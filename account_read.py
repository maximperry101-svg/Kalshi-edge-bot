"""On-demand, authenticated read-only account connectivity check. No order transport."""
import base64
import os
import time

import requests

PATH = "/trade-api/v2/portfolio/balance"
URL = "https://external-api-read.kalshi.com" + PATH


def sign_read(key, timestamp_ms):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

    message = f"{int(timestamp_ms)}GET{PATH}".encode()
    if isinstance(key, ed25519.Ed25519PrivateKey):
        signature = key.sign(message)
    elif isinstance(key, rsa.RSAPrivateKey):
        digest = hashes.SHA256()
        signature = key.sign(message, padding.PSS(
            mgf=padding.MGF1(digest), salt_length=digest.digest_size), digest)
    else:
        raise ValueError("Unsupported signing key")
    return base64.b64encode(signature).decode("ascii")


def status(environ=None, get=None, now=None):
    env = os.environ if environ is None else environ
    result = {"mode": "read_only", "live_trading": False}
    key_id = env.get("EDGE_KALSHI_KEY_ID", "").strip()
    pem = env.get("EDGE_KALSHI_PRIVATE_KEY", "").strip().replace("\\n", "\n")
    if not key_id or not pem:
        return dict(result, state="not_configured")
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        key = load_pem_private_key(pem.encode(), password=None)
        timestamp = str(int((time.time() if now is None else now) * 1000))
        headers = {
            "KALSHI-ACCESS-KEY": key_id,
            "KALSHI-ACCESS-TIMESTAMP": timestamp,
            "KALSHI-ACCESS-SIGNATURE": sign_read(key, timestamp),
        }
    except Exception:
        return dict(result, state="invalid_key")
    # Fixed GET only, no redirection, credential logging or upstream-body forwarding.
    try:
        response = (requests.get if get is None else get)(
            URL, headers=headers, timeout=(2, 3), allow_redirects=False)
        if response.status_code != 200:
            state = "authentication_failed" if response.status_code in (401, 403) else "unavailable"
            return dict(result, state=state)
        balance = response.json().get("balance")
        if type(balance) is not int or balance < 0:
            return dict(result, state="invalid_response")
        # The actual balance stays on the exchange; the check only confirms access.
        return dict(result, state="connected")
    except Exception:
        return dict(result, state="unavailable")
