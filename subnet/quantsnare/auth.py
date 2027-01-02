"""btauth/1 wrappers (SDK `bittensor.http_auth` does the crypto) and a SQLite nonce store.

Validator side: `sign_request` (synchronous: our hotkeys are sr25519, which needs no
`prepare_signer`; that async step is only for hashed hotkeys, which are unsupported here).
Miner side: `verify_request`, which maps SDK failures to the `AuthError` subclasses below.
Error messages never carry header values.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Mapping

from bittensor import http_auth as _sdk
from bittensor.wallets import CRYPTO_SR25519

MAX_AGE_S = _sdk.DEFAULT_MAX_AGE
ALLOWED_SKEW_S = _sdk.DEFAULT_ALLOWED_SKEW
Caller = _sdk.Caller
NonceStore = _sdk.NonceStore


class AuthError(Exception):
    """Request failed authentication or authorization. `status` is the HTTP status to return."""

    status = 401


class MalformedAuth(AuthError): ...


class WrongReceiver(AuthError): ...


class StaleRequest(AuthError): ...


class ReplayedRequest(AuthError): ...


class BadSignature(AuthError): ...


class NotPermitted(AuthError):
    """Valid signature, but the hotkey is not an allowed validator."""

    status = 403


_SDK_TO_OURS: tuple[tuple[type[Exception], type[AuthError]], ...] = (
    (_sdk.MalformedAuth, MalformedAuth),
    (_sdk.WrongReceiver, WrongReceiver),
    (_sdk.StaleRequest, StaleRequest),
    (_sdk.ReplayedRequest, ReplayedRequest),
    (_sdk.BadSignature, BadSignature),
)


def sign_request(
    wallet,
    method: str,
    path: str,
    body: bytes,
    receiver_ss58: str,
    *,
    nonce_ns: int | None = None,
) -> dict[str, str]:
    """btauth/1 headers for one request. `path` is the target as sent (with any ?query)."""
    return _sdk.sign(
        wallet, method=method, path=path, body=body, receiver_ss58=receiver_ss58, nonce_ns=nonce_ns
    )


def check_headers(headers: Mapping[str, str], self_ss58: str) -> str:
    """The cheap part of verify_request, for use before the body is read: version, receiver and
    freshness. Returns the claimed sender. Nothing here is proven yet: anyone can write headers
    that pass, so verify_request must still follow."""
    sender = headers.get(_sdk.HEADER_HOTKEY)
    if headers.get(_sdk.HEADER_VERSION) != _sdk.VERSION or not sender:
        raise MalformedAuth("MalformedAuth")
    if headers.get(_sdk.HEADER_RECEIVER) != self_ss58:
        raise WrongReceiver("WrongReceiver")
    try:
        age = (time.time_ns() - int(headers.get(_sdk.HEADER_NONCE, ""))) / 1e9
    except (ValueError, OverflowError):
        raise MalformedAuth("MalformedAuth") from None
    if not -ALLOWED_SKEW_S <= age <= MAX_AGE_S:
        raise StaleRequest("StaleRequest")
    return sender


def verify_request(
    headers: Mapping[str, str],
    body: bytes,
    method: str,
    path: str,
    self_ss58: str,
    nonce_store: NonceStore,
) -> Caller:
    """Authenticate (signature, receiver binding, freshness, replay). Raises `AuthError`.

    The sender scheme comes from trusted config (sr25519), never from the request header.
    """
    try:
        return _sdk.verify(
            headers,
            body,
            method=method,
            path=path,
            self_hotkey_ss58=self_ss58,
            expected_crypto_type=CRYPTO_SR25519,
            max_age=MAX_AGE_S,
            allowed_skew=ALLOWED_SKEW_S,
            nonce_store=nonce_store,
        )
    except _sdk.AuthError as exc:
        for sdk_cls, ours in _SDK_TO_OURS:
            if isinstance(exc, sdk_cls):
                raise ours(ours.__name__) from None
        raise AuthError("AuthError") from None


class SqliteNonceStore:
    """Replay store. The PRIMARY KEY insert is the atomic test-and-set, safe across threads
    and across processes sharing the file."""

    def __init__(
        self,
        path: str,
        *,
        retention: float = 60.0,
        clock: Callable[[], float] = time.time,
    ):
        if retention < MAX_AGE_S + ALLOWED_SKEW_S:
            raise ValueError("retention must cover the btauth freshness window")
        self.retention = retention
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS nonces ("
            "hotkey TEXT NOT NULL, nonce TEXT NOT NULL, seen_at REAL NOT NULL, "
            "PRIMARY KEY (hotkey, nonce))"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS nonces_seen ON nonces (seen_at)")

    def check_and_store(self, hotkey_ss58: str, nonce_ns: int) -> bool:
        now = self._clock()
        with self._lock:
            self._db.execute("DELETE FROM nonces WHERE seen_at < ?", (now - self.retention,))
            try:
                self._db.execute(
                    "INSERT INTO nonces (hotkey, nonce, seen_at) VALUES (?, ?, ?)",
                    (hotkey_ss58, str(nonce_ns), now),
                )
            except sqlite3.IntegrityError:
                return False
            return True

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM nonces").fetchone()[0]


class PermitGatedNonceStore:
    """Wraps a nonce store so nothing is written for a hotkey that is not permitted.

    The SDK consults the store only after the signature verifies, so a forged request is
    still 401, while a validly signed request from a stranger raises `NotPermitted` (403)
    before any SQLite write.
    """

    def __init__(self, inner: NonceStore, allowed: Callable[[str], bool]):
        self._inner = inner
        self._allowed = allowed
        self.retention = getattr(inner, "retention", None)

    def check_and_store(self, hotkey_ss58: str, nonce_ns: int) -> bool:
        if not self._allowed(hotkey_ss58):
            raise NotPermitted("NotPermitted")
        return self._inner.check_and_store(hotkey_ss58, nonce_ns)
