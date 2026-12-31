"""Rank entries and expose public brackets without personal account data."""

from __future__ import annotations

import json
import os
import time
import uuid
import zlib

import predictions
import profiles
import scoring
import storage
from api_utils import encode_decimal
from league import NBA, NFL_DIVISIONS, SPORT, conferences, first_round_games

LEADERBOARD_TTL_SECONDS = 60


def scoring_result(entry: dict) -> tuple:
    return (entry["total"], entry["regularSeason"], entry["playoffs"])


def load_profiles(member_ids: set[str] | None) -> dict:
    table = storage.profiles_table()
    rows = (storage.scan_all(table, ConsistentRead=True) if member_ids is None else
            storage.batch_get(table, "profileKey", [profiles.profile_item_key(user) for user in member_ids]))
    return {
        item["profileKey"].removeprefix("user#"): item
        for item in rows
        if item.get("recordType") == "profile" and item.get("profileKey", "").startswith("user#")
    }


def build_leaderboard(member_ids: set[str] | None = None, scoring_option: str = "classic", *,
                      include_forecast=True, results=None, profiles_by_key=None) -> dict:
    results = results if results is not None else scoring.load_season_results()
    if profiles_by_key is None:
        profiles_by_key = load_profiles(member_ids)
    entries = []
    forecast_picks = []
    prediction_rows = (storage.scan_all(storage.predictions_table(), ConsistentRead=True) if member_ids is None else
                   storage.batch_get(storage.predictions_table(), "profileKey", [predictions.prediction_key(user) for user in member_ids]))
    for prediction in prediction_rows:
        if prediction.get("sport", "nfl") != SPORT.get():
            continue
        if SPORT.get() == "nba" and prediction.get("season") != NBA["season"]:
            continue
        prediction = {**prediction, "profileKey": prediction.get("ownerId", prediction.get("profileKey"))}
        if member_ids is not None and prediction.get("profileKey") not in member_ids:
            continue
        profile = profiles_by_key.get(prediction.get("profileKey"))
        if not profile:
            continue
        predicted_picks = prediction.get("picks") or {}
        scoring_modes = ("classic", "vegas") if member_ids is None else (scoring_option,)
        scores = {mode: scoring.score_prediction(prediction, results, mode)
                  for mode in scoring_modes}
        score = scores[scoring_option]
        if include_forecast:
            forecast_picks.append(prediction)
        entries.append(
            {
                "leaderboardName": profile["leaderboardName"],
                **({"memberId": prediction["profileKey"]} if member_ids is not None else {}),
                "hasPrediction": True,
                "superBowl": predicted_picks.get("superBowl", ""),
                "scores": {mode: {key: value.get(key, 0) for key in ("regularSeason", "playoffs", "total")}
                           for mode, value in scores.items()},
                "regularSeason": score["regularSeason"],
                "playoffs": score["playoffs"],
                "total": score["total"],
            }
        )

    forecast_info = None
    if entries and include_forecast and os.environ.get("RESULTS_TABLE"):
        try:
            import forecast
            forecast_info = forecast.attach(storage.results_table(), SPORT.get(), results, entries, forecast_picks,
                                            scoring.exact_seed_values(), first_round_games(), member_ids is not None)
        except Exception as error:
            print(json.dumps({"type": "forecast_unavailable", "reason": type(error).__name__}))

    entries.sort(
        key=lambda entry: (
            -entry["total"],
            -entry["regularSeason"],
            -entry["playoffs"],
            entry["leaderboardName"].casefold(),
        )
    )
    previous, rank = None, None
    for position, entry in enumerate(entries, start=1):
        result_key = scoring_result(entry)
        if result_key != previous:
            rank = position
        entry["rank"] = rank if entry["total"] > 0 else None
        previous = result_key

    return {
        "season": results.get("season"),
        "status": results.get("status", "Results unavailable"),
        "updatedAt": results.get("updatedAt"),
        "maximum": scoring.maximum_score() if scoring_option == "classic" else None,
        "classicMaximum": scoring.maximum_score(),
        **({"forecast": forecast_info} if forecast_info else {}),
        "entries": entries,
        "scoringOption": scoring_option,
    }


