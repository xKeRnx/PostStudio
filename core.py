# -*- coding: utf-8 -*-
"""
Render request templates, send HTTP requests, and measure timings.

The static analysis checks the template without contacting its target.
"""

import json
import re
import socket
import ssl
import time
from urllib.parse import urlparse

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")

SEV_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}


# ---------------------------------------------------------------- Rendering

def placeholders(text):
    "Return (name, raw token) pairs in order of appearance, including duplicates."
    return [(m.group(1), m.group(0)) for m in PLACEHOLDER_RE.finditer(text or "")]


def json_escape(value):
    "Escape a value for insertion into a JSON string literal."
    return json.dumps(str(value), ensure_ascii=False)[1:-1]


def render(template, values, mode="json"):
    """Use JSON escaping in json mode, or insert values verbatim in raw mode."""
    def repl(m):
        val = values.get(m.group(1), "")
        return json_escape(val) if mode == "json" else str(val)
    return PLACEHOLDER_RE.sub(repl, template or "")


# ---------------------------------------------------------------- Timings

def phase_timings(url, timeout=10.0):
    "Measure DNS, TCP, and TLS on a separate connection."
    res = {"dns_ms": None, "tcp_ms": None, "tls_ms": None, "ip": None,
           "tls_version": None, "error": None}
    p = urlparse(url)
    host = p.hostname
    port = p.port or (443 if p.scheme == "https" else 80)
    sock = None
    try:
        t0 = time.perf_counter()
        infos = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
        t1 = time.perf_counter()
        res["dns_ms"] = (t1 - t0) * 1000.0
        family, stype, proto, _, sockaddr = infos[0]
        res["ip"] = sockaddr[0]
        sock = socket.socket(family, stype, proto)
        sock.settimeout(timeout)
        t2 = time.perf_counter()
        sock.connect(sockaddr)
        t3 = time.perf_counter()
        res["tcp_ms"] = (t3 - t2) * 1000.0
        if p.scheme == "https":
            ctx = ssl.create_default_context()
            t4 = time.perf_counter()
            tls = ctx.wrap_socket(sock, server_hostname=host)
            t5 = time.perf_counter()
            res["tls_ms"] = (t5 - t4) * 1000.0
            res["tls_version"] = tls.version()
            sock = tls
    except Exception as exc:
        res["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        try:
            if sock:
                sock.close()
        except Exception:
            pass
    return res


def send_request(session, url, headers, body_text, timeout=30.0, encoding="utf-8",
                 method="POST"):
    "Send a request and measure timings. Encode the body as UTF-8 by default."
    body = (body_text or "").encode(encoding, errors="replace")
    out = {"ok": False, "status": None, "reason": "", "ttfb_ms": None, "total_ms": None,
           "download_ms": None, "bytes": 0, "text": "", "error": None,
           "sent_bytes": len(body), "headers": {}}
    t0 = time.perf_counter()
    try:
        resp = session.request(method, url, headers=headers, data=body,
                               timeout=timeout, stream=True)
        t1 = time.perf_counter()
        content = resp.content
        t2 = time.perf_counter()
        out.update(ok=True, status=resp.status_code, reason=resp.reason or "",
                   ttfb_ms=(t1 - t0) * 1000.0, download_ms=(t2 - t1) * 1000.0,
                   total_ms=(t2 - t0) * 1000.0, bytes=len(content))
        try:
            out["text"] = content.decode(resp.encoding or "utf-8", errors="replace")
        except Exception:
            out["text"] = repr(content[:2000])
        out["headers"] = dict(resp.headers)
    except Exception as exc:
        out["error"] = "%s: %s" % (type(exc).__name__, exc)
        out["total_ms"] = (time.perf_counter() - t0) * 1000.0
    return out


# ---------------------------------------------------------------- Analysis

CRED_KEY_RE = re.compile(r"(passwor[dt]|pwd|secret|token|apikey|api_key|credential|"
                         r"bearer|userlogin|username|login)", re.I)
YESNO = {"yes", "no", "ja", "nein", "true", "false", "0", "1"}


def lint_config(cfg):
    """Analyze a template with request settings, body text, and schema metadata."""
    findings = []

    def add(sev, title, detail, fix=""):
        findings.append({"sev": sev, "title": title, "detail": detail, "fix": fix})

    req = cfg.get("request", {}) or {}
    tpl = (req.get("postData", {}) or {}).get("text", "") or ""
    params = cfg.get("parameters", {}) or {}
    props = params.get("properties", {}) or {}
    required = set(params.get("required", []) or [])
    ph = placeholders(tpl)
    used_set = {n for n, _ in ph}

    # --- JSON template validation
    obj = None
    looks_json = tpl.strip().startswith(("{", "["))
    if looks_json:
        try:
            obj = json.loads(render(tpl, {n: "x" for n in used_set}, "json"))
        except Exception as exc:
            add("CRITICAL", "Template renders invalid JSON",
                "JSON parser error: %s" % exc,
                "Serialize the payload as a JSON object.")
        broke = False
        try:
            json.loads(render(tpl, {n: 'ab"cd' for n in used_set}, "raw"))
        except Exception:
            broke = True
        if broke and used_set:
            add("CRITICAL", "Raw substitution can break JSON",
                "If a template engine inserts values directly into JSON strings, "
                "quotes, backslashes, newlines, and tabs can make the body invalid.",
                "Use JSON escaping for placeholders or build the payload as an object. "
                "To compare behavior, render the template in raw mode "
                "with a value that contains special characters.")

    # --- Credentials
    def walk(o, path=()):
        if isinstance(o, dict):
            for k, v in o.items():
                yield from walk(v, path + (str(k),))
        elif isinstance(o, list):
            for i, v in enumerate(o):
                yield from walk(v, path + (str(i),))
        else:
            yield path, o

    if obj is not None:
        empty_creds, filled_creds = [], []
        for path, val in walk(obj):
            if not path or not CRED_KEY_RE.search(path[-1]):
                continue
            (empty_creds if isinstance(val, str) and val == "" else filled_creds).append(
                ".".join(path))
        if empty_creds:
            add("CRITICAL", "Empty credentials in body",
                "Empty fields in the payload: %s." % ", ".join(empty_creds),
                "Supply credential values at send time.")
        if any("passwor" in c.lower() or "pwd" in c.lower() for c in filled_creds):
            add("MEDIUM", "Password in request body",
                "A password sent in the body can appear in logs, traces, and proxies.",
                "Use the authentication mechanism supported by the server.")

    # --- Placeholders
    spaced = sorted({raw for n, raw in ph if raw != "{{%s}}" % n})
    if spaced:
        add("HIGH", "Whitespace inside placeholder",
            "Found: %s. Some template engines only recognize {{name}} "
            "without spaces." % ", ".join(spaced),
            "Remove whitespace within placeholders for those engines.")

    undeclared = sorted(used_set - set(props.keys()))
    if undeclared and props:
        add("HIGH", "Placeholders missing from schema",
            "Used in the body but missing from the schema: %s." % ", ".join(undeclared),
            "Declare the fields in the schema or document how "
            "the platform supplies them.")

    unused = sorted(set(props.keys()) - used_set)
    if unused:
        add("LOW", "Schema parameters unused in body",
            "Declared in the schema but unused in the body: %s."
            % ", ".join(unused),
            "Include the fields in the payload or document where they are used.")

    opt_used = sorted((used_set & set(props.keys())) - required)
    if opt_used:
        add("MEDIUM", "Optional parameters used in body",
            "The body uses these optional parameters: %s. Missing values "
            "can render as empty strings." % ", ".join(opt_used),
            "Require these fields or omit them when their values are empty.")

    bad_req = sorted(required - set(props.keys()))
    if bad_req:
        add("HIGH", "Required list names unknown parameters", ", ".join(bad_req),
            "Update the required list to match the schema.")

    for name, spec in props.items():
        if spec.get("enum") and "default" not in spec:
            add("LOW", "Enum has no default: %s" % name,
                "The caller has to choose a value for every request.",
                "Add a default if appropriate.")
        if re.search(r"e?mail", name, re.I) and "format" not in spec and "pattern" not in spec:
            add("LOW", "Email field lacks format validation: %s" % name,
                "The schema declares a string without an email format "
                "or validation pattern.",
                "Set the schema format to email or add a validation pattern.")

    # --- Payload field checks
    if isinstance(obj, dict):
        for path, val in walk(obj):
            if not path or not isinstance(val, str):
                continue
            key = path[-1]
            if key.lower() in ("title", "subject", "name", "summary"):
                src = [n for n, _ in ph if "{{%s}}" % n in json.dumps(obj)] or []
                if val == "x" and any(k in key.lower() for k in ("title", "subject")):
                    add("MEDIUM", "Text placeholder in a short field: %s"
                        % ".".join(path),
                        "Long input can exceed the server's length limit or be truncated "
                        "in lists.",
                        "Use a concise value appropriate for the target field.")
                    break
        same = {}
        for path, val in walk(obj):
            if isinstance(val, str) and val and val != "x":
                same.setdefault(val, []).append(".".join(path))
        for val, paths in same.items():
            if len(paths) > 1 and len(val) > 3:
                add("LOW", "Same value in multiple fields",
                    "These fields share the value '%s': %s." % (val, ", ".join(paths)),
                    "Check whether each field should carry a distinct value.")
                break
        for path, val in walk(obj):
            if isinstance(val, str) and val.strip().lower() in YESNO and path:
                add("MEDIUM", "Boolean-like value sent as text: %s" % ".".join(path),
                    "The value '%s' is sent as written. Check whether "
                    "the server expects this spelling or a JSON boolean." % val,
                    "Match the value and type expected by the target API. "
                    "Check how the server processes a sample request.")
                break

    # --- Headers
    hdrs = {h.get("name", "").lower(): h.get("value", "")
            for h in req.get("headers", []) or []}
    ct = hdrs.get("content-type", "")
    if looks_json and "charset" not in ct.lower():
        non_ascii = any(ord(c) > 127 for c in tpl)
        add("HIGH" if non_ascii else "LOW", "Content-Type has no charset",
            "Content-Type is '%s'.%s Check that the server interprets the body "
            "using the expected character encoding."
            % (ct or "unset",
               " The template contains non-ASCII characters." if non_ascii else ""),
            "Set an appropriate Content-Type and send the body as UTF-8.")
    if not hdrs.get("accept"):
        add("LOW", "Missing Accept header", "",
            "Add an Accept header to specify the expected response format.")

    # --- Transport
    url = req.get("url", "") or ""
    if url.startswith("http://"):
        add("CRITICAL", "Unencrypted HTTP", url, "Use HTTPS when supported by the target.")
    if not (req.get("timeout_ms") or req.get("timeout") or cfg.get("timeout_ms")):
        add("MEDIUM", "No timeout in template",
            "A slow or unreachable server can delay the caller.",
            "Set a timeout and confirm how the API handles retries.")
    if (req.get("method") or "POST").upper() in ("POST", "PUT"):
        add("INFO", "Review whether retries are safe",
            "The server may have applied the first request before a timeout. "
            "Retrying can repeat the operation.",
            "Use the API's idempotency mechanism where available, and check "
            "the result of the original request before retrying.")
    if len(cfg.get("description", "") or "") < 40:
        add("LOW", "Short description",
            "The tool description '%s' may give the caller too little context "
            "to decide when to send the request." % (cfg.get("description", "") or ""),
            "Describe when to call the tool, what it returns, "
            "and whether it changes data.")

    findings.sort(key=lambda f: SEV_ORDER.get(f["sev"], 9))
    return findings
