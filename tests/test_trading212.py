"""Wire-level regressions using synthetic Trading 212 responses only."""

from collections import deque
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import format_datetime
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from investing_os.mock_broker import MockResponse
from investing_os.trading212 import (
    DIVIDENDS, ORDERS, ORIGIN, POSITIONS, SUMMARY, TRANSACTIONS,
    Trading212FixtureReader, Trading212ReadError,
)

NOW = 1_800_000_000
DATE = "2026-11-07T15:00:00Z"
INSTRUMENT = {"ticker": "SYNTH_UK_EQ", "isin": "GB00SYNTH001", "currency": "GBp", "name": "Synthetic Plc"}
ACCOUNT = {
    "id": 91234567890, "currency": "GBP", "totalValue": 210.50,
    "cash": {"availableToTrade": 20.50, "inPies": 2, "reservedForOrders": 4},
    "investments": {"currentValue": 184, "totalCost": 120, "realizedProfitLoss": 27,
                    "unrealizedProfitLoss": 64},
}
POSITION = {
    "instrument": INSTRUMENT, "quantity": 2.5, "currentPrice": 7360, "averagePricePaid": 4800,
    "walletImpact": {"currency": "GBP", "currentValue": 184, "totalCost": 120,
                     "unrealizedProfitLoss": 64, "fxImpact": None},
}
ORDER = {
    "id": 617, "side": "BUY", "status": "FILLED", "instrument": INSTRUMENT,
    "ticker": INSTRUMENT["ticker"], "createdAt": DATE,
}
CASH = {"reference": "cash-a", "dateTime": DATE, "currency": "USD", "type": "WITHDRAW", "amount": -10.25}
DIVIDEND = {
    "reference": "div-a", "paidOn": "2026-11-07", "currency": "GBP",
    "amount": 1.22, "grossAmountPerShare": 62, "instrument": INSTRUMENT, "type": "ORDINARY",
}


def order_fill(identifier, quantity):
    return {
        "order": ORDER,
        "fill": {
            "id": identifier, "filledAt": DATE, "type": "TRADE", "quantity": quantity, "price": 4800,
            "walletImpact": {
                "currency": "GBP", "netValue": -60, "fxRate": 1, "realisedProfitLoss": 0,
                "taxes": [{"name": "STAMP_DUTY", "currency": "GBP", "quantity": -0.30}],
            },
        },
    }


def page(items=(), next_path=None):
    return {"items": list(items), "nextPagePath": next_path}


def response(body, headers=None):
    return MockResponse(200, json.dumps(body), headers or {})


class Wire:
    def __init__(self, responses=None):
        seeded = {
            SUMMARY: ACCOUNT, POSITIONS: [POSITION],
            f"{ORDERS}?limit=50": page([order_fill(901, 1.25)]),
            f"{DIVIDENDS}?limit=50": page([DIVIDEND]),
            f"{TRANSACTIONS}?limit=50": page([CASH]),
        }
        self.responses = {path: deque([response(body)]) for path, body in seeded.items()}
        self.responses.update({path: deque(items) for path, items in (responses or {}).items()})
        self.time = NOW
        self.requests = []
        self.waits = []

    def request(self, method, url):
        self.requests.append((method, url))
        item = self.responses[url.removeprefix(ORIGIN)].popleft()
        if isinstance(item, Exception):
            raise item
        return item

    def sleep(self, delay):
        self.waits.append(delay)
        self.time += delay

    def reader(self):
        return Trading212FixtureReader(self.request, clock=lambda: self.time, sleep=self.sleep)


