"""GoatCounter's real CSV v2 schema, range deduplication and private export cache."""
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import gzip
import importlib
import io
import json
import os
from pathlib import Path
import sys
from threading import Lock
import types
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).parent / "lambda"))
sys.modules.setdefault("boto3", types.SimpleNamespace(resource=lambda _name: None))
sessions = importlib.import_module("goatcounter_sessions")
providers = importlib.import_module("analytics_providers")

START, END = date(2026, 10, 5), date(2026, 10, 6)
COLLECTED = datetime(2026, 10, 5, tzinfo=timezone.utc)
SETTINGS = {"site": "predictplayoffs", "sessions_started_at": COLLECTED.isoformat()}
NOW = int(datetime(2026, 10, 6, 12, tzinfo=timezone.utc).timestamp())
SESSION_A, SESSION_B = "0123456789abcdef-0123456789abcdef", "fedcba9876543210-fedcba9876543210"


def row(path="/", session=SESSION_A, created="2026-10-05T10:00:00Z", **kwargs):
    data = dict(zip(sessions.CSV_HEADER, [path, "Public page", "0", "", "Chrome 1", "Windows",
                                        session, "0", "", "h", "1000,0,1", "US", "1", created]))
    data.update(kwargs)
    return [data[field] for field in sessions.CSV_HEADER]


def export(rows, header=None):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(sessions.CSV_HEADER if header is None else header)
    writer.writerows(rows)
    return gzip.compress(stream.getvalue().encode())


class ConditionalFailure(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class ExportCache:
    def __init__(self):
        self.item = {}
        self.writes = []
        self.lock = Lock()

    def get_item(self, **_kwargs):
        with self.lock:
            return {"Item": self.item.copy()}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, ConditionExpression, **_kwargs):
        with self.lock:
            values = ExpressionAttributeValues
            self.writes.append(json.dumps(values))
            if ":now" in values:
                if self.item.get("nextExportAt", 0) > values[":now"]:
                    raise ConditionalFailure()
            else:
                if self.item["nextExportAt"] != values[":next"]:
                    raise ConditionalFailure()
                if "pendingUntil" in ConditionExpression and self.item.get("pendingUntil") != values[":next"]:
                    raise ConditionalFailure()
            # Exercise the actual SET/REMOVE fields, including what survives
            # the gap between reserving quota and receiving a response.
            assignments, _, removals = UpdateExpression.removeprefix("SET ").partition(" REMOVE ")
            for assignment in assignments.split(", "):
                name, param = assignment.split(" = ")
                self.item[name] = values[param]
            for name in removals.split(", "):
                self.item.pop(name, None)


