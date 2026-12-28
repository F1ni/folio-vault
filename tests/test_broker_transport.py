"""Transport and credential boundary tests with invented values and disabled sockets."""

from contextlib import nullcontext
from pathlib import Path
import json
import os
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch

from investing_os.broker_cli import parser as broker_parser, run as broker_run
from investing_os.broker_transport import (
    LIVE_HOST, SOCKET_TIMEOUT, _LiveReadTransport, authorized_reader,
)
from investing_os.live_store import LiveStore
from investing_os.mock_broker import MAX_BODY
from investing_os.trading212 import (
    DIVIDENDS, LIVE_ORIGIN, ORDERS, POSITIONS, SUMMARY, TRANSACTIONS, Trading212ReadError, broker_identity_digest,
)

ACCOUNT = "123456789abc4def876512343456abcd"
SECOND = "fedcba9876544321a9876543fedcba98"


def summary_body(number):
    return json.dumps({
        "id": number, "currency": "GBP", "totalValue": 25,
        "cash": {"availableToTrade": 25, "inPies": 0, "reservedForOrders": 0},
        "investments": {"currentValue": 0},
    }).encode()


class BrokerTransportTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.credentials = root / ".env"
        self.verify_identity = Mock()
        self.write_private(self.credentials, self.credential_lines(ACCOUNT, "injected-key", "injected-secret")
                           + self.credential_lines(SECOND, "another-key", "another-secret"))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("outbound network forbidden in tests")))

    @staticmethod
    def write_private(path, value):
        path.write_text(value, encoding="utf8")
        path.chmod(0o600)

    @staticmethod
    def credential_lines(account, key, secret):
        prefix = f"T212_{account.upper()}_API_"
        return f"{prefix}KEY={key}\n{prefix}SECRET={secret}\n"

    def reader(self, account=ACCOUNT, **kwargs):
        options = {"expected_account_id": 123, "verify_identity": self.verify_identity, **kwargs}
        return authorized_reader(account, credential_path=self.credentials, **options)

    def test_gate_runs_before_credentials_and_transport_construction(self):
        for options in ({}, {"confirmed": True, "expected_account_id": 0},
                        {"confirmed": True, "expected_account_id": True},
                        {"confirmed": True, "verify_identity": None}):
            with (patch("investing_os.broker_transport._credential_pair") as load,
                  patch("investing_os.broker_transport._LiveReadTransport") as transport,
                  self.assertRaisesRegex(Trading212ReadError, "^live_not_authorized$")):
                self.reader(**options)
            load.assert_not_called()
            transport.assert_not_called()

    def test_reader_loads_only_selected_pair_after_preflight(self):
        with patch("investing_os.broker_transport._LiveReadTransport") as constructor:
            self.reader(ACCOUNT, confirmed=True)
            constructor.assert_called_once_with("injected-key", "injected-secret")
        with patch("investing_os.broker_transport._LiveReadTransport") as constructor:
            self.reader(SECOND, confirmed=True, expected_account_id=987)
            constructor.assert_called_once_with("another-key", "another-secret")

    def test_known_local_binding_is_checked_before_credentials_and_network(self):
        verify = Mock(side_effect=ValueError("sensitive local binding mismatch"))
        with (patch("investing_os.broker_transport._credential_pair") as load,
              patch("investing_os.broker_transport._LiveReadTransport") as transport,
              self.assertRaisesRegex(Trading212ReadError, "^broker_binding_rejected$")):
            self.reader(confirmed=True, verify_identity=verify)
        verify.assert_called_once_with(ACCOUNT, broker_identity_digest(123))
        load.assert_not_called()
        transport.assert_not_called()

    def test_binding_is_rechecked_before_first_https_request(self):
        verify = Mock(side_effect=[None, ValueError("private binding changed")])
        reader = self.reader(confirmed=True, verify_identity=verify)
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as connection:
            with self.assertRaisesRegex(Trading212ReadError, "^broker_binding_rejected$"):
                reader.read_snapshot()
        self.assertEqual(verify.call_count, 2)
        connection.assert_not_called()

    def test_parse_credential_errors_are_generic(self):
        for invalid in (
            "OTHER_SETTING=${secret}\n",
            self.credential_lines(ACCOUNT, "REPLACE_WITH_KEY", "injected-secret"),
            self.credential_lines(ACCOUNT, "possible-key", "injected-secret") * 2,
        ):
            with self.subTest(case=invalid.split("=")[0]):
                self.write_private(self.credentials, invalid)
                with patch("investing_os.broker_transport._LiveReadTransport") as transport, self.assertRaisesRegex(
                    Trading212ReadError, "^credential_config_unavailable$"
                ):
                    self.reader(confirmed=True)
                transport.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits")
    def test_unsafe_credential_mode_fails_closed(self):
        self.credentials.chmod(0o644)
        with self.assertRaisesRegex(Trading212ReadError, "^credential_config_unavailable$"):
            self.reader(confirmed=True)

    def test_symlink_when_supported_is_rejected(self):
        original = self.credentials.rename(self.credentials.with_name("original.env"))
        try:
            self.credentials.symlink_to(original)
        except OSError:
            self.skipTest("Symlinks are unavailable in this environment")
        with self.assertRaisesRegex(Trading212ReadError, "^credential_config_unavailable$"):
            self.reader(confirmed=True)

    @staticmethod
    def response(status, body=b"", headers=(), expected=None):
        result = Mock()
        result.status, result.length = status, expected
        result.read.return_value = body
        result.getheaders.return_value = list(headers)
        result.getheader.side_effect = lambda name, default: dict(headers).get(name, default)
        return result

    def test_https_request_has_verified_fixed_origin_and_reads_bounded_body(self):
        body = b'{"id":123}'
        response = self.response(200, body, [("X-RateLimit-Remaining", "1")], expected=len(body))
        no_keylog = self.credentials.with_name("tls-keylog.txt")
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://synthetic.invalid", "SSLKEYLOGFILE": str(no_keylog)}):
            transport = _LiveReadTransport("injected-key", "injected-secret")
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            connection = client.return_value
            connection.getresponse.return_value.__enter__.return_value = response
            result = transport("GET", LIVE_ORIGIN + SUMMARY)
        self.assertFalse(no_keylog.exists())
        self.assertEqual(client.call_args.args, (LIVE_HOST, 443))
        self.assertEqual(client.call_args.kwargs["timeout"], SOCKET_TIMEOUT)
        context = client.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertIsNone(context.keylog_filename)
        self.assertEqual(connection.request.call_args.args, ("GET", SUMMARY))
        self.assertEqual(connection.request.call_args.kwargs["headers"]["Authorization"],
                         "Basic aW5qZWN0ZWQta2V5OmluamVjdGVkLXNlY3JldA==")
        response.read.assert_called_once_with(MAX_BODY + 1)
        connection.close.assert_called_once()
        self.assertEqual(result.body, '{"id":123}')
        self.assertEqual(result.headers, {"x-ratelimit-remaining": "1"})

    def test_authorised_reader_uses_full_five_route_https_path_with_fake_responses(self):
        summary = summary_body(123)
        page = b'{"items":[],"nextPagePath":null}'
        expected_paths = [SUMMARY, POSITIONS, *(f"{route}?limit=50" for route in (ORDERS, DIVIDENDS, TRANSACTIONS))]
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            connection = client.return_value
            connection.getresponse.side_effect = [
                nullcontext(self.response(200, body))
                for body in (summary, b"[]", page, page, page)
            ]
            snapshot = self.reader(confirmed=True).read_snapshot()
        self.assertEqual([request.args for request in connection.request.call_args_list],
                         [("GET", path) for path in expected_paths])
        self.assertEqual(snapshot.summary["totalValue"], 25)
        self.assertEqual(snapshot.positions, ())
        self.assertNotIn("id", snapshot.summary)
        self.assertEqual(len(snapshot.broker_account_identity), 64)

    def test_wrong_broker_summary_pin_stops_before_other_endpoints(self):
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            connection = client.return_value
            connection.getresponse.return_value = nullcontext(self.response(200, summary_body(987)))
            with self.assertRaisesRegex(Trading212ReadError, "^broker_account_mismatch$"):
                self.reader(confirmed=True).read_snapshot()
            self.assertEqual(connection.request.call_count, 1)
            self.assertEqual(connection.request.call_args.args, ("GET", SUMMARY))

    def test_broker_command_publishes_and_backs_up_mock_wire_observations(self):
        root = self.credentials.parent
        store = LiveStore(root / "accounts.sqlite3")
        account = store.add_account("Test account")["id"]
        self.write_private(self.credentials, self.credential_lines(account, "test-key", "test-secret"))
        arguments = ["--data-dir", str(root)]
        preflight = broker_parser().parse_args([*arguments, "preflight", "--account", account])
        activate = broker_parser().parse_args([
            *arguments, "--confirm-live", "activate", "--account", account, "--broker-account-id", "123",
        ])
        refresh = broker_parser().parse_args([
            *arguments, "--credentials", str(self.credentials), "refresh", "--account", account,
        ])
        with (patch("investing_os.broker_transport._credential_pair") as load,
              patch("investing_os.broker_transport.http.client.HTTPSConnection") as client):
            for command in (preflight, refresh):
                with self.assertRaisesRegex(ValueError, "^live_not_authorized$"):
                    broker_run(command)
            self.assertEqual(broker_run(activate), {"status": "ready", "operation": "activate", "network_used": False})
            self.assertEqual(broker_run(preflight), {"status": "ready", "operation": "preflight", "network_used": False})
        load.assert_not_called()
        client.assert_not_called()
        page = b'{"items":[],"nextPagePath":null}'
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            client.return_value.getresponse.side_effect = [
                nullcontext(self.response(200, body)) for body in (summary_body(123), b"[]", page, page, page)
            ]
            result = broker_run(refresh)
        self.assertEqual(result, {"status": "ready", "operation": "refresh", "counts": {"updated": 1}})
        observed = store.portfolio(account)["accounts"][0]["snapshot"]
        self.assertEqual(observed["total_value"], "25")
        backup = root / "backup.sqlite3"
        args = broker_parser().parse_args(["--data-dir", str(root), "backup", str(backup)])
        self.assertEqual(broker_run(args)["status"], "ready")
        restored = LiveStore(backup)
        self.assertEqual(restored.portfolio(account)["accounts"][0]["snapshot"], observed)
        self.assertFalse(restored.get_account(account)["live_enabled"])

    def test_refresh_all_reports_http_failure_and_keeps_other_accounts_independent(self):
        root = self.credentials.parent
        store = LiveStore(root / "accounts.sqlite3")
        account = store.add_account("Test account")["id"]
        other = store.add_account("Z other account")["id"]
        store.activate_account(account, 123)
        store.activate_account(other, 456)
        self.write_private(self.credentials, self.credential_lines(account, "test-key", "test-secret")
                           + self.credential_lines(other, "other-key", "other-secret"))
        refresh = broker_parser().parse_args([
            "--data-dir", str(root), "--credentials", str(self.credentials), "refresh", "--account", account,
        ])
        empty = b'{"items":[],"nextPagePath":null}'
        transaction = {"reference": "test-transaction", "type": "DEPOSIT", "dateTime": "2026-01-20T00:00:00Z",
                       "amount": 25, "currency": "GBP"}
        transactions = json.dumps({"items": [transaction], "nextPagePath": None}).encode()

        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            client.return_value.getresponse.side_effect = [
                nullcontext(self.response(200, body)) for body in (summary_body(123), b"[]", empty, empty, transactions)
            ]
            self.assertEqual(broker_run(refresh)["counts"], {"updated": 1})
        accepted = store.history(account)
        activity = store.activity(account)
        last_success = store.get_account(account)["last_success_at"]
        self.assertEqual(len(accepted), 1)

        refresh_all = broker_parser().parse_args([
            "--data-dir", str(root), "--credentials", str(self.credentials), "refresh", "--all",
        ])
        failure = self.response(400, b"private broker response", [("X-Private", "sensitive header")])
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            connection = client.return_value
            connection.getresponse.side_effect = [
                *(nullcontext(self.response(200, body)) for body in (summary_body(123), b"[]", empty, empty)),
                nullcontext(failure),
                *(nullcontext(self.response(200, body)) for body in (summary_body(456), b"[]", empty, empty, empty)),
            ]
            report = broker_run(refresh_all)
            self.assertEqual(connection.request.call_count, 10)
            cash_requests = [call.args for call in connection.request.call_args_list
                             if call.args[1].startswith(TRANSACTIONS)]
            self.assertEqual(cash_requests, [("GET", f"{TRANSACTIONS}?limit=50")] * 2)
        failure.read.assert_not_called()
        self.assertEqual(report, {
            "status": "error", "operation": "refresh", "counts": {"failed": 1, "updated": 1},
            "http_failures": [
                {"code": "unexpected_status", "http_status": 400, "endpoint": "cash_transactions", "count": 1},
            ],
        })
        updated = store.get_account(account)
        self.assertEqual(updated["error_code"], "unexpected_status:400:cash_transactions")
        self.assertEqual(updated["last_success_at"], last_success)
        self.assertEqual(store.history(account), accepted)
        self.assertEqual(store.activity(account), activity)
        self.assertEqual(store.get_account(other)["status"], "ready")
        self.assertEqual(len(store.history(other)), 1)

    def test_normal_refresh_replays_cash_history_when_time_only_requests_would_fail(self):
        root = self.credentials.parent
        store = LiveStore(root / "accounts.sqlite3")
        account = store.add_account("Test account")["id"]
        store.activate_account(account, 123)
        self.write_private(self.credentials, self.credential_lines(account, "test-key", "test-secret"))
        arguments = ["--data-dir", str(root), "--credentials", str(self.credentials), "refresh", "--account", account]
        opening = {"reference": "opening", "type": "DEPOSIT", "dateTime": "2024-01-20T00:00:00Z",
                   "amount": 25, "currency": "GBP"}
        latest = {**opening, "reference": "latest", "dateTime": "2026-01-20T00:00:00Z"}
        late = {**opening, "reference": "late", "amount": 2, "dateTime": "2024-02-15T00:00:00Z"}
        corrected = {**opening, "amount": 26}
        initial = f"{TRANSACTIONS}?limit=50"
        next_query = "limit=50&cursor=transaction%2Fpage&time=2026-01-20T00%3A00%3A00.500Z"
        continuation = f"{TRANSACTIONS}?{next_query}"
        old_filtered_request = f"{initial}&time=2025-12-21T00%3A00%3A00Z"

        def transaction_page(items, next_path=None):
            return json.dumps({"items": items, "nextPagePath": next_path}).encode()

        for options, pages in (
            (["--full-history"], {initial: transaction_page([latest, opening])}),
            ([], {initial: transaction_page([latest], next_query),
                  continuation: transaction_page([latest, late, corrected])}),
        ):
            with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
                connection = client.return_value
                payloads = {SUMMARY: summary_body(123), POSITIONS: b"[]",
                            f"{ORDERS}?limit=50": transaction_page([]),
                            f"{DIVIDENDS}?limit=50": transaction_page([]), **pages}

                def answer():
                    method, path = connection.request.call_args.args
                    self.assertEqual(method, "GET")
                    if path == old_filtered_request:
                        return nullcontext(self.response(400, b"synthetic bad filter"))
                    return nullcontext(self.response(200, payloads[path]))

                connection.getresponse.side_effect = answer
                def reader(*args, **kwargs):
                    return authorized_reader(*args, **kwargs, clock=lambda: 0, sleep=lambda _: None)

                with patch("investing_os.broker_transport.authorized_reader", side_effect=reader):
                    result = broker_run(broker_parser().parse_args([*arguments, *options]))
                self.assertEqual(result["counts"], {"updated": 1})
                cash_paths = [call.args[1] for call in connection.request.call_args_list
                              if call.args[1].startswith(TRANSACTIONS)]
                self.assertEqual(cash_paths, list(pages))

        self.assertEqual([item["amount"] for item in store.activity(account, stream="transactions")],
                         ["25", "2", "26"])
        original_activity = store.activity(account, through_revision=1, stream="transactions")
        self.assertEqual([item["amount"] for item in original_activity], ["25", "25"])
        self.assertEqual([snapshot["revision"] for snapshot in store.history(account)], [2, 1])

    def test_old_wire_run_stops_after_deactivation_and_reactivation(self):
        root = self.credentials.parent
        store = LiveStore(root / "accounts.sqlite3")
        account = store.add_account("Test account")["id"]
        store.activate_account(account, 123)
        self.write_private(self.credentials, self.credential_lines(account, "test-key", "test-secret"))
        refresh = broker_parser().parse_args([
            "--data-dir", str(root), "--credentials", str(self.credentials), "refresh", "--account", account,
        ])

        def reconnect_after_summary():
            store.deactivate_account(account)
            store.activate_account(account, 123)
            return nullcontext(self.response(200, summary_body(123)))

        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            connection = client.return_value
            connection.getresponse.side_effect = reconnect_after_summary
            result = broker_run(refresh)
        self.assertEqual(connection.request.call_count, 1)
        self.assertEqual(connection.request.call_args.args, ("GET", SUMMARY))
        self.assertEqual(result["counts"], {"skipped": 1})
        self.assertEqual(store.history(account), [])

    def test_transport_never_follows_redirects_or_reads_error_body(self):
        response = self.response(302, headers=[("Location", "https://synthetic.invalid/redirect")])
        with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
            connection = client.return_value
            connection.getresponse.return_value.__enter__.return_value = response
            result = _LiveReadTransport("injected-key", "injected-secret")("GET", LIVE_ORIGIN + SUMMARY)
        self.assertEqual(result.status, 302)
        self.assertEqual(result.headers, {})
        response.read.assert_not_called()
        self.assertEqual(client.call_count, 1)
        self.assertEqual(connection.request.call_count, 1)

    def test_transport_rejects_bad_verb_origin_and_path_before_connection(self):
        for method, url in (
            ("POST", LIVE_ORIGIN + SUMMARY),
            ("GET", LIVE_ORIGIN + ":443" + SUMMARY),
            ("GET", LIVE_ORIGIN + ".synthetic.invalid" + SUMMARY),
            ("GET", "http://live.trading212.com" + SUMMARY),
            ("GET", LIVE_ORIGIN + "//synthetic.invalid" + SUMMARY),
            ("GET", LIVE_ORIGIN + "/api/v0/equity/orders"),
            ("GET", LIVE_ORIGIN + SUMMARY + "?limit=50"),
            ("GET", LIVE_ORIGIN + ORDERS + "?limit=50&cursor=%0A9"),
            ("GET", LIVE_ORIGIN + TRANSACTIONS + "?limit=50&time=2026-11-07T15%3A00%3A00Z"),
        ):
            with self.subTest(method=method, url=url), patch(
                "investing_os.broker_transport.http.client.HTTPSConnection"
            ) as connection:
                with self.assertRaises(Trading212ReadError):
                    _LiveReadTransport("injected-key", "injected-secret")(method, url)
                connection.assert_not_called()

    def test_response_body_encoding_bounds_and_duplicate_headers_fail_closed(self):
        cases = (
            (self.response(200, expected=MAX_BODY + 1), "invalid_response"),
            (self.response(200, b"{}", expected=3), "invalid_response"),
            (self.response(200, b"\xff"), "invalid_response"),
            (self.response(200, b"{}", [("Content-Encoding", "gzip")]), "invalid_response"),
            (self.response(429, headers=[("retry-after", "1"), ("Retry-After", "5")]), "invalid_quota_header"),
        )
        for response, result in cases:
            with patch("investing_os.broker_transport.http.client.HTTPSConnection") as client:
                client.return_value.getresponse.return_value.__enter__.return_value = response
                with self.assertRaisesRegex(Trading212ReadError, f"^{result}$") as caught:
                    _LiveReadTransport("injected-key", "injected-secret")("GET", LIVE_ORIGIN + SUMMARY)
                self.assertEqual((caught.exception.http_status, caught.exception.endpoint),
                                 (response.status, "account_summary"))
                client.return_value.close.assert_called_once()
