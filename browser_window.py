# -*- coding: utf-8 -*-
"""
Inspect a test site's traffic in a separate browser profile.

The DevTools client can pause requests for review, editing, or forwarding.
"""

import json
import re
import threading
from datetime import datetime
from urllib.parse import urlparse

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

import cdp
import theme as mt

MAX_ROWS = 500

# Replace recognized credential values before copying a capture to the library.
# Match common credential names in headers and structured body fields.
CRED_RE = re.compile(r"(passwor[dt]|pwd|^pw$|secret|token|apikey|api_key|"
                     r"credential|auth|session|cookie)", re.I)


def mask_credentials(headers, body):
    """Replace recognized credentials with placeholders.
    Return the headers, body, and list of replaced fields."""
    masked = []
    out_headers = {}
    for k, v in headers.items():
        if CRED_RE.search(k) and v:
            out_headers[k] = "{{%s}}" % re.sub(r"[^A-Za-z0-9_]", "_", k.lower())
            masked.append("Header %s" % k)
        else:
            out_headers[k] = v

    def placeholder(key):
        return "{{%s}}" % re.sub(r"[^A-Za-z0-9_]", "_", key.lower())

    def walk(node):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if CRED_RE.search(k) and isinstance(v, str) and v:
                    out[k] = placeholder(k)
                    masked.append("Field %s" % k)
                else:
                    out[k] = walk(v)
            return out
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    out_body = body or ""
    if out_body.strip().startswith(("{", "[")):
        try:
            out_body = json.dumps(walk(json.loads(out_body)), ensure_ascii=False,
                                  indent=2)
        except Exception:
            pass
    elif "=" in out_body:
        parts = []
        for pair in out_body.split("&"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                if CRED_RE.search(k) and v:
                    parts.append("%s={{%s}}" % (k, re.sub(r"[^A-Za-z0-9_]", "_",
                                                          k.lower())))
                    masked.append("Form field %s" % k)
                    continue
            parts.append(pair)
        out_body = "&".join(parts)
    return out_headers, out_body, masked


class BrowserWindow(tk.Toplevel):
    def __init__(self, master, theme, on_capture=None):
        super().__init__(master)
        self.title("PostStudio · Browser mode")
        self.geometry("1480x900")
        self.minsize(1100, 680)
        self.configure(bg=mt.CANVAS)
        self.th = theme
        self.on_capture = on_capture          # Callback that saves the parsed request in the library.
        self.browser = None
        self.rows = {}                        # Tree row ID to captured entry.
        self.paused = {}                      # iid -> (session, requestId, stage)
        self.counter = 0
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(120, self._poll)

    # ------------------------------------------------ Layout
    def _build(self):
        th = self.th
        th.header(self, "Browser mode", "Inspect and edit requests from your test site",
                  byline="by KeRnWS")
        root = ttk.Frame(self, padding=(12, 10))
        root.pack(fill="both", expand=True)

        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=(0, 10))
        self.browser_var = tk.StringVar()
        names = [n for n, _ in cdp.available_browsers()]
        self.exe_by_name = dict(cdp.available_browsers())
        box = ttk.Combobox(bar, textvariable=self.browser_var, width=16,
                           state="readonly", values=names)
        box.pack(side="left")
        if names:
            self.browser_var.set(names[0])
        self.start_btn = ttk.Button(bar, text="Start browser", style="Accent.TButton",
                                    command=self.toggle_browser)
        self.start_btn.pack(side="left", padx=8)
        ttk.Label(bar, text="URL", style="Section.TLabel").pack(side="left", padx=(8, 4))
        self.url_var = tk.StringVar(value="https://")
        e = ttk.Entry(bar, textvariable=self.url_var, width=46)
        e.pack(side="left")
        e.bind("<Return>", lambda _e: self.open_url())
        ttk.Button(bar, text="Open", command=self.open_url).pack(side="left", padx=6)
        self.state_lbl = ttk.Label(bar, text="Disconnected", style="Status.TLabel",
                                   foreground=mt.GREY_MUTED)
        self.state_lbl.pack(side="right")

        bar2 = ttk.Frame(root)
        bar2.pack(fill="x", pady=(0, 10))
        self.arm_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar2, text="Pause", variable=self.arm_var,
                        style="Toggle.TCheckbutton",
                        command=self.on_arm).pack(side="left")
        self.resp_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar2, text="Capture responses", variable=self.resp_var,
                        style="Toggle.TCheckbutton",
                        command=self.apply_filter).pack(side="left", padx=8)
        ttk.Label(bar2, text="URL FILTER", style="Section.TLabel").pack(side="left",
                                                                         padx=(12, 4))
        self.filter_var = tk.StringVar(value="*")
        fe = ttk.Entry(bar2, textvariable=self.filter_var, width=28)
        fe.pack(side="left")
        fe.bind("<Return>", lambda _e: self.apply_filter())
        ttk.Button(bar2, text="Apply", command=self.apply_filter).pack(side="left",
                                                                            padx=6)
        ttk.Button(bar2, text="Clear list", style="Ghost.TButton",
                   command=self.clear).pack(side="left", padx=(12, 0))
        self.pause_lbl = ttk.Label(bar2, text="", style="Status.TLabel",
                                   foreground=mt.RED)
        self.pause_lbl.pack(side="right")

        split = ttk.Panedwindow(root, orient="horizontal")
        split.pack(fill="both", expand=True)
        leftwrap, left = th.card(split, "Traffic")
        rightf = ttk.Frame(split)
        split.add(leftwrap, weight=3)
        split.add(rightf, weight=4)

        cols = ("time", "phase", "method", "host", "path", "type", "status")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        widths = {"time": 62, "phase": 78, "method": 56, "host": 130, "path": 230,
                  "type": 80, "status": 54}
        for c in cols:
            self.tree.heading(c, text=c.upper())
            self.tree.column(c, width=widths[c],
                             anchor="e" if c == "status" else "w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.tag_configure("PAUSED", background=mt.AMBER_SOFT,
                                foreground="#8A5A00")
        self.tree.tag_configure("BLOCKED", background=mt.RED_SOFT,
                                foreground="#8E1B16")
        self.tree.tag_configure("EDITED", background="#E6F2E9",
                                foreground=mt.OK_GREEN)

        nb = ttk.Notebook(rightf)
        nb.pack(fill="both", expand=True, padx=(10, 0))
        self.nb = nb

        rq = ttk.Frame(nb, style="White.TFrame", padding=10)
        nb.add(rq, text="Request")

        # Pack the buttons first so the body editor cannot crowd them out.
        # Keep the action row visible when the window is resized.
        act = ttk.Frame(rq, style="White.TFrame")
        act.pack(side="bottom", fill="x", pady=(10, 0))
        self.send_btn = ttk.Button(act, text="Forward edited",
                                   style="Accent.TButton", command=self.forward_edited)
        self.send_btn.pack(side="left")
        ttk.Button(act, text="Forward unchanged",
                   command=self.forward_plain).pack(side="left", padx=8)
        ttk.Button(act, text="Block", style="Danger.TButton",
                   command=self.block).pack(side="left")
        ttk.Button(act, text="Save as request", style="Ghost.TButton",
                   command=self.capture).pack(side="right")

        line = ttk.Frame(rq, style="White.TFrame")
        line.pack(fill="x")
        self.m_var = tk.StringVar(value="GET")
        ttk.Combobox(line, textvariable=self.m_var, width=8, state="readonly",
                     values=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]
                     ).pack(side="left")
        self.u_var = tk.StringVar()
        ttk.Entry(line, textvariable=self.u_var).pack(side="left", fill="x",
                                                      expand=True, padx=(6, 0))
        ttk.Label(rq, text="HEADER", style="Section.TLabel",
                  background=mt.WHITE).pack(anchor="w", pady=(10, 2))
        self.rq_hdr = th.text(rq, height=8, wrap="none")
        self.rq_hdr.pack(fill="x")
        ttk.Label(rq, text="BODY", style="Section.TLabel",
                  background=mt.WHITE).pack(anchor="w", pady=(10, 2))
        self.rq_body = th.text(rq, wrap="none", height=6)
        self.rq_body.pack(fill="both", expand=True)

        rs = ttk.Frame(nb, style="White.TFrame", padding=10)
        nb.add(rs, text="Response")
        self.rs_info = ttk.Label(rs, text="", background=mt.WHITE)
        self.rs_info.pack(anchor="w")
        ttk.Label(rs, text="HEADER", style="Section.TLabel",
                  background=mt.WHITE).pack(anchor="w", pady=(8, 2))
        self.rs_hdr = th.text(rs, height=8, wrap="none")
        self.rs_hdr.pack(fill="x")
        ttk.Label(rs, text="BODY", style="Section.TLabel",
                  background=mt.WHITE).pack(anchor="w", pady=(10, 2))
        self.rs_body = th.text(rs, wrap="none")
        self.rs_body.pack(fill="both", expand=True)

        self.log_txt = th.text(ttk.Frame(nb, style="White.TFrame", padding=10),
                               wrap="word")
        logf = self.log_txt.master
        nb.add(logf, text="Log")
        self.log_txt.pack(fill="both", expand=True)

        hint = ttk.Label(root, foreground=mt.GREY_MUTED, font=th.f_small,
                         text="When Pause is off, matching requests are recorded as they pass through. "
                              "Turn it on to hold matching requests until you forward or block them.")
        hint.pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------ Browser
    def log(self, msg):
        self.log_txt.insert("end", "[%s] %s\n" % (datetime.now().strftime("%H:%M:%S"), msg))
        self.log_txt.see("end")

    def toggle_browser(self):
        if self.browser and self.browser.alive():
            self.stop_browser()
            return
        name = self.browser_var.get()
        exe = self.exe_by_name.get(name)
        if not exe:
            messagebox.showerror("Browser", "Install Microsoft Edge or Google Chrome to use browser mode.",
                                 parent=self)
            return
        self.state_lbl.config(text="Starting...", foreground=mt.BLUE)
        self.update_idletasks()
        try:
            self.browser = cdp.Browser(exe, on_log=self.log).start()
        except Exception as exc:
            self.browser = None
            self.state_lbl.config(text="Could not start browser", foreground=mt.RED)
            messagebox.showerror("Browser", str(exc), parent=self)
            return
        self.start_btn.config(text="Stop browser", style="Danger.TButton")
        self.state_lbl.config(text="%s connected" % name, foreground=mt.OK_GREEN)
        self.after(600, self.apply_filter)

    def stop_browser(self):
        if self.browser:
            self.browser.stop()
            self.browser = None
        self.paused.clear()
        self.update_pause_label()
        self.start_btn.config(text="Start browser", style="Accent.TButton")
        self.state_lbl.config(text="Disconnected", foreground=mt.GREY_MUTED)
        self.log("Browser stopped.")

    def open_url(self):
        url = self.url_var.get().strip()
        if not url or url == "https://":
            return
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
            self.url_var.set(url)
        if not (self.browser and self.browser.alive()):
            self.toggle_browser()
            if not self.browser:
                return
            self.after(900, lambda: self._nav(url))
            return
        self._nav(url)

    def _nav(self, url):
        try:
            self.browser.navigate(url)
            self.log("Opening %s" % url)
        except Exception as exc:
            messagebox.showerror("Open", str(exc), parent=self)

    def apply_filter(self):
        if not (self.browser and self.browser.alive()):
            return
        pat = self.filter_var.get().strip() or "*"
        if "*" not in pat:
            pat = "*%s*" % pat
        try:
            self.browser.intercept(True, response_stage=self.resp_var.get(),
                                   url_pattern=pat)
            self.log("Capturing traffic for %s%s" % (pat, "" if self.resp_var.get()
                                                   else " (requests only)"))
        except Exception as exc:
            self.log("Could not apply URL filter: %s" % exc)

    def on_arm(self):
        if self.arm_var.get():
            self.log("Pause on. Matching requests will wait for your action.")
        else:
            self.log("Pause off. Forwarding pending requests.")
            for iid in list(self.paused):
                self._release(iid, edited=False)
        self.update_pause_label()

    def update_pause_label(self):
        n = len(self.paused)
        self.pause_lbl.config(text=("%d PAUSED" % n) if n else "")

    def clear(self):
        for iid in self.tree.get_children():
            if iid not in self.paused:
                self.tree.delete(iid)
                self.rows.pop(iid, None)

    # ------------------------------------------------ Events
    def _poll(self):
        b = self.browser
        if b:
            try:
                while True:
                    method, params, sid = b.events.get_nowait()
                    self._on_event(method, params, sid)
            except Exception:
                pass
        self.after(120, self._poll)

    def _on_event(self, method, params, sid):
        if method == "Fetch.requestPaused":
            self._on_paused(params, sid)
        elif method == "Target.attachedToTarget":
            self.after(300, self.apply_filter)
        elif method in ("__error__", "__closed__"):
            self.log("Browser disconnected. %s" % params.get("message", ""))
            self.stop_browser()

    def _on_paused(self, params, sid):
        req = params.get("request", {}) or {}
        stage = "Response" if "responseStatusCode" in params else "Request"
        url = req.get("url", "")
        u = urlparse(url)
        self.counter += 1
        iid = "e%d" % self.counter
        entry = {"session": sid, "rid": params.get("requestId"), "stage": stage,
                 "url": url, "method": req.get("method", ""),
                 "headers": dict(req.get("headers", {})),
                 "body": req.get("postData", "") or "",
                 "status": params.get("responseStatusCode", ""),
                 "resp_headers": {h.get("name", ""): h.get("value", "")
                                  for h in params.get("responseHeaders", []) or []},
                 "type": params.get("resourceType", ""), "resp_body": None,
                 "released": False}
        self.rows[iid] = entry
        armed = self.arm_var.get()
        self.tree.insert("", "end", iid=iid, values=(
            datetime.now().strftime("%H:%M:%S"),
            "PAUSED" if armed else stage, entry["method"],
            u.netloc, (u.path or "/") + (("?" + u.query) if u.query else ""),
            entry["type"], entry["status"]),
            tags=("PAUSED",) if armed else ())
        self.tree.see(iid)
        if armed:
            self.paused[iid] = entry
            self.update_pause_label()
            if len(self.tree.selection()) == 0:
                self.tree.selection_set(iid)
        else:
            self._release(iid, edited=False)
        while len(self.tree.get_children()) > MAX_ROWS:
            old = self.tree.get_children()[0]
            if old in self.paused:
                break
            self.tree.delete(old)
            self.rows.pop(old, None)

    def _release(self, iid, edited=False, url=None, method=None, headers=None, body=None):
        entry = self.rows.get(iid)
        if not entry or entry.get("released") or not self.browser:
            return
        try:
            if entry["stage"] == "Response":
                self.browser.continue_response(entry["session"], entry["rid"])
            else:
                self.browser.continue_request(entry["session"], entry["rid"], url=url,
                                              method=method, headers=headers,
                                              post_data=body)
        except Exception as exc:
            self.log("Could not forward request: %s" % exc)
        entry["released"] = True
        self.paused.pop(iid, None)
        self.update_pause_label()
        if self.tree.exists(iid):
            vals = list(self.tree.item(iid, "values"))
            vals[1] = "EDITED" if edited else entry["stage"]
            self.tree.item(iid, values=vals, tags=("EDITED",) if edited else ())

    # ------------------------------------------------ Selection and actions
    def on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        entry = self.rows.get(sel[0])
        if not entry:
            return
        self.m_var.set(entry["method"] or "GET")
        self.u_var.set(entry["url"])
        self.rq_hdr.delete("1.0", "end")
        self.rq_hdr.insert("1.0", "\n".join("%s: %s" % kv
                                            for kv in entry["headers"].items()))
        self.rq_body.delete("1.0", "end")
        self.rq_body.insert("1.0", self._pretty(entry["body"]))
        self.rs_hdr.delete("1.0", "end")
        self.rs_hdr.insert("1.0", "\n".join("%s: %s" % kv
                                            for kv in entry["resp_headers"].items()))
        self.rs_info.config(text="Status %s   %s" % (entry["status"] or "-",
                                                     entry["type"] or ""))
        self.rs_body.delete("1.0", "end")
        if entry["stage"] == "Response" and entry["resp_body"] is None and self.browser:
            try:
                entry["resp_body"] = self.browser.response_body(entry["session"],
                                                                entry["rid"])
            except Exception as exc:
                entry["resp_body"] = "(unavailable: %s)" % exc
        self.rs_body.insert("1.0", self._pretty(entry["resp_body"] or ""))
        waiting = sel[0] in self.paused
        state = "!disabled" if waiting else "disabled"
        for b in (self.send_btn,):
            b.state([state])

    @staticmethod
    def _pretty(text):
        try:
            return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except Exception:
            return text or ""

    def _selected_paused(self):
        sel = self.tree.selection()
        if not sel or sel[0] not in self.paused:
            messagebox.showinfo("No paused request selected",
                                "Select a paused row from the list.\n"
                                "Enable Pause to hold matching requests.", parent=self)
            return None
        return sel[0]

    def forward_plain(self):
        iid = self._selected_paused()
        if iid:
            self._release(iid, edited=False)

    def forward_edited(self):
        iid = self._selected_paused()
        if not iid:
            return
        entry = self.rows[iid]
        if entry["stage"] == "Response":
            self._release(iid, edited=False)
            self.log("Responses are forwarded unchanged.")
            return
        headers = {}
        for line in self.rq_hdr.get("1.0", "end-1c").split("\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip()] = v.strip()
        body = self.rq_body.get("1.0", "end-1c")
        self._release(iid, edited=True, url=self.u_var.get().strip(),
                      method=self.m_var.get(), headers=headers,
                      body=body if body.strip() else None)
        self.log("Forwarded edited request: %s %s" % (self.m_var.get(),
                                                      self.u_var.get()[:70]))

    def block(self):
        iid = self._selected_paused()
        if not iid:
            return
        entry = self.rows[iid]
        try:
            self.browser.fail(entry["session"], entry["rid"])
        except Exception as exc:
            self.log("Could not block request: %s" % exc)
        entry["released"] = True
        self.paused.pop(iid, None)
        self.update_pause_label()
        vals = list(self.tree.item(iid, "values"))
        vals[1] = "BLOCKED"
        self.tree.item(iid, values=vals, tags=("BLOCKED",))
        self.log("Blocked: %s" % entry["url"][:70])

    def capture(self):
        "Save the selected request to the library."
        sel = self.tree.selection()
        if not sel or not self.on_capture:
            return
        entry = self.rows.get(sel[0])
        if not entry:
            return
        headers = {}
        for line in self.rq_hdr.get("1.0", "end-1c").split("\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() not in ("content-length", "host"):
                    headers[k.strip()] = v.strip()
        headers, body, masked = mask_credentials(headers,
                                                 self.rq_body.get("1.0", "end-1c"))
        u = urlparse(self.u_var.get())
        vorschlag = (u.path.rsplit("/", 1)[-1] or u.netloc or "post")
        name = simpledialog.askstring("Save as request",
                                      "Name in the library:",
                                      initialvalue=vorschlag, parent=self)
        if not name or not name.strip():
            return
        parsed = {"kind": "browser", "name": name.strip(), "description":
                  "Captured in browser mode: %s" % self.u_var.get(),
                  "url": self.u_var.get().strip(), "method": self.m_var.get(),
                  "headers": headers, "body": body,
                  "schema": {}, "timeout_ms": None, "notes": []}
        self.on_capture(name.strip(), parsed)
        self.log("Saved as request: %s" % name.strip())
        if masked:
            self.log("Replaced with placeholders: %s" % ", ".join(masked))
            messagebox.showinfo(
                "Credential placeholders",
                "PostStudio replaced these values with placeholders.\n\n%s\n\n"
                "Review the target URL and the rest of the template "
                "for private data." % "\n".join("  - " + m for m in masked),
                parent=self)

    def close(self):
        if self.paused and not messagebox.askyesno(
                "Pending requests",
                "%d requests are still paused. Close the window and forward them?"
                % len(self.paused), parent=self):
            return
        for iid in list(self.paused):
            self._release(iid, edited=False)
        self.stop_browser()
        self.destroy()