class Trading212Tests(TestCase):
    def test_preserves_separate_observations_when_position_values_differ(self):
        changed = {**ACCOUNT, "totalValue": 211.50, "investments": {**ACCOUNT["investments"], "currentValue": 185}}
        wire = Wire({SUMMARY: [response(changed)]})
        snapshot = wire.reader().read_snapshot()
        self.assertEqual(snapshot.summary["investments"]["currentValue"], Decimal(185))
        self.assertEqual(snapshot.positions[0]["walletImpact"]["currentValue"], Decimal(184))
        self.assertEqual([url for _, url in wire.requests].count(ORIGIN + SUMMARY), 1)

    def test_scope_path_order_projection_and_precise_fractional_amounts(self):
        second = f"{ORDERS}?limit=50&cursor=1760346100000"
        excluded = {"order": {**ORDER, "id": 618, "status": "CANCELLED"}, "fill": None}
        first_fill = order_fill(901, 1.25)
        second_fill = order_fill(902, 1.25)
        continuation = f"{TRANSACTIONS}?limit=50&cursor=token%2F2&time=2026-11-07T15%3A00%3A00Z"
        wire = Wire({
            f"{ORDERS}?limit=50": [response(page([first_fill], second))],
            second: [response(page([first_fill, second_fill, excluded]))],
            f"{TRANSACTIONS}?limit=50": [response(page([CASH], continuation))],
            continuation: [response(page([{**CASH, "reference": "cash-b"}]))],
        })

        with patch("socket.socket", side_effect=AssertionError("socket opened")):
            snapshot = wire.reader().read_snapshot()

        self.assertEqual(wire.requests, [
            ("GET", ORIGIN + path) for path in [
                SUMMARY, POSITIONS, f"{ORDERS}?limit=50", second, f"{DIVIDENDS}?limit=50",
                f"{TRANSACTIONS}?limit=50", continuation,
            ]
        ])
        self.assertEqual(wire.waits, [3, 3])
        self.assertNotIn("id", snapshot.summary)
        self.assertEqual(snapshot.positions[0]["instrument"]["currency"], "GBp")
        self.assertEqual(snapshot.positions[0]["walletImpact"]["currentValue"], Decimal("184"))
        self.assertEqual([row["id"] for row in snapshot.fills], [901, 902])
        self.assertEqual([row["orderId"] for row in snapshot.fills], [617, 617])
        self.assertEqual(snapshot.fills[0]["walletImpact"]["taxes"][0]["quantity"], Decimal("-0.30"))
        self.assertEqual(snapshot.dividends[0]["amount"], Decimal("1.22"))
        self.assertEqual(snapshot.transactions[0]["amount"], Decimal("-10.25"))
        self.assertEqual(snapshot.transactions[0]["currency"], "USD")

    def test_pagination_rejects_invalid_destinations_without_following_them(self):
        for invalid in (
            f"https://other.invalid{ORDERS}?limit=50&cursor=1",
            f"//other.invalid{ORDERS}?limit=50&cursor=1",
            f"{POSITIONS}?limit=50&cursor=1",
            f"{ORDERS}?limit=50&cursor=1&cursor=1",
            f"{ORDERS}?limit=51&cursor=1",
            f"{ORDERS}?limit=50&cursor=1&secret=private",
            f"{ORDERS}?limit=50&cursor=1#fragment",
            f"{ORDERS}?limit=50&cursor=%0d1",
            f"{ORDERS}?limit=50&cursor=1\n",
        ):
            with self.subTest(invalid=invalid):
                wire = Wire({f"{ORDERS}?limit=50": [response(page([order_fill(901, 1.25)], invalid))]})
                with self.assertRaisesRegex(Trading212ReadError, "^invalid_cursor$"):
                    wire.reader().read_snapshot()
                self.assertEqual(len(wire.requests), 3)

    def test_repeated_cursor_conflicting_duplicate_and_page_budget_fail_entire_snapshot(self):
        cursor = f"{ORDERS}?limit=50&cursor=1"
        first_page = response(page([order_fill(901, 1.25)], cursor))
        for following, reason in [
            (page([order_fill(901, 1.25)], f"{ORDERS}?cursor=%31&limit=50"), "invalid_cursor"),
            (page([order_fill(901, 2.50)]), "conflicting_duplicate"),
        ]:
            with self.subTest(reason=reason):
                wire = Wire({f"{ORDERS}?limit=50": [first_page], cursor: [response(following)]})
                with self.assertRaisesRegex(Trading212ReadError, f"^{reason}$"):
                    wire.reader().read_snapshot()
                self.assertEqual(len(wire.requests), 4)
        with patch("investing_os.trading212.MAX_PAGES", 1):
            wire = Wire({f"{ORDERS}?limit=50": [first_page]})
            with self.assertRaisesRegex(Trading212ReadError, "^page_budget_exceeded$"):
                wire.reader().read_snapshot()
            self.assertEqual(len(wire.requests), 3)

    def test_rate_limits_and_transient_errors_respect_retry_after_and_reset(self):
        second = f"{ORDERS}?limit=50&cursor=1"
        headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(NOW + 8)}
        wire = Wire({
            f"{ORDERS}?limit=50": [response(page([order_fill(901, 1.25)], second), headers)],
            second: [
                MockResponse(429, "ignored body", {"Retry-After": "12", "x-ratelimit-reset": str(NOW + 14)}),
                TimeoutError("sensitive error detail"),
                response(page()),
            ],
        })
        wire.reader().read_snapshot()
        self.assertEqual(wire.waits, [8, 12, 5])

    def test_retry_after_date_and_retry_exhaustion(self):
        retry_at = format_datetime(datetime.fromtimestamp(NOW + 10, UTC), usegmt=True)
        wire = Wire({SUMMARY: [
            MockResponse(503, "unavailable", {"Retry-After": retry_at}),
            TimeoutError("sensitive timeout"),
            MockResponse(503, "more sensitive details"),
        ]})
        with self.assertRaisesRegex(Trading212ReadError, "^transient_failure$") as caught:
            wire.reader().read_snapshot()
        self.assertEqual((caught.exception.http_status, caught.exception.endpoint), (503, "account_summary"))
        self.assertEqual(wire.waits, [10, 7])
        self.assertEqual(wire.requests, [("GET", ORIGIN + SUMMARY)] * 3)

    def test_transport_failure_after_http_retry_does_not_report_stale_status(self):
        wire = Wire({SUMMARY: [MockResponse(503, ""), TimeoutError("private"), TimeoutError("private")]})
        with self.assertRaisesRegex(Trading212ReadError, "^transient_failure$") as caught:
            wire.reader().read_snapshot()
        self.assertIsNone(caught.exception.http_status)
        self.assertIsNone(caught.exception.endpoint)
        self.assertEqual(len(wire.requests), 3)

    def test_unexpected_http_status_is_attributed_at_each_refresh_stage(self):
        for path, endpoint in (
            (SUMMARY, "account_summary"),
            (POSITIONS, "positions"),
            (f"{ORDERS}?limit=50", "order_history"),
            (f"{DIVIDENDS}?limit=50", "dividend_history"),
            (f"{TRANSACTIONS}?limit=50", "cash_transactions"),
        ):
            with self.subTest(endpoint=endpoint):
                wire = Wire({path: [MockResponse(422, "private response")]})
                with self.assertRaisesRegex(Trading212ReadError, "^unexpected_status$") as caught:
                    wire.reader().read_snapshot()
                self.assertEqual((caught.exception.http_status, caught.exception.endpoint), (422, endpoint))
                self.assertEqual(wire.requests[-1], ("GET", ORIGIN + path))
                self.assertEqual(wire.waits, [])

    def test_final_wire_gate_denies_other_broker_routes(self):
        wire = Wire()
        reader = wire.reader()
        with self.assertRaisesRegex(Trading212ReadError, "^route_not_allowed$"):
            reader._get(SUMMARY, "/api/v0/equity/orders")
        self.assertEqual(wire.requests, [])

    def test_sensitive_diagnostics_never_escape_on_redirect_quota_or_permission(self):
        for status, reason, headers in [
            (302, "redirect_rejected", {"Location": "https://credential.invalid"}),
            (401, "authorization_failed", {}),
            (403, "authorization_failed", {}),
            (429, "quota_wait_exceeds_budget", {"Retry-After": "61"}),
            (429, "invalid_quota_header", {"Retry-After": "not-a-date"}),
        ]:
            with self.subTest(status=status, reason=reason):
                wire = Wire({SUMMARY: [MockResponse(status, "sensitive body", headers)]})
                with self.assertRaisesRegex(Trading212ReadError, f"^{reason}$") as caught:
                    wire.reader().read_snapshot()
                self.assertEqual((caught.exception.http_status, caught.exception.endpoint), (status, "account_summary"))
                self.assertEqual(wire.requests, [("GET", ORIGIN + SUMMARY)])

    def test_missing_reconciled_fields_duplicate_json_and_nonfinite_are_rejected(self):
        incomplete = deepcopy(POSITION)
        del incomplete["walletImpact"]["currentValue"]
        bad_fill = {"order": ORDER, "fill": None}
        source_id = "sensitive_identifier"
        cases = [
            (SUMMARY, MockResponse(200, '{"cash": {}, "cash": {}}'), "invalid_response"),
            (POSITIONS, MockResponse(200, '[{"quantity": NaN}]'), "invalid_response"),
            (POSITIONS, response([incomplete]), "invalid_schema"),
            (POSITIONS, response([{**POSITION, "quantity": -1}]), "invalid_schema"),
            (f"{ORDERS}?limit=50", response(page([bad_fill])), "invalid_schema"),
            (f"{TRANSACTIONS}?limit=50", response(page([{**CASH, "type": source_id}])), "invalid_schema"),
        ]
        for route, bad_response, reason in cases:
            with self.subTest(route=route):
                wire = Wire({route: [bad_response]})
                with self.assertRaisesRegex(Trading212ReadError, f"^{reason}$"):
                    wire.reader().read_snapshot()

    def test_missing_supplementary_quote_and_basis_are_preserved_as_unavailable(self):
        account = {**ACCOUNT, "investments": {"currentValue": 184, "totalCost": None}}
        position = {
            "instrument": INSTRUMENT, "quantity": 2.5,
            "walletImpact": {"currency": "GBP", "currentValue": 184, "unrealizedProfitLoss": None},
        }
        wire = Wire({SUMMARY: [response(account)], POSITIONS: [response([position])]})
        snapshot = wire.reader().read_snapshot()
        self.assertIsNone(snapshot.summary["investments"]["totalCost"])
        self.assertIsNone(snapshot.summary["investments"]["realizedProfitLoss"])
        self.assertIsNone(snapshot.positions[0]["currentPrice"])
        self.assertIsNone(snapshot.positions[0]["averagePricePaid"])
        self.assertIsNone(snapshot.positions[0]["walletImpact"]["totalCost"])
        self.assertIsNone(snapshot.positions[0]["walletImpact"]["fxImpact"])

    def test_cash_history_replays_with_saved_checkpoints_and_follows_broker_continuation(self):
        initial = f"{TRANSACTIONS}?limit=50"
        query = "limit=50&cursor=token%2F2&time=2026-11-07T15%3A00%3A00.123Z"
        onward = f"{TRANSACTIONS}?{query}"
        checkpoints = {"transactions": {"latest": "2026-11-07T15:00:00+01:00"}}
        for next_page in (onward, query, "?" + query):
            with self.subTest(next_page=next_page):
                wire = Wire({
                    initial: [response(page([CASH], next_page))],
                    onward: [response(page([CASH, {**CASH, "reference": "cash-b"}]))],
                })
                snapshot = wire.reader().read_snapshot(checkpoints=checkpoints)
                self.assertEqual(snapshot.history_start,
                                 {"orders": None, "dividends": None, "transactions": None})
                self.assertEqual([row["reference"] for row in snapshot.transactions], ["cash-a", "cash-b"])
                self.assertEqual(wire.requests[-2:], [("GET", ORIGIN + initial), ("GET", ORIGIN + onward)])
                self.assertEqual(wire.waits, [3])

    def test_cash_history_rejects_time_without_cursor_or_unknown_query_fields(self):
        initial = f"{TRANSACTIONS}?limit=50"
        for next_page in ("limit=50&time=2026-11-07T15%3A00%3A00Z",
                          "cursor=token&target=https://elsewhere.invalid"):
            with self.subTest(next_page=next_page):
                wire = Wire({initial: [response(page([CASH], next_page))]})
                with self.assertRaisesRegex(Trading212ReadError, "^invalid_cursor$"):
                    wire.reader().read_snapshot()
                self.assertEqual(wire.requests[-1], ("GET", ORIGIN + initial))
                self.assertEqual(len(wire.requests), 5)

    def test_broker_identity_pin_stops_mismatched_secret_before_fetching_positions(self):
        wire = Wire()
        with self.assertRaisesRegex(Trading212ReadError, "^broker_account_mismatch$"):
            Trading212FixtureReader(
                wire.request, clock=lambda: wire.time, sleep=wire.sleep, expected_account_id=1,
            ).read_snapshot()
        self.assertEqual(wire.requests, [("GET", ORIGIN + SUMMARY)])
        wire = Wire()
        snapshot = Trading212FixtureReader(
            wire.request, clock=lambda: wire.time, sleep=wire.sleep, expected_account_id=ACCOUNT["id"],
        ).read_snapshot()
        self.assertNotIn("id", snapshot.summary)
        self.assertEqual(snapshot.broker_account_identity,
                         sha256(f"investing-os:trading212:{ACCOUNT['id']}".encode()).hexdigest())
