"""Authorization, caching, provider contracts and deployment guards."""
import importlib
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend/lambda"))
sys.modules.setdefault("boto3", types.SimpleNamespace(resource=lambda _name: None))
admin = importlib.import_module("admin_analytics")
providers = importlib.import_module("analytics_providers")

ENV = {"ENVIRONMENT": "dev", "ACTIVE_ENGAGEMENT_ENABLED": "true", "ADMIN_COGNITO_ISSUER": "https://cognito-idp.us-east-1.amazonaws.com/dev-pool",
       "ADMIN_COGNITO_CLIENT_ID": "dev-client", "ADMIN_ANALYTICS_CACHE_TABLE": "dev-cache",
       "ADMIN_ANALYTICS_CONFIG_PARAMETER": "/dev/admin-analytics/config",
       "ADMIN_GOOGLE_CREDENTIALS_PARAMETER": "/dev/admin-analytics/google-service-account",
       "ADMIN_ANALYTICS_LOG_GROUP": "/aws/lambda/dev-backend"}


def event(provider="", groups=None, **overrides):
    claims = {"iss": ENV["ADMIN_COGNITO_ISSUER"], "client_id": "dev-client", "token_use": "access",
              "sub": "admin-user", "exp": time.time() + 3600, "iat": time.time() - 10,
              "cognito:groups": ["admin"] if groups is None else groups, **overrides}
    return {"rawPath": "/api/admin/analytics" + (f"/{provider}" if provider else ""),
            "requestContext": {"http": {"method": "GET"}, "authorizer": {"jwt": {"claims": claims}}},
            "queryStringParameters": {"start": str(date.today() - timedelta(days=7)),
                                      "end": str(date.today() - timedelta(days=1))}}