def get_leaderboard() -> dict:
    """Share only the sanitized public board. Group and personal reads bypass this."""
    if not os.environ.get("CACHE_TABLE"):
        return build_leaderboard()
    key = storage.leaderboard_cache_key(SPORT.get())
    now = int(time.time())
    try:
        table = storage.cache_table()
        item = table.get_item(Key={"cacheKey": key}, ConsistentRead=True).get("Item", {})
        if item.get("expiresAt", 0) > now:
            return json.loads(zlib.decompress(bytes(item["board"])))
    except Exception:
        print('{"type":"leaderboard_cache_read_failed"}')
        return build_leaderboard()

    board = build_leaderboard()
    try:
        data = zlib.compress(json.dumps(board, default=encode_decimal, separators=(",", ":")).encode())
        # Keep room for metadata under DynamoDB's single-item limit.
        if len(data) < 390_000:
            condition = ({"ConditionExpression": "#rev = :previous",
                          "ExpressionAttributeNames": {"#rev": "revision"},
                          "ExpressionAttributeValues": {":previous": item["revision"]}}
                         if "revision" in item else {"ConditionExpression": "attribute_not_exists(cacheKey)"})
            table.put_item(Item={"cacheKey": key, "revision": uuid.uuid4().hex,
                                 "expiresAt": now + LEADERBOARD_TTL_SECONDS, "board": data},
                           **condition)
    except Exception as error:
        if not storage.is_conditional_failure(error):
            print('{"type":"leaderboard_cache_write_failed"}')
    return board


def public_pick_results(picks: dict, results: dict) -> dict:
    """Return verdicts only for settled picks, matching advancement by team and round."""
    rounds = results.get("roundWinners", {})
    verdicts = {c: {} for c in conferences()}
    for category, slots in (("wildCard", first_round_games()), ("divisional", ("div-1", "div-2"))):
        winners = set(filter(None, rounds.get(category, [])))
        if not winners:
            continue
        # A single NBA game does not settle a series. Only include opponents
        # of teams confirmed as round winners by the results updater.
        settled = set(winners)
        for game in results.get("processedGames", {}).values():
            if game.get("round") == category and game.get("winner") in winners:
                settled.update(game.get("teams", []))
        for conference in conferences():
            field = set(results.get("seeds", {}).get(conference, []))
            complete = (len(winners & field) == len(slots)
                        or len(winners) == len(slots) * len(conferences()))
            for slot in slots:
                team = picks.get(conference, {}).get(slot)
                if team and (team in settled or complete):
                    verdicts[conference][slot] = team in winners
    for conference in conferences():
        team = picks.get(conference, {}).get("conf")
        winner = rounds.get("conferenceChampions", {}).get(conference)
        if team and winner:
            verdicts[conference]["conf"] = team == winner
    if picks.get("superBowl") and rounds.get("superBowlChampion"):
        verdicts["superBowl"] = picks["superBowl"] == rounds["superBowlChampion"]
    return verdicts


def public_bracket(profile: dict, prediction: dict) -> dict:
    division_winners = prediction.get("divisionWinners", {})
    seeds = prediction.get("seeds", {})
    picks = prediction.get("picks", {})
    results = scoring.load_season_results()
    score = scoring.score_prediction(prediction, results)

    return {
        "leaderboardName": profile["leaderboardName"],
        "season": results.get("season"),
        "championStatus": prediction_champion_status(prediction, results),
        "pickResults": public_pick_results(picks, results),
        "savedAt": prediction.get("savedAt"),
        "vegasScore": scoring.score_prediction(prediction, results, "vegas"),
        "divisionWinners": {
            conference: {
                division: division_winners.get(conference, {}).get(division, "")
                for division in ("North", "South", "East", "West")
            }
            for conference in conferences()
        },
        "seeds": {
            conference: list(seeds.get(conference, []))[:len(scoring.exact_seed_values())]
            for conference in conferences()
        },
        "picks": {
            conference: {
                game_id: picks.get(conference, {}).get(game_id, "")
                for game_id in (*first_round_games(), "div-1", "div-2", "conf")
            }
            for conference in conferences()
        }
        | {"superBowl": picks.get("superBowl", "")},
        "bracketBuilt": bool(prediction.get("bracketBuilt")),
        "score": {
            "status": score["status"],
            "regularSeason": score["regularSeason"],
            "playoffs": score["playoffs"],
            "total": score["total"],
            "possible": score["possible"],
            "maximum": score["maximum"],
        },
    }


