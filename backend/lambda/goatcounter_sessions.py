"""Deduplicate GoatCounter exports in memory; persist no pageviews/session IDs."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import gzip
import io
import os
import re
import time
from urllib.error import HTTPError, URLError

import boto3

PUBLIC_PATHS = frozenset({"/", "/index.html", "/nba", "/nba.html", "/picks", "/picks.html",
                         "/leaderboard", "/leaderboard.html", "/scoring", "/scoring.html",
                         "/privacy", "/privacy.html",
                         "/nfl/picks", "/nba/picks", "/nfl/leaderboard", "/nba/leaderboard",
                         "/nfl/scoring", "/nba/scoring"})
CSV_HEADER = ["2Path", "Title", "Event", "UserAgent", "Browser", "System", "Session", "Bot",
              "Referrer", "Referrer scheme", "Screen size", "Location", "FirstVisit", "Date"]
MAX_COMPRESSED = 2_000_000
MAX_DECOMPRESSED = 10_000_000
MAX_ROWS = 100_000
EXPORT_INTERVAL = 3605  # Shared across date ranges/containers; GoatCounter allows one/hour.
RESERVATION_TTL = 172800


class ExportUnavailable(ValueError):
    """Only fixed application-authored diagnostics may reach the private UI."""


class ExportCheckFailed(Exception):
    """Authentication failed before any export POST was attempted."""


class ExportCooldown(ExportUnavailable):
    def __init__(self, code, retry_at, previous, attempted_at=None):
        super().__init__(failure_message(code))
        self.pause_reads = code in ("check_401", "check_403", "check_429", "check_limited")
        self.retry_at = retry_at
        self.previous = previous
        self.attempted_at = attempted_at


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ExportUnavailable("Export timestamp has no timezone.")
    return parsed.astimezone(timezone.utc)


def public_paths(environment):
    if environment == "dev":
        return PUBLIC_PATHS
    if environment == "prod":
        return frozenset("/prod" + ("" if path == "/" else path) for path in PUBLIC_PATHS)
    raise ValueError("Invalid traffic environment")


def traffic_counts(compressed, start, end, collected_from, expected_rows, *, environment="dev"):
    """All public paths, all rows (not just FirstVisit), one set for the whole range."""
    allowed_paths = public_paths(environment)
    if len(compressed) > MAX_COMPRESSED:
        raise ExportUnavailable("Export exceeds the compressed size limit.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            data = stream.read(MAX_DECOMPRESSED + 1)
    except (OSError, EOFError):
        raise ExportUnavailable("Export compression is invalid or incomplete.") from None
    if len(data) > MAX_DECOMPRESSED:
        raise ExportUnavailable("Export exceeds the decompressed size limit.")
    reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
    header = next(reader, None)
    # Hosted releases differ in names of unused columns (User-Agent/UserAgent).
    # Check version and the fields we actually consume, not incidental labels.
    required = {"2Path", "Event", "Session", "Bot", "Date"}
    if (not header or header[0] != "2Path" or len(header) != len(CSV_HEADER)
            or len(set(header)) != len(header) or not required.issubset(header)):
        raise ExportUnavailable("GoatCounter CSV version or required columns are unsupported.")
    indexes = [header.index(field) for field in ("2Path", "Event", "Session", "Bot", "Date")]
    begin = max(datetime.combine(start, datetime.min.time(), timezone.utc), collected_from)
    finish = datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc)
    sessions, days, pages = {}, {}, {}
    rows = 0
    for row in reader:
        if not row:
            continue
        rows += 1
        if rows > MAX_ROWS or len(row) != len(header):
            raise ExportUnavailable("Export row count or field count is invalid.")
        path, event, session, bot, created = [row[index] for index in indexes]
        # SQLite-backed exports serialize booleans as 0/1; other releases use
        # true/false. Both describe the same CSV v2 field.
        if event not in {"true", "false", "0", "1"} or not re.fullmatch(r"\d+", bot):
            raise ExportUnavailable("Export event or bot field is invalid.")
        # Exact allowlist: a private URL (even one with a public-looking path
        # plus query/fragment) must not contribute to the public visitor count.
        if event not in {"false", "0"} or bot != "0" or path not in allowed_paths:
            continue
        created_at = timestamp(created)
        if not begin <= created_at < finish:
            continue
        # zint.Uint128.String uses two 64-bit hex halves separated by a dash.
        # Each half omits leading zeroes. Preserve the 64-bit boundary when
        # normalizing; concatenating unpadded halves would merge distinct IDs.
        if not re.fullmatch(r"(?:[0-9a-fA-F]{1,16}-[0-9a-fA-F]{1,16}|[0-9a-fA-F]{1,32})", session):
            raise ExportUnavailable("Export session information is missing or invalid.")
        if "-" in session:
            high, low = session.split("-")
            normalized = (int(high, 16) << 64) | int(low, 16)
        else:
            normalized = int(session, 16)
        if normalized == 0:
            raise ExportUnavailable("Export session information is missing or invalid.")
        day = created_at.date().isoformat()
        days.setdefault(day, {"sessions": set(), "pageviews": 0})
        days[day]["sessions"].add(normalized)
        days[day]["pageviews"] += 1
        page = (path.removeprefix("/prod") or "/") if environment == "prod" else path
        pages[page] = pages.get(page, 0) + 1
        first, last = sessions.get(normalized, (created_at, created_at))
        sessions[normalized] = (min(first, created_at), max(last, created_at))
    if rows != expected_rows:
        raise ExportUnavailable("Export row count does not match the completed export.")
    return {"sessions": len(sessions), "pageviews": sum(pages.values()), "pages": pages,
            "duration": sum((last - first).total_seconds() for first, last in sessions.values()) / len(sessions) if sessions else None,
            "daily": {day: {"sessions": len(counts["sessions"]), "pageviews": counts["pageviews"]} for day, counts in days.items()}}


def distinct_count(compressed, start, end, collected_from, expected_rows):
    return traffic_counts(compressed, start, end, collected_from, expected_rows)["sessions"]


# Only these diagnostic codes (or an HTTP status) may cross requests.
EXPORT_FAILURES = {
    "timeout": "The export request timed out before an ID was received.",
    "invalid": "GoatCounter returned an invalid export ID.",
    "create": "The export request failed before an ID could be read.",
    "check": "GoatCounter authentication check failed. No export request was sent.",
    "check_limited": "GoatCounter requested a delay during authentication. No export request was sent.",
    "save": "The dashboard could not save the new export ID.",
    "interrupted": "No response was saved for this export reservation.",
    "http_404_html": "Starting the GoatCounter export returned HTTP 404 (HTML response).",
    "http_404_json": "Starting the GoatCounter export returned HTTP 404 (JSON response).",
    "http_404_quota": "Starting the GoatCounter export returned HTTP 404 with no requests left in the rate limit window.",
}


def failure_message(code):
    if not isinstance(code, str):
        return EXPORT_FAILURES["interrupted"]
    if re.fullmatch(r"http_[45][0-9]{2}", code):
        return f"GoatCounter returned HTTP {code[-3:]} for the export request."
    if re.fullmatch(r"check_[45][0-9]{2}", code):
        return f"GoatCounter authentication check returned HTTP {code[-3:]}. No export request was sent."
    return EXPORT_FAILURES.get(code, EXPORT_FAILURES["interrupted"])


def previous_export(item):
    if item.get("exportId") and item.get("snapshotAt"):
        return {"exportId": item["exportId"], "snapshotAt": item["snapshotAt"]}
    return item.get("previousExport")  # Reservations written before the upgrade.


def record_failure(table, key, deadline, code, retry_at):
    # The first report can expire well before the next slot. Preserve the
    # cause for subsequent readers, without storing exception text or URLs.
    print(f"analytics_export_failure {code}")
    try:
        table.update_item(Key=key,
            UpdateExpression="SET exportFailure = :code, nextExportAt = :retry, pendingUntil = :retry",
            ConditionExpression="nextExportAt = :next AND pendingUntil = :next",
            ExpressionAttributeValues={":next": deadline, ":code": code, ":retry": retry_at})
    except Exception:
        # Never shorten the wait if the reservation update is uncertain.
        return deadline
    return retry_at


def reservation_start(item):
    # Only the original reservation sets the two-day TTL, including on
    # older records. nextExportAt may have changed after an HTTP rejection.
    if item.get("expiresAt"):
        return int(item["expiresAt"]) - RESERVATION_TTL
    return None


def rejection_retry_at(error, item, now):
    """Schedule a new reservation only after a definite creation rejection."""
    deadline = now + EXPORT_INTERVAL
    headers = error.headers or {}
    if error.code == 404:
        # The POST targets the collection, not an existing ID. A transient
        # route failure can clear quickly. Bound retries across all readers
        # using the prior slot's original deadline. A full hour of waiting
        # replenishes the retry, even if there hasn't been a success yet.
        if str(item.get("exportFailure", "")).startswith("http_404"):
            previous_start = reservation_start(item)
            if previous_start is None or now - previous_start < EXPORT_INTERVAL:
                return deadline
    elif error.code != 429 or "Retry-After" not in headers:
        return deadline
    return provider_retry_at(headers, deadline)


def provider_retry_at(headers, deadline):
    """Respect provider delays, with a one-minute minimum for shared retries."""
    delays = []
    if "Retry-After" in headers:
        delays.append(headers["Retry-After"])
    if headers.get("X-Rate-Limit-Remaining") == "0":
        # The request may have passed through GoatCounter's limiter before
        # the error. Without a usable reset or retry time, keep the full hold.
        delays.append(headers.get("X-Rate-Limit-Reset", headers.get("Retry-After", "")))
    if any(not re.fullmatch(r"[0-9]{1,4}", value) for value in delays):
        return deadline
    wait = max(60, max(map(int, delays), default=0) + 5)
    return min(deadline, int(time.time()) + wait)


def create_export(table, key, item, now, request):
    deadline = now + EXPORT_INTERVAL
    retry_at = deadline
    try:
        result = request("export", body={"format": "csv", "start_from_hit_id": 0})
    except ExportCheckFailed as error:
        # Only the read-only check ran. A failed check must not consume a
        # full hour of export quota or be mistaken for a failed POST.
        cause = error.__cause__
        code = "check"
        headers = {}
        if isinstance(cause, HTTPError):
            code = f"check_{int(cause.code)}"
            headers = cause.headers or {}
            if cause.code != 429 and ("Retry-After" in headers or headers.get("X-Rate-Limit-Remaining") == "0"):
                code = "check_limited"
            cause.close()
        retry_at = provider_retry_at(headers, deadline)
    except HTTPError as error:
        code = f"http_{int(error.code)}"
        if error.code == 404:
            # Keep only fixed categories. Never store response text or raw headers.
            headers = error.headers or {}
            media = headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if headers.get("X-Rate-Limit-Remaining") == "0":
                code = "http_404_quota"
            elif media == "text/html":
                code = "http_404_html"
            elif media == "application/json":
                code = "http_404_json"
        retry_at = rejection_retry_at(error, item, now)
    except Exception as error:
        cause = error.reason if isinstance(error, URLError) else error
        code = "timeout" if isinstance(cause, TimeoutError) else "create"
    else:
        export_id = result.get("id") if isinstance(result, dict) else None
        if type(export_id) is int and 0 < export_id <= 2_147_483_647:
            return save_export(table, key, deadline, export_id, now)
        code = "invalid"
    retry_at = record_failure(table, key, deadline, code, retry_at)
    raise ExportCooldown(code, retry_at, previous_export(item), now)


def save_export(table, key, deadline, export_id, now):
    snapshot = datetime.fromtimestamp(now, timezone.utc).isoformat()
    new_item = {"exportId": export_id, "snapshotAt": snapshot}
    # Start the next hour after acceptance, not before network latency.
    next_allowed = max(deadline, int(time.time()) + EXPORT_INTERVAL)
    # The first successful write clears pendingUntil. Repeating the write
    # cannot overwrite an acknowledged ID or a newer reservation.
    for attempt in range(2):
        try:
            table.update_item(Key=key,
                UpdateExpression="SET exportId = :id, snapshotAt = :snapshot, nextExportAt = :accepted "
                                 "REMOVE pendingUntil, exportFailure, previousExport",
                ConditionExpression="nextExportAt = :next AND pendingUntil = :next",
                ExpressionAttributeValues={":id": export_id, ":snapshot": snapshot, ":next": deadline,
                                           ":accepted": next_allowed})
            return new_item
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                # A lost acknowledgement or another owner. Use only the winner.
                return table.get_item(Key=key, ConsistentRead=True)["Item"]
            if not attempt:
                time.sleep(0.15)
    record_failure(table, key, deadline, "save", deadline)
    # The provider accepted the request. This invocation can still fetch
    # the CSV even if the cache is temporarily unable to store its ID.
    return new_item


def export_snapshot(site, request):
    """Share only export metadata across environments, never reports."""
    poll_deadline = time.monotonic() + 4
    table = boto3.resource("dynamodb").Table(os.environ.get("GOATCOUNTER_EXPORT_CACHE_TABLE") or os.environ["ADMIN_ANALYTICS_CACHE_TABLE"])
    key = {"cacheKey": f"goatcounter-export:v1:{site}"}
    now = int(time.time())
    item = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
    if int(item.get("nextExportAt", 0)) <= now:
        try:
            # Keep the active ID intact until its replacement is published.
            # Tie the pending marker to this slot so legacy writers sharing
            # the same table cannot accidentally revive an old failure.
            table.update_item(Key=key,
                UpdateExpression="SET nextExportAt = :next, pendingUntil = :next, expiresAt = :ttl REMOVE exportFailure",
                ConditionExpression="attribute_not_exists(nextExportAt) OR nextExportAt <= :now",
                ExpressionAttributeValues={":next": now + EXPORT_INTERVAL, ":now": now, ":ttl": now + RESERVATION_TTL})
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            item = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
        else:
            item = create_export(table, key, item, now, request)

    # Another request may own this slot. Poll for publication, then for
    # completion at GoatCounter. Never treat the prior ID as the new one.
    waiting = False
    for delay in (0, 0.4, 0.8, 1.6):
        if delay:
            if time.monotonic() + delay > poll_deadline:
                break
            time.sleep(delay)
            if waiting:
                item = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
        deadline = int(item.get("nextExportAt", 0))
        pending = item.get("pendingUntil") == deadline
        waiting = pending or not item.get("exportId")
        if waiting:
            failure = item.get("exportFailure") if pending else None
            if failure or now - (deadline - EXPORT_INTERVAL) > 10:
                raise ExportCooldown(failure, deadline, previous_export(item), reservation_start(item))
            continue
        snapshot = read_export(item, request)
        if snapshot is not None:
            return snapshot
    return None


def read_export(item, request):
    export_id = int(item["exportId"])
    if not 0 < export_id <= 2_147_483_647:
        raise ExportUnavailable("GoatCounter returned an invalid export ID.")
    metadata = request(f"export/{export_id}")
    if metadata.get("error"):
        raise ExportUnavailable("GoatCounter could not finish the export.")
    if not metadata.get("finished_at"):
        return None
    if (metadata.get("format") != "csv" or metadata.get("start_from_hit_id") not in {None, 0}
            or type(metadata.get("num_rows")) is not int or not 0 <= metadata["num_rows"] <= MAX_ROWS):
        raise ExportUnavailable("Export metadata indicates an incomplete or oversized CSV.")
    # Construct the URL locally; never follow a returned path/download URL.
    compressed = request(f"export/{export_id}/download", binary=True)
    if compressed is None:  # HTTP 202
        return None
    return compressed, metadata["num_rows"], timestamp(item["snapshotAt"])


def report(settings, start, end, request, *, include_traffic=False, environment=None):
    label = "Distinct visitors (GoatCounter sessions)"
    definition = ("Cookieless short-lived session estimate across all public pages for the selected UTC dates; "
                  "not a permanent person ID. The same session counts once across pages and days. "
                  "Returning after the eight-hour identification window can count again.")
    result = {"label": label, "value": None, "format": "number", "note": definition}
    traffic = None
    def finish(ttl):
        return (result, ttl, traffic) if include_traffic else (result, ttl)
    if not settings.get("sessions_started_at"):
        result["note"] += " Enable Individual pageviews and Sessions, grant Export permission, and record sessions_started_at in this environment's configuration."
        return finish(900)
    try:
        collected_from = timestamp(settings["sessions_started_at"])
        if start < collected_from.date():
            result["note"] += f" Tracking began {collected_from.isoformat()}. Earlier site-wide counts cannot be reconstructed."
            if end < collected_from.date() or not include_traffic:
                return finish(900)
        measured_end = end
        try:
            snapshot = export_snapshot(settings.get("site", "predictplayoffs"), request)
        except ExportCooldown as error:
            retry = datetime.fromtimestamp(error.retry_at, timezone.utc).isoformat()
            result["exportRetryAt"] = retry
            result["exportIssue"] = str(error)
            if error.attempted_at is not None:
                result["exportAttemptedAt"] = datetime.fromtimestamp(error.attempted_at, timezone.utc).isoformat()
            result["note"] += f" {error} Next export allowed at {retry}."
            if error.pause_reads:
                # /me uses the ordinary read quota, shared with stats and
                # downloads. Do not immediately send more rejected reads.
                result["pauseReads"] = True
                return finish(60)
            previous = error.previous
            if not previous:
                return finish(60)
            # A rolling range advances at midnight UTC. Recompute over the
            # overlap from the CSV, never by adding daily session counts.
            prior = timestamp(previous["snapshotAt"])
            measured_end = min(end, prior.date() - timedelta(days=1))
            if (measured_end < max(start, collected_from.date())
                    or (not include_traffic and measured_end != end)
                    or not 0 <= time.time() - prior.timestamp() < 86400):
                return finish(60)
            snapshot = read_export(previous, request)
            if snapshot is None:
                return finish(60)
        if snapshot is None:
            result["preparing"] = True
            result["note"] += " The shared hourly export is preparing. Try again in 30 seconds."
            return finish(30)
        compressed, rows, as_of = snapshot
        if as_of < collected_from:
            result["note"] += " The shared export predates this environment's collection. Its next hourly refresh will include new views."
            return finish(60)
        if start > as_of.date():
            result["note"] += " This export predates the selected range."
            return finish(60)
        traffic = traffic_counts(compressed, start, measured_end, collected_from, rows, environment=environment or os.environ.get("ENVIRONMENT", "dev"))
        traffic.update(collectedFrom=collected_from.isoformat(), asOf=as_of.isoformat())
        if measured_end < end:
            traffic["coveredThrough"] = measured_end.isoformat()
            result["note"] += f" Totals include only dates through {measured_end} UTC."
        result["value"] = traffic["sessions"]
        result["note"] += (f" Export requested {as_of.isoformat()}; refreshed at most hourly. "
                           "New pageviews can take a few minutes to reach an export. Events and identified bots excluded.")
        if start <= collected_from.date():
            result["note"] += f" Initial collection day is partial, starting {collected_from.isoformat()}."
        if measured_end >= as_of.date():
            result["note"] += " Current-day data is incomplete."
        return finish(900)
    except HTTPError as error:
        # Only a fixed status number, never upstream body/URL/header or session ID.
        result["note"] += f" Session export unavailable (GoatCounter HTTP {int(error.code)}). Check Export permission; existing per-page metrics remain available."
    except ExportUnavailable as error:
        result["note"] += f" Session export unavailable: {error} Existing per-page metrics remain available; no partial count is shown."
    except Exception:
        result["note"] += " Session export unavailable or incomplete; existing per-page metrics remain available. No partial count is shown."
    return finish(60)