class ConditionalFailure(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeCache:
    def __init__(self):
        self.items = {}

    def get_item(self, Key, **_kwargs):
        return {"Item": self.items.get(Key["cacheKey"], {}).copy()}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, **_kwargs):
        item = self.items.setdefault(Key["cacheKey"], {})
        values = ExpressionAttributeValues
        if ":lease" in values:
            if item.get("leaseUntil", 0) >= values[":now"]:
                raise ConditionalFailure()
            item.update(leaseUntil=values[":lease"], leaseOwner=values[":owner"], expiresAt=values[":ttl"])
        else:
            if item.get("leaseOwner") != values[":owner"]:
                raise ConditionalFailure()
            item.update(report=values[":report"], freshUntil=values[":fresh"], expiresAt=values[":ttl"])
            item.pop("leaseUntil", None)
            item.pop("leaseOwner", None)


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, ENV)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        admin._config, admin._config_until = None, 0
        self.cache = FakeCache()
        self.resource = patch.object(admin.boto3, "resource", return_value=types.SimpleNamespace(Table=lambda _name: self.cache))
        self.resource.start()
        self.addCleanup(self.resource.stop)

    def test_exact_admin_groups_and_gateway_string_formats(self):
        for groups in (["admin"], ["member", "admin"], '["admin","member"]', "[admin, member]", "admin"):
            self.assertEqual(admin.handler(event(groups=groups), None)["statusCode"], 200, groups)
        for groups in ([], ["administrator"], ["not-admin"], '[[admin]]', "[notadmin]", '["superadmin"]', {}, 123):
            with patch.object(admin, "cached_report") as report:
                self.assertEqual(admin.handler(event("custom", groups), None)["statusCode"], 403, groups)
                report.assert_not_called()

    def test_application_dispatch_rejects_non_admins_on_every_analytics_route(self):
        application = importlib.import_module("app")
        for provider in ["", *admin.NAMES]:
            with patch.object(admin, "cached_report") as report:
                self.assertEqual(application.handler(event(provider, ["member"]), None)["statusCode"], 403)
                report.assert_not_called()

    def test_invalid_or_missing_verified_jwt_claims_fail_before_cache_or_providers(self):
        for changes in ({"exp": time.time() - 1}, {"exp": "NaN"}, {"iat": "Infinity"},
                        {"iat": time.time() + 3600}, {"iss": "https://attacker.example/pool"},
                        {"client_id": "other-client"}, {"token_use": "other"}, {"sub": ""}):
            with patch.object(admin, "cached_report") as report:
                self.assertEqual(admin.handler(event("goatcounter", **changes), None)["statusCode"], 401)
                report.assert_not_called()
        forged = event("custom")
        forged["requestContext"].pop("authorizer")
        forged["headers"] = {"Authorization": "Bearer forged.admin.token", "cognito:groups": "admin"}
        self.assertEqual(admin.handler(forged, None)["statusCode"], 401)
        valid_id = event(token_use="id", aud="dev-client")
        self.assertEqual(admin.handler(valid_id, None)["statusCode"], 200)

    def test_every_endpoint_requires_admin_including_unknown_or_wrong_method(self):
        for provider in ["", *admin.NAMES, "unknown"]:
            request = event(provider, ["member"])
            self.assertEqual(admin.handler(request, None)["statusCode"], 403)
            request["requestContext"]["http"]["method"] = "POST"
            self.assertEqual(admin.handler(request, None)["statusCode"], 403)
        with patch.dict(os.environ, {"ENVIRONMENT": "unknown"}), patch.object(admin, "cached_report") as report:
            self.assertEqual(admin.handler(event("custom"), None)["statusCode"], 404)
            report.assert_not_called()

    def test_trusted_analytics_client_still_requires_admin_and_correct_pool(self):
        with patch.dict(os.environ, ADMIN_TRUSTED_CLIENT_ID="trusted"):
            self.assertEqual(admin.authorize(event(client_id="trusted")), 200)
            self.assertEqual(admin.authorize(event(client_id="trusted", groups=["member"])), 403)
            self.assertEqual(admin.authorize(event(client_id="trusted", iss="other")), 401)
            self.assertEqual(admin.authorize(event(client_id=None)), 401)

    def test_production_authorization_is_pool_specific_before_any_report_access(self):
        application = importlib.import_module("app")
        prod = {**ENV, "ENVIRONMENT": "prod", "ADMIN_COGNITO_ISSUER": "https://cognito-idp.us-east-1.amazonaws.com/prod-pool",
                "ADMIN_COGNITO_CLIENT_ID": "prod-client"}
        with patch.dict(os.environ, prod), patch.object(admin, "cached_report", return_value={"metrics": []}) as report:
            for provider in ["", *admin.NAMES, "unknown"]:
                valid = event(provider, iss=prod["ADMIN_COGNITO_ISSUER"], client_id="prod-client")
                member = event(provider, ["member"], iss=prod["ADMIN_COGNITO_ISSUER"], client_id="prod-client")
                self.assertEqual(application.handler(member, None)["statusCode"], 403)
                self.assertEqual(application.handler(event(provider), None)["statusCode"], 401)
                unsigned = event(provider)
                unsigned["requestContext"].pop("authorizer")
                unsigned["headers"] = {"Authorization": "Bearer forged-admin-token"}
                self.assertEqual(application.handler(unsigned, None)["statusCode"], 401)
                report.assert_not_called()
                result = application.handler(valid, None)
                self.assertEqual(result["statusCode"], 404 if provider == "unknown" else 200)
                self.assertEqual(result["headers"]["Cache-Control"], "private, no-store")
                if not provider:
                    self.assertEqual(json.loads(result["body"])["environment"], "prod")
                elif provider in admin.NAMES:
                    report.assert_called_once()
                report.reset_mock()

    def test_preview_is_dev_admin_only_and_deployment_controlled(self):
        with patch.object(admin, "cached_report") as report:
            for provider in ["", *admin.NAMES]:
                req = event(provider)
                req["queryStringParameters"]["preview"] = "production"
                with patch.dict(os.environ, ADMIN_PREVIEW_PREFIX=""):
                    self.assertEqual(admin.handler(req, None)["statusCode"], 400)
                with patch.dict(os.environ, ADMIN_PREVIEW_PREFIX="app", ENVIRONMENT="prod"):
                    self.assertEqual(admin.handler(req, None)["statusCode"], 400)
                with patch.dict(os.environ, ADMIN_PREVIEW_PREFIX="app"):
                    denied = event(provider, ["member"])
                    denied["queryStringParameters"]["preview"] = "production"
                    self.assertEqual(admin.handler(denied, None)["statusCode"], 403)
                    req["queryStringParameters"]["preview"] = "other-table"
                    self.assertEqual(admin.handler(req, None)["statusCode"], 400)
            report.assert_not_called()

    def test_preview_isolates_all_reports_including_last_good_and_all_seasons(self):
        with patch.dict(os.environ, ADMIN_PREVIEW_PREFIX="app"), patch.object(admin, "settings", return_value={}):
            index = event()
            index["queryStringParameters"]["preview"] = "production"
            session = json.loads(admin.handler(index, None)["body"])
            self.assertEqual((session["environment"], session["sourceEnvironment"]), ("dev", "prod"))
            for provider in admin.NAMES:
                adapter = Mock(side_effect=[{"metrics": [1]}, TimeoutError(), {"metrics": [2]}])
                request = event(provider)
                preview = event(provider)
                preview["queryStringParameters"]["preview"] = "production"
                with patch.dict(admin.PROVIDERS, {provider: adapter}):
                    dev = json.loads(admin.handler(request, None)["body"])
                    failed = json.loads(admin.handler(preview, None)["body"])
                    self.assertEqual(failed["status"], "unavailable")
                    self.assertEqual(failed["metrics"], [])
                    for key, item in self.cache.items.items():
                        if key.startswith("preview:prod:"):
                            item["freshUntil"] = 0
                    actual = json.loads(admin.handler(preview, None)["body"])
                    self.assertEqual(adapter.call_args.kwargs, {"preview_prefix": "app"})
                    self.assertEqual((actual["sourceEnvironment"], actual["metrics"]), ("prod", [2]))
                    self.assertEqual(json.loads(admin.handler(request, None)["body"])["metrics"], dev["metrics"])
                    self.assertEqual(dev["sourceEnvironment"], "dev")
                    self.assertEqual(adapter.call_count, 3)

    def test_production_traffic_uses_authorized_private_cache_and_provider(self):
        adapter = Mock(return_value={"metrics": [], "tables": [], "note": "Production traffic"})
        with patch.dict(os.environ, {"ENVIRONMENT": "prod"}), patch.object(admin, "settings", return_value={}) as settings, \
                patch.dict(admin.PROVIDERS, goatcounter=adapter):
            result = admin.handler(event("goatcounter"), None)
            self.assertEqual(json.loads(result["body"])["status"], "ok")
            self.assertEqual(result["headers"]["Cache-Control"], "private, no-store")
            settings.assert_called_once()
            adapter.assert_called_once()

    def test_last_good_report_is_private_bounded_and_exact_range_only(self):
        adapter = Mock(side_effect=[{"metrics": [{"value": 8}]}, TimeoutError(), TimeoutError(), TimeoutError()])
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=adapter):
            request = event("goatcounter")
            first = json.loads(admin.handler(request, None)["body"])
            item = next(iter(self.cache.items.values()))
            item["freshUntil"] = 0
            stale = json.loads(admin.handler(request, None)["body"])
            self.assertTrue(stale["stale"])
            self.assertEqual(stale["fetchedAt"], first["fetchedAt"])
            self.assertEqual(stale["metrics"], first["metrics"])
            self.assertEqual(admin.handler(event("goatcounter", ["member"]), None)["statusCode"], 403)
            other = event("goatcounter")
            other["queryStringParameters"]["start"] = other["queryStringParameters"]["end"]
            self.assertEqual(json.loads(admin.handler(other, None)["body"])["status"], "unavailable")
            item["freshUntil"] = 0
            stale["fetchedAt"] = "2000-01-01T00:00:00+00:00"
            item["report"] = json.dumps(stale)
            self.assertEqual(json.loads(admin.handler(request, None)["body"])["status"], "unavailable")

    def test_season_failure_logs_only_allowlisted_diagnostics(self):
        class Denied(Exception):
            response = {"Error": {"Code": "AccessDeniedException", "Message": "SECRET invite user"}}
        with patch.dict(admin.PROVIDERS, seasons=Mock(side_effect=Denied("SECRET"))), patch("builtins.print") as log:
            result = admin.handler(event("seasons"), None)
            self.assertEqual(json.loads(result["body"])["status"], "unavailable")
            log.assert_called_once_with(json.dumps({"type": "admin_analytics_error", "provider": "seasons", "reason": "AccessDeniedException"}))
            self.assertNotIn("SECRET", result["body"])

    def test_http_failure_logs_only_status_without_credentials_or_upstream_url(self):
        error = HTTPError("https://private.example/SECRET", 400, "SECRET token", {}, None)
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=Mock(side_effect=error)), patch("builtins.print") as log:
            result = admin.handler(event("goatcounter"), None)
            self.assertEqual(json.loads(result["body"])["status"], "unavailable")
            log.assert_called_once_with(json.dumps({"type": "admin_analytics_error", "provider": "goatcounter", "reason": "HTTP_400"}))
            self.assertNotIn("SECRET", result["body"])

    def test_date_ranges_are_bounded_and_cannot_be_used_for_query_injection(self):
        for params in ({"start": "2026-01-01"}, {"start": "2026-02-30", "end": "2026-03-01"},
                       {"start": "2025-01-01", "end": "2026-10-04"}, {"start": "2026-12-01", "end": "2026-10-01"},
                       {"start": "2099-01-01", "end": "2099-01-02"}, {"start": "|filter secret", "end": "2026-10-01"},
                       {"provider_url": "https://attacker.example"}):
            request = event("custom")
            request["queryStringParameters"] = params
            with patch.object(admin, "cached_report") as report:
                self.assertEqual(admin.handler(request, None)["statusCode"], 400, params)
                report.assert_not_called()

    def test_cached_reports_do_not_bypass_authorization_and_have_private_headers(self):
        with patch.dict(admin.PROVIDERS, custom=Mock(return_value={"metrics": [], "tables": []})):
            first = admin.handler(event("custom"), None)
            second = admin.handler(event("custom"), None)
            self.assertEqual(first["statusCode"], 200)
            self.assertFalse(json.loads(first["body"])["cached"])
            self.assertTrue(json.loads(second["body"])["cached"])
            self.assertEqual(admin.PROVIDERS["custom"].call_count, 1)
            denied = admin.handler(event("custom", ["member"]), None)
            self.assertEqual(denied["statusCode"], 403)
            self.assertNotIn("metrics", json.loads(denied["body"]))
            self.assertEqual(first["headers"]["Cache-Control"], "private, no-store")
            self.assertEqual(first["headers"]["Vary"], "Authorization")

    def test_provider_failure_does_not_expose_secret_error_or_break_other_provider(self):
        with patch.object(admin, "settings", return_value={"token": "super-secret"}), patch.dict(admin.PROVIDERS,
             goatcounter=Mock(side_effect=RuntimeError("super-secret private@example.org")),
             custom=Mock(return_value={"metrics": [], "tables": []})):
            result = admin.handler(event("goatcounter"), None)
            self.assertEqual(json.loads(result["body"])["status"], "unavailable")
            self.assertNotIn("super-secret", result["body"])
            self.assertNotIn("private@example.org", result["body"])
            self.assertEqual(admin.handler(event("custom"), None)["statusCode"], 200)
            self.assertEqual(json.loads(admin.handler(event("goatcounter"), None)["body"])["cached"], True)

    def test_cache_lease_prevents_concurrent_provider_requests(self):
        request = event("custom")
        params = request["queryStringParameters"]
        self.cache.items[f"v7:custom:{params['start']}:{params['end']}"] = {"leaseUntil": time.time() + 20}
        with patch.dict(admin.PROVIDERS, custom=Mock()) as adapter:
            result = admin.handler(request, None)
            self.assertEqual(json.loads(result["body"])["status"], "updating")
            adapter["custom"].assert_not_called()

    def test_season_cache_is_shared_across_date_ranges_without_provider_credentials(self):
        self.cache.items["v2:seasons:all"] = {"freshUntil": time.time() + 900,
                                              "report": json.dumps({"status": "ok", "tables": []})}
        adapter = Mock(return_value={"metrics": [], "tables": [],
                                     "range": {"window": "All retained seasons", "timezone": "Season totals"}})
        with patch.dict(admin.PROVIDERS, seasons=adapter), patch.object(admin, "settings") as settings:
            first = json.loads(admin.handler(event("seasons"), None)["body"])
            request = event("seasons")
            request["queryStringParameters"] = {"start": str(date.today() - timedelta(days=28)),
                                                "end": str(date.today() - timedelta(days=1))}
            second = json.loads(admin.handler(request, None)["body"])
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["range"]["window"], "All retained seasons")
        self.assertIn("v3:seasons:all", self.cache.items)
        adapter.assert_called_once()
        settings.assert_not_called()

    def test_cache_expiry_and_missing_configuration(self):
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS,
             goatcounter=Mock(side_effect=providers.NotConfigured)):
            result = admin.handler(event("goatcounter"), None)
            self.assertEqual(json.loads(result["body"])["status"], "not_configured")
            next(iter(self.cache.items.values()))["freshUntil"] = 0
            admin.handler(event("goatcounter"), None)
            self.assertEqual(admin.PROVIDERS["goatcounter"].call_count, 2)

    def test_missing_export_id_preserves_report_and_expires_at_next_slot(self):
        now = int(time.time())
        retry = admin.datetime.fromtimestamp(now + 13, admin.timezone.utc).isoformat()
        adapter = Mock(side_effect=[{"metrics": [{"value": 8}]},
                                    {"exportPending": True, "_cache_seconds": 60, "exportRetryAt": retry,
                                     "exportIssue": "GoatCounter returned HTTP 429 for the export request."},
                                    {"metrics": [{"value": 12}]}])
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=adapter), \
                patch.object(admin.time, "time", return_value=now) as clock:
            request = event("goatcounter")
            admin.handler(request, None)
            item = next(iter(self.cache.items.values()))
            item["freshUntil"] = 0
            stale = json.loads(admin.handler(request, None)["body"])
            self.assertEqual(stale["metrics"], [{"value": 8}])
            self.assertEqual(stale["exportRetryAt"], retry)
            self.assertIn("HTTP 429", stale["exportIssue"])
            self.assertNotIn("retryAfter", stale)
            self.assertEqual(item["freshUntil"], now + 13)
            clock.return_value = now + 13
            ready = json.loads(admin.handler(request, None)["body"])
            self.assertEqual(ready["metrics"], [{"value": 12}])
            self.assertNotIn("exportRetryAt", ready)
            self.assertNotIn("exportIssue", ready)

    def test_complete_traffic_avoids_repeat_exports_until_utc_rollover(self):
        midnight = int(admin.datetime(2026, 12, 29, tzinfo=admin.timezone.utc).timestamp())
        start, end = date(2026, 12, 1), date(2026, 12, 28)
        adapter = Mock(return_value={"exportAsOf": "2026-12-29T00:15:00+00:00", "metrics": [{"value": 8}]})
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=adapter), \
                patch.object(admin.time, "time", return_value=midnight + 3600) as clock:
            admin.cached_report("goatcounter", start, end)
            clock.return_value = midnight + 86399
            self.assertTrue(admin.cached_report("goatcounter", start, end)["cached"])
            adapter.assert_called_once()
            clock.return_value += 1
            self.assertFalse(admin.cached_report("goatcounter", start, end)["cached"])
            self.assertEqual(adapter.call_count, 2)

    def test_current_partial_and_recently_closed_ranges_keep_short_cache(self):
        now = int(admin.datetime(2026, 12, 29, 12, tzinfo=admin.timezone.utc).timestamp())
        for snapshot, partial in [("2026-12-28T23:30:00Z", False), ("2026-12-29T00:14:59Z", False),
                                  ("2026-12-29T11:00:00Z", True)]:
            adapter = Mock(return_value={"exportAsOf": snapshot, "partialRange": partial})
            self.cache.items.clear()
            with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=adapter), \
                    patch.object(admin.time, "time", return_value=now):
                admin.cached_report("goatcounter", date(2026, 12, 1), date(2026, 12, 28))
                self.assertEqual(next(iter(self.cache.items.values()))["freshUntil"], now + 900)

    def test_previous_full_report_beats_shorter_coverage_and_keeps_retry(self):
        retry = (admin.datetime.now(admin.timezone.utc) + timedelta(minutes=10)).isoformat()
        adapter = Mock(side_effect=[{"metrics": [{"value": 8}]},
                                    {"metrics": [{"value": 5}], "stale": True, "coveredThrough": "2026-12-27",
                                     "partialRange": True, "exportRetryAt": retry, "exportIssue": "HTTP 404"}])
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=adapter):
            start, end = date(2026, 12, 1), date(2026, 12, 28)
            first = admin.cached_report("goatcounter", start, end)
            next(iter(self.cache.items.values()))["freshUntil"] = 0
            stale = admin.cached_report("goatcounter", start, end)
            self.assertEqual(stale["fetchedAt"], first["fetchedAt"])
            self.assertEqual(stale["metrics"], first["metrics"])
            self.assertEqual(stale["exportRetryAt"], retry)
            self.assertNotIn("coveredThrough", stale)

    def test_pending_goatcounter_export_short_cache_hint_is_internal_and_admin_only(self):
        adapter = Mock(return_value={"metrics": [{"label": "Distinct visitors (GoatCounter sessions)",
                                                 "value": None}], "tables": [], "_cache_seconds": 30})
        with patch.object(admin, "settings", return_value={}), patch.dict(admin.PROVIDERS, goatcounter=adapter):
            self.assertEqual(admin.handler(event("goatcounter", ["member"]), None)["statusCode"], 403)
            adapter.assert_not_called()
            result = admin.handler(event("goatcounter"), None)
            self.assertEqual(json.loads(result["body"])["status"], "ok")
            self.assertNotIn("_cache_seconds", result["body"])
            cached = next(iter(self.cache.items.values()))
            self.assertNotIn("_cache_seconds", cached["report"])
            self.assertLessEqual(cached["freshUntil"] - int(time.time()), 30)