def prediction_champion_status(prediction: dict, results: dict) -> str | None:
    """Use finalized field, games/series, and round results; never guess from live scores."""
    champion = prediction.get("picks", {}).get("superBowl")
    if not champion:
        return None
    rounds = results.get("roundWinners", {})
    actual_champion = rounds.get("superBowlChampion")
    if actual_champion:
        return "won" if champion == actual_champion else "eliminated"
    league_teams = NBA["teams"] if SPORT.get() == "nba" else {
        c: [team for division in NFL_DIVISIONS[c].values() for team in division]
        for c in conferences()
    }
    conference = next((c for c in conferences() if champion in league_teams[c]), None)
    if not conference:
        return None
    actual_seeds = results.get("seeds", {}).get(conference, [])
    field = set(results.get("playoffTeams", {}).get(conference, [])) | set(actual_seeds)
    field.discard("")
    field_complete = len(field) == len(scoring.exact_seed_values())
    if field_complete and champion not in field:
        return "eliminated"
    conference_champion = rounds.get("conferenceChampions", {}).get(conference)
    if conference_champion and champion != conference_champion:
        return "eliminated"
    # NFL games settle elimination immediately; NBA needs four wins in the series.
    series = {}
    for game in results.get("processedGames", {}).values():
        if game.get("round") == "regularSeason" or not game.get("winner"):
            continue
        teams = game.get("teams", [])
        if champion not in teams or game["winner"] == champion:
            continue
        if SPORT.get() != "nba":
            return "eliminated"
        key = (game.get("round"), tuple(sorted(teams)), game["winner"])
        series[key] = series.get(key, 0) + 1
        if series[key] >= 4:
            return "eliminated"
    # Manual round overrides may not have game records. Only a completed round
    # can rule out a team this way (the NFL #1 seed bypasses the wild-card round).
    uncertain = False
    for category, required in (("wildCard", 4 if SPORT.get() == "nba" else 3), ("divisional", 2)):
        winners = [team for team in rounds.get(category, []) if team in league_teams[conference]]
        if category == "wildCard" and SPORT.get() != "nba" and actual_seeds and champion == actual_seeds[0]:
            continue
        if len(set(winners)) != required:
            # Sparse manual results can omit the losing team. Without a game
            # record, don't label an unconfirmed pick as still alive.
            known_game = any(game.get("round") == category and champion in game.get("teams", [])
                             for game in results.get("processedGames", {}).values())
            uncertain |= bool(winners) and champion not in winners and not known_game
            continue
        if champion not in winners:
            return "eliminated"
    return "alive" if field_complete and not uncertain else None


def get_public_bracket(leaderboard_name: str) -> dict | None:
    try:
        _, normalized_name = profiles.normalize_leaderboard_name(leaderboard_name)
    except ValueError:
        return None

    reservation = storage.profiles_table().get_item(
        Key={"profileKey": profiles.name_item_key(normalized_name)}
    ).get("Item")
    if not reservation or reservation.get("recordType") != "leaderboardName":
        return None

    owner_id = reservation.get("ownerId")
    profile = profiles.get_profile(owner_id) if isinstance(owner_id, str) else None
    prediction = predictions.get_prediction(owner_id) if isinstance(owner_id, str) else None
    if not profile or not prediction:
        return None
    if profiles.normalize_leaderboard_name(profile.get("leaderboardName"))[1] != normalized_name:
        return None
    return public_bracket(profile, prediction)
