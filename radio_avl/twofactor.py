"""
Two-factor sign-in with an authenticator app (TOTP, RFC 6238: 6 digits, 30 s, SHA-1, the
settings every authenticator app uses). No outside service, so it works on a box with no internet.

Each user can turn it on in My account: scan the QR code, confirm with one code, and keep the ten
one-time backup codes for a lost phone. A company's administrator can require it for
administrators or for everyone (Settings -> Users), and can reset a user's two-factor.
"""
import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from urllib.parse import quote

STEP = 30
POLICIES = ("optional", "admins", "all")


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret, counter):
    key = base64.b32decode(secret)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def matching_counter(secret, code, now=None, after=0):
    """-> the time step the code belongs to (this one, or one either side for clock drift),
    or None. Steps up to `after` are refused, so a code can't be used twice."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 6:
        return None
    c = int((now or time.time()) // STEP)
    for k in (c, c - 1, c + 1):
        if k > after and hmac.compare_digest(code_at(secret, k), code):
            return k
    return None


def uri(secret, username, issuer):
    label = quote(f"{issuer}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits=6&period={STEP}"


def new_backup_codes(n=10):
    """-> (codes to show once, their hashes to store)."""
    codes = [f"{secrets.randbelow(10**8):08d}" for _ in range(n)]
    shown = [f"{c[:4]}-{c[4:]}" for c in codes]
    return shown, [hashlib.sha256(c.encode()).hexdigest() for c in codes]


def use_backup_code(stored_json, code):
    """-> the remaining hashes as JSON if the code was one of them, else None."""
    digits = "".join(ch for ch in str(code) if ch.isdigit())
    if len(digits) != 8:
        return None
    h = hashlib.sha256(digits.encode()).hexdigest()
    left = json.loads(stored_json or "[]")
    if h not in left:
        return None
    left.remove(h)
    return json.dumps(left)