class ProviderTests(unittest.TestCase):
    start, end = date(2026, 10, 1), date(2026, 10, 4)

    def setUp(self):
        environment = patch.dict(os.environ, ENV)
        environment.start()
        self.addCleanup(environment.stop)
        active = patch.object(providers.engagement, "report", return_value={"value": None, "daily": {}, "rows": []})
        self.active = active.start()
        self.addCleanup(active.stop)

    def test_engagement_total_daily_and_page_breakdown_and_isolated_failure(self):
        self.active.return_value = {"value": 125, "daily": {"2026-10-02": 125},
                                    "rows": [{"page": "Leaderboard", "sport": "NBA", "seconds": 125}]}
        with patch.object(providers, "cloudwatch_query", return_value=[]):
            result = providers.custom({}, self.start, self.end)
            self.assertEqual(len(result["metrics"]), 14)
            self.assertEqual(result["engagement"]["value"], 125)
            self.assertEqual(result["engagement"]["format"], "seconds")
            self.assertEqual([row["active_time"] for row in result["tables"][0]["rows"]], [None, 125, None, None])
            self.assertEqual(result["tables"][-1]["rows"], self.active.return_value["rows"])
            self.active.side_effect = RuntimeError("secret must not escape")
            result = providers.custom({}, self.start, self.end)
            self.assertEqual(len(result["metrics"]), 14)
            self.assertIsNone(result["engagement"]["value"])
            self.assertNotIn("secret", json.dumps(result))

    def test_activity_daily_totals_types_and_historical_events(self):
        rows = [{"day": "2026-10-01 00:00:00.000", "event": "bracket_created", "bracketType": "nba", "count": "2"},
                {"day": "2026-10-02 00:00:00.000", "event": "bracket_started", "bracketType": "unknown", "count": "3"},
                {"day": "2026-10-02 00:00:00.000", "event": "account_deleted", "count": "1"},
                {"day": "2026-10-01", "event": "group_invite_joined", "count": "4"},
                {"day": "2026-10-01", "event": "page_view", "count": "900"}]
        with patch.object(providers, "cloudwatch_query", return_value=rows) as query:
            result = providers.custom({}, self.start, self.end)
        self.assertEqual(query.call_count, 1)
        metrics = {item["label"]: item["value"] for item in result["metrics"]}
        self.assertEqual(metrics["Brackets created"], 5)
        self.assertEqual(metrics["Accounts deleted"], 1)
        self.assertEqual(metrics["Invite joins"], 4)
        days = result["tables"][0]["rows"]
        self.assertEqual(len(days), 4)
        self.assertEqual([row["total"] for row in days], [6, 4, 0, 0])
        self.assertEqual(days[-1]["cumulative"], 10)
        kinds = {row["bracketType"]: row for row in result["tables"][1]["rows"]}
        self.assertEqual(kinds["NBA"]["bracket_created"], 2)
        self.assertEqual(kinds["Historical / unknown"]["bracket_created"], 3)

    def test_prod_activity_keeps_active_totals_breakdowns_and_disabled_configuration_isolated(self):
        self.active.return_value = {"value": 30, "daily": {"2026-10-02": 30},
                                   "rows": [{"page": "Leaderboard", "sport": "NBA", "seconds": 30}]}
        with patch.dict(os.environ, ENVIRONMENT="prod"), patch.object(providers, "cloudwatch_query", return_value=[]):
            report = providers.custom({}, self.start, self.end)
            self.assertEqual(report["engagement"]["value"], 30)
            self.assertEqual(report["tables"][-1]["rows"], self.active.return_value["rows"])
            self.active.reset_mock()
            with patch.dict(os.environ, ACTIVE_ENGAGEMENT_ENABLED="false"):
                report = providers.custom({}, self.start, self.end)
            self.active.assert_not_called()
            self.assertEqual(len(report["metrics"]), 14)
            self.assertIsNone(report["engagement"]["value"])
            self.assertIn("collection is disabled", report["engagement"]["note"])

    def test_activity_queries_and_engagement_are_aligned_in_both_environments(self):
        for environment in ("dev", "prod"):
            self.active.reset_mock()
            with patch.dict(os.environ, {"ENVIRONMENT": environment}), patch.object(providers, "cloudwatch_query", return_value=[]) as query:
                report = providers.custom({}, self.start, self.end)
                self.assertIn(f'environment = "{environment}"', query.call_args.args[0])
                self.assertIn(f"AWS · {environment}", report["note"])
                self.active.assert_called_once_with(self.start, self.end)
                self.assertEqual(report["engagement"]["label"], "Total active engagement time")
                self.assertNotIn("disabled", report["engagement"]["note"])
        with patch.dict(os.environ, {"ENVIRONMENT": 'dev" | filter true'}), patch.object(providers, "cloudwatch_query") as query:
            with self.assertRaises(ValueError):
                providers.custom({}, self.start, self.end)
            query.assert_not_called()

    def test_preview_uses_fixed_production_sources_without_changing_dev_state(self):
        with patch.object(providers, "cloudwatch_query", return_value=[]) as query:
            providers.custom({}, self.start, self.end, preview_prefix="app")
            self.assertIn('environment = "prod"', query.call_args.args[0])
            self.assertEqual(query.call_args.kwargs["log_group"], "/aws/lambda/app-backend")
            self.active.assert_called_once_with(self.start, self.end, table_name="app-admin-analytics-cache")
        with patch.object(providers.season_analytics, "reporting_resource") as resource:
            table = resource.return_value.Table
            table.return_value.scan.return_value = {}
            providers.season_analytics.report({}, self.start, self.end, preview_prefix="app")
            self.assertEqual([call.args[0] for call in table.call_args_list], ["app-predictions", "app-groups"])
            for call in table.return_value.scan.call_args_list:
                self.assertEqual(call.kwargs["Select"], "SPECIFIC_ATTRIBUTES")
                self.assertNotIn("picks", call.kwargs["ExpressionAttributeNames"].values())
        config = {"goatcounter": {"token": "test", "sessions_started_at": "2026-10-05T12:00:00Z"},
                  "search_console": {"site_url": "sc-domain:predictplayoffs.com"}}
        with patch.object(providers.goatcounter_sessions, "report", return_value=(
                {"value": None, "note": ""}, 900, None)) as sessions, patch.object(providers, "http_json", return_value={}) as http:
            traffic = providers.goatcounter(config, self.start, self.end, preview_prefix="app")
            self.assertEqual(traffic["trackingStart"], "2026-10-08")
            self.assertEqual(sessions.call_args.kwargs["environment"], "prod")
            self.assertTrue(config["goatcounter"]["sessions_started_at"].startswith("2026-10-05"))
            for call in http.call_args_list:
                paths = parse_qs(urlsplit(call.args[0]).query)["include_paths"][0]
                self.assertEqual(set(paths.split(",")), providers.goatcounter_sessions.public_paths("prod"))
        with patch.object(providers, "google_token", return_value="test"), patch.object(providers, "http_json", return_value={}) as http:
            providers.search_console(config, self.start, self.end, preview_prefix="app")
            self.assertEqual(len(http.call_args_list), 6)
            for call in http.call_args_list:
                self.assertIn("dimensionFilterGroups", call.args[2])
        self.assertEqual(os.environ["ENVIRONMENT"], "dev")

    def test_production_search_is_restricted_to_production_hosts_on_every_query(self):
        with patch.dict(os.environ, {"ENVIRONMENT": "prod"}), patch.object(providers, "google_token", return_value="server-only") as token, \
                patch.object(providers, "http_json", return_value={}) as http:
            for site in ("sc-domain:dev.predictplayoffs.com", "https://dev.example.com/", "sc-domain:other.com"):
                with self.assertRaises(ValueError):
                    providers.search_console({"search_console": {"site_url": site}}, self.start, self.end)
                token.assert_not_called()
                http.assert_not_called()
            for site in ("sc-domain:predictplayoffs.com", "https://predictplayoffs.com/"):
                http.reset_mock()
                providers.search_console({"search_console": {"site_url": site}}, self.start, self.end)
                self.assertEqual(http.call_count, 6)
                for call in http.call_args_list:
                    filters = call.args[2]["dimensionFilterGroups"][0]["filters"]
                    self.assertEqual(filters, [{"dimension": "page", "operator": "includingRegex",
                                               "expression": r"^https://(www\.)?predictplayoffs\.com/"}])

    def test_traffic_stats_are_filtered_to_exact_environment_paths(self):
        for environment in ("dev", "prod"):
            prefix = "/prod" if environment == "prod" else ""
            def answer(url, token):
                query = parse_qs(urlsplit(url).query)
                self.assertEqual(query["path_by_name"], ["true"])
                self.assertEqual(set(query["include_paths"][0].split(",")),
                                 providers.goatcounter_sessions.public_paths(environment))
                return {"total": 2, "total_events": 0} if "/total?" in url else {"hits": [{"path": prefix + "/nba/picks", "count": 2},
                                                                                          {"path": "/private?secret", "count": 99}]}
            with patch.dict(os.environ, {"ENVIRONMENT": environment}), patch.object(providers, "http_json", side_effect=answer):
                result = providers.goatcounter({"goatcounter": {"token": "test-token"}}, self.start, self.end)
            self.assertEqual(result["metrics"][-1]["value"], 2)
            self.assertEqual(result["tables"][-1]["rows"], [{"page": "/nba/picks", "visits": 2}])
            self.assertIn(f"cookieless {environment} traffic", result["note"])
            self.assertNotIn("secret", json.dumps(result))

    def test_search_totals_daily_and_all_breakdowns(self):
        def answer(url, token, body):
            self.assertEqual(token, "SERVER-SECRET")
            self.assertEqual(body["dataState"], "final")
            dimension = (body.get("dimensions") or [None])[0]
            entry = {"clicks": 10, "impressions": 200, "ctr": .05, "position": 3.2}
            if dimension is not None:
                entry["keys"] = [{"date": "2026-10-01", "page": "https://example.org/picks?invite=PRIVATE"}.get(dimension, "test")]
            return {"rows": [entry]}
        with patch.object(providers, "google_token", return_value="SERVER-SECRET"), patch.object(providers, "http_json", side_effect=answer) as http:
            result = providers.search_console({"search_console": {"site_url": "sc-domain:example.org"}}, self.start, self.end)
        self.assertEqual(http.call_count, 6)
        self.assertEqual({tuple(call.args[2].get("dimensions", [])) for call in http.call_args_list},
                         {(), ("date",), ("query",), ("page",), ("country",), ("device",)})
        self.assertEqual(result["metrics"][2]["value"], .05)
        self.assertEqual(result["metrics"][3]["value"], 3.2)
        self.assertEqual(result["tables"][0]["rows"][0]["cumulative"], 10)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("SERVER-SECRET", json.dumps(result))

    def test_goatcounter_fallback_is_not_mislabeled_pageviews(self):
        def answer(url, token):
            return {"total": 5, "total_events": 1} if "/total?" in url else {"hits": [{"path": "/", "count": 4}, {"path": "/private?secret", "count": 100}]}
        with patch.object(providers, "http_json", side_effect=answer):
            report = providers.goatcounter({"goatcounter": {"token": "secret"}}, self.start, self.end)
        values = {item["label"]: item["value"] for item in report["metrics"]}
        self.assertEqual(values["Unique visits per page"], 4)
        self.assertIsNone(values["Pageviews"])
        self.assertIsNone(values["Distinct visitors / sessions"])
        self.assertNotIn("private", json.dumps(report))

    def test_google_service_account_uses_only_readonly_scopes_and_fixed_token_endpoint(self):
        # Exercise the real Google library's constructor contract, no network.
        try:
            from google.auth import crypt
            from google.oauth2 import service_account
        except ImportError:
            self.skipTest("Dev Google provider dependencies are not installed in this checkout")
        self.assertTrue(callable(crypt.RSASigner.from_string))
        fake = Mock(valid=False, token="server-only")
        parameter = Mock()
        parameter.get_parameter.return_value = {"Parameter": {"Value": json.dumps({
            "client_email": "analytics@example.iam.gserviceaccount.com", "private_key": "test-key",
            "token_uri": "https://attacker.invalid"})}}
        providers._google_credentials.clear()
        with patch.object(providers.boto3, "client", return_value=parameter, create=True), patch.object(service_account.Credentials, "from_service_account_info", return_value=fake) as constructor:
            self.assertEqual(providers.google_token(), "server-only")
        info = constructor.call_args.args[0]
        self.assertEqual(info["token_uri"], "https://oauth2.googleapis.com/token")
        self.assertEqual(constructor.call_args.kwargs["scopes"], ["https://www.googleapis.com/auth/webmasters.readonly"])
        self.assertTrue(parameter.get_parameter.call_args.kwargs["WithDecryption"])
        fake.refresh.assert_called_once()

    def test_http_redirects_do_not_forward_provider_credentials(self):
        with self.assertRaises(ValueError):
            providers.NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://attacker.example")