class SessionTests(unittest.TestCase):
    def test_traffic_preserves_repeat_views_range_uniques_daily_uniques_and_elapsed_duration(self):
        rows = [row(created="2026-10-05T23:50:00Z"),
                row(path="/picks", created="2026-10-06T00:10:00Z", FirstVisit="0"),
                row(path="/", created="2026-10-06T00:20:00Z", FirstVisit="0"),
                row(session=SESSION_B, created="2026-10-06T10:00:00Z"),
                row(path="/private", created="2026-10-06T11:00:00Z"),
                row(Event="1"), row(Bot="1")]
        result = sessions.traffic_counts(export(rows), START, END, COLLECTED, len(rows))
        self.assertEqual(result["sessions"], 2)
        self.assertEqual(result["pageviews"], 4)
        self.assertEqual(result["pages"], {"/": 3, "/picks": 1})
        self.assertEqual(result["duration"], 900)
        self.assertEqual(result["daily"]["2026-10-05"], {"sessions": 1, "pageviews": 1})
        self.assertEqual(result["daily"]["2026-10-06"], {"sessions": 2, "pageviews": 3})
        for identifier in (SESSION_A, SESSION_B):
            self.assertNotIn(identifier, json.dumps(result))

    def count(self, rows, start=START, end=END, collected=COLLECTED):
        return sessions.distinct_count(export(rows), start, end, collected, len(rows))

    def test_site_wide_dedup_includes_every_public_page_not_just_top_ten(self):
        rows = [row(path=path) for path in sessions.PUBLIC_PATHS]
        rows += [row(session=SESSION_B), row(FirstVisit="false"), row(created="2026-10-06T01:00:00Z")]
        self.assertEqual(self.count(rows), 2)
        self.assertGreater(len(sessions.PUBLIC_PATHS), 10)

    def test_same_session_across_midnight_counts_once_across_range(self):
        rows = [row(created="2026-10-05T23:59:59Z"), row(path="/picks", created="2026-10-06T00:00:00Z")]
        self.assertEqual(self.count(rows), 1)
        self.assertEqual(self.count(rows, end=START), 1)
        self.assertEqual(self.count(rows, start=END), 1)

    def test_utc_inclusive_days_timezone_offsets_and_revisits(self):
        rows = [row(created="2026-10-04T19:00:00-05:00", FirstVisit="false"),
                row(session=SESSION_B, created="2026-10-06T23:59:59Z"),
                row(session="abc", created="2026-10-07T00:00:00Z"),
                row(session="def", created="2026-10-04T23:59:59Z")]
        self.assertEqual(self.count(rows), 2)

    def test_private_urls_query_fragments_events_and_bots_are_excluded(self):
        rows = [row(), row(path="/admin/analytics", session="ab"), row(path="/groups?invite=PRIVATE", session="cd"),
                row(path="/picks?invite=PRIVATE", session="ef"), row(path="/picks#PRIVATE", session="aa"),
                row(path="https://private.example/picks", session="bb"), row(session="cc", Event="true"),
                row(session="dd", Bot="1")]
        self.assertEqual(self.count(rows), 1)

    def test_sport_paths_preserve_separate_counts_and_reject_extra_private_data(self):
        rows = [row(path="/leaderboard"), row(path="/nfl/leaderboard"), row(path="/nba/leaderboard"),
                row(path="/nba/leaderboard", FirstVisit="0"),
                row(path="/nba/leaderboard?invite=PRIVATE", session=SESSION_B),
                row(path="/nba/leaderboard#PRIVATE", session=SESSION_B),
                row(path="/other/leaderboard", session=SESSION_B)]
        result = sessions.traffic_counts(export(rows), START, END, COLLECTED, len(rows))
        self.assertEqual(result["pages"], {"/leaderboard": 1, "/nfl/leaderboard": 1, "/nba/leaderboard": 2})
        self.assertEqual(result["pageviews"], 4)
        self.assertEqual(result["sessions"], 1)
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_activation_time_excludes_earlier_rows_on_initial_day(self):
        self.assertEqual(self.count([row(), row(session=SESSION_B, created="2026-10-05T12:00:00Z")],
                                   collected=sessions.timestamp("2026-10-05T11:00:00Z")), 1)

    def test_empty_export_is_zero_but_invalid_missing_sessions_fail_closed(self):
        self.assertEqual(self.count([]), 0)
        for value in ("", "0", "not-a-session", "f" * 33):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.count([row(session=value)])

    def test_real_v2_header_quoted_fields_boolean_and_session_normalization(self):
        rows = [row(Title='Quoted "title", with\nnewline'), row(session=SESSION_A.upper()),
                row(session=SESSION_A.replace("-", ""), Event="false"), row(session=SESSION_B, Event="1")]
        self.assertEqual(self.count(rows), 1)
        for header in (["3Path", *sessions.CSV_HEADER[1:]], ["2", "Path", *sessions.CSV_HEADER[1:]]):
            with self.assertRaises(ValueError):
                sessions.distinct_count(export(rows, header), START, END, COLLECTED, len(rows))
        hosted_header = sessions.CSV_HEADER.copy()
        hosted_header[3] = "User-Agent"
        self.assertEqual(sessions.distinct_count(export(rows, hosted_header), START, END, COLLECTED, len(rows)), 1)

    def test_unpadded_provider_session_halves_deduplicate_without_boundary_collisions(self):
        # GoatCounter's zint.Uint128.Format prints each half without zero padding.
        rows = [row(session="1-23"), row(session="0000000000000001-0000000000000023"),
                row(session="00000000000000010000000000000023"), row(session="12-3"), row(session="0-ab")]
        self.assertEqual(self.count(rows), 3)
        for malformed in ("0-0", "-1", "1-", "1-2-3", "1-" + "f" * 17):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                self.count([row(session=malformed)])

    def test_truncated_corrupt_or_oversized_exports_never_return_partial_counts(self):
        with self.assertRaises(ValueError):
            sessions.distinct_count(export([row()]), START, END, COLLECTED, 2)
        with self.assertRaises(sessions.ExportUnavailable):
            sessions.distinct_count(export([row()])[:-8], START, END, COLLECTED, 1)
        with patch.object(sessions, "MAX_DECOMPRESSED", 10), self.assertRaises(ValueError):
            self.count([row()])
        with patch.object(sessions, "MAX_ROWS", 1), self.assertRaises(ValueError):
            self.count([row(), row()])
        with patch.object(sessions, "MAX_COMPRESSED", 10), self.assertRaises(ValueError):
            self.count([row()])

    def test_date_without_timezone_fails_closed(self):
        with self.assertRaises(ValueError):
            self.count([row(created="2026-10-05T01:00:00")])

    def test_historical_range_and_unconfigured_collection_do_not_request_exports(self):
        request = Mock()
        result, _ = sessions.report(SETTINGS, date(2026, 10, 4), END, request)
        self.assertIsNone(result["value"])
        self.assertIn("cannot be reconstructed", result["note"])
        sessions.report({}, START, END, request)
        request.assert_not_called()

    def setUp(self):
        self.cache = ExportCache()
        self.opener = MagicMock()
        self.auth_response = self.opener.open.return_value.__enter__.return_value
        self.auth_response.status = 200
        self.patchers = [patch.dict(os.environ, {"ENVIRONMENT": "dev", "ADMIN_ANALYTICS_CACHE_TABLE": "dev-cache"}),
            patch.object(providers, "build_opener", return_value=self.opener),
            patch.object(sessions.boto3, "resource", return_value=types.SimpleNamespace(Table=lambda _name: self.cache)),
            patch.object(sessions.time, "time", return_value=NOW)]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def request(self, suffix, body=None, binary=False):
        if suffix == "export":
            self.assertEqual(body, {"format": "csv", "start_from_hit_id": 0})
            return {"id": 123, "path": "https://attacker.example/private"}
        if suffix == "export/123":
            return {"format": "csv", "finished_at": "2026-10-06T12:00:01Z", "num_rows": 2, "start_from_hit_id": None}
        self.assertEqual(suffix, "export/123/download")
        self.assertTrue(binary)
        return export([row(), row(path="/privacy", session=SESSION_B)])

    def test_partial_range_uses_only_measured_days_and_skips_stats(self):
        def api(url, token, body=None, *, timeout=4):
            return self.request(url.split("/api/v0/")[1], body=body)
        with patch.object(providers, "http_json", side_effect=api) as reads, \
                patch.object(providers, "http_export", return_value=self.request("export/123/download", binary=True)):
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "test"}},
                                           date(2026, 10, 4), END)
        self.assertEqual(reads.call_count, 2)
        self.assertEqual(reads.call_args_list[0].kwargs, {"timeout": 7})
        self.assertEqual(reads.call_args_list[1].kwargs, {})
        self.assertTrue(report["partialRange"])
        self.assertEqual(report["trackingStart"], "2026-10-05")
        self.assertEqual([m["value"] for m in report["metrics"][:2]], [2, 2])
        self.assertEqual([r["pageviews"] for r in report["tables"][0]["rows"]], [None, 2, 0])

    def test_shared_hourly_export_reused_for_different_ranges_only_aggregates_returned(self):
        request = Mock(side_effect=self.request)
        report, ttl = sessions.report(SETTINGS, START, END, request)
        self.assertEqual(report["value"], 2)
        self.assertEqual(ttl, 900)
        self.assertIn("not a permanent person ID", report["note"])
        self.assertIn("Initial collection day is partial", report["note"])
        self.assertIn("refreshed at most hourly", report["note"])
        second, _ = sessions.report(SETTINGS, END, END, request)
        self.assertEqual(second["value"], 0)
        self.assertEqual(sum(call.args[0] == "export" for call in request.call_args_list), 1)
        for secret in (SESSION_A, SESSION_B, "attacker.example"):
            self.assertNotIn(secret, json.dumps([report, second, self.cache.item, self.cache.writes]))

    def test_new_hour_refreshes_export_but_uncertain_post_is_never_retried(self):
        request = Mock(side_effect=self.request)
        sessions.report(SETTINGS, START, END, request)
        with patch.object(sessions.time, "time", return_value=NOW + sessions.EXPORT_INTERVAL):
            sessions.report(SETTINGS, START, END, request)
        self.assertEqual(sum(call.args[0] == "export" for call in request.call_args_list), 2)
        self.cache.item.clear()
        failed = Mock(side_effect=TimeoutError("PRIVATE-TOKEN"))
        result, _ = sessions.report(SETTINGS, START, END, failed)
        with patch.object(sessions.time, "time", return_value=NOW + 60), patch.object(sessions.time, "sleep") as sleep:
            retry, ttl = sessions.report(SETTINGS, END, END, failed)
        sleep.assert_not_called()
        self.assertEqual(ttl, 60)
        self.assertIn("timed out", retry["note"])
        self.assertEqual(result["exportRetryAt"], retry["exportRetryAt"])
        self.assertEqual(sessions.timestamp(retry["exportRetryAt"]).timestamp(), NOW + sessions.EXPORT_INTERVAL)
        self.assertNotIn("preparing", retry)
        self.assertIsNone(result["value"])
        self.assertNotIn("PRIVATE-TOKEN", json.dumps(result))
        failed.assert_called_once()

    def test_missing_id_reuses_only_completed_days_from_unexpired_export(self):
        sessions.report(SETTINGS, START, END, self.request)
        def api(suffix, **kwargs):
            if suffix == "export":
                raise TimeoutError("PRIVATE")
            return self.request(suffix, **kwargs)
        request = Mock(side_effect=api)
        with patch.object(sessions.time, "time", return_value=NOW + sessions.EXPORT_INTERVAL):
            first, _, traffic = sessions.report(SETTINGS, START, START, request, include_traffic=True)
        with patch.object(sessions.time, "time", return_value=NOW + sessions.EXPORT_INTERVAL + 60):
            again, _ = sessions.report(SETTINGS, START, START, request)
            incomplete, _ = sessions.report(SETTINGS, START, END, request)
        self.assertEqual(first["value"], 2)
        self.assertEqual(again["value"], 2)
        self.assertEqual(first["exportRetryAt"], again["exportRetryAt"])
        self.assertEqual(sessions.timestamp(traffic["asOf"]).timestamp(), NOW)
        self.assertIsNone(incomplete["value"])
        self.assertEqual(sum(c.args[0] == "export" for c in request.call_args_list), 1)
        self.assertNotIn("PRIVATE", json.dumps([first, again, self.cache.item]))
        with patch.object(sessions.time, "time", return_value=NOW + 86400):
            expired, _ = sessions.report(SETTINGS, START, START, request)
        self.assertIsNone(expired["value"])
        self.assertEqual(request.call_args_list[-1].args[0], "export")

    def test_existing_id_is_never_removed_during_a_failed_replacement(self):
        sessions.report(SETTINGS, START, END, self.request)
        original = self.cache.item.copy()
        during = []
        def timeout(suffix, **kwargs):
            during.append(self.cache.item.copy())
            raise TimeoutError("PRIVATE")
        with patch.object(sessions.time, "time", return_value=NOW + sessions.EXPORT_INTERVAL):
            failed, _ = sessions.report(SETTINGS, START, END, timeout)
        for item in [during[0], self.cache.item]:
            self.assertEqual(item.get("exportId"), original["exportId"])
            self.assertEqual(item.get("snapshotAt"), original["snapshotAt"])
        with patch.object(sessions.time, "time", return_value=NOW + sessions.EXPORT_INTERVAL + 60):
            later, _ = sessions.report(SETTINGS, START, END, timeout)
        self.assertIsNone(later["value"])
        self.assertEqual(len(during), 1)
        self.assertIn("timed out", later["note"])
        self.assertEqual(failed["exportRetryAt"], later["exportRetryAt"])
        self.assertNotIn("PRIVATE", json.dumps([failed, later, self.cache.writes]))

    def test_transient_save_failure_recovers_id_without_second_post(self):
        write = self.cache.update_item
        attempts = []
        def flaky(**kwargs):
            if ":id" in kwargs["ExpressionAttributeValues"]:
                attempts.append(1)
                if len(attempts) == 1:
                    raise TimeoutError("PRIVATE")
            return write(**kwargs)
        request = Mock(side_effect=self.request)
        with patch.object(self.cache, "update_item", side_effect=flaky):
            first, _ = sessions.report(SETTINGS, START, END, request)
            second, _ = sessions.report(SETTINGS, START, END, request)
        self.assertEqual((first["value"], second["value"]), (2, 2))
        self.assertEqual(self.cache.item["exportId"], 123)
        self.assertEqual(sum(c.args[0] == "export" for c in request.call_args_list), 1)

    @patch.object(sessions.time, "sleep")
    def test_lost_write_acknowledgement_reads_back_committed_id(self, _sleep):
        write = self.cache.update_item
        def lost_ack(**kwargs):
            write(**kwargs)
            if ":id" in kwargs["ExpressionAttributeValues"]:
                raise TimeoutError("PRIVATE")
        request = Mock(side_effect=self.request)
        with patch.object(self.cache, "update_item", side_effect=lost_ack):
            report, _ = sessions.report(SETTINGS, START, END, request)
        self.assertEqual(report["value"], 2)
        self.assertNotIn("pendingUntil", self.cache.item)
        self.assertNotIn("exportFailure", self.cache.item)
        self.assertEqual(sum(c.args[0] == "export" for c in request.call_args_list), 1)

    @patch.object(sessions.time, "sleep")
    def test_failed_storage_still_serves_returned_id_and_preserves_diagnostic(self, _sleep):
        write = self.cache.update_item
        def fail_save(**kwargs):
            if ":id" in kwargs["ExpressionAttributeValues"]:
                raise TimeoutError("PRIVATE")
            write(**kwargs)
        request = Mock(side_effect=self.request)
        with patch.object(self.cache, "update_item", side_effect=fail_save):
            first, _ = sessions.report(SETTINGS, START, END, request)
            later, _ = sessions.report(SETTINGS, START, END, request)
        self.assertEqual(first["value"], 2)
        self.assertIn("could not save", later["exportIssue"])
        self.assertEqual(self.cache.item["exportFailure"], "save")
        self.assertNotIn("PRIVATE", json.dumps([later, self.cache.writes]))
        self.assertEqual(sum(c.args[0] == "export" for c in request.call_args_list), 1)

    def test_first_authenticated_call_404_cannot_consume_the_hourly_post(self):
        # Reproduce the rolling last_used_at failure described in GoatCounter
        # #948. Any authenticated call can be first, including the export POST.
        config = {"goatcounter": {**SETTINGS, "token": "PRIVATE"}}
        calls = []
        def transport(request, timeout):
            suffix = request.full_url.split("/api/v0/")[1]
            calls.append((request.get_method(), suffix))
            self.assertEqual(request.get_header("Authorization"), "Bearer PRIVATE")
            if len(calls) == 1:
                raise HTTPError(request.full_url, 404, "PRIVATE", {"X-Rate-Limit-Remaining": "3"}, None)
            if suffix == "me":
                self.assertEqual(timeout, 2)
                return self.opener.open.return_value
            response = MagicMock()
            response.__enter__.return_value = response
            response.status = 200
            body = json.loads(request.data) if request.data else None
            data = self.request(suffix, body, suffix.endswith("/download"))
            response.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
            return response
        self.opener.open.side_effect = transport
        with patch.object(sessions.time, "sleep"):
            report = providers.goatcounter(config, START, END)
            other = providers.goatcounter(config, END, END)
        self.assertEqual(calls, [("GET", "me"), ("GET", "me"), ("POST", "export"),
                                 ("GET", "export/123"), ("GET", "export/123/download"),
                                 ("GET", "export/123"), ("GET", "export/123/download")])
        self.assertEqual(report["metrics"][1]["value"], 2)
        self.assertIn("HTTP 404, then succeeded", report["note"])
        self.assertNotIn("HTTP 404", other["note"])
        self.assertNotIn("exportRetryAt", report)
        self.assertNotIn("PRIVATE", json.dumps([report, other, self.cache.writes]))
        self.auth_response.read.assert_not_called()

    def test_failed_auth_check_sends_no_post_and_has_its_own_short_hold(self):
        config = {"goatcounter": {**SETTINGS, "token": "PRIVATE"}}
        for status, headers, expected_checks, delay in [
                (404, {}, 2, 60), (401, {}, 1, 60), (403, {}, 1, 60),
                (429, {"Retry-After": "180"}, 1, 185),
                (404, {"X-Rate-Limit-Remaining": "0", "X-Rate-Limit-Reset": "120"}, 1, 125),
                (None, {}, 1, 60)]:
            with self.subTest(status=status, headers=headers):
                self.cache.item.clear()
                self.opener.open.reset_mock()
                self.opener.open.side_effect = (HTTPError("https://private.example", status, "PRIVATE", headers, None)
                                                if status else TimeoutError("PRIVATE"))
                with patch.object(providers, "http_json", return_value={"total": 40, "hits": []}) as reads:
                    report = providers.goatcounter(config, START, END)
                    other = providers.goatcounter(config, END, END)
                self.assertEqual(self.opener.open.call_count, expected_checks)
                self.assertTrue(all("/stats/" in call.args[0] for call in reads.call_args_list))
                self.assertIn("No export request was sent", report["exportIssue"])
                self.assertEqual(report["exportIssue"], other["exportIssue"])
                self.assertEqual(sessions.timestamp(report["exportRetryAt"]).timestamp(), NOW + delay)
                if status in (401, 403, 429) or "X-Rate-Limit-Remaining" in headers:
                    reads.assert_not_called()
                    self.assertTrue(all(m["value"] is None for m in report["metrics"]))
                else:
                    self.assertEqual(report["metrics"][-1]["value"], 40)
                self.assertNotIn("PRIVATE", json.dumps([report, other, self.cache.writes]))

    def test_cached_export_can_recover_first_read_404_without_new_post(self):
        self.cache.item = {"exportId": 123, "snapshotAt": "2026-10-06T12:00:00Z", "nextExportAt": NOW + 120}
        error = HTTPError("https://private.example", 404, "PRIVATE", {}, None)
        with patch.object(providers, "http_json", side_effect=[error, self.request("export/123")]) as reads, \
                patch.object(providers, "http_export", return_value=export([row(), row()])):
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "test"}}, START, END)
        self.opener.open.assert_not_called()
        self.assertEqual(reads.call_count, 2)
        self.assertTrue(all(c.args[0].endswith("/export/123") for c in reads.call_args_list))
        self.assertEqual(report["metrics"][1]["value"], 2)
        self.assertFalse(self.cache.writes)

    def test_create_404_schedules_one_shared_retry_and_recovers(self):
        # Exercise the real adapter path, including per-page fallback. No
        # attempt to fetch metadata for an ID that was never returned.
        posts = []
        def api(url, token, body=None, **kwargs):
            if body is not None:
                posts.append((url, body))
                if len(posts) == 1:
                    raise HTTPError(url, 404, "PRIVATE", {"Content-Type": "text/html; PRIVATE"}, None)
                return self.request("export", body=body)
            if "/stats/" in url:
                return {"total": 40, "hits": []}
            return self.request(url.split("/api/v0/")[1])

        config = {"goatcounter": {**SETTINGS, "token": "PRIVATE"}}
        with patch.object(providers, "http_json", side_effect=api), \
                patch.object(providers, "http_export", return_value=export([row(), row()])) as download:
            failed = providers.goatcounter(config, START, END)
            self.assertEqual(failed["metrics"][-1]["value"], 40)
            self.assertIn("HTTP 404 (HTML response)", failed["exportIssue"])
            self.assertEqual(sessions.timestamp(failed["exportRetryAt"]).timestamp(), NOW + 60)
            with patch.object(sessions.time, "time", return_value=NOW + 59):
                other = providers.goatcounter(config, END, END)
            self.assertEqual(failed["exportRetryAt"], other["exportRetryAt"])
            self.assertEqual(failed["exportIssue"], other["exportIssue"])
            self.assertEqual(len(posts), 1)
            download.assert_not_called()
            with patch.object(sessions.time, "time", return_value=NOW + 60):
                ready = providers.goatcounter(config, START, END)
        self.assertEqual(posts, [("https://predictplayoffs.goatcounter.com/api/v0/export",
                                  {"format": "csv", "start_from_hit_id": 0})] * 2)
        self.assertEqual(ready["metrics"][1]["value"], 2)
        self.assertNotIn("exportRetryAt", ready)
        self.assertNotIn("PRIVATE", json.dumps([failed, other, self.cache.writes]))

    def test_repeated_create_404_returns_to_hourly_cooldown(self):
        request = Mock(side_effect=HTTPError("https://private.example", 404, "PRIVATE",
                                             {"Content-Type": "application/json"}, None))
        sessions.report(SETTINGS, START, END, request)
        with patch.object(sessions.time, "time", return_value=NOW + 60):
            failed, _ = sessions.report(SETTINGS, START, END, request)
        self.assertIn("HTTP 404 (JSON response)", failed["exportIssue"])
        self.assertEqual(sessions.timestamp(failed["exportRetryAt"]).timestamp(),
                         NOW + 60 + sessions.EXPORT_INTERVAL)
        with patch.object(sessions.time, "time", return_value=NOW + 120):
            sessions.report(SETTINGS, START, END, request)
        self.assertEqual(request.call_count, 2)
        next_hour = NOW + 60 + sessions.EXPORT_INTERVAL
        with patch.object(sessions.time, "time", return_value=next_hour):
            fresh, _ = sessions.report(SETTINGS, START, END, request)
        self.assertEqual(sessions.timestamp(fresh["exportRetryAt"]).timestamp(), next_hour + 60)
        with patch.object(sessions.time, "time", return_value=next_hour + 60):
            ready, _ = sessions.report(SETTINGS, START, END, self.request)
        self.assertEqual(ready["value"], 2)
        self.assertNotIn("exportAttemptedAt", ready)

    def test_rolling_range_during_legacy_404_uses_only_complete_utc_days(self):
        now = int(sessions.timestamp("2026-12-29T20:24:16Z").timestamp())
        deadline = now + 2380
        self.cache.item = {"nextExportAt": deadline, "pendingUntil": deadline, "exportFailure": "http_404",
                           "expiresAt": deadline - 3605 + 172800, "exportId": 123, "snapshotAt": "2026-12-28T22:00:00Z"}
        data = export([row(path="/prod/nba", created="2026-12-01T12:00:00Z"),
                       row(path="/prod/nba", created="2026-12-27T23:59:59Z"),
                       row(path="/prod", session=SESSION_B, created="2026-12-28T00:00:00Z"),
                       row(path="/nba", session=SESSION_B, created="2026-12-26T00:00:00Z")])
        with patch.dict(os.environ, {"ENVIRONMENT": "prod"}), patch.object(sessions.time, "time", return_value=now), \
                patch.object(providers, "http_json", return_value={**self.request("export/123"), "num_rows": 4}) as api, \
                patch.object(providers, "http_export", return_value=data):
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "test"}},
                                           date(2026, 12, 1), date(2026, 12, 28))
        self.assertTrue(report["stale"] and report["partialRange"])
        self.assertIn("2026-12-01 through 2026-12-27 UTC only", report["message"])
        self.assertEqual(report["coveredThrough"], "2026-12-27")
        self.assertEqual(report["exportAsOf"], "2026-12-28T22:00:00+00:00")
        self.assertEqual(sessions.timestamp(report["exportRetryAt"]).timestamp(), deadline)
        self.assertEqual(report["exportAttemptedAt"], "2026-12-29T20:03:51+00:00")
        self.assertEqual([m["value"] for m in report["metrics"][:2]], [1, 2])
        days = report["tables"][0]["rows"]
        self.assertEqual(days[-2]["cumulative"], 2)
        self.assertEqual(days[-1], {"day": "2026-12-28", "sessions": None, "pageviews": None, "cumulative": None})
        self.assertEqual(report["tables"][1]["rows"], [{"page": "/nba", "pageviews": 2}])
        api.assert_called_once_with("https://predictplayoffs.goatcounter.com/api/v0/export/123", "test")
        self.assertFalse(self.cache.writes)

    def test_prior_snapshot_without_a_complete_requested_day_never_claims_zero(self):
        self.cache.item = {"nextExportAt": NOW + 600, "pendingUntil": NOW + 600, "exportFailure": "http_404",
                           "exportId": 123, "snapshotAt": "2026-10-06T10:00:00Z"}
        request = Mock()
        result, _, traffic = sessions.report(SETTINGS, END, END, request, include_traffic=True)
        self.assertIsNone(result["value"])
        self.assertIsNone(traffic)
        self.assertIn("HTTP 404", result["exportIssue"])
        request.assert_not_called()

    def test_create_404_respects_retry_and_quota_headers(self):
        for headers, wait in [
            ({"Retry-After": "180"}, 185),
            ({"X-Rate-Limit-Remaining": "0", "X-Rate-Limit-Reset": "900"}, 905),
            ({"Retry-After": "120", "X-Rate-Limit-Remaining": "0", "X-Rate-Limit-Reset": "600"}, 605),
            ({"X-Rate-Limit-Remaining": "0"}, sessions.EXPORT_INTERVAL),
            ({"Retry-After": "invalid"}, sessions.EXPORT_INTERVAL),
        ]:
            with self.subTest(headers=headers):
                self.cache.item.clear()
                failure = HTTPError("https://private.example", 404, "PRIVATE", headers, None)
                result, _ = sessions.report(SETTINGS, START, END, Mock(side_effect=failure))
                self.assertEqual(sessions.timestamp(result["exportRetryAt"]).timestamp(), NOW + wait)
                if "X-Rate-Limit-Remaining" in headers:
                    self.assertIn("no requests left", result["exportIssue"])

    def test_metadata_404_does_not_reopen_creation_slot(self):
        def api(suffix, **kwargs):
            if suffix == "export":
                return self.request(suffix, **kwargs)
            raise HTTPError("https://private.example", 404, "PRIVATE", {}, None)
        request = Mock(side_effect=api)
        result, _ = sessions.report(SETTINGS, START, END, request)
        self.assertNotIn("exportRetryAt", result)
        self.assertEqual(self.cache.item["nextExportAt"], NOW + sessions.EXPORT_INTERVAL)
        with patch.object(sessions.time, "time", return_value=NOW + 60):
            sessions.report(SETTINGS, START, END, request)
        self.assertEqual(sum(c.args[0] == "export" for c in request.call_args_list), 1)

    def test_rejected_create_honors_rate_limit_reset_and_clears_diagnostic_on_success(self):
        failure = HTTPError("https://private.example", 429, "PRIVATE", {"Retry-After": "120"}, None)
        request = Mock(side_effect=failure)
        result, _ = sessions.report(SETTINGS, START, END, request)
        self.assertEqual(sessions.timestamp(result["exportRetryAt"]).timestamp(), NOW + 125)
        with patch.object(sessions.time, "time", return_value=NOW + 124):
            other, _ = sessions.report(SETTINGS, END, END, request)
        request.assert_called_once()
        self.assertIn("HTTP 429", other["exportIssue"])
        self.assertNotIn("PRIVATE", json.dumps([other, self.cache.item]))
        with patch.object(sessions.time, "time", return_value=NOW + 125):
            ready, _ = sessions.report(SETTINGS, START, END, self.request)
        self.assertEqual(ready["value"], 2)
        self.assertNotIn("exportFailure", self.cache.item)
        self.assertNotIn("pendingUntil", self.cache.item)

    def test_uncertain_responses_never_release_quota_early(self):
        for status, delay in [(503, "20"), (429, "invalid"), (429, "999999")]:
            with self.subTest(status=status, delay=delay):
                self.cache.item.clear()
                failure = HTTPError("https://private.example", status, "PRIVATE", {"Retry-After": delay}, None)
                result, _ = sessions.report(SETTINGS, START, END, Mock(side_effect=failure))
                self.assertEqual(sessions.timestamp(result["exportRetryAt"]).timestamp(), NOW + sessions.EXPORT_INTERVAL)

    def test_late_writer_cannot_replace_newer_id_or_publish_a_failure(self):
        deadline = NOW + sessions.EXPORT_INTERVAL
        self.cache.item = {"nextExportAt": deadline + sessions.EXPORT_INTERVAL, "exportId": 456,
                           "snapshotAt": "2026-10-06T13:00:05Z"}
        winner = self.cache.item.copy()
        self.assertEqual(sessions.save_export(self.cache, {}, deadline, 123, NOW), winner)
        sessions.record_failure(self.cache, {}, deadline, "timeout", NOW + 60)
        self.assertEqual(self.cache.item, winner)

    def test_legacy_missing_id_uses_previous_metadata_and_ignores_untrusted_error_text(self):
        self.cache.item = {"nextExportAt": NOW + 300, "exportFailure": "PRIVATE",
                           "previousExport": {"exportId": 123, "snapshotAt": "2026-10-06T11:00:00Z"}}
        result, _ = sessions.report(SETTINGS, START, START, self.request)
        self.assertEqual(result["value"], 2)
        self.assertIn("No response was saved", result["exportIssue"])
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_production_fallback_filters_shared_export_and_reports_its_original_time(self):
        sessions.report(SETTINGS, START, END, self.request)
        data = export([row(), row(path="/prod/nba", session=SESSION_B)])
        with patch.dict(os.environ, {"ENVIRONMENT": "prod"}), \
                patch.object(sessions.time, "time", return_value=NOW + sessions.EXPORT_INTERVAL), \
                patch.object(providers, "http_json", side_effect=[TimeoutError(), self.request("export/123")]), \
                patch.object(providers, "http_export", return_value=data):
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "test"}}, START, START)
        self.assertTrue(report["stale"])
        self.assertEqual(sessions.timestamp(report["exportRetryAt"]).timestamp(), NOW + 2 * sessions.EXPORT_INTERVAL)
        self.assertEqual(sessions.timestamp(report["exportAsOf"]).timestamp(), NOW)
        self.assertEqual(report["tables"][1]["rows"], [{"page": "/nba", "pageviews": 1}])

    def test_concurrent_date_ranges_cannot_create_duplicate_hourly_exports(self):
        request = Mock(side_effect=self.request)
        with ThreadPoolExecutor(max_workers=4) as pool:
            reports = list(pool.map(lambda day: sessions.report(SETTINGS, day, END, request), [START, END, START, END]))
        self.assertEqual(sum(call.args[0] == "export" for call in request.call_args_list), 1)
        self.assertTrue(all(result["value"] in {None, 0, 2} for result, _ in reports))

    def test_concurrent_request_picks_up_id_after_reservation_without_another_post(self):
        self.cache.item = {"nextExportAt": NOW + sessions.EXPORT_INTERVAL, "pendingUntil": NOW + sessions.EXPORT_INTERVAL,
                           "exportId": 111, "snapshotAt": "2026-10-06T10:00:00Z"}
        def publish_id(_delay):
            self.cache.item.pop("pendingUntil")
            self.cache.item.update(exportId=123, snapshotAt="2026-10-06T12:00:00Z")
        request = Mock(side_effect=self.request)
        with patch.object(sessions.time, "sleep", side_effect=publish_id):
            result, ttl = sessions.report(SETTINGS, START, END, request)
        self.assertEqual((result["value"], ttl), (2, 900))
        self.assertEqual([call.args[0] for call in request.call_args_list], ["export/123", "export/123/download"])

    @patch.object(sessions.time, "sleep")
    def test_first_load_waits_for_background_export_without_falling_back_to_stats(self, sleep):
        metadata = iter([{"finished_at": None}, {"finished_at": None}, self.request("export/123")])
        def api(url, token, body=None, *, timeout=4):
            if url.endswith("/export/123"):
                return next(metadata)
            if "/stats/" in url:
                return {"total": 32, "hits": []}
            return self.request(url.split("/api/v0/")[1], body=body)

        with patch.object(providers, "http_json", side_effect=api) as reads, \
                patch.object(providers, "http_export", return_value=self.request("export/123/download", binary=True)):
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "test"}}, START, END)
        self.assertEqual([m["value"] for m in report["metrics"]], [2, 2, 0])
        self.assertEqual([call.args[0].split("/api/v0/")[1] for call in reads.call_args_list],
                         ["export", "export/123", "export/123", "export/123"])
        self.assertEqual(report["_cache_seconds"], 900)
        self.assertTrue(sleep.called)

    @patch.object(sessions.time, "sleep")
    def test_pending_export_short_retry_then_finished_export_is_read(self, sleep):
        request = Mock(side_effect=lambda suffix, **kw: {"finished_at": None} if suffix == "export/123" else self.request(suffix, **kw))
        result, ttl = sessions.report(SETTINGS, START, END, request)
        self.assertIsNone(result["value"])
        self.assertEqual(ttl, 30)
        self.assertTrue(result["preparing"])
        self.assertEqual(sleep.call_count, 3)
        self.assertLessEqual(sum(call.args[0] for call in sleep.call_args_list), 3)
        self.assertEqual([call.args[0] for call in request.call_args_list], ["export"] + ["export/123"] * 4)
        self.assertFalse(any(call.kwargs.get("binary") for call in request.call_args_list))
        ready, _ = sessions.report(SETTINGS, START, END, self.request)
        self.assertEqual(ready["value"], 2)

    def test_slow_initial_request_skips_extra_polls_and_keeps_per_page_counts(self):
        def api(url, token, body=None, *, timeout=4):
            if url.endswith("/export"):
                clock.return_value = 4
                sessions.time.time.return_value = NOW + 4
                return {"id": 123}
            if url.endswith("/export/123"):
                return {"finished_at": None}
            return {"total": 32, "hits": []}
        with patch.object(providers, "http_json", side_effect=api) as reads, \
                patch.object(sessions.time, "monotonic", return_value=0) as clock, \
                patch.object(sessions.time, "sleep") as sleep:
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "test"}}, START, END)
        self.assertEqual(reads.call_count, 4)
        self.assertEqual(self.cache.item["nextExportAt"], NOW + 4 + sessions.EXPORT_INTERVAL)
        self.assertEqual(sessions.timestamp(self.cache.item["snapshotAt"]).timestamp(), NOW)
        sleep.assert_not_called()
        self.assertTrue(report["exportPreparing"])
        self.assertTrue(report["exportPending"])
        self.assertEqual(report["_cache_seconds"], 30)
        self.assertEqual([metric["value"] for metric in report["metrics"]], [None, None, None, 32])

    @patch.object(sessions.time, "sleep")
    def test_download_202_waits_for_completed_csv(self, sleep):
        with patch.object(providers, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 202
            pending = providers.http_export("https://example.com/export/123/download", "test")
            response.read.assert_not_called()
        downloads = iter([pending, self.request("export/123/download", binary=True)])
        def api(suffix, **kwargs):
            return next(downloads) if kwargs.get("binary") else self.request(suffix, **kwargs)
        result, ttl = sessions.report(SETTINGS, START, END, api)
        self.assertEqual((result["value"], ttl), (2, 900))
        sleep.assert_called_once()

    def test_export_403_or_error_body_never_exposes_private_details(self):
        result, _ = sessions.report(SETTINGS, START, END,
            Mock(side_effect=HTTPError("https://private.example", 403, "PRIVATE-TOKEN", {}, None)))
        self.assertIsNone(result["value"])
        self.assertIn("HTTP 403", result["note"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("private.example", json.dumps(result))

    def test_export_failure_does_not_hide_existing_per_page_provider_metrics(self):
        def stats(url, token, body=None, *, timeout=4):
            if "/stats/total?" in url:
                return {"total": 3, "total_events": 0}
            if "/stats/hits?" in url:
                return {"hits": []}
            raise HTTPError(url, 403, "PRIVATE-TOKEN", {}, None)
        with patch.object(providers, "http_json", side_effect=stats):
            report = providers.goatcounter({"goatcounter": {**SETTINGS, "token": "PRIVATE-TOKEN"}}, START, END)
        self.assertEqual(report["metrics"][-1]["value"], 3)
        self.assertIsNone(report["metrics"][0]["value"])
        self.assertFalse(report["exportPreparing"])
        self.assertNotIn("PRIVATE-TOKEN", json.dumps(report))

    def test_shared_export_is_reused_between_environments_without_mixed_counts(self):
        rows = [row(), row(path="/prod", session=SESSION_B),
                row(path="/prod/nba/picks", session=SESSION_B, created="2026-10-05T10:01:00Z"),
                row(path="/prod/picks?invite=PRIVATE"), row(path="/prod/admin/analytics")]
        def request(suffix, **kw):
            if suffix == "export/123":
                return {"format": "csv", "finished_at": "2026-10-06T12:00:01Z", "num_rows": len(rows)}
            if kw.get("binary"):
                return export(rows)
            return self.request(suffix, **kw)
        request = Mock(side_effect=request)
        table = Mock(return_value=self.cache)
        with patch.object(sessions.boto3, "resource", return_value=types.SimpleNamespace(Table=table)), \
                patch.dict(os.environ, {"GOATCOUNTER_EXPORT_CACHE_TABLE": "shared-metadata"}):
            dev, _, dev_traffic = sessions.report(SETTINGS, START, END, request, include_traffic=True)
            with patch.dict(os.environ, {"ENVIRONMENT": "prod", "ADMIN_ANALYTICS_CACHE_TABLE": "prod-private-reports"}):
                prod, _, prod_traffic = sessions.report(SETTINGS, START, END, request, include_traffic=True)
        self.assertEqual(dev["value"], 1)
        self.assertEqual(prod["value"], 1)
        self.assertEqual(dev_traffic["pageviews"], 1)
        self.assertEqual(prod_traffic["pageviews"], 2)
        self.assertEqual(prod_traffic["pages"], {"/": 1, "/nba/picks": 1})
        self.assertEqual(prod_traffic["duration"], 60)
        self.assertEqual(sum(call.args[0] == "export" for call in request.call_args_list), 1)
        self.assertTrue(all(call.args == ("shared-metadata",) for call in table.call_args_list))
        self.assertNotIn("PRIVATE", json.dumps([dev_traffic, prod_traffic]))

    def test_export_before_first_requested_day_cannot_claim_zero_views(self):
        tomorrow = date(2026, 10, 7)
        result, ttl, traffic = sessions.report(SETTINGS, tomorrow, tomorrow, self.request, include_traffic=True)
        self.assertIsNone(result["value"])
        self.assertIsNone(traffic)
        self.assertEqual(ttl, 60)

    def test_export_before_new_production_collection_is_pending_not_zero(self):
        with patch.dict(os.environ, {"ENVIRONMENT": "prod"}):
            result, ttl, traffic = sessions.report({**SETTINGS, "sessions_started_at": "2026-10-06T13:00:00Z"},
                                                  END, END, self.request, include_traffic=True)
        self.assertIsNone(result["value"])
        self.assertIsNone(traffic)
        self.assertEqual(ttl, 60)
        self.assertIn("predates this environment", result["note"])

    def test_public_path_allowlist_stays_aligned_with_tracking_loader(self):
        loader = (Path(__file__).parent.parent / "frontend/goatcounter.js").read_text()
        for path in sessions.PUBLIC_PATHS:
            self.assertIn(json.dumps(path), loader)


if __name__ == "__main__":
    unittest.main()
