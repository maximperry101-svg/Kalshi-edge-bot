"""No order transport. Prices and modeled fees in ten-thousandths of a dollar."""
from base64 import b64encode
from typing import NamedTuple, Protocol
import os
from opening import fee


class Fill(NamedTuple):
    price: int
    fee: int


class Executor(Protocol):
    def fill(self, quote: int, *, sell: bool = False) -> Fill: ...


class PaperExecutor:
    def fill(self, quote, *, sell=False):
        price = quote + (-100 if sell else 100)
        if type(price) is not int or not 0 < price < 10000:
            raise ValueError("Unfillable quote")
        return Fill(price, fee(price))


class KalshiLiveExecutor:
    """Offline signing stub only. A flag alone can never enable order submission."""
    def sign(self, key, timestamp_ms, method, path):
        if os.getenv("LIVE_TRADING_ENABLED", "false").lower() != "true":
            raise PermissionError("Live adapter disabled")
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        digest = hashes.SHA256()
        pss = padding.PSS(mgf=padding.MGF1(digest), salt_length=digest.digest_size)
        message = f"{int(timestamp_ms)}{method.upper()}{path.split('?')[0]}"
        return b64encode(key.sign(message.encode(), pss, digest)).decode()

    def fill(self, quote, *, sell=False):
        raise PermissionError("Live orders are not implemented")


EXECUTOR = PaperExecutor()