class DeploymentTests(unittest.TestCase):
    def test_bootstrap_additions_are_scoped_without_membership_or_data_access(self):
        config = (ROOT / "terraform/bootstrap/main.tf").read_text()
        group = config.split('sid = "ManageProdCognitoGroups"', 1)[1].split('\n  statement {', 1)[0]
        self.assertIn('userpool/*', group)
        self.assertIn('aws:ResourceTag/Project', group)
        self.assertIn('aws:ResourceTag/Environment', group)
        self.assertIn('values   = ["prod"]', group)
        for operation in ("CreateGroup", "GetGroup", "UpdateGroup", "DeleteGroup"):
            self.assertIn(f'"cognito-idp:{operation}"', group)
        self.assertNotIn("AdminAddUserToGroup", group)
        self.assertNotIn("AdminRemoveUserFromGroup", group)
        cache = config.split('sid = "ProdAdminAnalyticsCache"', 1)[1].split('\n  statement {', 1)[0]
        self.assertIn('table/${var.project_name}-admin-analytics-cache', cache)
        for forbidden in ('"dynamodb:*"', "GetItem", "Scan", "Query", "PutItem", "ssm:"):
            self.assertNotIn(forbidden, cache)
        for operation in ("CreateTable", "DescribeTable", "DescribeTimeToLive", "UpdateTimeToLive", "ListTagsOfResource"):
            self.assertIn(f'"dynamodb:{operation}"', cache)

    def test_admin_routes_use_native_cognito_jwt_authorizer_and_no_public_tracking_scripts(self):
        config = (ROOT / "terraform/modules/app/admin-analytics.tf").read_text()
        self.assertIn('"GET /api/admin/analytics/{provider}"', config)
        self.assertIn('authorization_type = "JWT"', config)
        self.assertIn('authorizer_id      = aws_apigatewayv2_authorizer.analytics.id', config)
        shared, preview = config.split('resource "aws_iam_role_policy" "analytics_preview"')
        preview, routes = preview.split('# The player API')
        self.assertNotIn('var.environment == "dev"', shared + routes)
        self.assertIn('var.environment == "dev" ? 1 : 0', preview)
        for forbidden in ("ssm:", "dynamodb:UpdateItem", "dynamodb:PutItem", "dynamodb:DeleteItem", "-profiles"):
            self.assertNotIn(forbidden, preview)
        self.assertIn('count        = 1', config)
        self.assertIn('name         = "admin"', config)
        self.assertNotIn('"ssm:*"', config)
        page = (ROOT / "frontend/admin-analytics.html").read_text()
        self.assertIn('name="robots" content="noindex,nofollow"', page)
        self.assertIn('id="analytics-main" class="analytics-main" hidden', page)
        self.assertNotIn('/goatcounter.js', page)
        self.assertNotIn('/monitoring.js', page)
        self.assertNotIn('src="/analytics.js', page)
        for environment in ("dev", "prod"):
            workflow = (ROOT / f".github/workflows/deploy-{environment}.yml").read_text()
            self.assertIn('--target backend/lambda/vendor', workflow)
            self.assertIn('--python-version 3.12', workflow)
        self.assertNotIn("seed_dev.py", workflow)


if __name__ == "__main__":
    unittest.main()
