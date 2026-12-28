"""Read and validate Trading 212 observations separately from storage and transport."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import re
from urllib.parse import parse_qsl, urlsplit

from .fixture import object_keys
from .mock_broker import MAX_ATTEMPTS, MAX_BODY, TRANSIENT_STATUS, MockResponse

ORIGIN = "https://trading212.fixture.invalid"
LIVE_ORIGIN = "https://live.trading212.com"
PREFIX = "/api/v0/equity"
SUMMARY = f"{PREFIX}/account/summary"
POSITIONS = f"{PREFIX}/positions"
ORDERS = f"{PREFIX}/history/orders"
DIVIDENDS = f"{PREFIX}/history/dividends"
TRANSACTIONS = f"{PREFIX}/history/transactions"
HTTP_ENDPOINTS = {
    SUMMARY: "account_summary",
    POSITIONS: "positions",
    ORDERS: "order_history",
    DIVIDENDS: "dividend_history",
    TRANSACTIONS: "cash_transactions",
}
HISTORY = {ORDERS, DIVIDENDS, TRANSACTIONS}
MIN_INTERVAL = {SUMMARY: 5, POSITIONS: 1, ORDERS: 3, DIVIDENDS: 3, TRANSACTIONS: 3}
PAGE_SIZE = 50
MAX_PAGES = 200
MAX_WAIT = 60
CURSOR = re.compile(r"[A-Za-z0-9_.~+=/-]{1,512}")
TRANSACTION_TYPES = {
    "WITHDRAW", "DEPOSIT", "FEE", "TRANSFER", "INTEREST_ON_FREE_CASH", "LENDING_INTEREST",
}


class Trading212ReadError(ValueError):
    """A categorical failure. Messages contain no payload, URL or identifier."""

    def __init__(self, code, *, http_status=None, route=None):
        super().__init__(code)
        self.http_status = http_status if type(http_status) is int and 100 <= http_status <= 999 else None
        self.endpoint = HTTP_ENDPOINTS.get(route) if self.http_status is not None else None


@dataclass(frozen=True, repr=False)
class Trading212Snapshot:
    summary: dict
    positions: tuple
    fills: tuple
    dividends: tuple
    transactions: tuple
    history_start: dict = field(default_factory=dict)
    broker_account_identity: str | None = None


def text_field(value, pattern=None):
    if (not isinstance(value, str) or not value or len(value) > 512
            or not value.isprintable() or (pattern and not re.fullmatch(pattern, value))):
        raise ValueError
    return value


def currency(value):
    return text_field(value, r"[A-Z]{3}")


def listing_currency(value):
    return "GBp" if value == "GBp" else currency(value)


def money(value):
    if type(value) not in {int, Decimal}:
        raise ValueError
    result = Decimal(value)
    if not result.is_finite() or abs(result.adjusted()) > 100:
        raise ValueError
    return result


def nonnegative_money(value):
    result = money(value)
    if result < 0:
        raise ValueError
    return result


def positive_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError
    return value


def broker_identity_digest(source_id):
    return sha256(f"investing-os:trading212:{positive_id(source_id)}".encode()).hexdigest()


def timestamp(value):
    text_field(value, r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})")
    datetime.fromisoformat(value)
    return value


def iso_date_or_timestamp(value):
    # The paidOn and chargedAt fields can carry date-only observations.
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        datetime.fromisoformat(value)
        return value
    return timestamp(value)


def fields(record, *, optional=(), **validators):
    if not isinstance(record, dict):
        raise ValueError
    return {
        key: None if key in optional and record.get(key) is None else validate(record[key])
        for key, validate in validators.items()
    }


def instrument(record):
    data = fields(record, ticker=text_field, isin=text_field, currency=listing_currency)
    if record.get("name") is not None:
        data["name"] = text_field(record["name"])
    return data


def summary(record):
    return fields(
        record, currency=currency, totalValue=money,
        cash=lambda cash: fields(cash, availableToTrade=money, inPies=money, reservedForOrders=money),
        investments=lambda investments: fields(
            investments, optional=("totalCost", "realizedProfitLoss", "unrealizedProfitLoss"),
            currentValue=money, totalCost=money, realizedProfitLoss=money, unrealizedProfitLoss=money,
        ),
    )


def position(record):
    return fields(
        record, optional=("currentPrice", "averagePricePaid"), instrument=instrument,
        quantity=nonnegative_money, currentPrice=nonnegative_money, averagePricePaid=nonnegative_money,
        walletImpact=lambda impact: fields(
            impact, optional=("totalCost", "unrealizedProfitLoss", "fxImpact"),
            currency=currency, currentValue=money, totalCost=money, unrealizedProfitLoss=money, fxImpact=money,
        ),
    )


def charge(record):
    item = fields(record, name=text_field, currency=currency, quantity=money)
    if record.get("chargedAt") is not None:
        item["chargedAt"] = iso_date_or_timestamp(record["chargedAt"])
    return item


def fill(record):
    order = fields(record["order"], id=positive_id, side=lambda side: text_field(side, r"BUY|SELL"),
                   instrument=instrument, status=text_field)
    execution = record.get("fill")
    if execution is None:
        if order["status"] in {"FILLED", "PARTIALLY_FILLED"}:
            raise ValueError
        return None
    booked = fields(execution, id=positive_id, filledAt=timestamp, type=text_field, quantity=money, price=money)
    wallet = fields(execution["walletImpact"], currency=currency, netValue=money)
    for key in ("fxRate", "realisedProfitLoss"):
        value = execution["walletImpact"].get(key)
        wallet[key] = money(value) if value is not None else None
    taxes = execution["walletImpact"].get("taxes")
    if not isinstance(taxes, list):
        raise ValueError
    wallet["taxes"] = tuple(charge(tax) for tax in taxes)
    return {**booked, "orderId": order["id"], "side": order["side"], "instrument": order["instrument"],
            "walletImpact": wallet}


def dividend(record):
    return fields(record, reference=text_field, paidOn=iso_date_or_timestamp, amount=money,
                  currency=currency, grossAmountPerShare=money, instrument=instrument, type=text_field)


def transaction(record):
    entry = fields(record, reference=text_field, dateTime=timestamp, amount=money, currency=currency,
                   type=text_field)
    if entry["type"] not in TRANSACTION_TYPES:
        raise ValueError
    return entry


def project(validate, record):
    try:
        return validate(record)
    except (KeyError, ValueError, TypeError, AttributeError):
        raise Trading212ReadError("invalid_schema") from None


def history_parameters(route, path, *, require_cursor=False):
    if not isinstance(path, str) or not path.isascii() or len(path) > 1024:
        raise Trading212ReadError("invalid_cursor")
    if any(ord(character) < 33 or ord(character) > 126 for character in path):
        raise Trading212ReadError("invalid_cursor")
    try:
        parts = urlsplit(path)
        pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True,
                          errors="strict", max_num_fields=3)
        params = dict(pairs)
        allowed = {"limit", "cursor", "time"} if route == TRANSACTIONS else {"limit", "cursor"}
        if (parts.path != route or not path.startswith(f"{route}?") or "#" in path
                or parts.scheme or parts.netloc or len(pairs) != len(params) or params.keys() - allowed
                or ("limit" in params and params["limit"] != str(PAGE_SIZE))):
            raise ValueError
        if require_cursor or "cursor" in params:
            cursor = params["cursor"]
            if not CURSOR.fullmatch(cursor) or (route != TRANSACTIONS and not re.fullmatch(r"-?\d{1,20}", cursor)):
                raise ValueError
        elif params.get("limit") != str(PAGE_SIZE):
            raise ValueError
        if "time" in params:
            if "cursor" not in params:
                raise ValueError
            timestamp(params["time"])
    except (KeyError, ValueError):
        raise Trading212ReadError("invalid_cursor") from None
    return params


def allowed_request_path(route, path):
    """Use the same path contract at the reader and credential-bearing transport."""
    if route not in MIN_INTERVAL:
        raise Trading212ReadError("route_not_allowed")
    if route in HISTORY:
        history_parameters(route, path)
    elif path != route:
        raise Trading212ReadError("route_not_allowed")


def integer_header(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}", value):
        raise Trading212ReadError("invalid_quota_header")
    return int(value)


def quota_delay(headers, now, quota_exhausted):
    relevant = {"retry-after", "x-ratelimit-remaining", "x-ratelimit-reset"}
    if not isinstance(headers, dict):
        raise Trading212ReadError("invalid_response")
    quota = {}
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() in relevant:
            key = key.lower()
            if key in quota:
                raise Trading212ReadError("invalid_quota_header")
            quota[key] = value

    remaining = integer_header(quota["x-ratelimit-remaining"]) if "x-ratelimit-remaining" in quota else None
    reset = integer_header(quota["x-ratelimit-reset"]) if "x-ratelimit-reset" in quota else None
    delays = [0]
    if quota_exhausted or remaining == 0:
        if reset is not None:
            delays.append(reset - now)
        if remaining == 0 and reset is None and "retry-after" not in quota:
            raise Trading212ReadError("invalid_quota_header")
    if "retry-after" in quota:
        retry_after = quota["retry-after"]
        if isinstance(retry_after, str) and re.fullmatch(r"[0-9]{1,12}", retry_after):
            delays.append(int(retry_after))
        else:
            try:
                retry_at = parsedate_to_datetime(retry_after)
                if retry_at.tzinfo is None:
                    raise ValueError
                delays.append(retry_at.timestamp() - now)
            except (TypeError, ValueError, IndexError, OverflowError, OSError):
                raise Trading212ReadError("invalid_quota_header") from None
    return max(delays)


def reject_constant(_constant):
    raise ValueError


class Trading212Reader:
    """One transport per account, called synchronously."""

    def __init__(self, request, *, clock, sleep, origin=ORIGIN, expected_account_id=None):
        self._request = request
        self._clock = clock
        self._sleep = sleep
        self._origin = origin
        self._expected_account_id = expected_account_id
        self._available = {}

    def _get(self, route, path):
        allowed_request_path(route, path)
        status = None
        for attempt in range(MAX_ATTEMPTS):
            delay = self._available.get(route, 0) - self._clock()
            if delay > MAX_WAIT:
                raise Trading212ReadError("quota_wait_exceeds_budget", http_status=status, route=route)
            if delay > 0:
                self._sleep(delay)
            now = self._clock()
            self._available[route] = now + MIN_INTERVAL[route]
            retry = MIN_INTERVAL[route] + 2**attempt
            try:
                response = self._request("GET", f"{self._origin}{path}")
            except (TimeoutError, ConnectionError):
                status = None
                code = "transient_failure"
            else:
                if not isinstance(response, MockResponse) or type(response.status) is not int:
                    raise Trading212ReadError("invalid_response")
                status = response.status
                if status in {401, 403}:
                    raise Trading212ReadError("authorization_failed", http_status=status, route=route)
                if 300 <= status < 400:
                    raise Trading212ReadError("redirect_rejected", http_status=status, route=route)
                if status == 200 or status == 429 or status in TRANSIENT_STATUS:
                    observed_at = self._clock()
                    try:
                        quota = quota_delay(response.headers, observed_at, status == 429)
                    except Trading212ReadError as error:
                        raise Trading212ReadError(str(error), http_status=status, route=route) from None
                    self._available[route] = max(self._available[route], observed_at + quota)
                if status == 200:
                    if not isinstance(response.body, str) or len(response.body) > MAX_BODY:
                        raise Trading212ReadError("invalid_response", http_status=status, route=route)
                    try:
                        return json.loads(response.body, object_pairs_hook=object_keys, parse_float=Decimal,
                                          parse_constant=reject_constant)
                    except (ValueError, RecursionError, ArithmeticError):
                        raise Trading212ReadError("invalid_response", http_status=status, route=route) from None
                if status == 429:
                    code = "quota_exhausted"
                    retry = max(retry, 60 if quota == 0 else quota)
                elif status in TRANSIENT_STATUS:
                    code = "transient_failure"
                else:
                    raise Trading212ReadError("unexpected_status", http_status=status, route=route)
            self._available[route] = max(self._available[route], self._clock() + retry)
        raise Trading212ReadError(code, http_status=status, route=route)

    def _history(self, route, validate, key):
        path = f"{route}?limit={PAGE_SIZE}"
        seen = set()
        history = {}
        for _ in range(MAX_PAGES):
            page = self._get(route, path)
            if (not isinstance(page, dict) or "nextPagePath" not in page
                    or not isinstance(page.get("items"), list) or len(page["items"]) > PAGE_SIZE):
                raise Trading212ReadError("invalid_page")
            for record in page["items"]:
                observation = project(validate, record)
                if observation is None:
                    continue
                identity = observation[key]
                if identity in history and history[identity] != observation:
                    raise Trading212ReadError("conflicting_duplicate")
                history[identity] = observation
            path = page["nextPagePath"]
            if path is None:
                return tuple(history.values())
            # Cash history may return only the query. Bind it to the fixed route
            # and preserve the broker's encoding of the cursor and timestamp.
            if route == TRANSACTIONS and isinstance(path, str):
                query = path.removeprefix("?")
                if query.startswith(("limit=", "cursor=", "time=")):
                    path = f"{route}?{query}"
            continuation = history_parameters(route, path, require_cursor=True)
            cursor = continuation["cursor"]
            if not page["items"] or cursor in seen:
                raise Trading212ReadError("invalid_cursor")
            seen.add(cursor)
        raise Trading212ReadError("page_budget_exceeded")

    def read_snapshot(self, *, checkpoints=None):
        """Replay bounded history and return projections only after every read succeeds."""
        # Checkpoints record publication. Trading 212 uses time only as part of
        # its cash history continuation, so a saved date cannot start a read.
        raw_summary = self._get(SUMMARY, SUMMARY)
        account = project(summary, raw_summary)
        source_id = project(positive_id, raw_summary["id"]) if "id" in raw_summary else None
        if self._expected_account_id is not None and source_id != self._expected_account_id:
            raise Trading212ReadError("broker_account_mismatch")
        identity = None if source_id is None else broker_identity_digest(source_id)
        values = self._get(POSITIONS, POSITIONS)
        if not isinstance(values, list):
            raise Trading212ReadError("invalid_schema")
        positions = tuple(project(position, item) for item in values)
        listings = {item["instrument"]["ticker"] for item in positions}
        if len(listings) != len(positions):
            raise Trading212ReadError("conflicting_duplicate")
        return Trading212Snapshot(
            account, positions,
            self._history(ORDERS, fill, "id"),
            self._history(DIVIDENDS, dividend, "reference"),
            self._history(TRANSACTIONS, transaction, "reference"),
            {"orders": None, "dividends": None, "transactions": None},
            identity,
        )


# The fixture transport uses the same parsing, validation and paging contract.
Trading212FixtureReader = Trading212Reader
