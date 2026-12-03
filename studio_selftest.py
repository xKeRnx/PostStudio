# -*- coding: utf-8 -*-
"""Offline checks for import, field mapping, request rendering, and the library."""

import json
import os

import post_studio as ps

HERE = os.path.dirname(os.path.abspath(__file__))

print("=== 1) Tool configuration (example_post.json) ===")
raw = open(os.path.join(HERE, "example_post.json"), encoding="utf-8").read()
p = ps.detect_and_parse(raw)
print("kind:", p["kind"], "|", p["method"], p["url"], "| headers:", list(p["headers"]))
f, n = ps.analyze(p)
for x in f:
    print("  %-22s %-46s %s" % (x["label"], x["source"], "REQUIRED" if x["required"] else ""))
print("  notes:", n)

vals = {x["name"]: "" for x in f}
chk = ps.validate(f, vals, p, p["body"], p["url"])
print("  Empty form: %d required checks" % len([c for c in chk if c[0] == "REQUIRED"]))

vals.update({
    "message": 'Hello, "PostStudio"\\\nSecond line',
    "mode": "demo",
    "body:details.label": "Echo test",
})
url, hdr, body, note = ps.build_request(p, f, vals)
obj = json.loads(body)
assert obj["message"] == vals["message"]
assert obj["mode"] == vals["mode"]
assert obj["details"]["label"] == vals["body:details.label"]
print("  JSON body preserves special characters.")
rest = [(c[0], c[1]) for c in ps.validate(f, vals, p, body, url) if c[0] != "NOTE"]
assert not rest, rest
print("  Remaining issues:", rest or "none")

print("\n=== 2) curl ===")
curl = ("curl -X POST \"https://api.example.com/v1/items?lang=en\" "
        '-H "Content-Type: application/json" -H "Authorization: Bearer {{api_token}}" '
        "-d '{\"title\":\"{{title}}\",\"priority\":\"\",\"meta\":{\"user\":\"\"}}'")
p2 = ps.detect_and_parse(curl)
print("kind:", p2["kind"], "|", p2["method"], p2["url"])
f2, _ = ps.analyze(p2)
for x in f2:
    print("  %-18s %-44s %s" % (x["label"], x["source"], "REQUIRED" if x["required"] else ""))
_u, h2, b2, _ = ps.build_request(p2, f2, {"api_token": "T", "title": "Test",
                                          "body:priority": "high", "body:meta.user": "mm"})
print("  ->", h2.get("Authorization"), "|", b2.replace("\n", ""))

print("\n=== 3) Raw HTTP request ===")
p3 = ps.detect_and_parse("POST /api/v2/create HTTP/1.1\nHost: api.example.com\n"
                         "Content-Type: application/json\n\n"
                         "{\"name\":\"{{customer}}\",\"token\":\"\"}")
print("kind:", p3["kind"], "|", p3["method"], p3["url"])
f3, _ = ps.analyze(p3)
print("  Fields:", [(x["label"], "secret" if x["secret"] else "visible") for x in f3])

print("\n=== 4) JSON body only ===")
p4 = ps.detect_and_parse('{"a":"{{x}}","b":""}')
f4, n4 = ps.analyze(p4)
print("kind:", p4["kind"], "| fields:", [x["label"] for x in f4])
print("  Checklist:", [(c[0], c[1]) for c in ps.validate(f4, {}, p4, p4["body"], "")])

print("\n=== 5) Unrecognized format ===")
try:
    ps.detect_and_parse("hello world")
except ValueError as e:
    print("  Rejected:", str(e).split("\n")[0])

print("\n=== 6) Library ===")
st = ps.Store(":memory:")
pid = st.save_post("sample", p, raw)
st.save_values(pid, "Default case", ps.strip_secrets(f, vals))
st.add_run(pid, {"dns_ms": 9, "tcp_ms": 46, "tls_ms": 49, "ip": "203.0.113.10"},
           {"status": 200, "text": '{"id":"4711"}', "ttfb_ms": 320, "total_ms": 340,
            "bytes": 40, "sent_bytes": 1200, "headers": {}}, url, body,
           ps.strip_secrets(f, vals))
print("  requests:", [r["name"] for r in st.posts()],
      "| test cases:", [r["name"] for r in st.valuesets(pid)])
r = st.runs(pid)[0]
print("  run:", r["verdict"], r["info"], "total", r["total"])

print("\n=== 7) Edit and save the template ===")
p["body"] = p["body"].replace("{{message}}", "{{text}}")
st.save_post("sample", p, json.dumps(p, ensure_ascii=False))
again = json.loads(st.post(pid)["parsed"])
assert "{{text}}" in again["body"]
print("  Template edit saved.")

print("\n=== 8) Secret fields ===")
f5, _ = ps.analyze(ps.detect_and_parse('{"user":"","password":"","pw":"","api_token":""}'))
saved = ps.strip_secrets(f5, {x["name"]: "sample" for x in f5})
print("  Detected:", [(x["label"], x["secret"]) for x in f5])
print("  Saved fields:", sorted(saved))
assert not any("passw" in k.lower() or "token" in k.lower() for k in saved), \
    "A secret field would be saved"

st.cx.close()
print("\nALL CHECKS PASSED")
