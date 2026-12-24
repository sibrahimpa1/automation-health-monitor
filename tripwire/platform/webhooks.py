"""Signed webhooks, both ways.

Inbound: each platform posts its runs with `X-Tripwire-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of
"t.body">`, one secret per platform. A delivery is accepted only with a valid signature and inside a
five-minute window, so a captured request can't be sent again later.

Outbound: incidents opened, reopened and resolved, connections about to expire or failing, and repaired
records are posted to the client's endpoint with the same scheme, so the receiver can check them."""
import hashlib
import hmac
import json


class BadSignature(ValueError):
    pass


def sign(secret, ts, body):
    mac = hmac.new(secret.encode(), f"{int(ts)}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={int(ts)},v1={mac}"


def verify(header, body, secret, now, tolerance=300):
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        raise BadSignature("missing or malformed signature header")
    if abs(now - ts) > tolerance:
        raise BadSignature("timestamp outside the five-minute window")
    if not hmac.compare_digest(sign(secret, ts, body).encode(), f"t={ts},v1={parts.get('v1', '')}".encode()):
        raise BadSignature("signature does not match")
    return ts


def envelope(event, data, at):
    return json.dumps({"event": event, "at": int(at), "data": data}, sort_keys=True, ensure_ascii=False).encode()
