# -*- coding: utf-8 -*-
"""
Encrypt remembered credentials with Windows DPAPI (CryptProtectData).

Windows binds the encrypted values to the user context. A fixed entropy
value is part of the stored format. Storage is unavailable outside Windows.
"""

import ctypes
import sys

AVAILABLE = sys.platform == "win32"
ENTROPY = b"PostStudio/credentials/v1"

if AVAILABLE:
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    CRYPTPROTECT_UI_FORBIDDEN = 0x01

    def _in(data):
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def _out(blob):
        try:
            return ctypes.string_at(blob.pbData, blob.cbData)
        finally:
            _kernel32.LocalFree(blob.pbData)


def protect(text):
    "Return encrypted bytes, or None if protection is unavailable or fails."
    if not AVAILABLE or text is None:
        return None
    data = str(text).encode("utf-8")
    out = _Blob()
    ent = _in(ENTROPY)
    ok = _crypt32.CryptProtectData(ctypes.byref(_in(data)), None,
                                   ctypes.byref(ent), None, None,
                                   CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        return None
    return _out(out)


def unprotect(blob):
    """Return decrypted text, or None when Windows cannot decrypt the value."""
    if not AVAILABLE or not blob:
        return None
    out = _Blob()
    ent = _in(ENTROPY)
    ok = _crypt32.CryptUnprotectData(ctypes.byref(_in(bytes(blob))), None,
                                     ctypes.byref(ent), None, None,
                                     CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        return None
    try:
        return _out(out).decode("utf-8", errors="replace")
    except Exception:
        return None


def describe():
    return ("encrypted with Windows DPAPI" if AVAILABLE
            else "credential storage is unavailable on this system")


if __name__ == "__main__":
    print("DPAPI available:", AVAILABLE)
    b = protect("sample-value")
    print("Encrypted:", (b or b"")[:24], "...", len(b or b""), "bytes")
    print("Decrypted:", unprotect(b))
