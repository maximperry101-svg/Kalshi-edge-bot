import base64
import hashlib
import unittest
from unittest.mock import Mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

import account_read
from guide import access_policy


class AccountReadTests(unittest.TestCase):
    def test_missing_key_never_calls_network(self):
        get = Mock()
        self.assertEqual(account_read.status({}, get)["state"], "not_configured")
        get.assert_not_called()

    def test_signatures_and_fixed_read_endpoint(self):
        for key in (ed25519.Ed25519PrivateKey.generate(),
                    rsa.generate_private_key(public_exponent=65537, key_size=2048)):
            pem = key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
            env = {"EDGE_KALSHI_KEY_ID": "fake-id", "EDGE_KALSHI_PRIVATE_KEY": pem}
            response = Mock(status_code=200)
            response.json.return_value = {"balance": 511}
            get = Mock(return_value=response)
            self.assertEqual(account_read.status(env, get, now=1),
                             {"mode": "read_only", "live_trading": False, "state": "connected"})
            args, kwargs = get.call_args
            self.assertEqual(args, (account_read.URL,))
            self.assertFalse(kwargs["allow_redirects"])
            self.assertEqual(kwargs["headers"]["KALSHI-ACCESS-KEY"], "fake-id")
            sig = base64.b64decode(kwargs["headers"]["KALSHI-ACCESS-SIGNATURE"])
            msg = ("1000GET" + account_read.PATH).encode()
            if isinstance(key, ed25519.Ed25519PrivateKey):
                key.public_key().verify(sig, msg)
            else:
                d = hashes.SHA256()
                key.public_key().verify(sig, msg, padding.PSS(
                    mgf=padding.MGF1(d), salt_length=d.digest_size), d)
            response.status_code = 403
            self.assertEqual(account_read.status(env, get)["state"], "authentication_failed")
            response.status_code = 302
            self.assertEqual(account_read.status(env, get)["state"], "unavailable")

    def test_bad_key_no_network(self):
        get = Mock()
        result = account_read.status({"EDGE_KALSHI_KEY_ID":"id",
                                     "EDGE_KALSHI_PRIVATE_KEY":"bad"}, get)
        self.assertEqual(result["state"], "invalid_key")
        get.assert_not_called()

    def test_privacy(self):
        path = "/account-check"
        auth = "Basic " + base64.b64encode(b"user:password").decode()
        digest = hashlib.sha256(b"user:password").hexdigest()
        for reviewer, h, token, header, expected in [
            (False, "", "", "", False),
            (False, digest, "", "", False),
            (False, digest, "", auth, True),
            (False, "", "token", "Bearer token", True),
            (True, digest, "token", auth, False),
        ]:
            allowed, _, private = access_policy(path, header, dashboard_hash=h,
                                               admin_token=token, reviewer=reviewer)
            self.assertEqual(allowed, expected)
            self.assertTrue(private)
