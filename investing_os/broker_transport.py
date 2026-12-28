"""Authorised Trading 212 HTTPS reads for the separate broker process."""

from base64 import b64encode
import http.client
import sqlite3
import ssl
import time
from urllib.parse import urlsplit

from .broker_config import credential_pair as _credential_pair
from .live_store import ACCOUNT_ID
from .mock_broker import MAX_BODY, MockResponse
from .trading212 import (
    LIVE_ORIGIN, Trading212ReadError, Trading212Reader, allowed_request_path, broker_identity_digest, positive_id,
)

LIVE_HOST = "live.trading212.com"
SOCKET_TIMEOUT = 10
QUOTA_HEADERS = {"retry-after", "x-ratelimit-remaining", "x-ratelimit-reset"}


def _tls_context():
    # Explicit trust setup avoids inheriting SSLKEYLOGFILE through create_default_context.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_default_certs()
    return context


class _LiveReadTransport:
    """Direct verified TLS request. http.client neither uses proxies nor follows redirects."""

    def __init__(self, key, secret):
        self._authorization = "Basic " + b64encode(f"{key}:{secret}".encode("ascii")).decode("ascii")
        try:
            self._context = _tls_context()
        except (OSError, ValueError):
            raise Trading212ReadError("tls_verification_failed") from None

    def __call__(self, method, url):
        if method != "GET" or not isinstance(url, str) or not url.startswith(f"{LIVE_ORIGIN}/"):
            raise Trading212ReadError("route_not_allowed")
        path = url.removeprefix(LIVE_ORIGIN)
        try:
            route = urlsplit(path).path
        except ValueError:
            raise Trading212ReadError("route_not_allowed") from None
        allowed_request_path(route, path)
        connection = http.client.HTTPSConnection(LIVE_HOST, 443, timeout=SOCKET_TIMEOUT, context=self._context)
        try:
            connection.request("GET", path, headers={
                "Authorization": self._authorization,
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "Connection": "close",
            })
            with connection.getresponse() as response:
                headers = {}
                for name, value in response.getheaders():
                    field_name = name.lower()
                    if field_name in QUOTA_HEADERS:
                        if field_name in headers:
                            raise Trading212ReadError("invalid_quota_header", http_status=response.status, route=route)
                        headers[field_name] = value
                body = ""
                if response.status == 200:
                    if response.getheader("Content-Encoding", "identity").lower() != "identity":
                        raise Trading212ReadError("invalid_response", http_status=response.status, route=route)
                    expected = response.length
                    if expected is not None and expected > MAX_BODY:
                        raise Trading212ReadError("invalid_response", http_status=response.status, route=route)
                    raw = response.read(MAX_BODY + 1)
                    if len(raw) > MAX_BODY or (expected is not None and len(raw) != expected):
                        raise Trading212ReadError("invalid_response", http_status=response.status, route=route)
                    try:
                        body = raw.decode("utf-8")
                    except UnicodeError:
                        raise Trading212ReadError("invalid_response", http_status=response.status, route=route) from None
                return MockResponse(response.status, body, headers)
        except ssl.SSLError:
            raise Trading212ReadError("tls_verification_failed") from None
        except (http.client.LineTooLong, http.client.UnknownProtocol):
            raise Trading212ReadError("invalid_response") from None
        except (OSError, http.client.HTTPException):
            raise ConnectionError("transport_failure") from None
        finally:
            connection.close()


def authorized_reader(account_id, *, credential_path, expected_account_id, confirmed=False, verify_identity,
                      clock=time.time, sleep=time.sleep):
    """Check the owner's saved activation and binding before opening credentials or performing a read."""
    if (confirmed is not True or not isinstance(account_id, str) or not ACCOUNT_ID.fullmatch(account_id)
            or not callable(verify_identity)):
        raise Trading212ReadError("live_not_authorized")
    try:
        broker_account = positive_id(expected_account_id)
    except ValueError:
        raise Trading212ReadError("live_not_authorized") from None
    digest = broker_identity_digest(broker_account)

    def check_binding():
        try:
            verify_identity(account_id, digest)
        except (OSError, ValueError, sqlite3.Error):
            raise Trading212ReadError("broker_binding_rejected") from None

    check_binding()
    transport = _LiveReadTransport(*_credential_pair(credential_path, account_id))

    def request(method, url):
        check_binding()
        return transport(method, url)

    return Trading212Reader(request, clock=clock, sleep=sleep, origin=LIVE_ORIGIN, expected_account_id=broker_account)
