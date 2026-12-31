"""Weekly team probabilities and final aggregate errors. No user-level archive."""
import json
import logging
import math
import zlib
from datetime import datetime
from decimal import Decimal

import forecast
import league
import scoring
import storage


def history_key(sport, season):
    return {"season": (500000 if sport == "nba" else 400000) + season}


def capture(table, sport, snapshot):
    """Keep the first published forecast of each ISO week, using an optimistic write."""
    season = forecast.frozen(sport)["season"]
    key = history_key(sport, season)
    when = datetime.fromisoformat(snapshot["updatedAt"])
    week = when.strftime("%G-W%V")
    current = table.get_item(Key=key, ConsistentRead=True).get("Item", {})
    weeks = current.get("weeks", {})
    if week in weeks:
        return
    # Reuse the exact de-vigged, futures-weighted award probabilities from the board.
    odds = forecast.index_samples(sport, snapshot["count"], snapshot["samples"], snapshot["weights"])[2]
    payload = json.dumps([[slot, team, p] for (slot, team), p in odds.items()], separators=(",", ":"))
    record = {k: snapshot[k] for k in ("updatedAt", "count", "lines", "markets", "model")}
    record["probabilities"] = zlib.compress(payload.encode())
    revision = int(current.get("revision", 0))
    table.put_item(
        Item={**key, "weeks": {**weeks, week: record}, "revision": revision + 1},
        ConditionExpression="attribute_not_exists(#pk) OR #rev = :expected",
        ExpressionAttributeNames={"#pk": "season", "#rev": "revision"},
        ExpressionAttributeValues={":expected": revision},
    )


def summarize(errors):
    n = len(errors)
    if not n:
        return {"count": 0}
    return {
        "count": n,
        "mae": round(sum(map(abs, errors)) / n, 2),
        "bias": round(sum(errors) / n, 2),
        "rmse": round(math.sqrt(sum(e * e for e in errors) / n), 2),
        "within10": round(100 * sum(abs(e) <= 10 for e in errors) / n, 2),
        "within20": round(100 * sum(abs(e) <= 20 for e in errors) / n, 2),
    }


def measure(sport, results, weeks, predictions):
    """Reconstruct the projection only if the retained picks predate that forecast."""
    modes = ("classic", "vegas")
    config = forecast.frozen(sport)
    decoded = {}
    for week, item in weeks.items():
        pairs = json.loads(zlib.decompress(bytes(item["probabilities"])))
        odds = {(slot, team): p for slot, team, p in pairs}
        cutoff = int(datetime.fromisoformat(item["updatedAt"]).timestamp() * 1000)
        decoded[week] = (cutoff, odds, {mode: [] for mode in modes})
    for pick in predictions:
        if (pick.get("sport", "nfl") != sport or pick.get("season", config["season"]) != config["season"]
                or not pick.get("savedAt") or not pick.get("bracketBuilt")
                or str(pick.get("profileKey", "")).startswith("demo-user-")
                or str(pick.get("ownerId", "")).startswith("demo-user-")):
            continue
        eligible = [(odds, errors) for cutoff, odds, errors in decoded.values() if pick["savedAt"] <= cutoff]
        if not eligible:
            continue
        choices = list(forecast.awards(pick, scoring.exact_seed_values(), league.first_round_games()))
        for mode in modes:
            actual = float(scoring.score_prediction(pick, results, mode)["total"])
            values = list(forecast.point_values(choices, sport, mode, config["totals"]))
            for odds, errors in eligible:
                errors[mode].append(round(forecast.expected_points(values, odds) - actual, 2))
    return {week: {"updatedAt": weeks[week]["updatedAt"], "model": weeks[week]["model"],
                   **{mode: summarize(errors[mode]) for mode in modes}}
            for week, (_, _, errors) in decoded.items()}


def settle(sport, results):
    """Run on the existing scheduled API invocation. Recompute after official corrections."""
    season = int(results["season"])
    if season != forecast.frozen(sport)["season"] or not results.get("roundWinners", {}).get("superBowlChampion"):
        return
    cache = storage.cache_table()
    key = {"cacheKey": f"forecast-accuracy:v1:{sport}:{season}"}
    signature = forecast.result_key(results)
    if cache.get_item(Key=key, ConsistentRead=True).get("Item", {}).get("settled") == signature:
        return
    history = storage.results_table().get_item(Key=history_key(sport, season), ConsistentRead=True).get("Item", {})
    if not history.get("weeks"):
        return
    picks = storage.scan_all(storage.predictions_table(), ConsistentRead=True)
    report = measure(sport, results, history["weeks"], picks)
    cache.put_item(Item={**key, "settled": signature, "weeks": json.loads(json.dumps(report), parse_float=Decimal)})
    logging.info("Measured %s point accuracy for %d weeks", sport, len(report))


def settle_finished_seasons(context):
    for sport in ("nfl", "nba"):
        if context and context.get_remaining_time_in_millis() < 5000:
            return
        token = league.SPORT.set(sport)
        try:
            settle(sport, scoring.load_season_results())
        except Exception:
            logging.exception("Could not measure %s forecasts, retrying next scheduled run", sport)
        finally:
            league.SPORT.reset(token)
