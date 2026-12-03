#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PostStudio imports HTTP requests, detects missing fields, and saves runs for review.

Paste a tool configuration, cURL command, raw HTTP request, or JSON body.
The preview renders placeholders and body fields before sending the request.
The local SQLite library stores templates, test cases, and run data.
Templates and run data can contain private information.
"""

import json
import os
import re
import shlex
import sqlite3
import sys
import threading
import queue
import time
from datetime import datetime
from urllib.parse import urlparse, urlunparse

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import secretstore
import theme as mt
from core import (placeholders, render, phase_timings, send_request,
                  lint_config, SEV_ORDER)

# The executable stores its library beside the app outside the temporary bundle.
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR
DB_PATH = os.path.join(APP_DIR, "post_studio.db")


def resource(name):
    """Find a resource beside the app or inside the executable bundle."""
    for base in (APP_DIR, BUNDLE_DIR):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return os.path.join(APP_DIR, name)

SECRET_RE = re.compile(r"(passwor[dt]|pwd|(^|[_.])pw([_.]|$)|secret|token|apikey|api_key|"
                       r"credential|bearer|private)", re.I)
LOGINISH_RE = re.compile(r"(user$|userlogin|username|user_name|login|account)", re.I)
EMAILISH_RE = re.compile(r"(e?mail)", re.I)
METHOD_RE = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(\S+)(\s+HTTP/[\d.]+)?\s*$",
                       re.I)


# ============================================================ Parser

class ParseResult(dict):
    """kind, url, method, headers{}, body, schema{properties, required}, notes[]"""


def _flatten_headers(hdrs):
    if isinstance(hdrs, dict):
        return {str(k): str(v) for k, v in hdrs.items()}
    out = {}
    for h in hdrs or []:
        if isinstance(h, dict):
            n = h.get("name") or h.get("key")
            if n:
                out[str(n)] = str(h.get("value", ""))
    return out


def parse_tool_config(obj):
    "Parse a tool or web service configuration with request and parameters keys."
    req = obj.get("request") or {}
    schema = obj.get("parameters") or obj.get("input_schema") or {}
    if isinstance(schema, dict) and "function" in obj:
        schema = (obj.get("function") or {}).get("parameters", schema)
    body = ""
    pd = req.get("postData")
    if isinstance(pd, dict):
        body = pd.get("text", "")
        if not body and "params" in pd:
            body = json.dumps(pd["params"], ensure_ascii=False)
    elif isinstance(req.get("body"), str):
        body = req["body"]
    elif isinstance(req.get("body"), (dict, list)):
        body = json.dumps(req["body"], ensure_ascii=False)
    elif isinstance(obj.get("body"), (dict, list)):
        body = json.dumps(obj["body"], ensure_ascii=False)
    return ParseResult(
        kind="tool-config",
        name=obj.get("name") or "",
        description=obj.get("description") or "",
        url=req.get("url") or obj.get("url") or "",
        method=(req.get("method") or obj.get("method") or "POST").upper(),
        headers=_flatten_headers(req.get("headers") or obj.get("headers")),
        body=body,
        schema=schema if isinstance(schema, dict) else {},
        timeout_ms=req.get("timeout_ms") or obj.get("timeout_ms"),
        notes=[],
    )


def parse_curl(text):
    "Parse a cURL command copied from developer tools or a terminal."
    t = text.strip()
    t = re.sub(r"\\\s*\n", " ", t)      # Bash continuation
    t = re.sub(r"\^\s*\n", " ", t)      # cmd.exe continuation
    t = re.sub(r"`\s*\n", " ", t)       # PowerShell continuation
    t = t.replace("\n", " ")
    try:
        parts = shlex.split(t, posix=True)
    except ValueError:
        parts = shlex.split(t.replace("'", '"'), posix=False)
        parts = [p.strip('"') for p in parts]
    url, method, body = "", "", ""
    headers, notes = {}, []
    i = 0
    while i < len(parts):
        p = parts[i]
        nxt = parts[i + 1] if i + 1 < len(parts) else ""
        low = p.lower()
        if low == "curl":
            pass
        elif low in ("-x", "--request"):
            method = nxt.upper(); i += 1
        elif low in ("-h", "--header"):
            if ":" in nxt:
                k, v = nxt.split(":", 1)
                headers[k.strip()] = v.strip()
            i += 1
        elif low in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii"):
            body = nxt; i += 1
        elif low == "--json":
            body = nxt
            headers.setdefault("Content-Type", "application/json")
            i += 1
        elif low == "--url":
            url = nxt; i += 1
        elif low in ("-u", "--user"):
            notes.append("cURL Basic Auth (-u) was detected. Configure it as a header or "
                         "use a field value.")
            i += 1
        elif low in ("-b", "--cookie"):
            headers["Cookie"] = nxt; i += 1
        elif low.startswith("-"):
            pass
        elif not url:
            url = p
        i += 1
    if not method:
        method = "POST" if body else "GET"
    return ParseResult(kind="curl", name="", description="", url=url, method=method,
                       headers=headers, body=body, schema={}, notes=notes)


def parse_raw_http(text):
    "Parse a raw HTTP request line, headers, a blank line, and an optional body."
    lines = text.replace("\r\n", "\n").split("\n")
    m = METHOD_RE.match(lines[0].strip())
    method, target = m.group(1).upper(), m.group(2)
    headers = {}
    idx = 1
    while idx < len(lines) and lines[idx].strip():
        if ":" in lines[idx]:
            k, v = lines[idx].split(":", 1)
            headers[k.strip()] = v.strip()
        idx += 1
    body = "\n".join(lines[idx + 1:]).strip()
    if target.lower().startswith("http"):
        url = target
    else:
        host = headers.get("Host") or headers.get("host") or ""
        scheme = "http" if host.endswith(":80") else "https"
        url = urlunparse((scheme, host, target, "", "", "")) if host else target
    notes = [] if headers.get("Host") or target.lower().startswith("http") else \
        ["No Host header found. Enter the target URL above."]
    return ParseResult(kind="raw-http", name="", description="", url=url, method=method,
                       headers=headers, body=body, schema={}, notes=notes)


def detect_and_parse(text):
    "Detect and parse the input format. Raise ValueError with an explanation."
    t = (text or "").strip()
    if not t:
        raise ValueError("Paste a request first.")
    if t.lower().startswith("curl ") or t.lower().startswith("curl."):
        return parse_curl(t)
    if METHOD_RE.match(t.split("\n")[0].strip()):
        return parse_raw_http(t)
    try:
        obj = json.loads(t)
    except Exception as exc:
        raise ValueError("Unrecognized format. Expected a tool configuration, "
                         "cURL command, raw HTTP request, or JSON body.\n"
                         "JSON error: %s" % exc)
    if isinstance(obj, dict) and ("request" in obj or "url" in obj):
        return parse_tool_config(obj)
    if isinstance(obj, dict) and ("input_schema" in obj or "parameters" in obj or "function" in obj):
        r = parse_tool_config(obj)
        if not r["url"]:
            r["notes"].append("The tool schema has no URL. Enter the target URL above.")
        if not r["body"]:
            r["notes"].append("The schema has no body. Enter one in the template editor "
                              "using {{name}} for placeholders.")
        return r
    # Standalone JSON body
    return ParseResult(kind="json-body", name="", description="",
                       url="", method="POST",
                       headers={"Content-Type": "application/json; charset=utf-8"},
                       body=json.dumps(obj, ensure_ascii=False, indent=2), schema={},
                       notes=["Imported a JSON body. Enter the target URL above."])


# ============================================================ Field mapping

def walk_empty_strings(obj, path=()):
    "Yield paths whose values are empty strings."
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(walk_empty_strings(v, path + (k,)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(walk_empty_strings(v, path + (i,)))
    elif isinstance(obj, str) and obj.strip() == "":
        out.append(path)
    return out


def set_by_path(obj, path, value):
    cur = obj
    for key in path[:-1]:
        cur = cur[key]
    cur[path[-1]] = value


def norm(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def analyze(parsed):
    """Detect fields from placeholders, schema parameters, and empty body values.

    Return (fields, notes). A field's path is set for an empty JSON value.
    """
    notes = list(parsed.get("notes") or [])
    body = parsed.get("body") or ""
    url = parsed.get("url") or ""
    hdr_text = "\n".join("%s: %s" % kv for kv in (parsed.get("headers") or {}).items())
    schema = parsed.get("schema") or {}
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])

    ph_body = [n for n, _ in placeholders(body)]
    ph_other = [n for n, _ in placeholders(url + "\n" + hdr_text)]
    ph_all = []
    for n in ph_body + ph_other:
        if n not in ph_all:
            ph_all.append(n)

    by_norm = {norm(k): k for k in props.keys()}
    fields, seen = [], set()

    for name in ph_all:
        key = by_norm.get(norm(name))
        spec = props.get(key, {}) if key else {}
        where = "Body" if name in ph_body else "URL/Header"
        fields.append({
            "name": name, "label": name, "kind": "placeholder",
            "source": "Placeholder in %s%s" % (where, " + Schema" if key else ""),
            "required": (key in required) if key else True,
            "enum": spec.get("enum"), "default": spec.get("default", ""),
            "description": spec.get("description", ""),
            "secret": bool(SECRET_RE.search(name)),
            "path": None,
            "mapped": bool(key),
        })
        seen.add(norm(name))

    for key, spec in props.items():
        if norm(key) in seen:
            continue
        fields.append({
            "name": key, "label": key, "kind": "schema-only",
            "source": "Declared in schema only",
            "required": key in required, "enum": spec.get("enum"),
            "default": spec.get("default", ""), "description": spec.get("description", ""),
            "secret": bool(SECRET_RE.search(key)), "path": None, "mapped": True,
        })
        seen.add(norm(key))

    # Detect empty body fields, including username and password fields.
    try:
        body_obj = json.loads(render(body, {n: "x" for n in ph_all}, "json"))
    except Exception:
        body_obj = None
    if isinstance(body_obj, (dict, list)):
        for path in walk_empty_strings(body_obj):
            leaf = str(path[-1])
            pretty = ".".join(str(p) for p in path)
            is_cred = bool(SECRET_RE.search(leaf) or LOGINISH_RE.search(leaf))
            fields.append({
                "name": "body:" + pretty, "label": pretty, "kind": "body-gap",
                "source": "Empty field in body" + (" (credentials)" if is_cred else ""),
                "required": is_cred, "enum": None, "default": "",
                "description": "Fill in this empty string before sending."
                               if is_cred else "Check whether this value should stay empty.",
                "secret": bool(SECRET_RE.search(leaf)), "path": list(path), "mapped": True,
            })

    unmapped = [f["name"] for f in fields if f["kind"] == "placeholder" and not f["mapped"]]
    if unmapped:
        notes.append("Placeholder without a schema entry: %s. Treated as required."
                     % ", ".join(unmapped))
    only_schema = [f["name"] for f in fields if f["kind"] == "schema-only"]
    if only_schema:
        notes.append("Schema fields unused in the body: %s." % ", ".join(only_schema))
    if not parsed.get("url"):
        notes.append("Enter a target URL before sending.")
    return fields, notes


def validate(fields, values, parsed, rendered_body, rendered_url):
    """Return checklist rows (status, field, message)."""
    items = []
    for f in fields:
        name, val = f["name"], str(values.get(f["name"], ""))
        if not val.strip():
            if f["required"]:
                items.append(("REQUIRED", f["label"],
                              "Required field is empty." +
                              (" Credential field." if f["secret"] else "") +
                              ((" " + f["description"]) if f["description"] else "")))
            elif f["kind"] != "schema-only":
                items.append(("NOTE", f["label"], "Optional field is empty."))
            continue
        if f["enum"] and val not in f["enum"]:
            items.append(("INVALID", f["label"],
                          "'%s' is not an allowed value. Choose one of: %s"
                          % (val, ", ".join(f["enum"]))))
        if EMAILISH_RE.search(name) and "@" not in val:
            items.append(("INVALID", f["label"], "Enter a valid email address."))
    if not rendered_url:
        items.append(("REQUIRED", "URL", "Enter a target URL."))
    elif not rendered_url.lower().startswith(("http://", "https://")):
        items.append(("INVALID", "URL", "The URL must begin with http:// or https://."))
    left = sorted({r for _, r in placeholders(rendered_body + " " + rendered_url)})
    if left:
        items.append(("REQUIRED", "Placeholders", "Unresolved: %s" % ", ".join(left)))
    ct = {k.lower(): v for k, v in (parsed.get("headers") or {}).items()}.get("content-type", "")
    if "json" in ct.lower() or rendered_body.strip().startswith(("{", "[")):
        try:
            json.loads(rendered_body)
        except Exception as exc:
            items.append(("INVALID", "Body", "Invalid JSON: %s" % exc))
    order = {"REQUIRED": 0, "INVALID": 1, "NOTE": 2, "OK": 3}
    items.sort(key=lambda i: order.get(i[0], 9))
    return items


def build_request(parsed, fields, values):
    "Render the URL, headers, and body. Return (url, headers, body, note)."
    vals = {f["name"]: values.get(f["name"], "") for f in fields}
    url = render(parsed.get("url") or "", vals, "raw")
    headers = {k: render(v, vals, "raw") for k, v in (parsed.get("headers") or {}).items()}
    body = render(parsed.get("body") or "", vals, "json")
    note = ""
    gaps = [f for f in fields if f.get("path") and str(values.get(f["name"], "")).strip()]
    if gaps:
        try:
            obj = json.loads(body)
            for f in gaps:
                set_by_path(obj, [int(p) if isinstance(p, int) else p for p in f["path"]],
                            values[f["name"]])
            body = json.dumps(obj, ensure_ascii=False, indent=2)
        except Exception as exc:
            note = "Could not fill empty body fields (%s). The body must be valid JSON." % exc
    if "json" in json.dumps(headers).lower() or body.strip().startswith(("{", "[")):
        for k in list(headers):
            if k.lower() == "content-type" and "charset" not in headers[k].lower():
                headers[k] = headers[k].split(";")[0].strip() + "; charset=utf-8"
    return url, headers, body, note


def classify(result):
    if result.get("error"):
        return "ERROR", result["error"]
    status = result.get("status") or 0
    body = result.get("text", "")
    info = ""
    try:
        data = json.loads(body)
    except Exception:
        data = None
    if isinstance(data, dict):
        if data.get("Error"):
            err = data["Error"]
            return "API ERROR", "%s: %s" % (err.get("ErrorCode"), err.get("ErrorMessage"))
        for k in ("TicketNumber", "TicketID", "id", "Id", "ID"):
            if data.get(k):
                info = "%s=%s" % (k, data[k])
                break
        if not info:
            info = json.dumps(data, ensure_ascii=False)[:200]
    else:
        info = (body or "")[:200]
    if 200 <= status < 300:
        return "OK", info or ("HTTP %s" % status)
    return "HTTP %s" % status, info


# ============================================================ SQLite library

class Store:
    def __init__(self, path=DB_PATH):
        self.cx = sqlite3.connect(path, check_same_thread=False)
        self.cx.row_factory = sqlite3.Row
        self.cx.executescript("""
        CREATE TABLE IF NOT EXISTS posts(
            id INTEGER PRIMARY KEY, name TEXT UNIQUE, kind TEXT,
            created TEXT, updated TEXT, parsed TEXT, source TEXT);
        CREATE TABLE IF NOT EXISTS valuesets(
            id INTEGER PRIMARY KEY, post_id INTEGER, name TEXT, updated TEXT, vals TEXT,
            UNIQUE(post_id, name));
        CREATE TABLE IF NOT EXISTS secrets(
            post_id INTEGER, field TEXT, blob BLOB,
            PRIMARY KEY(post_id, field));
        CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, post_id INTEGER, ts TEXT, verdict TEXT, info TEXT,
            status INTEGER, dns REAL, tcp REAL, tls REAL, ttfb REAL, total REAL,
            req_url TEXT, req_body TEXT, resp_body TEXT, vals TEXT);
        """)
        self.cx.commit()

    # posts
    def save_post(self, name, parsed, source):
        now = datetime.now().isoformat(timespec="seconds")
        cur = self.cx.execute("SELECT id FROM posts WHERE name=?", (name,))
        row = cur.fetchone()
        if row:
            self.cx.execute("UPDATE posts SET kind=?,updated=?,parsed=?,source=? WHERE id=?",
                            (parsed["kind"], now, json.dumps(parsed, ensure_ascii=False),
                             source, row["id"]))
            pid = row["id"]
        else:
            cur = self.cx.execute(
                "INSERT INTO posts(name,kind,created,updated,parsed,source) VALUES(?,?,?,?,?,?)",
                (name, parsed["kind"], now, now, json.dumps(parsed, ensure_ascii=False), source))
            pid = cur.lastrowid
        self.cx.commit()
        return pid

    def posts(self):
        return self.cx.execute("SELECT * FROM posts ORDER BY name").fetchall()

    def post(self, pid):
        return self.cx.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()

    def rename_post(self, pid, name):
        self.cx.execute("UPDATE posts SET name=? WHERE id=?", (name, pid))
        self.cx.commit()

    def rename_valueset(self, vid, name):
        self.cx.execute("UPDATE valuesets SET name=? WHERE id=?", (name, vid))
        self.cx.commit()

    def delete_post(self, pid):
        self.cx.execute("DELETE FROM runs WHERE post_id=?", (pid,))
        self.cx.execute("DELETE FROM valuesets WHERE post_id=?", (pid,))
        self.cx.execute("DELETE FROM secrets WHERE post_id=?", (pid,))
        self.cx.execute("DELETE FROM posts WHERE id=?", (pid,))
        self.cx.commit()

    # value sets
    def save_values(self, pid, name, vals):
        now = datetime.now().isoformat(timespec="seconds")
        self.cx.execute("INSERT INTO valuesets(post_id,name,updated,vals) VALUES(?,?,?,?) "
                        "ON CONFLICT(post_id,name) DO UPDATE SET updated=?,vals=?",
                        (pid, name, now, json.dumps(vals, ensure_ascii=False), now,
                         json.dumps(vals, ensure_ascii=False)))
        self.cx.commit()

    def valuesets(self, pid):
        return self.cx.execute("SELECT * FROM valuesets WHERE post_id=? ORDER BY name",
                               (pid,)).fetchall()

    def delete_valueset(self, vid):
        self.cx.execute("DELETE FROM valuesets WHERE id=?", (vid,))
        self.cx.commit()

    # Encrypted credentials (see secretstore.py)
    def save_secrets(self, pid, mapping):
        "Encrypt and store field values. Remove values when their input is empty."
        stored = 0
        for field, value in mapping.items():
            if not str(value):
                self.cx.execute("DELETE FROM secrets WHERE post_id=? AND field=?",
                                (pid, field))
                continue
            blob = secretstore.protect(value)
            if blob is None:
                continue
            self.cx.execute("INSERT INTO secrets(post_id,field,blob) VALUES(?,?,?) "
                            "ON CONFLICT(post_id,field) DO UPDATE SET blob=?",
                            (pid, field, blob, blob))
            stored += 1
        self.cx.commit()
        return stored

    def secrets(self, pid):
        "Return the values Windows can decrypt for the current user."
        out = {}
        for row in self.cx.execute("SELECT field, blob FROM secrets WHERE post_id=?",
                                   (pid,)):
            val = secretstore.unprotect(row["blob"])
            if val is not None:
                out[row["field"]] = val
        return out

    def has_secrets(self, pid):
        return bool(self.cx.execute("SELECT 1 FROM secrets WHERE post_id=? LIMIT 1",
                                    (pid,)).fetchone())

    def delete_secrets(self, pid):
        self.cx.execute("DELETE FROM secrets WHERE post_id=?", (pid,))
        self.cx.commit()

    # runs
    def add_run(self, pid, ph, r, url, body, vals):
        verdict, info = classify(r)
        self.cx.execute(
            "INSERT INTO runs(post_id,ts,verdict,info,status,dns,tcp,tls,ttfb,total,"
            "req_url,req_body,resp_body,vals) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, datetime.now().isoformat(timespec="seconds"), verdict, info,
             r.get("status"), ph.get("dns_ms"), ph.get("tcp_ms"), ph.get("tls_ms"),
             r.get("ttfb_ms"), r.get("total_ms"), url, body, r.get("text") or r.get("error"),
             json.dumps(vals, ensure_ascii=False)))
        self.cx.commit()

    def runs(self, pid, limit=200):
        return self.cx.execute("SELECT * FROM runs WHERE post_id=? ORDER BY id DESC LIMIT ?",
                               (pid, limit)).fetchall()

    def run(self, rid):
        return self.cx.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()


def strip_secrets(fields, values):
    "Omit recognized secret fields from the saved form values."
    secret = {f["name"] for f in fields if f["secret"]}
    return {k: v for k, v in values.items() if k not in secret}


# ============================================================ Import dialog

class PasteDialog(tk.Toplevel):
    def __init__(self, master, theme=None):
        super().__init__(master)
        self.title("Paste request")
        self.geometry("960x680")
        self.configure(bg=mt.CANVAS)
        self.transient(master)
        self.result = None
        self.parsed = None
        self.th = theme or mt.apply(self)
        th = self.th
        try:
            self.iconbitmap(resource("post_studio.ico"))
        except Exception:
            pass

        th.header(self, "Paste request", "Automatically detects the request format",
                  byline="by KeRnWS")
        wrap = ttk.Frame(self, padding=12)
        wrap.pack(fill="both", expand=True)

        ttk.Label(wrap, text="Paste a tool configuration or schema, a cURL command, "
                             "a raw HTTP request, or a JSON body.",
                  wraplength=900).pack(anchor="w", pady=(0, 8))

        card, body = th.card(wrap, "Source")
        card.pack(fill="both", expand=True)
        self.txt = th.text(body, height=16, wrap="none", undo=True)
        self.txt.pack(fill="both", expand=True)

        row = ttk.Frame(wrap)
        row.pack(fill="x", pady=10)
        ttk.Button(row, text="From clipboard",
                   command=self.from_clipboard).pack(side="left")
        ttk.Button(row, text="From file", command=self.from_file).pack(side="left", padx=6)
        ttk.Button(row, text="Analyze", style="Accent.TButton",
                   command=self.analyze).pack(side="left")
        ttk.Label(row, text="NAME", style="Section.TLabel").pack(side="left", padx=(18, 6))
        self.name_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.name_var, width=30).pack(side="left")

        card2, body2 = th.card(wrap, "Import summary")
        card2.pack(fill="x")
        self.out = th.text(body2, height=11, wrap="word")
        self.out.pack(fill="x")

        br = ttk.Frame(wrap)
        br.pack(fill="x", pady=(10, 0))
        self.ok_btn = ttk.Button(br, text="Import", style="Accent.TButton",
                                 command=self.accept, state="disabled")
        self.ok_btn.pack(side="right")
        ttk.Button(br, text="Cancel", style="Ghost.TButton",
                   command=self.destroy).pack(side="right", padx=8)
        self.txt.focus_set()
        self.grab_set()

    def from_clipboard(self):
        try:
            data = self.clipboard_get()
        except Exception:
            messagebox.showinfo("Clipboard", "The clipboard is empty.", parent=self)
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", data)
        self.analyze()

    def from_file(self):
        p = filedialog.askopenfilename(parent=self, initialdir=APP_DIR,
                                       filetypes=[("JSON/Text", "*.json *.txt *.sh"),
                                                  ("All files", "*.*")])
        if not p:
            return
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", fh.read())
        if not self.name_var.get():
            self.name_var.set(os.path.splitext(os.path.basename(p))[0])
        self.analyze()

    def analyze(self):
        raw = self.txt.get("1.0", "end-1c")
        self.out.delete("1.0", "end")
        try:
            parsed = detect_and_parse(raw)
        except ValueError as exc:
            self.out.insert("1.0", "FORMAT NOT RECOGNIZED\n\n%s" % exc)
            self.ok_btn.config(state="disabled")
            return
        fields, notes = analyze(parsed)
        self.parsed = parsed
        self.source = raw
        if not self.name_var.get():
            self.name_var.set(parsed.get("name") or
                              (urlparse(parsed["url"]).path.rsplit("/", 1)[-1] or "post") or "post")
        lines = ["FORMAT: %s" % parsed["kind"],
                 "%s %s" % (parsed["method"], parsed["url"] or "(no URL)"),
                 "Headers: %s" % (", ".join(parsed["headers"]) or "-"),
                 "Body: %d characters" % len(parsed["body"] or ""),
                 "",
                 "Detected fields: %d" % len(fields)]
        for f in fields:
            lines.append("  %-28s %s%s" % (f["label"], f["source"],
                                           "  [REQUIRED]" if f["required"] else ""))
        if notes:
            lines.append("")
            lines.extend("Note: " + n for n in notes)
        self.out.insert("1.0", "\n".join(lines))
        self.ok_btn.config(state="normal")

    def accept(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Name", "Enter a name for the library.", parent=self)
            return
        self.result = (name, self.parsed, self.source)
        self.destroy()


# ============================================================ Main window

class Studio(ttk.Frame):
    def __init__(self, master, theme=None):
        super().__init__(master, padding=0)
        self.pack(fill="both", expand=True)
        self.th = theme or mt.apply(master)
        self.store = Store()
        self.q = queue.Queue()
        self.session = None
        self.pid = None
        self.vs_id = None
        self.vs_name = ""
        self.parsed = None
        self.fields = []
        self.widgets = {}
        self.notes = []
        self._build()
        self.after(120, self._poll)
        self.bootstrap()

    # ---------------- layout
    def _build(self):
        th = self.th
        th.header(self, "PostStudio", "Check, send, and replay HTTP requests",
                  byline="by KeRnWS")
        root = ttk.Frame(self, padding=(12, 10, 12, 8))
        root.pack(fill="both", expand=True)

        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=(0, 10))
        ttk.Button(bar, text="Paste request", style="Accent.TButton",
                   command=self.paste_post).pack(side="left")
        ttk.Button(bar, text="Rename", style="Ghost.TButton",
                   command=self.rename_post).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Delete request", style="Danger.TButton",
                   command=self.delete_post).pack(side="left", padx=6)
        ttk.Button(bar, text="Edit template",
                   command=self.edit_template).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Browser mode",
                   command=self.open_browser_mode).pack(side="left")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Button(bar, text="Check", command=self.check).pack(side="left")
        self.send_btn = ttk.Button(bar, text="Send", style="Accent.TButton",
                                   command=self.send)
        self.send_btn.pack(side="left", padx=6)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Button(bar, text="Save test case", style="Ghost.TButton",
                   command=self.save_valueset).pack(side="left")
        ttk.Button(bar, text="Delete test case", style="Ghost.TButton",
                   command=self.delete_valueset).pack(side="left", padx=6)
        self.hint = ttk.Label(bar, text="Ready", style="Status.TLabel")
        self.hint.pack(side="right")
        self.vs_lbl = ttk.Label(bar, text="", style="Section.TLabel",
                                foreground=mt.GREY_MUTED)
        self.vs_lbl.pack(side="right", padx=14)

        split = ttk.Panedwindow(root, orient="horizontal")
        split.pack(fill="both", expand=True)
        libwrap, libf = th.card(split, "Library")
        midf = ttk.Frame(split)
        rightf = ttk.Frame(split)
        split.add(libwrap, weight=1)
        split.add(midf, weight=2)
        split.add(rightf, weight=3)

        # --- Library
        self.lib = ttk.Treeview(libf, show="tree", selectmode="browse")
        self.lib.pack(fill="both", expand=True)
        self.lib.bind("<<TreeviewSelect>>", self.on_lib_select)

        # --- Target, checklist, and fields
        tgtwrap, tgt = th.card(midf, "Target")
        tgtwrap.pack(fill="x", padx=(10, 0))
        self.method_var = tk.StringVar(value="POST")
        ttk.Combobox(tgt, textvariable=self.method_var, width=8, state="readonly",
                     values=["POST", "PUT", "PATCH", "GET", "DELETE"]).grid(row=0, column=0)
        self.url_var = tk.StringVar()
        ttk.Entry(tgt, textvariable=self.url_var).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        tgt.columnconfigure(1, weight=1)
        opt = ttk.Frame(tgt, style="White.TFrame")
        opt.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(opt, text="TIMEOUT (S)", style="Section.TLabel",
                  background=mt.WHITE).pack(side="left")
        self.timeout_var = tk.StringVar(value="15")
        ttk.Entry(opt, textvariable=self.timeout_var, width=5).pack(side="left", padx=(6, 14))
        self.verify_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="Verify TLS", variable=self.verify_var,
                        style="Toggle.TCheckbutton").pack(side="left")
        self.keep_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="Keep-Alive", variable=self.keep_var,
                        style="Toggle.TCheckbutton").pack(side="left", padx=8)
        self.remember_var = tk.BooleanVar(value=False)
        self.remember_cb = ttk.Checkbutton(
            opt, text="Remember credentials", variable=self.remember_var,
            style="Toggle.TCheckbutton", command=self.toggle_remember)
        self.remember_cb.pack(side="left")
        if not secretstore.AVAILABLE:
            self.remember_cb.state(["disabled"])

        chkwrap, chk = th.card(midf, "Checklist")
        chkwrap.pack(fill="x", pady=10, padx=(10, 0))
        self.chk = ttk.Treeview(chk, columns=("status", "field", "message"),
                                show="headings", height=7)
        for c, w, t in (("status", 90, "STATUS"), ("field", 140, "FIELD"),
                        ("message", 420, "DETAILS")):
            self.chk.heading(c, text=t)
            self.chk.column(c, width=w, anchor="w")
        self.chk.pack(fill="both", expand=True)
        th.tag_colors(self.chk)

        formwrap, formf = th.card(midf, "Fields")
        formwrap.pack(fill="both", expand=True, padx=(10, 0))
        canvas = tk.Canvas(formf, highlightthickness=0, width=380, bg=mt.WHITE)
        sb = ttk.Scrollbar(formf, orient="vertical", command=canvas.yview)
        self.form = ttk.Frame(canvas, style="White.TFrame")
        self.form.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=self.form, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))

        # --- Detail tabs
        nb = ttk.Notebook(rightf)
        nb.pack(fill="both", expand=True, padx=(10, 0))
        self.nb = nb
        self.t_req = self._text_tab(nb, "Request")
        self.t_resp = self._text_tab(nb, "Response")

        # --- Template editor
        vf = ttk.Frame(nb, style="White.TFrame", padding=10)
        nb.add(vf, text="Template")
        ttk.Label(vf, text="HEADERS   One per line: Name: Value",
                  style="Section.TLabel", background=mt.WHITE).pack(anchor="w")
        self.t_hdr = th.text(vf, height=4, wrap="none")
        self.t_hdr.pack(fill="x", pady=(3, 10))
        ttk.Label(vf, text="BODY TEMPLATE   Use {{name}} for placeholders",
                  style="Section.TLabel", background=mt.WHITE).pack(anchor="w")
        # Pack the buttons first so the editor cannot crowd them out.
        # Keep the action row visible when the window is resized.
        vb = ttk.Frame(vf, style="White.TFrame")
        vb.pack(side="bottom", fill="x", pady=(10, 0))
        self.t_tpl = th.text(vf, wrap="none", height=6)
        self.t_tpl.pack(fill="both", expand=True, pady=(3, 0))
        ttk.Button(vb, text="Save", style="Accent.TButton",
                   command=self.save_post_changes).pack(side="left")
        ttk.Button(vb, text="Apply for this session",
                   command=self.apply_template).pack(side="left", padx=8)
        ttk.Button(vb, text="Revert", style="Ghost.TButton",
                   command=self.load_template).pack(side="left")
        self.vhint = ttk.Label(vb, text="", background=mt.WHITE, foreground=mt.GREY_MUTED)
        self.vhint.pack(side="left", padx=14)

        hf = ttk.Frame(nb, style="White.TFrame", padding=10)
        nb.add(hf, text="History")
        cols = ("ts", "verdict", "status", "dns", "tcp", "tls", "ttfb", "total", "info")
        self.hist = ttk.Treeview(hf, columns=cols, show="headings")
        widths = {"ts": 140, "verdict": 90, "status": 55, "dns": 50, "tcp": 50, "tls": 50,
                  "ttfb": 60, "total": 60, "info": 260}
        for c in cols:
            self.hist.heading(c, text=c.upper())
            self.hist.column(c, width=widths[c],
                             anchor="w" if c in ("ts", "verdict", "info") else "e")
        self.hstat = th.text(hf, height=7, wrap="none")
        self.hstat.pack(side="bottom", fill="x")
        hb = ttk.Frame(hf, style="White.TFrame")
        hb.pack(side="bottom", fill="x", pady=8)
        ttk.Button(hb, text="Load values from this run",
                   command=self.load_run_values).pack(side="left")
        ttk.Button(hb, text="Send again", style="Accent.TButton",
                   command=self.resend_run).pack(side="left", padx=8)
        self.hist.pack(fill="both", expand=True)
        th.tag_colors(self.hist)
        self.hist.bind("<<TreeviewSelect>>", self.on_run_select)

        af = ttk.Frame(nb, style="White.TFrame", padding=10)
        nb.add(af, text="Analysis")
        self.atree = ttk.Treeview(af, columns=("sev", "title"), show="headings")
        self.atree.heading("sev", text="SEVERITY")
        self.atree.heading("title", text="FINDING")
        self.atree.column("sev", width=90)
        self.atree.column("title", width=460)
        self.adetail = th.text(af, height=10, wrap="word", mono=False)
        self.adetail.pack(side="bottom", fill="x", pady=(8, 0))
        self.atree.pack(fill="both", expand=True)
        th.tag_colors(self.atree)
        self.atree.bind("<<TreeviewSelect>>", self.show_finding)
        self.findings = []

        self.t_log = self._text_tab(nb, "Log")

        # --- Footer
        foot = ttk.Frame(root)
        foot.pack(fill="x", pady=(8, 0))
        ttk.Separator(foot, orient="horizontal").pack(fill="x", pady=(0, 6))
        self.foot = ttk.Label(foot, text="Library: %s" % DB_PATH,
                              foreground=mt.GREY_MUTED, font=th.f_small)
        self.foot.pack(side="left")
        ttk.Label(foot, text="PostStudio by KeRnWS", style="Section.TLabel",
                  foreground=mt.GREY_MUTED).pack(side="right")

    def _text_tab(self, nb, title):
        f = ttk.Frame(nb, style="White.TFrame", padding=10)
        nb.add(f, text=title)
        t = self.th.text(f, wrap="none")
        ys = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        xs = ttk.Scrollbar(f, orient="horizontal", command=t.xview)
        t.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        t.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        return t

    # ---------------- Library
    def bootstrap(self):
        "Load request files beside the application on first launch."
        if not self.store.posts():
            seeds = [f for f in sorted(os.listdir(APP_DIR))
                     if f.endswith(".json") and f != "post_studio.db"]
            if not seeds and os.path.exists(resource("example_post.json")):
                seeds = ["example_post.json"]
            for fname in seeds:
                path = resource(fname)
                try:
                    raw = open(path, encoding="utf-8").read()
                    parsed = detect_and_parse(raw)
                except Exception:
                    continue  # Skip files that cannot be parsed as requests.
                if not parsed.get("url") and not parsed.get("body"):
                    continue
                name = parsed.get("name") or os.path.splitext(fname)[0]
                try:
                    self.store.save_post(name, parsed, raw)
                    self.log("Imported '%s' into the library." % fname)
                except Exception as exc:
                    self.log("Could not import %s: %s" % (fname, exc))
        self.refresh_lib()
        first = self.lib.get_children()
        if first:
            self.lib.selection_set(first[0])
            self.lib.focus(first[0])

    def refresh_lib(self, select_pid=None, select_iid=None):
        """Rebuild the library tree while preserving its current selection."""
        previous = self.lib.selection()[0] if self.lib.selection() else None
        self.lib.delete(*self.lib.get_children())
        for p in self.store.posts():
            node = self.lib.insert("", "end", iid="p%d" % p["id"],
                                   text="%s  [%s]" % (p["name"], p["kind"]), open=True)
            for v in self.store.valuesets(p["id"]):
                self.lib.insert(node, "end", iid="v%d" % v["id"],
                                text="  Test case: " + v["name"])
            n = len(self.store.runs(p["id"]))
            if n:
                self.lib.insert(node, "end", iid="r%d" % p["id"], text="  Runs: %d" % n)
        for target in (select_iid, previous,
                       ("p%d" % select_pid) if select_pid else None):
            if target and self.lib.exists(target):
                self.lib.selection_set(target)
                self.lib.focus(target)
                self.lib.see(target)
                break

    def on_lib_select(self, _e=None):
        """Load a selection only when it changes so pending edits and form values survive."""
        sel = self.lib.selection()
        if not sel:
            return
        iid = sel[0]
        if iid.startswith("p"):
            pid = int(iid[1:])
            # Load a different request, or leave its current test case.
            # Keep current edits if the request itself is already selected.
            # Rebuilding the library can trigger this handler.
            if pid != self.pid or self.vs_id:
                self.load_post(pid)
        elif iid.startswith("v"):
            vid = int(iid[1:])
            if vid == self.vs_id:
                return
            row = self.store.cx.execute("SELECT * FROM valuesets WHERE id=?",
                                        (vid,)).fetchone()
            if row:
                if self.pid != row["post_id"]:
                    self.load_post(row["post_id"])
                self.fill(json.loads(row["vals"]))
                self.set_active_valueset(vid, row["name"])
                self.log("Loaded test case '%s'." % row["name"])
                self.check()
        elif iid.startswith("r"):
            pid = int(iid[1:])
            if pid != self.pid:
                self.load_post(pid)
            self.nb.select(3)

    # ---------------- Credentials
    def secret_values(self):
        return {f["name"]: self.values().get(f["name"], "")
                for f in self.fields if f["secret"]}

    def toggle_remember(self):
        "Save or clear credentials when the toggle changes."
        if not self.pid:
            self.remember_var.set(False)
            return
        if self.remember_var.get():
            if not secretstore.AVAILABLE:
                self.remember_var.set(False)
                messagebox.showinfo("Credentials", secretstore.describe())
                return
            n = self.store.save_secrets(self.pid, self.secret_values())
            self.log("Remembered credentials (%d fields, %s)."
                     % (n, secretstore.describe()))
        else:
            self.store.delete_secrets(self.pid)
            self.log("Cleared remembered credentials.")
        self.build_form_keep_values()

    def remember_now(self):
        "Update remembered values after saving or sending."
        if self.pid and self.remember_var.get() and secretstore.AVAILABLE:
            self.store.save_secrets(self.pid, self.secret_values())

    def build_form_keep_values(self):
        keep = self.values()
        self.build_form()
        self.fill({k: v for k, v in keep.items() if k in self.widgets})

    def set_active_valueset(self, vid, name):
        self.vs_id = vid
        self.vs_name = name or ""
        self.vs_lbl.config(text=("Test case: %s" % name) if name else "",
                           foreground=mt.BLUE if name else mt.GREY_MUTED)

    def paste_post(self):
        dlg = PasteDialog(self.winfo_toplevel(), self.th)
        self.wait_window(dlg)
        if not dlg.result:
            return
        name, parsed, source = dlg.result
        pid = self.store.save_post(name, parsed, source)
        self.refresh_lib(pid)
        self.load_post(pid)
        self.log("Saved request '%s' (%s)." % (name, parsed["kind"]))

    def rename_post(self):
        "Rename the request or test case selected in the library."
        sel = self.lib.selection()
        if sel and sel[0].startswith("v"):
            vid, cur = self.selected_valueset()
            new = simpledialog.askstring("Rename test case", "New name:",
                                         initialvalue=cur, parent=self)
            if not new or not new.strip():
                return
            try:
                self.store.rename_valueset(vid, new.strip())
            except sqlite3.IntegrityError:
                messagebox.showerror("Rename",
                                     "A test case with this name already exists.")
                return
            if vid == self.vs_id:
                self.set_active_valueset(vid, new.strip())
            self.refresh_lib(self.pid, select_iid="v%d" % vid)
            self.log("Renamed test case '%s' to '%s'." % (cur, new.strip()))
            return
        if not self.pid:
            return
        cur = self.store.post(self.pid)["name"]
        new = simpledialog.askstring("Rename request", "New name:",
                                     initialvalue=cur, parent=self)
        if not new or not new.strip():
            return
        try:
            self.store.rename_post(self.pid, new.strip())
        except sqlite3.IntegrityError:
            messagebox.showerror("Rename", "A request with this name already exists.")
            return
        self.refresh_lib(self.pid, select_iid="p%d" % self.pid)
        self.log("Renamed request '%s' to '%s'." % (cur, new.strip()))

    def delete_post(self):
        if not self.pid:
            return
        name = self.store.post(self.pid)["name"]
        if messagebox.askyesno("Delete request", "Permanently delete '%s' and all its "
                                           "test cases and runs?\n\nThis action cannot be "
                                           "undone." % name):
            self.store.delete_post(self.pid)
            self.pid = None
            self.set_active_valueset(None, "")
            self.parsed = None
            self.fields = []
            for w in self.form.winfo_children():
                w.destroy()
            self.refresh_lib()
            self.log("Deleted request '%s'." % name)

    def save_valueset(self):
        """Save the form as a test case and suggest the current name when available."""
        if not self.pid:
            return
        name = simpledialog.askstring(
            "Save test case",
            "Test case name.\nUse an existing name to update that test case.",
            initialvalue=self.vs_name or "", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        known = {v["name"]: v["id"] for v in self.store.valuesets(self.pid)}
        update = name in known
        self.store.save_values(self.pid, name, strip_secrets(self.fields, self.values()))
        self.remember_now()
        vid = {v["name"]: v["id"] for v in self.store.valuesets(self.pid)}.get(name)
        self.set_active_valueset(vid, name)
        self.refresh_lib(self.pid, select_iid="v%d" % vid if vid else None)
        secrets = [f["label"] for f in self.fields if f["secret"]]
        self.log("Test case '%s' %s.%s" % (
            name, "updated" if update else "created",
            (" Omitted secret fields: %s" % ", ".join(secrets)) if secrets else ""))

    def selected_valueset(self):
        "Return the ID and name of the selected or active test case."
        sel = self.lib.selection()
        if sel and sel[0].startswith("v"):
            vid = int(sel[0][1:])
            row = self.store.cx.execute("SELECT * FROM valuesets WHERE id=?",
                                        (vid,)).fetchone()
            if row:
                return row["id"], row["name"]
        if self.vs_id:
            return self.vs_id, self.vs_name
        return None, None

    def delete_valueset(self):
        vid, name = self.selected_valueset()
        if not vid:
            messagebox.showinfo("Delete test case",
                                "Select a test case from the library.")
            return
        if messagebox.askyesno("Delete test case", "Delete test case '%s'?" % name):
            self.store.delete_valueset(vid)
            if vid == self.vs_id:
                self.set_active_valueset(None, "")
            self.refresh_lib(self.pid, select_iid="p%d" % self.pid)
            self.log("Deleted test case '%s'." % name)

    # ---------------- Load a request and its form
    def load_post(self, pid):
        row = self.store.post(pid)
        if not row:
            return
        self.pid = pid
        self.set_active_valueset(None, "")
        self.parsed = json.loads(row["parsed"])
        self.fields, self.notes = analyze(self.parsed)
        self.url_var.set(self.parsed.get("url") or "")
        self.method_var.set(self.parsed.get("method") or "POST")
        self.load_template()
        self.build_form()
        self.remember_var.set(self.store.has_secrets(pid))
        if self.remember_var.get():
            kept = self.store.secrets(pid)
            self.fill(kept)
            self.log("Loaded %d remembered credentials." % len(kept))
        self.refresh_history()
        self.run_lint()
        self.check()

    # ---------------- Browser mode
    def open_browser_mode(self):
        "Open the browser traffic inspection window."
        if getattr(self, "_browser_win", None) and self._browser_win.winfo_exists():
            self._browser_win.lift()
            self._browser_win.focus_force()
            return
        try:
            import browser_window
        except Exception as exc:
            messagebox.showerror("Browser mode", "Missing module: %s" % exc)
            return
        if not browser_window.cdp.available_browsers():
            messagebox.showerror("Browser mode",
                                 "Microsoft Edge or Google Chrome is required.\n"
                                 "Install one of these browsers to use browser mode.")
            return
        self._browser_win = browser_window.BrowserWindow(
            self.winfo_toplevel(), self.th, on_capture=self.add_captured_post)

    def add_captured_post(self, name, parsed):
        "Add a browser capture to the library."
        pid = self.store.save_post(name, parsed, json.dumps(parsed, ensure_ascii=False))
        self.refresh_lib(pid, select_iid="p%d" % pid)
        self.load_post(pid)
        self.log("Imported '%s' from the browser." % name)
        self.winfo_toplevel().lift()

    # ---------------- Edit templates
    def edit_template(self):
        "Open the template editor and focus the body field."
        if not self.parsed:
            messagebox.showinfo("Template", "Select a request from the library.")
            return
        self.nb.select(2)
        self.t_tpl.focus_set()

    def load_template(self):
        "Copy the active request's header and body templates into the editor."
        if not self.parsed:
            return
        self.t_hdr.delete("1.0", "end")
        self.t_hdr.insert("1.0", "\n".join(
            "%s: %s" % kv for kv in (self.parsed.get("headers") or {}).items()))
        body = self.parsed.get("body") or ""
        try:  # Format the body when it is valid JSON.
            body = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
        except Exception:
            pass
        self.t_tpl.delete("1.0", "end")
        self.t_tpl.insert("1.0", body)
        self.vhint.config(text="", foreground=mt.GREY_MUTED)

    def read_template(self):
        "Return (headers, body) from the editor, or None on invalid input."
        headers = {}
        for i, line in enumerate(self.t_hdr.get("1.0", "end-1c").split("\n"), 1):
            line = line.strip()
            if not line:
                continue
            if ":" not in line:
                messagebox.showerror("Headers", "Line %d is not a valid header "
                                               "(expected 'Name: Value'):\n%s" % (i, line))
                return None
            k, v = line.split(":", 1)
            headers[k.strip()] = v.strip()
        return headers, self.t_tpl.get("1.0", "end-1c")

    def apply_template(self, quiet=False):
        "Apply editor contents to the active request for this session."
        if not self.parsed:
            return False
        got = self.read_template()
        if got is None:
            return False
        headers, body = got
        keep = self.values()
        self.parsed["headers"] = headers
        self.parsed["body"] = body
        self.parsed["url"] = self.url_var.get().strip()
        self.parsed["method"] = self.method_var.get()
        self.fields, self.notes = analyze(self.parsed)
        self.build_form()
        self.fill({k: v for k, v in keep.items() if k in self.widgets})
        self.run_lint()
        self.check()
        if not quiet:
            self.vhint.config(text="Applied for this session", foreground=mt.RED)
            self.log("Applied template with %d detected fields." % len(self.fields))
        return True

    def save_post_changes(self):
        "Apply editor contents and save the template to the library."
        if not self.pid or not self.apply_template(quiet=True):
            return
        name = self.store.post(self.pid)["name"]
        self.store.save_post(name, self.parsed, json.dumps(self.parsed, ensure_ascii=False))
        self.remember_now()
        self.refresh_lib(self.pid)
        self.vhint.config(text="Saved", foreground=mt.OK_GREEN)
        self.log("Saved the URL, headers, and body template for '%s'." % name)

    def build_form(self):
        for w in self.form.winfo_children():
            w.destroy()
        self.widgets = {}
        row = 0
        for f in self.fields:
            head = ttk.Frame(self.form, style="White.TFrame")
            head.grid(row=row, column=0, sticky="w", pady=(10, 2))
            ttk.Label(head, text=f["label"],
                      style="FieldReq.TLabel" if f["required"] else "Field.TLabel"
                      ).pack(side="left")
            if f["required"]:
                ttk.Label(head, text="*", foreground=mt.RED, background=mt.WHITE,
                          font=(self.th.body, 10, "bold")).pack(side="left", padx=(3, 0))
            row += 1
            var = tk.StringVar(value=str(f.get("default") or ""))
            if f["enum"]:
                w = ttk.Combobox(self.form, textvariable=var, values=f["enum"], state="readonly")
            elif f["secret"]:
                w = ttk.Entry(self.form, textvariable=var, show="*")
            else:
                w = ttk.Entry(self.form, textvariable=var)
            w.grid(row=row, column=0, sticky="ew")
            self.widgets[f["name"]] = var
            row += 1
            if f["secret"]:
                meta = f["source"] + ("  ·  Encrypted with Windows DPAPI"
                                      if self.remember_var.get()
                                      else "  ·  Omitted from saved value sets")
            else:
                meta = f["source"]
            ttk.Label(self.form, text=meta, style="Meta.TLabel").grid(
                row=row, column=0, sticky="w", pady=(2, 0))
            row += 1
            if f["description"]:
                ttk.Label(self.form, text=f["description"], style="Desc.TLabel",
                          wraplength=350, justify="left").grid(row=row, column=0,
                                                               sticky="w", pady=(1, 0))
                row += 1
        self.form.columnconfigure(0, weight=1)

    def fill(self, vals):
        for name, var in self.widgets.items():
            if name in vals:
                var.set(vals[name])

    def values(self):
        return {k: v.get() for k, v in self.widgets.items()}

    # ---------------- Check and send
    def current_parsed(self):
        p = dict(self.parsed or {})
        p["url"] = self.url_var.get().strip()
        p["method"] = self.method_var.get()
        return p

    def check(self):
        if not self.parsed:
            return None
        parsed = self.current_parsed()
        vals = self.values()
        url, headers, body, note = build_request(parsed, self.fields, vals)
        items = validate(self.fields, vals, parsed, body, url)
        self.chk.delete(*self.chk.get_children())
        for status, field, message in items:
            self.chk.insert("", "end", values=(status, field, message), tags=(status,))
        must = sum(1 for i in items if i[0] in ("REQUIRED", "INVALID"))
        if must:
            self.hint.config(text="%d ISSUES" % must, foreground=mt.RED)
            self.send_btn.state(["!disabled"])
        else:
            self.hint.config(text="READY TO SEND", foreground=mt.OK_GREEN)
        head = ("# Preview of the outgoing request. Make changes in the Template tab.\n\n"
                "%s %s\n%s\n" % (parsed["method"], url or "(no URL)",
                                 "\n".join("%s: %s" % kv for kv in headers.items())))
        if note:
            head += "\nNOTE: %s\n" % note
        for n in self.notes:
            head += "\nNote: %s" % n
        try:
            shown = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
        except Exception:
            shown = body
        self.t_req.configure(state="normal")
        self.t_req.delete("1.0", "end")
        self.t_req.insert("1.0", head + "\n\n" + shown)
        self.t_req.configure(state="disabled")
        return url, headers, body, items

    def send(self):
        if not self.parsed:
            return
        got = self.check()
        if not got:
            return
        url, headers, body, items = got
        must = [i for i in items if i[0] in ("REQUIRED", "INVALID")]
        if must:
            txt = "\n".join("- %s: %s" % (m[1], m[2]) for m in must[:8])
            if not messagebox.askyesno("Unresolved issues",
                                       "Review these issues:\n\n%s\n\nSend anyway?" % txt):
                return
        if not messagebox.askyesno(
                "Send",
                "Send %s to\n%s\n\nThis request can create or change data "
                "on the server.\n\nSend now?" % (self.method_var.get(), url)):
            return
        self.hint.config(text="SENDING...", foreground=mt.BLUE)
        vals = self.values()
        threading.Thread(target=self._work, args=(url, headers, body, vals), daemon=True).start()

    def _work(self, url, headers, body, vals):
        try:
            timeout = float(self.timeout_var.get() or 15)
            if self.keep_var.get():
                if self.session is None:
                    import requests
                    self.session = requests.Session()
                sess = self.session
            else:
                import requests
                sess = requests.Session()
            sess.verify = self.verify_var.get()
            ph = phase_timings(url, min(timeout, 15))
            r = send_request(sess, url, headers, body, timeout,
                             method=self.method_var.get())
            self.q.put(("done", (ph, r, url, body, vals)))
        except Exception as exc:
            self.q.put(("error", "%s: %s" % (type(exc).__name__, exc)))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "done":
                    ph, r, url, body, vals = payload
                    self.store.add_run(self.pid, ph, r, url, body,
                                       strip_secrets(self.fields, vals))
                    self.show_response(ph, r)
                    self.refresh_history()
                    self.refresh_lib(self.pid)
                elif kind == "error":
                    self.log("ERROR " + payload)
                    self.hint.config(text=payload[:70], foreground=mt.RED)
        except queue.Empty:
            pass
        self.after(120, self._poll)

    @staticmethod
    def _ms(v):
        return "-" if v is None else "%.0f" % v

    def show_response(self, ph, r):
        verdict, info = classify(r)
        out = ["%s   %s" % (verdict, datetime.now().strftime("%H:%M:%S")),
               info, "",
               "HTTP     : %s %s" % (r.get("status"), r.get("reason", "")),
               "Sent     : %d bytes   Received: %d bytes" % (r.get("sent_bytes", 0),
                                                              r.get("bytes", 0)),
               "",
               "Timings (ms)",
               "  DNS    : %s  (%s)" % (self._ms(ph.get("dns_ms")), ph.get("ip")),
               "  TCP    : %s" % self._ms(ph.get("tcp_ms")),
               "  TLS    : %s  (%s)" % (self._ms(ph.get("tls_ms")), ph.get("tls_version")),
               "  TTFB   : %s  (network and server processing)" % self._ms(r.get("ttfb_ms")),
               "  TOTAL  : %s" % self._ms(r.get("total_ms")), ""]
        if r.get("headers"):
            out.append("Response headers")
            out += ["  %s: %s" % kv for kv in r["headers"].items()]
            out.append("")
        body = r.get("text") or r.get("error") or ""
        try:
            body = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
        except Exception:
            pass
        out += ["Response body", body]
        self.t_resp.configure(state="normal")
        self.t_resp.delete("1.0", "end")
        self.t_resp.insert("1.0", "\n".join(out))
        self.t_resp.configure(state="disabled")
        self.nb.select(1)
        self.hint.config(text="%s - %s" % (verdict, info[:50]),
                         foreground=mt.OK_GREEN if verdict == "OK" else mt.RED)
        self.log("%s %s total=%s ms" % (verdict, info[:70], self._ms(r.get("total_ms"))))

    # ---------------- History
    def refresh_history(self):
        self.hist.delete(*self.hist.get_children())
        if not self.pid:
            return
        rows = self.store.runs(self.pid)
        for row in rows:
            self.hist.insert("", "end", iid=str(row["id"]), values=(
                row["ts"].replace("T", " "), row["verdict"], row["status"] or "-",
                self._ms(row["dns"]), self._ms(row["tcp"]), self._ms(row["tls"]),
                self._ms(row["ttfb"]), self._ms(row["total"]), (row["info"] or "")[:200]),
                tags=("OK",) if row["verdict"] == "OK" else ("REQUIRED",))
        self.hstat.delete("1.0", "end")
        if not rows:
            self.hstat.insert("1.0", "No runs saved yet.")
            return
        tot = [r["total"] for r in rows if r["total"] is not None]
        ok = sum(1 for r in rows if r["verdict"] == "OK")
        lines = ["Runs saved: %d, successful: %d" % (len(rows), ok)]
        if tot:
            import statistics as st
            s = sorted(tot)
            p95 = s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]
            lines.append("Total response time: min=%.0f  median=%.0f  avg=%.0f  p95=%.0f  max=%.0f ms"
                         % (s[0], st.median(s), st.fmean(s), p95, s[-1]))
            if len(s) > 2 and s[-1] > 3 * st.median(s):
                lines.append("The slowest run took more than three times the median.")
        verdicts = {}
        for r in rows:
            verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
        lines.append("Results: " + ", ".join("%s=%d" % kv for kv in verdicts.items()))
        self.hstat.insert("1.0", "\n".join(lines))

    def on_run_select(self, _e=None):
        sel = self.hist.selection()
        if not sel:
            return
        row = self.store.run(int(sel[0]))
        if not row:
            return
        body = row["resp_body"] or ""
        try:
            body = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
        except Exception:
            pass
        self.t_resp.configure(state="normal")
        self.t_resp.delete("1.0", "end")
        self.t_resp.insert("1.0",
                           "SAVED RUN %s\n%s - %s\nHTTP %s   total %s ms\n\n"
                           "--- Request body ---\n%s\n\n--- Response ---\n%s"
                           % (row["ts"], row["verdict"], row["info"], row["status"],
                              self._ms(row["total"]), row["req_body"] or "", body))
        self.t_resp.configure(state="disabled")

    def load_run_values(self):
        sel = self.hist.selection()
        if not sel:
            return
        row = self.store.run(int(sel[0]))
        if row and row["vals"]:
            self.fill(json.loads(row["vals"]))
            self.check()
            self.log("Loaded values from run %s. Secret fields were omitted." % row["ts"])

    def resend_run(self):
        self.load_run_values()
        self.send()

    # ---------------- Analysis
    def run_lint(self):
        self.atree.delete(*self.atree.get_children())
        self.findings = []
        p = self.current_parsed()
        cfg = {"description": p.get("description", ""),
               "request": {"url": p.get("url", ""), "method": p.get("method", "POST"),
                           "timeout_ms": p.get("timeout_ms"),
                           "headers": [{"name": k, "value": v}
                                       for k, v in (p.get("headers") or {}).items()],
                           "postData": {"text": p.get("body", "")}},
               "parameters": p.get("schema") or {"properties": {}, "required": []}}
        try:
            self.findings = lint_config(cfg)
        except Exception as exc:
            self.findings = [{"sev": "INFO", "title": "Analysis unavailable",
                              "detail": str(exc), "fix": ""}]
        for i, f in enumerate(self.findings):
            self.atree.insert("", "end", iid=str(i), values=(f["sev"], f["title"]),
                              tags=(f["sev"],))
        self.adetail.delete("1.0", "end")
        self.adetail.insert("1.0", "%d findings. Select a row for details.\n"
                                   "The analysis checks the template's escaping, headers, "
                                   "schema, and payload without sending a request."
                            % len(self.findings))

    def show_finding(self, _e=None):
        sel = self.atree.selection()
        if not sel:
            return
        f = self.findings[int(sel[0])]
        self.adetail.delete("1.0", "end")
        self.adetail.insert("1.0", "[%s] %s\n\n%s\n\nSUGGESTED CHANGE:\n%s"
                            % (f["sev"], f["title"], f["detail"], f["fix"] or "-"))

    def log(self, msg):
        self.t_log.insert("end", "[%s] %s\n" % (datetime.now().strftime("%H:%M:%S"), msg))
        self.t_log.see("end")


def main():
    root = tk.Tk()
    root.title("PostStudio by KeRnWS")
    root.geometry("1540x940")
    root.minsize(1180, 720)
    theme = mt.apply(root)
    try:
        root.iconbitmap(resource("post_studio.ico"))
    except Exception:
        pass
    Studio(root, theme)
    root.mainloop()


if __name__ == "__main__":
    main()
