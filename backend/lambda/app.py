"""AWS Lambda API for NFL/NBA predictions, scoring, profiles, and groups."""

from __future__ import annotations

import calendar
from datetime import datetime
from contextvars import ContextVar
import hashlib
import hmac
from html import unescape
import json
import os
import re
import secrets
import statistics
import time
import uuid
import zlib
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote
from urllib.request import Request, urlopen

import boto3

API_VERSION = 2
ODDS_URL = "https://www.vegasinsider.com/nfl/odds/win-totals/"
CACHE_KEY = "current"
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "21600"))
LEADERBOARD_TTL_SECONDS = 60
PREDICTION_LOCK_AT = os.environ.get(
    "PREDICTION_LOCK_AT", "2099-12-31T23:59:59Z"
)
RESULTS_PATH = Path(__file__).with_name("season_results.json")
NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._'’-]*[A-Za-z0-9]")
ANALYTICS_EVENTS = {
    "account_created",
    "account_deleted",
    "bracket_created",
    "bracket_completed",
    "group_created",
    "group_invite_joined",
    "group_joined",
    "prediction_saved",
    "sign_in",
    "share_card_opened",
    "share_image_generated",
    "share_native_used",
    "share_image_downloaded",
    "share_link_copied",
}
ANALYTICS_PAGES = {"/", "/nba", "/leaderboard", "/picks", "/scoring", "/privacy", "/groups"}

EXACT_SEED_POINTS = (5, 3, 3, 3, 2, 2, 2)
NBA_EXACT_SEED_POINTS = (6, 4, 4, 4, 3, 3, 3, 3)

SCORING_RULES = {
    "playoffField": {"label": "Correct playoff team", "points": 5, "maximum": 70},
    "divisionWinners": {"label": "Correct division winner", "points": 5, "maximum": 40},
    "exactSeeds": {
        "label": "Exact playoff seed",
        "maximum": sum(EXACT_SEED_POINTS) * 2,
    },
    "wildCard": {"label": "Correct Wild Card winner", "points": 5, "maximum": 30},
    "divisional": {"label": "Correct Divisional winner", "points": 10, "maximum": 40},
    "conferenceChampions": {
        "label": "Correct conference champion",
        "points": 20,
        "maximum": 40,
    },
    "superBowlChampion": {
        "label": "Correct Super Bowl champion",
        "points": 40,
        "maximum": 40,
    },
}
MAX_SCORE = sum(rule["maximum"] for rule in SCORING_RULES.values())

FALLBACK_TOTALS = {
    "Arizona Cardinals": 4.5,
    "Atlanta Falcons": 7.5,
    "Baltimore Ravens": 11.5,
    "Buffalo Bills": 10.5,
    "Carolina Panthers": 7.5,
    "Chicago Bears": 9.5,
    "Cincinnati Bengals": 8.5,
    "Cleveland Browns": 6.5,
    "Dallas Cowboys": 8.5,
    "Denver Broncos": 9.5,
    "Detroit Lions": 10.5,
    "Green Bay Packers": 10.5,
    "Houston Texans": 9.5,
    "Indianapolis Colts": 7.5,
    "Jacksonville Jaguars": 8.5,
    "Kansas City Chiefs": 10.5,
    "Las Vegas Raiders": 6.5,
    "Los Angeles Chargers": 10.5,
    "Los Angeles Rams": 11.5,
    "Miami Dolphins": 4.5,
    "Minnesota Vikings": 7.5,
    "New England Patriots": 9.5,
    "New Orleans Saints": 6.5,
    "New York Giants": 7.5,
    "New York Jets": 5.5,
    "Philadelphia Eagles": 10.5,
    "Pittsburgh Steelers": 8.5,
    "San Francisco 49ers": 10.5,
    "Seattle Seahawks": 11.5,
    "Tampa Bay Buccaneers": 8.5,
    "Tennessee Titans": 6.5,
    "Washington Commanders": 7.5,
}


# Request-local league selection prevents warm Lambda invocations leaking sports.
SPORT = ContextVar("sport", default="nfl")
NBA = json.loads(Path(__file__).with_name("nba_season.json").read_text(encoding="utf-8"))

# Server-owned membership; never infer conferences or divisions from a submission.
NFL_DIVISIONS = {
    "AFC": {
        "North": ("Baltimore Ravens", "Cincinnati Bengals", "Cleveland Browns", "Pittsburgh Steelers"),
        "South": ("Houston Texans", "Indianapolis Colts", "Jacksonville Jaguars", "Tennessee Titans"),
        "East": ("Buffalo Bills", "Miami Dolphins", "New England Patriots", "New York Jets"),
        "West": ("Kansas City Chiefs", "Los Angeles Chargers", "Denver Broncos", "Las Vegas Raiders"),
    },
    "NFC": {
        "North": ("Minnesota Vikings", "Green Bay Packers", "Chicago Bears", "Detroit Lions"),
        "South": ("Tampa Bay Buccaneers", "Atlanta Falcons", "New Orleans Saints", "Carolina Panthers"),
        "East": ("Philadelphia Eagles", "Dallas Cowboys", "Washington Commanders", "New York Giants"),
        "West": ("San Francisco 49ers", "Los Angeles Rams", "Seattle Seahawks", "Arizona Cardinals"),
    },
}


def require_keys(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"{label} must contain exactly the expected properties")


def validate_nfl_bracket(prediction):
    seeds = prediction["seeds"]
    picks = prediction["picks"]
    divisions = prediction["divisionWinners"]
    require_keys(divisions, NFL_DIVISIONS, "divisionWinners")
    finalists = []
    for conference, membership in NFL_DIVISIONS.items():
        selected = seeds[conference]
        teams = {team for division in membership.values() for team in division}
        if (not isinstance(selected, list) or len(selected) != 7
                or any(not isinstance(team, str) or team not in teams for team in selected)
                or len(set(selected)) != 7):
            raise ValueError(f"Choose seven different {conference} teams")
        winners = divisions[conference]
        require_keys(winners, membership, f"{conference} division winners")
        for division, members in membership.items():
            if not isinstance(winners[division], str) or winners[division] not in members:
                raise ValueError(f"Invalid {conference} {division} winner")
        if set(selected[:4]) != set(winners.values()):
            raise ValueError("Seeds 1–4 must be the four division winners")

        choices = picks[conference]
        advanced = [selected[0]]  # The first seed has a Wild Card bye.
        for game, (a, b) in zip(first_round_games(), ((2, 7), (3, 6), (4, 5))):
            winner = choices[game]
            if not isinstance(winner, str) or winner not in (selected[a-1], selected[b-1]):
                raise ValueError("Wild Card winner must be in its game")
            advanced.append(winner)
        advanced.sort(key=selected.index)
        divisional_winners = []
        # Reseed: first seed plays the lowest surviving seed; the others meet.
        for game, participants in (("div-1", (advanced[0], advanced[3])),
                                   ("div-2", (advanced[1], advanced[2]))):
            winner = choices[game]
            if not isinstance(winner, str) or winner not in participants:
                raise ValueError("Divisional winner must advance into its reseeded game")
            divisional_winners.append(winner)
        if not isinstance(choices["conf"], str) or choices["conf"] not in divisional_winners:
            raise ValueError("Conference champion must win its Divisional game")
        finalists.append(choices["conf"])
    if not isinstance(picks["superBowl"], str) or picks["superBowl"] not in finalists:
        raise ValueError("Super Bowl champion must be an AFC or NFC champion")


def conferences():
    return ("East", "West") if SPORT.get() == "nba" else ("AFC", "NFC")


def exact_seed_values():
    return NBA_EXACT_SEED_POINTS if SPORT.get() == "nba" else EXACT_SEED_POINTS


def first_round_games():
    return ("r1-1-8", "r1-4-5", "r1-2-7", "r1-3-6") if SPORT.get() == "nba" else ("wc-2-7", "wc-3-6", "wc-4-5")


def scoring_rules():
    if SPORT.get() != "nba":
        return SCORING_RULES
    return {
        **SCORING_RULES,
        "playoffField": {"label": "Correct playoff team", "points": 5, "maximum": 80},
        "divisionWinners": {"label": "Not scored in NBA", "points": 0, "maximum": 0},
        "exactSeeds": {"label": "Exact playoff seed", "maximum": sum(NBA_EXACT_SEED_POINTS) * 2},
        "wildCard": {"label": "Correct first-round winner", "points": 5, "maximum": 40},
        "divisional": {"label": "Correct conference semifinal winner", "points": 10, "maximum": 40},
        "superBowlChampion": {"label": "Correct NBA Finals champion", "points": 40, "maximum": 40},
    }


def maximum_score():
    return sum(rule["maximum"] for rule in scoring_rules().values())


def prediction_key(user_id):
    return f"nba#{NBA['season']}#{user_id}" if SPORT.get() == "nba" else user_id


def validate_nba_bracket(prediction):
    seeds, picks = prediction.get("seeds"), prediction.get("picks")
    if not isinstance(seeds, dict) or not isinstance(picks, dict):
        raise ValueError("Seeds and picks must be objects")
    finalists = []
    for conference, teams in NBA["teams"].items():
        selected = seeds.get(conference)
        if (not isinstance(selected, list) or len(selected) != 8
                or any(not isinstance(team, str) or team not in teams for team in selected)
                or len(set(selected)) != 8):
            raise ValueError(f"Choose eight different {conference} teams")
        choices = picks.get(conference)
        if not isinstance(choices, dict):
            raise ValueError(f"Complete the {conference} bracket")
        winners = []
        for game, (a, b) in zip(first_round_games(), ((1, 8), (4, 5), (2, 7), (3, 6))):
            winner = choices.get(game)
            if winner not in (selected[a-1], selected[b-1]):
                raise ValueError("First-round winner must be in its series")
            winners.append(winner)
        semifinalists = []
        for index, game in enumerate(("div-1", "div-2")):
            winner = choices.get(game)
            if winner not in winners[index*2:index*2+2]:
                raise ValueError("Semifinal winner must advance from its fixed bracket")
            semifinalists.append(winner)
        if choices.get("conf") not in semifinalists:
            raise ValueError("Conference champion must win its semifinal")
        finalists.append(choices["conf"])
    if picks.get("superBowl") not in finalists:
        raise ValueError("NBA champion must be a conference champion")


def cache_table():
    return boto3.resource("dynamodb").Table(os.environ["CACHE_TABLE"])


def predictions_table():
    return boto3.resource("dynamodb").Table(os.environ["PREDICTIONS_TABLE"])


def profiles_table():
    return boto3.resource("dynamodb").Table(os.environ["PROFILES_TABLE"])


def groups_table():
    return boto3.resource("dynamodb").Table(os.environ["GROUPS_TABLE"])


def results_table():
    return boto3.resource("dynamodb").Table(os.environ["RESULTS_TABLE"])


def normalize_name(
    value,
    field_name: str,
    label: str,
    maximum_length: int,
) -> tuple[str, str]:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")

    display_name = re.sub(r"\s+", " ", value.strip())
    if not 3 <= len(display_name) <= maximum_length:
        raise ValueError(
            f"{label} name must be between 3 and {maximum_length} characters"
        )
    if not NAME_PATTERN.fullmatch(display_name):
        raise ValueError(
            f"{label} name may use letters, numbers, spaces, periods, apostrophes, underscores, and hyphens"
        )
    normalized_name = display_name.casefold().replace("’", "'")
    return display_name, normalized_name


def normalize_leaderboard_name(value) -> tuple[str, str]:
    return normalize_name(value, "leaderboardName", "Leaderboard", 24)


def profile_item_key(user_id: str) -> str:
    return f"user#{user_id}"


def name_item_key(normalized_name: str) -> str:
    return f"name#{normalized_name}"


def get_profile(user_id: str) -> dict | None:
    result = profiles_table().get_item(Key={"profileKey": profile_item_key(user_id)})
    return result.get("Item")


def is_conditional_failure(error: Exception) -> bool:
    return (
        getattr(error, "response", {}).get("Error", {}).get("Code")
        == "ConditionalCheckFailedException"
    )


def delete_name_reservation(table, user_id: str, normalized_name: str) -> None:
    try:
        table.delete_item(
            Key={"profileKey": name_item_key(normalized_name)},
            ConditionExpression="ownerId = :owner",
            ExpressionAttributeValues={":owner": user_id},
        )
    except Exception as error:
        if not is_conditional_failure(error):
            raise


def put_profile(user_id: str, event: dict) -> dict:
    display_name, normalized_name = normalize_leaderboard_name(
        parse_body(event).get("leaderboardName")
    )
    table = profiles_table()
    existing = get_profile(user_id)
    previous_name = existing.get("normalizedName") if existing else None

    try:
        table.put_item(
            Item={
                "profileKey": name_item_key(normalized_name),
                "recordType": "leaderboardName",
                "normalizedName": normalized_name,
                "displayName": display_name,
                "ownerId": user_id,
            },
            ConditionExpression="attribute_not_exists(profileKey) OR ownerId = :owner",
            ExpressionAttributeValues={":owner": user_id},
        )
    except Exception as error:
        if is_conditional_failure(error):
            raise ValueError("That leaderboard name is already taken") from error
        raise

    profile = {
        "profileKey": profile_item_key(user_id),
        "recordType": "profile",
        "leaderboardName": display_name,
        "normalizedName": normalized_name,
        "updatedAt": int(time.time() * 1000),
    }
    try:
        table.put_item(Item=profile)
    except Exception:
        if previous_name != normalized_name:
            delete_name_reservation(table, user_id, normalized_name)
        raise

    if previous_name and previous_name != normalized_name:
        delete_name_reservation(table, user_id, previous_name)
    invalidate_leaderboards("nfl", "nba")
    return profile


def delete_profile(user_id: str) -> None:
    table = profiles_table()
    existing = get_profile(user_id)
    table.delete_item(Key={"profileKey": profile_item_key(user_id)})
    invalidate_leaderboards("nfl", "nba")
    if existing and existing.get("normalizedName"):
        delete_name_reservation(table, user_id, existing["normalizedName"])


def public_profile(profile: dict) -> dict:
    return {
        "leaderboardName": profile["leaderboardName"],
        "updatedAt": profile["updatedAt"],
    }


def scan_all(table, **scan_arguments) -> list[dict]:
    items = []
    while True:
        result = table.scan(**scan_arguments)
        items.extend(result.get("Items", []))
        last_key = result.get("LastEvaluatedKey")
        if not last_key:
            return items
        scan_arguments["ExclusiveStartKey"] = last_key


def query_all(table, **arguments) -> list[dict]:
    items = []
    while True:
        result = table.query(**arguments)
        items.extend(result.get("Items", []))
        if not result.get("LastEvaluatedKey"):
            return items
        arguments["ExclusiveStartKey"] = result["LastEvaluatedKey"]


def batch_get(table, key_name: str, keys) -> list[dict]:
    """Bound batches and retry throttled keys without returning partial rosters."""
    keys = list(dict.fromkeys(keys))
    items = []
    for offset in range(0, len(keys), 100):
        pending = {table.name: {"Keys": [{key_name: key} for key in keys[offset:offset + 100]],
                                "ConsistentRead": True}}
        for attempt in range(6):
            result = table.meta.client.batch_get_item(RequestItems=pending)
            items.extend(result.get("Responses", {}).get(table.name, []))
            pending = result.get("UnprocessedKeys", {})
            if not pending:
                break
            time.sleep(min(0.05 * 2 ** attempt, 1))
        else:
            raise RuntimeError("Group data is temporarily unavailable. Try again")
    return items


def scoring_result(entry: dict) -> tuple:
    return (entry["total"], entry["regularSeason"], entry["playoffs"])


def build_leaderboard(member_ids: set[str] | None = None, scoring_option: str = "classic", *, history=False, results=None) -> dict:
    results = results if results is not None else load_season_results()
    profiles = {
        item["profileKey"].removeprefix("user#"): item
        for item in (scan_all(profiles_table(), ConsistentRead=True) if member_ids is None else
                     batch_get(profiles_table(), "profileKey", [profile_item_key(user) for user in member_ids]))
        if item.get("recordType") == "profile"
        and item.get("profileKey", "").startswith("user#")
    }
    entries = []
    forecast_picks = []
    predictions = (scan_all(predictions_table(), ConsistentRead=True) if member_ids is None else
                   batch_get(predictions_table(), "profileKey", [prediction_key(user) for user in member_ids]))
    for prediction in predictions:
        if prediction.get("sport", "nfl") != SPORT.get():
            continue
        if SPORT.get() == "nba" and prediction.get("season") != NBA["season"]:
            continue
        prediction = {**prediction, "profileKey": prediction.get("ownerId", prediction.get("profileKey"))}
        if member_ids is not None and prediction.get("profileKey") not in member_ids:
            continue
        profile = profiles.get(prediction.get("profileKey"))
        if not profile:
            continue
        predicted_picks = prediction.get("picks") or {}
        scoring_modes = ("classic", "vegas") if member_ids is None else (scoring_option,)
        scores = {mode: score_prediction(prediction, results, mode)
                  for mode in scoring_modes}
        score = scores[scoring_option]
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
    if entries and not history and os.environ.get("RESULTS_TABLE"):
        try:
            import forecast
            forecast_info = forecast.attach(results_table(), SPORT.get(), results, entries, forecast_picks,
                                            exact_seed_values(), first_round_games(), member_ids is not None)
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
        "maximum": maximum_score() if scoring_option == "classic" else None,
        "classicMaximum": maximum_score(),
        **({"forecast": forecast_info} if forecast_info else {}),
        "entries": entries,
        "scoringOption": scoring_option,
    }


def leaderboard_cache_key(sport: str) -> str:
    season = NBA["season"] if sport == "nba" else PREDICTION_LOCK_AT[:4]
    return f"public-standings:v1:{sport}:{season}"


def invalidate_leaderboards(*sports: str) -> None:
    if not os.environ.get("CACHE_TABLE"):
        return
    for sport in sports:
        try:
            # Replacing the revision also blocks older in-flight builds from
            # putting a previous name or deleted prediction back into the cache.
            cache_table().put_item(Item={"cacheKey": leaderboard_cache_key(sport),
                                         "revision": uuid.uuid4().hex})
        except Exception:
            print('{"type":"leaderboard_cache_invalidation_failed"}')


def get_leaderboard() -> dict:
    """Share only the sanitized public board. Group and personal reads bypass this."""
    if not os.environ.get("CACHE_TABLE"):
        return build_leaderboard()
    key = leaderboard_cache_key(SPORT.get())
    now = int(time.time())
    try:
        table = cache_table()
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
        if not is_conditional_failure(error):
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
    results = load_season_results()
    score = score_prediction(prediction, results)

    return {
        "leaderboardName": profile["leaderboardName"],
        "season": results.get("season"),
        "championStatus": prediction_champion_status(prediction, results),
        "pickResults": public_pick_results(picks, results),
        "savedAt": prediction.get("savedAt"),
        "vegasScore": score_prediction(prediction, results, "vegas"),
        "divisionWinners": {
            conference: {
                division: division_winners.get(conference, {}).get(division, "")
                for division in ("North", "South", "East", "West")
            }
            for conference in conferences()
        },
        "seeds": {
            conference: list(seeds.get(conference, []))[:len(exact_seed_values())]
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
    field_complete = len(field) == len(exact_seed_values())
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
        _, normalized_name = normalize_leaderboard_name(leaderboard_name)
    except ValueError:
        return None

    reservation = profiles_table().get_item(
        Key={"profileKey": name_item_key(normalized_name)}
    ).get("Item")
    if not reservation or reservation.get("recordType") != "leaderboardName":
        return None

    owner_id = reservation.get("ownerId")
    profile = get_profile(owner_id) if isinstance(owner_id, str) else None
    prediction = get_prediction(owner_id) if isinstance(owner_id, str) else None
    if not profile or not prediction:
        return None
    if normalize_leaderboard_name(profile.get("leaderboardName"))[1] != normalized_name:
        return None
    return public_bracket(profile, prediction)


def load_season_results() -> dict:
    if SPORT.get() == "nba":
        return load_nba_results()
    if os.environ.get("RESULTS_TABLE"):
        try:
            item = results_table().get_item(
                Key={"season": int(os.environ.get("RESULTS_SEASON", "2026"))},
                ConsistentRead=True,
            ).get("Item")
            if item:
                item["season"] = int(item["season"])
                return item
        except Exception as error:
            print(
                json.dumps(
                    {
                        "type": "results_read_failed",
                        "message": str(error),
                        "fallback": "bundled_preseason_results",
                    }
                )
            )
    with RESULTS_PATH.open(encoding="utf-8") as results_file:
        return json.load(results_file)


def score_prediction(prediction: dict, results: dict | None = None, scoring_option: str = "classic") -> dict:
    results = results or load_season_results()
    if scoring_option == "vegas":
        return score_vegas_prediction(prediction, results)
    if scoring_option != "classic":
        raise ValueError("Unknown scoring option")
    actual_seeds = results.get("seeds", {})
    actual_divisions = results.get("divisionWinners", {})
    round_winners = results.get("roundWinners", {})
    predicted_seeds = prediction.get("seeds", {})
    predicted_divisions = prediction.get("divisionWinners", {})
    predicted_picks = prediction.get("picks", {})

    actual_playoff_teams = {
        team
        for conference in conferences()
        for team in [
            *results.get("playoffTeams", {}).get(conference, []),
            *actual_seeds.get(conference, []),
        ]
        if team
    }
    predicted_playoff_teams = {
        team
        for conference in conferences()
        for team in predicted_seeds.get(conference, [])
        if team
    }
    playoff_field_hits = len(actual_playoff_teams & predicted_playoff_teams)

    division_hits = 0
    for conference in conferences():
        for division in ("North", "South", "East", "West"):
            actual = actual_divisions.get(conference, {}).get(division)
            predicted = predicted_divisions.get(conference, {}).get(division)
            division_hits += int(bool(actual) and actual == predicted)

    seed_hits = 0
    seed_points = 0
    possible_seed_points = 0
    settled_seed_slots = 0
    for conference in conferences():
        actual_conference_seeds = actual_seeds.get(conference, [])
        predicted_conference_seeds = predicted_seeds.get(conference, [])
        for index, actual in enumerate(actual_conference_seeds):
            if not actual:
                continue
            if index >= len(exact_seed_values()):
                continue
            point_value = exact_seed_values()[index]
            settled_seed_slots += 1
            possible_seed_points += point_value
            if index < len(predicted_conference_seeds):
                if actual == predicted_conference_seeds[index]:
                    seed_hits += 1
                    seed_points += point_value

    predicted_wild_card = {
        predicted_picks.get(conference, {}).get(game_id)
        for conference in conferences()
        for game_id in first_round_games()
    } - {None, ""}
    actual_wild_card = {team for team in round_winners.get("wildCard", []) if team}

    predicted_divisional = {
        predicted_picks.get(conference, {}).get(game_id)
        for conference in conferences()
        for game_id in ("div-1", "div-2")
    } - {None, ""}
    actual_divisional = {
        team for team in round_winners.get("divisional", []) if team
    }

    predicted_conference_champions = {
        conference: predicted_picks.get(conference, {}).get("conf")
        for conference in conferences()
    }
    actual_conference_champions = round_winners.get("conferenceChampions", {})
    conference_hits = sum(
        1
        for conference in conferences()
        if actual_conference_champions.get(conference)
        and actual_conference_champions[conference]
        == predicted_conference_champions[conference]
    )

    actual_super_bowl_champion = round_winners.get("superBowlChampion")
    predicted_super_bowl_champion = predicted_picks.get("superBowl")

    hit_counts = {
        "playoffField": playoff_field_hits,
        "divisionWinners": division_hits,
        "exactSeeds": seed_hits,
        "wildCard": len(actual_wild_card & predicted_wild_card),
        "divisional": len(actual_divisional & predicted_divisional),
        "conferenceChampions": conference_hits,
        "superBowlChampion": int(
            bool(actual_super_bowl_champion)
            and actual_super_bowl_champion == predicted_super_bowl_champion
        ),
    }
    settled_counts = {
        "playoffField": len(actual_playoff_teams),
        "divisionWinners": sum(
            bool(team)
            for conference in conferences()
            for team in actual_divisions.get(conference, {}).values()
        ),
        "exactSeeds": settled_seed_slots,
        "wildCard": len(actual_wild_card),
        "divisional": len(actual_divisional),
        "conferenceChampions": sum(
            bool(actual_conference_champions.get(conference))
            for conference in conferences()
        ),
        "superBowlChampion": int(bool(actual_super_bowl_champion)),
    }

    breakdown = {}
    for key, rule in scoring_rules().items():
        points = seed_points if key == "exactSeeds" else hit_counts[key] * rule["points"]
        possible = (
            possible_seed_points
            if key == "exactSeeds"
            else settled_counts[key] * rule["points"]
        )
        breakdown[key] = {
            "label": rule["label"],
            "hits": hit_counts[key],
            "settled": settled_counts[key],
            "points": points,
            "possible": possible,
            "maximum": rule["maximum"],
        }
    regular_season = sum(
        breakdown[key]["points"]
        for key in ("playoffField", "divisionWinners", "exactSeeds")
    )
    playoffs = sum(
        breakdown[key]["points"]
        for key in (
            "wildCard",
            "divisional",
            "conferenceChampions",
            "superBowlChampion",
        )
    )

    return {
        "season": results.get("season"),
        "status": results.get("status", "Results unavailable"),
        "updatedAt": results.get("updatedAt"),
        "breakdown": breakdown,
        "regularSeason": regular_season,
        "playoffs": playoffs,
        "total": regular_season + playoffs,
        "possible": sum(category["possible"] for category in breakdown.values()),
        "maximum": maximum_score(),
    }


@lru_cache(maxsize=1)
def frozen_nfl_odds():
    return json.loads(Path(__file__).with_name("scoring_odds.json").read_text(encoding="utf-8"))


def score_vegas_prediction(prediction: dict, results: dict) -> dict:
    """Weight each correct pick by its team's frozen preseason win total."""
    classic = score_prediction(prediction, results)
    if SPORT.get() == "nba":
        snapshot = NBA
    else:
        snapshot = frozen_nfl_odds()
    if snapshot["season"] != results.get("season"):
        raise ValueError("Upset Edge scoring needs a market snapshot for this season")
    totals = snapshot["totals"]
    earned = {key: Decimal("0.00") for key in scoring_rules()}
    available = {key: Decimal("0.00") for key in scoring_rules()}

    def rounded(value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def add(category, team, correct, base):
        if not team:
            return
        if team not in totals:
            raise ValueError(f"Missing frozen Vegas win total for {team}")
        multiplier = Decimal("1") + Decimal("0.02" if SPORT.get() == "nba" else "0.10") * (
            Decimal("41" if SPORT.get() == "nba" else "8.5") - Decimal(str(totals[team]))
        )
        points = rounded(Decimal(base) * multiplier)
        available[category] += points
        if correct:
            earned[category] += points

    predicted_seeds = prediction.get("seeds", {})
    actual_seeds = results.get("seeds", {})
    predicted_field = {team for conference in conferences()
                       for team in predicted_seeds.get(conference, []) if team}
    actual_field = {team for conference in conferences()
                    for team in [
                        *results.get("playoffTeams", {}).get(conference, []),
                        *actual_seeds.get(conference, []),
                    ] if team}
    for team in actual_field:
        add("playoffField", team, team in predicted_field, 5)
    for conference in conferences():
        seeds = predicted_seeds.get(conference, [])
        for index, team in enumerate(actual_seeds.get(conference, [])[:len(exact_seed_values())]):
            add("exactSeeds", team, index < len(seeds) and seeds[index] == team,
                exact_seed_values()[index])
        for division in ("North", "South", "East", "West"):
            team = results.get("divisionWinners", {}).get(conference, {}).get(division)
            selected = prediction.get("divisionWinners", {}).get(conference, {}).get(division)
            add("divisionWinners", team, selected == team, 5)

    picks = prediction.get("picks", {})
    winners = results.get("roundWinners", {})
    for category, games, base in (
        ("wildCard", first_round_games(), 5),
        ("divisional", ("div-1", "div-2"), 10),
    ):
        selected = {picks.get(conference, {}).get(game)
                    for conference in conferences() for game in games}
        for team in set(winners.get(category, [])):
            add(category, team, team in selected, base)
    for conference in conferences():
        team = winners.get("conferenceChampions", {}).get(conference)
        add("conferenceChampions", team, picks.get(conference, {}).get("conf") == team, 20)
    team = winners.get("superBowlChampion")
    add("superBowlChampion", team, picks.get("superBowl") == team, 40)

    breakdown = {}
    for category, item in classic["breakdown"].items():
        breakdown[category] = {
            **item,
            "points": float(rounded(earned[category])),
            "possible": float(rounded(available[category])),
            "classicMaximum": item["maximum"], "maximum": None,
        }
    regular_season = rounded(sum(
        (earned[key] for key in ("playoffField", "divisionWinners", "exactSeeds")),
        Decimal("0.00"),
    ))
    playoffs = rounded(sum(
        (earned[key] for key in (
            "wildCard", "divisional", "conferenceChampions", "superBowlChampion",
        )),
        Decimal("0.00"),
    ))
    total = rounded(regular_season + playoffs)
    possible = rounded(sum(available.values(), Decimal("0.00")))
    return {
        **classic, "scoringOption": "vegas", "oddsSource": snapshot["source"],
        "breakdown": breakdown,
        "regularSeason": float(regular_season),
        "playoffs": float(playoffs),
        "total": float(total),
        "possible": float(possible),
        "classicMaximum": maximum_score(), "maximum": None,
    }


def fetch_live_totals() -> dict[str, float]:
    request = Request(
        ODDS_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/126 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urlopen(request, timeout=12) as response:
        html = response.read().decode("utf-8", errors="ignore")

    totals: dict[str, float] = {}
    rows = re.findall(
        r'<tr[^>]*data-name="[^"]+"[^>]*>(.*?)</tr>',
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for row in rows:
        team_match = re.search(
            r'"description":"([^"]+)"',
            row,
            flags=re.IGNORECASE,
        )
        if not team_match:
            continue

        team = team_match.group(1)
        if team not in FALLBACK_TOTALS:
            continue

        book_lines = [
            float(value)
            for value in re.findall(
                r'class="data-value"[^>]*>\s*[ou](\d+(?:\.5)?)',
                row,
                flags=re.IGNORECASE,
            )
        ]
        valid_lines = [value for value in book_lines if 2.5 <= value <= 14.5]
        if valid_lines:
            totals[team] = float(statistics.median(valid_lines))

    if len(totals) < 32:
        raise ValueError(
            f"VegasInsider returned only {len(totals)} readable team win totals"
        )
    return totals


def load_cache() -> dict | None:
    response = cache_table().get_item(Key={"cacheKey": CACHE_KEY})
    item = response.get("Item")
    if not item or len(item.get("totals", {})) != 32:
        return None

    return {
        "apiVersion": API_VERSION,
        "totals": {
            team: float(value) for team, value in item["totals"].items()
        },
        "source": item["source"],
        "sourceUrl": ODDS_URL,
        "status": "cached",
        "updatedAt": int(item["updatedAt"]),
    }


def save_cache(payload: dict) -> None:
    cache_table().put_item(
        Item={
            "cacheKey": CACHE_KEY,
            "totals": {
                team: Decimal(str(value))
                for team, value in payload["totals"].items()
            },
            "source": payload["source"],
            "updatedAt": payload["updatedAt"],
        }
    )


def get_win_totals() -> dict:
    if SPORT.get() == "nba":
        return get_nba_win_totals()
    cached = None
    try:
        cached = load_cache()
        if cached and int(time.time()) - cached["updatedAt"] < CACHE_TTL_SECONDS:
            return cached

        payload = {
            "apiVersion": API_VERSION,
            "totals": fetch_live_totals(),
            "source": "VegasInsider sportsbook consensus",
            "sourceUrl": ODDS_URL,
            "status": "live",
            "updatedAt": int(time.time()),
        }
        save_cache(payload)
        return payload
    except Exception as error:
        if cached:
            cached["message"] = str(error)
            return cached
        return {
            "apiVersion": API_VERSION,
            "totals": FALLBACK_TOTALS,
            "source": "bundled 2026 FanDuel/DraftKings market snapshot",
            "sourceUrl": ODDS_URL,
            "status": "fallback",
            "updatedAt": None,
            "message": str(error),
        }


def encode_decimal(value):
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    raise TypeError


def response(status_code: int, payload: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(payload, default=encode_decimal),
    }


def parse_body(event) -> dict:
    try:
        body = json.loads(event.get("body") or "{}")
    except (TypeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Request body must be valid JSON") from error
    if not isinstance(body, dict):
        raise ValueError("Request body must be a JSON object")
    return body


def record_analytics_event(event: dict) -> None:
    if len(event.get("body") or "") > 2048:
        raise ValueError("Analytics payload is too large")

    payload = parse_body(event)
    event_name = payload.get("event")
    if event_name == "active_time":
        from engagement import record
        record(event, payload)
        return
    page = payload.get("page")
    bracket_type = payload.get("bracketType")
    if not isinstance(event_name, str) or event_name not in ANALYTICS_EVENTS:
        raise ValueError("Unknown analytics event")
    if not isinstance(page, str) or page not in ANALYTICS_PAGES:
        raise ValueError("Unknown analytics page")
    bracket_event = event_name in {"bracket_created", "bracket_completed", "prediction_saved"}
    if bracket_event and (not isinstance(bracket_type, str) or bracket_type not in {"nfl", "nba"}):
        raise ValueError("Unknown bracket type")
    headers = {key.lower(): value for key, value in (event.get("headers") or {}).items()}
    if headers.get("sec-gpc") == "1" or headers.get("dnt") == "1":
        return
    # Only fixed coarse fields reach logs. Never retain browser/account identifiers.
    print(json.dumps({"type": "site_analytics", "environment": os.environ.get("ENVIRONMENT"),
                      "event": event_name, "page": page,
                      **({"bracketType": bracket_type} if bracket_event else {})}, separators=(",", ":")))


def validate_prediction(user_id: str, prediction: dict) -> dict:
    require_keys(prediction, ("divisionWinners", "seeds", "picks", "bracketBuilt"), "Prediction")
    if prediction["bracketBuilt"] is not True:
        raise ValueError("Save a completed bracket")
    division_winners = prediction.get("divisionWinners")
    seeds = prediction.get("seeds")
    picks = prediction.get("picks")

    if not user_id or len(user_id) > 128:
        raise ValueError("Invalid authenticated user")
    if not isinstance(division_winners, dict):
        raise ValueError("divisionWinners must be an object")
    if not isinstance(seeds, dict):
        raise ValueError("seeds must be an object")
    if not isinstance(picks, dict):
        raise ValueError("picks must be an object")

    require_keys(seeds, conferences(), "Seeds")
    require_keys(picks, (*conferences(), "superBowl"), "Picks")
    for conference in conferences():
        require_keys(picks[conference], (*first_round_games(), "div-1", "div-2", "conf"),
                     f"{conference} picks")

    if SPORT.get() == "nba":
        # New NBA brackets use empty conference objects; reopened records use {}.
        # Neither form may carry division picks or arbitrary nested properties.
        if division_winners:
            require_keys(division_winners, conferences(), "NBA division winners")
            for conference in conferences():
                require_keys(division_winners[conference], (), f"{conference} division winners")
        validate_nba_bracket(prediction)
        seeds = {conference: seeds[conference] for conference in conferences()}
        picks = {conference: {game: picks[conference][game]
                              for game in (*first_round_games(), "div-1", "div-2", "conf")}
                 for conference in conferences()} | {"superBowl": picks["superBowl"]}
    else:
        validate_nfl_bracket(prediction)

    saved_at = int(time.time() * 1000)
    return {
        "profileKey": prediction_key(user_id),
        "ownerId": user_id,
        "sport": SPORT.get(),
        "season": NBA["season"] if SPORT.get() == "nba" else int(PREDICTION_LOCK_AT[:4]),
        "divisionWinners": {} if SPORT.get() == "nba" else division_winners,
        "seeds": seeds,
        "picks": picks,
        "bracketBuilt": True,
        "savedAt": saved_at,
    }


def get_prediction(user_id: str) -> dict | None:
    result = predictions_table().get_item(Key={"profileKey": prediction_key(user_id)})
    return result.get("Item")


def put_prediction(user_id: str, event: dict) -> dict:
    prediction = validate_prediction(user_id, parse_body(event))
    predictions_table().put_item(Item=prediction)
    invalidate_leaderboards(SPORT.get())
    return prediction


def delete_prediction(user_id: str) -> None:
    predictions_table().delete_item(Key={"profileKey": prediction_key(user_id)})
    invalidate_leaderboards(SPORT.get())


GROUP_PASSWORD_ITERATIONS = 310_000
GROUP_INVITE_CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{32}")
GROUP_ID_PATTERN = re.compile(r"[0-9a-f-]{36}")
GROUP_SPORTS = ("nfl", "nba")


def group_sports(group: dict) -> list[str]:
    """Groups created before sport selection remain NFL groups."""
    return group.get("sports", ["nfl"])


def validate_group_sports(value) -> list[str]:
    if not isinstance(value, list) or not value or any(
        sport not in GROUP_SPORTS for sport in value
    ) or len(set(value)) != len(value):
        raise ValueError("Choose NFL, NBA, or both for the group")
    return [sport for sport in GROUP_SPORTS if sport in value]


def normalize_group_name(value) -> tuple[str, str]:
    return normalize_name(value, "groupName", "Group", 40)


def validate_group_password(value) -> str:
    if not isinstance(value, str):
        raise ValueError("password must be a string")
    if not 6 <= len(value) <= 128:
        raise ValueError("Group password must be between 6 and 128 characters")
    return value


def hash_group_password(
    password: str,
    salt: str | None = None,
    iterations: int | None = None,
) -> tuple[str, str]:
    iteration_count = iterations or GROUP_PASSWORD_ITERATIONS
    password_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(password_salt),
        iteration_count,
    ).hex()
    return password_salt, digest


def group_item_key(group_id: str) -> str:
    return f"group#{group_id}"


def group_name_item_key(normalized_name: str) -> str:
    return f"name#{normalized_name}"


def membership_item_key(group_id: str, user_id: str) -> str:
    return f"membership#{group_id}#user#{user_id}"


def new_group_invite_code() -> str:
    return secrets.token_urlsafe(24)


def legacy_group_creator(group: dict, memberships: list[dict]) -> str | None:
    """Recover the creator for groups created before createdBy was stored."""
    created_at = group.get("createdAt")
    if created_at is None:
        return None
    creator_ids = {
        item.get("userId")
        for item in memberships
        if item.get("recordType") == "membership"
        and item.get("groupId") == group.get("groupId")
        and item.get("joinedAt") == created_at
        and isinstance(item.get("userId"), str)
    }
    return next(iter(creator_ids)) if len(creator_ids) == 1 else None


def group_commissioner_id(
    group: dict,
    memberships: list[dict] | None = None,
) -> str | None:
    """Return the current commissioner, including legacy creator fallbacks."""
    commissioner_id = group.get("commissionerId") or group.get("createdBy")
    if commissioner_id:
        return commissioner_id
    return legacy_group_creator(group, memberships or [])


def public_group(
    group: dict,
    user_id: str | None = None,
    creator_id: str | None = None,
) -> dict:
    commissioner_id = creator_id or group_commissioner_id(group)
    return {
        "groupId": group["groupId"],
        "groupName": group["groupName"],
        "createdAt": group["createdAt"],
        "scoringOption": group_scoring_option(group),
        "scoringOptions": {sport: group_scoring_option(group, sport) for sport in group_sports(group)},
        "sports": group_sports(group),
        "isCommissioner": bool(user_id and commissioner_id == user_id),
        # Kept for older deployed clients while commissioner terminology rolls out.
        "isCreator": bool(user_id and commissioner_id == user_id),
    }


def group_scoring_option(group: dict, sport: str | None = None) -> str:
    """Legacy groups retain their shared mode until a sport is explicitly changed."""
    return group.get("scoringOptions", {}).get(sport or SPORT.get(), group.get("scoringOption", "classic"))


def group_scoring_lock() -> dict:
    """Competition rules lock at the real deadline, even when dev picks are reopened."""
    window = prediction_window()
    deadline = calendar.timegm(time.strptime(window["lockAt"], "%Y-%m-%dT%H:%M:%SZ")) * 1000
    return {"lockAt": window["lockAt"], "locked": window["serverTime"] >= deadline}


def prediction_window(now_seconds: float | None = None) -> dict:
    lock_at = NBA["lockAt"] if SPORT.get() == "nba" else PREDICTION_LOCK_AT
    dev_nfl_unlocked = os.environ.get("ENVIRONMENT") == "dev" and SPORT.get() == "nfl"
    try:
        lock_seconds = calendar.timegm(
            time.strptime(lock_at, "%Y-%m-%dT%H:%M:%SZ")
        )
    except ValueError as error:
        raise RuntimeError("PREDICTION_LOCK_AT must be an ISO-8601 UTC timestamp") from error

    server_seconds = time.time() if now_seconds is None else now_seconds
    return {
        "lockAt": lock_at,
        "locked": server_seconds >= lock_seconds and not dev_nfl_unlocked,
        "devNflUnlocked": dev_nfl_unlocked,
        "serverTime": int(server_seconds * 1000),
        "season": NBA["season"] if SPORT.get() == "nba" else int(PREDICTION_LOCK_AT[:4]),
    }


def get_group(group_id: str) -> dict | None:
    result = groups_table().get_item(Key={"groupKey": group_item_key(group_id)}, ConsistentRead=True)
    item = result.get("Item")
    return item if item and item.get("recordType") == "group" else None


def is_group_member(group_id: str, user_id: str) -> bool:
    result = groups_table().get_item(
        Key={"groupKey": membership_item_key(group_id, user_id)}, ConsistentRead=True
    )
    return result.get("Item", {}).get("recordType") == "membership"


def group_records(group_id: str, prefix: str = "") -> list[dict]:
    values = {":group": group_id}
    condition = "groupId = :group"
    if prefix:
        condition += " AND begins_with(groupKey, :prefix)"
        values[":prefix"] = prefix
    return query_all(groups_table(), IndexName="group-records",
                     KeyConditionExpression=condition, ExpressionAttributeValues=values)


def group_memberships(group_id: str) -> list[dict]:
    candidates = group_records(group_id, "membership#")
    # GSIs are eventual. Recheck base records so kicked members cannot linger.
    return [item for item in batch_get(groups_table(), "groupKey",
                                      [item["groupKey"] for item in candidates])
            if item.get("recordType") == "membership"]


def user_memberships(user_id: str) -> list[dict]:
    candidates = query_all(groups_table(), IndexName="user-groups",
                           KeyConditionExpression="userId = :user",
                           ExpressionAttributeValues={":user": user_id})
    return [item for item in batch_get(groups_table(), "groupKey",
                                      [item["groupKey"] for item in candidates])
            if item.get("recordType") == "membership"]


def sport_eligibility(group: dict) -> dict:
    # Legacy records have no activation history. Preserve their recorded sports.
    return group.get("sportEligibility", {
        sport: [{"enabledAt": group["createdAt"]}] for sport in group_sports(group)
    })


def sport_eligible_at(group: dict, sport: str, cutoff: int) -> bool:
    return any(period["enabledAt"] <= cutoff < period.get("disabledAt", cutoff + 1)
               for period in sport_eligibility(group).get(sport, []))


def list_groups(user_id: str) -> dict:
    table = groups_table()
    memberships = user_memberships(user_id)
    groups = []
    for group in batch_get(table, "groupKey", [group_item_key(item["groupId"]) for item in memberships]):
        if group and group.get("recordType") == "group" and SPORT.get() in group_sports(group):
            groups.append(
                public_group(
                    group,
                    user_id,
                    group_commissioner_id(group) or group_commissioner_id(group, group_memberships(group["groupId"])),
                )
            )
    groups.sort(key=lambda group: group["groupName"].casefold())
    return {"groups": groups}


def create_group(user_id: str, event: dict) -> dict:
    body = parse_body(event)
    group_name, normalized_name = normalize_group_name(body.get("groupName"))
    password = validate_group_password(body.get("password"))
    scoring_option = body.get("scoringOption", "classic")
    sports = validate_group_sports(body.get("sports", [SPORT.get()]))
    if scoring_option not in ("classic", "vegas"):
        raise ValueError("Choose Classic or Upset Edge scoring")
    group_id = str(uuid.uuid4())
    created_at = int(time.time() * 1000)
    salt, digest = hash_group_password(password)
    table = groups_table()
    name_key = group_name_item_key(normalized_name)
    group_key = group_item_key(group_id)

    try:
        table.put_item(
            Item={
                "groupKey": name_key,
                "recordType": "groupName",
                "normalizedName": normalized_name,
                "groupId": group_id,
            },
            ConditionExpression="attribute_not_exists(groupKey)",
        )
    except Exception as error:
        if is_conditional_failure(error):
            raise ValueError("That group name is already taken") from error
        raise

    group = {
        "groupKey": group_key,
        "recordType": "group",
        "groupId": group_id,
        "groupName": group_name,
        "normalizedName": normalized_name,
        "createdBy": user_id,
        "commissionerId": user_id,
        "scoringOption": scoring_option,
        "sports": sports,
        "sportEligibility": {sport: [{"enabledAt": created_at}] for sport in sports},
        "passwordSalt": salt,
        "passwordHash": digest,
        "passwordIterations": GROUP_PASSWORD_ITERATIONS,
        # Shared group credential, readable only through the member-only invite API.
        # Keep the hash for join validation; DynamoDB encrypts the record at rest.
        "shareablePassword": password,
        "inviteCode": new_group_invite_code(),
        "createdAt": created_at,
    }
    try:
        table.put_item(Item=group, ConditionExpression="attribute_not_exists(groupKey)")
        table.put_item(
            Item={
                "groupKey": membership_item_key(group_id, user_id),
                "recordType": "membership",
                "groupId": group_id,
                "userId": user_id,
                "joinedAt": created_at,
            },
            ConditionExpression="attribute_not_exists(groupKey)",
        )
    except Exception:
        table.delete_item(Key={"groupKey": group_key})
        table.delete_item(Key={"groupKey": name_key})
        raise
    return public_group(group, user_id)


def commissioner_condition(group: dict, user_id: str) -> dict:
    """Guard a write against a concurrent role change, including legacy groups."""
    if group.get("commissionerId"):
        condition = "commissionerId = :commissioner"
    elif group.get("createdBy"):
        condition = "attribute_not_exists(commissionerId) AND createdBy = :commissioner"
    else:
        # No placeholder is needed when the commissioner was inferred from members.
        return {"ConditionExpression": "attribute_exists(groupKey) AND "
                "attribute_not_exists(commissionerId) AND attribute_not_exists(createdBy)"}
    return {"ConditionExpression": condition,
            "ExpressionAttributeValues": {":commissioner": user_id}}


def update_group_settings(group_id: str, user_id: str, event: dict) -> dict:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    table = groups_table()
    commissioner_id = group_commissioner_id(group) or group_commissioner_id(group, group_memberships(group_id))
    if commissioner_id != user_id:
        raise PermissionError("Only the group commissioner can change competition settings")
    body = parse_body(event)
    if not isinstance(body, dict) or set(body) - {"groupName", "sports", "scoringOption", "password"}:
        raise ValueError("Choose groupName, sports, scoringOption, or password to change")
    if not body:
        raise ValueError("Choose a group setting to change")
    sports = validate_group_sports(body["sports"]) if "sports" in body else group_sports(group)
    updates, values = [], {}
    renamed = False
    if "groupName" in body:
        name, normalized = normalize_group_name(body["groupName"])
        renamed = normalized != group["normalizedName"]
        updates.extend(["groupName = :name", "normalizedName = :normalized"])
        values.update({":name": name, ":normalized": normalized,
                       ":previousName": group["normalizedName"], ":previousLabel": group["groupName"]})
    if "sports" in body:
        eligibility = json.loads(json.dumps(sport_eligibility(group), default=int))
        now = int(time.time() * 1000)
        for sport in GROUP_SPORTS:
            if sport in sports and sport not in group_sports(group):
                eligibility.setdefault(sport, []).append({"enabledAt": now})
            elif sport not in sports and sport in group_sports(group):
                eligibility[sport][-1]["disabledAt"] = now
        updates.extend(["sports = :sports", "sportEligibility = :eligibility"])
        values.update({":sports": sports, ":eligibility": eligibility})
    guard = commissioner_condition(group, user_id)
    if "groupName" in body:
        guard["ConditionExpression"] += " AND normalizedName = :previousName AND groupName = :previousLabel"
    if "scoringOption" in body:
        mode = body["scoringOption"]
        if mode not in ("classic", "vegas"):
            raise ValueError("Choose Classic or Upset Edge scoring")
        if SPORT.get() not in sports:
            raise ValueError("Enable this sport before changing its scoring system")
        if group_scoring_lock()["locked"]:
            raise PermissionError("Scoring is locked for this sport at the prediction deadline")
        modes = dict(group.get("scoringOptions", {}))
        modes[SPORT.get()] = mode
        updates.append("scoringOptions = :scoringOptions")
        values[":scoringOptions"] = modes
        if "scoringOptions" in group:
            guard["ConditionExpression"] += " AND scoringOptions = :previousScoring"
            values[":previousScoring"] = group["scoringOptions"]
        else:
            guard["ConditionExpression"] += " AND attribute_not_exists(scoringOptions)"
    if "password" in body:
        salt, digest = hash_group_password(validate_group_password(body["password"]))
        updates.extend(["passwordSalt = :salt", "passwordHash = :hash", "passwordIterations = :iterations", "shareablePassword = :password"])
        values.update({":salt": salt, ":hash": digest, ":iterations": GROUP_PASSWORD_ITERATIONS,
                       ":password": body["password"]})
    # Preserve concurrent sports/eligibility changes and the current role.
    if "sports" in group:
        guard["ConditionExpression"] += " AND sports = :previousSports"
        guard.setdefault("ExpressionAttributeValues", {})[":previousSports"] = group["sports"]
    else:
        guard["ConditionExpression"] += " AND attribute_not_exists(sports)"
    if "scoringOption" in body and group_scoring_lock()["locked"]:
        raise PermissionError("Scoring is locked for this sport at the prediction deadline")
    try:
        if renamed:
            # Reserve the new name, release the old name, and update the group
            # together. A duplicate name or concurrent edit leaves all three intact.
            table.meta.client.transact_write_items(TransactItems=[
                {"Update": {"TableName": table.name, "Key": {"groupKey": group_item_key(group_id)},
                            "UpdateExpression": "SET " + ", ".join(updates),
                            "ConditionExpression": guard["ConditionExpression"],
                            "ExpressionAttributeValues": {**guard.get("ExpressionAttributeValues", {}), **values}}},
                {"Put": {"TableName": table.name,
                         "Item": {"groupKey": group_name_item_key(normalized), "recordType": "groupName",
                                  "normalizedName": normalized, "groupId": group_id},
                         "ConditionExpression": "attribute_not_exists(groupKey)"}},
                {"Delete": {"TableName": table.name,
                            "Key": {"groupKey": group_name_item_key(group["normalizedName"])},
                            "ConditionExpression": "groupId = :groupId",
                            "ExpressionAttributeValues": {":groupId": group_id}}},
            ])
            return public_group(get_group(group_id), user_id, commissioner_id)
        updated = table.update_item(
            Key={"groupKey": group_item_key(group_id)},
            UpdateExpression="SET " + ", ".join(updates),
            ConditionExpression=guard["ConditionExpression"],
            ExpressionAttributeValues={**guard.get("ExpressionAttributeValues", {}), **values},
            ReturnValues="ALL_NEW",
        )["Attributes"]
    except Exception as error:
        if renamed and group_transaction_conflict(error):
            raise ValueError("That group name is already taken or group settings changed. Refresh and try again") from error
        if is_conditional_failure(error):
            raise PermissionError("Group settings or commissioner changed. Refresh and try again") from error
        raise
    return public_group(updated, user_id, commissioner_id)


def update_group_sports(group_id: str, user_id: str, event: dict) -> dict:
    return update_group_settings(group_id, user_id, event)


def join_group(user_id: str, event: dict) -> dict:
    body = parse_body(event)
    _group_name, normalized_name = normalize_group_name(body.get("groupName"))
    password = validate_group_password(body.get("password"))
    table = groups_table()
    reservation = table.get_item(
        Key={"groupKey": group_name_item_key(normalized_name)}
    ).get("Item")
    group = get_group(reservation.get("groupId")) if reservation else None
    if not group:
        raise ValueError("Group name or password is incorrect")

    _salt, digest = hash_group_password(
        password,
        group["passwordSalt"],
        int(group.get("passwordIterations", GROUP_PASSWORD_ITERATIONS)),
    )
    if not hmac.compare_digest(digest, group["passwordHash"]):
        raise ValueError("Group name or password is incorrect")

    add_group_membership(group["groupId"], user_id, {"passwordHash": group["passwordHash"]})
    return public_group(group, user_id)


def add_group_membership(group_id: str, user_id: str, credentials: dict | None = None) -> None:
    if is_group_member(group_id, user_id):
        return

    try:
        table = groups_table()
        item = {
                "groupKey": membership_item_key(group_id, user_id),
                "recordType": "membership",
                "groupId": group_id,
                "userId": user_id,
                "joinedAt": int(time.time() * 1000),
            }
        values = {f":{key}": value for key, value in (credentials or {}).items()}
        condition = "attribute_exists(groupKey)" + "".join(f" AND {key} = :{key}" for key in (credentials or {}))
        check = {"TableName": table.name, "Key": {"groupKey": group_item_key(group_id)},
                 "ConditionExpression": condition}
        if values:
            check["ExpressionAttributeValues"] = values
        table.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": check},
            {"Put": {"TableName": table.name, "Item": item,
                     "ConditionExpression": "attribute_not_exists(groupKey)"}},
        ])
    except Exception as error:
        # A second join can win the race after the membership read. Keep its
        # original joinedAt and treat this request as an already successful join.
        if not group_transaction_conflict(error):
            raise
        current = groups_table().get_item(Key={"groupKey": membership_item_key(group_id, user_id)},
                                          ConsistentRead=True).get("Item", {})
        if current.get("recordType") != "membership":
            raise PermissionError("You cannot join this group. Ask the commissioner for help") from error


def group_transaction_conflict(error) -> bool:
    if is_conditional_failure(error):
        return True
    response = getattr(error, "response", {})
    return (response.get("Error", {}).get("Code") == "TransactionCanceledException"
            and any(reason.get("Code") == "ConditionalCheckFailed"
                    for reason in response.get("CancellationReasons", [])))


def require_commissioner(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    commissioner = group_commissioner_id(group) or group_commissioner_id(group, group_memberships(group_id))
    if commissioner != user_id or not is_group_member(group_id, user_id):
        raise PermissionError("Only the group commissioner can manage this group")
    return group


def remove_group_member(group_id: str, user_id: str, member_id: str) -> dict:
    group = require_commissioner(group_id, user_id)
    if member_id == user_id:
        raise ValueError("Transfer commissioner before leaving this group")
    if not is_group_member(group_id, member_id):
        raise ValueError("That user is not a current group member")
    table = groups_table()
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": group_item_key(group_id)},
                                **commissioner_condition(group, user_id)}},
            {"Put": {"TableName": table.name,
                     "Item": {"groupKey": membership_item_key(group_id, member_id),
                              "recordType": "removedMembership", "groupId": group_id,
                              "userId": member_id, "removedAt": int(time.time() * 1000)},
                     "ConditionExpression": "recordType = :membership",
                     "ExpressionAttributeValues": {":membership": "membership"}}},
        ])
    except Exception as error:
        if group_transaction_conflict(error):
            raise PermissionError("Group membership or commissioner changed. Refresh and try again") from error
        raise
    return {"removed": True}


def change_group_invite(group_id: str, user_id: str) -> dict:
    group = require_commissioner(group_id, user_id)
    code = new_group_invite_code()
    guard = commissioner_condition(group, user_id)
    try:
        groups_table().update_item(
            Key={"groupKey": group_item_key(group_id)},
            UpdateExpression="SET inviteCode = :inviteCode, inviteRevoked = :revoked",
            ConditionExpression=guard["ConditionExpression"],
            ExpressionAttributeValues={**guard.get("ExpressionAttributeValues", {}),
                                       ":inviteCode": code, ":revoked": False},
        )
    except Exception as error:
        if is_conditional_failure(error):
            raise PermissionError("The group commissioner changed. Refresh and try again") from error
        raise
    return {"groupId": group_id, "groupName": group["groupName"],
            "inviteCode": code}


def get_group_invite(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group or not is_group_member(group_id, user_id):
        raise PermissionError("Group membership required")

    invite_code = group.get("inviteCode")
    if group.get("inviteRevoked"):
        return {"groupId": group_id, "groupName": group["groupName"], "inviteCode": None,
                "revoked": True, "groupPassword": group.get("shareablePassword")}
    if not isinstance(invite_code, str) or not GROUP_INVITE_CODE_PATTERN.fullmatch(
        invite_code
    ):
        invite_code = new_group_invite_code()
        try:
            updated = groups_table().update_item(
                Key={"groupKey": group_item_key(group_id)},
                UpdateExpression="SET inviteCode = :inviteCode",
                ConditionExpression="attribute_exists(groupKey) AND attribute_not_exists(inviteCode) AND attribute_not_exists(inviteRevoked)",
                ExpressionAttributeValues={":inviteCode": invite_code},
                ReturnValues="ALL_NEW",
            )
            group = updated.get("Attributes", {**group, "inviteCode": invite_code})
        except Exception as error:
            if not is_conditional_failure(error):
                raise
            group = get_group(group_id)
            invite_code = group.get("inviteCode") if group else None

    if not isinstance(invite_code, str) or not GROUP_INVITE_CODE_PATTERN.fullmatch(
        invite_code
    ):
        raise RuntimeError("Group invite link could not be created")
    return {
        "groupId": group_id,
        "groupName": group["groupName"],
        "inviteCode": invite_code,
        "groupPassword": group.get("shareablePassword"),
    }


def join_group_by_invite(user_id: str, event: dict) -> dict:
    body = parse_body(event)
    group_id = body.get("groupId")
    invite_code = body.get("inviteCode")
    if not isinstance(group_id, str) or not GROUP_ID_PATTERN.fullmatch(group_id):
        raise ValueError("That group invite link is invalid")
    if not isinstance(invite_code, str) or not GROUP_INVITE_CODE_PATTERN.fullmatch(
        invite_code
    ):
        raise ValueError("That group invite link is invalid")

    group = get_group(group_id)
    stored_code = group.get("inviteCode") if group else None
    if not isinstance(stored_code, str) or not hmac.compare_digest(
        invite_code, stored_code
    ):
        raise ValueError("That group invite link is invalid")

    add_group_membership(group_id, user_id, {"inviteCode": invite_code})
    return public_group(group, user_id)


def get_group_leaderboard(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group or not is_group_member(group_id, user_id) or SPORT.get() not in group_sports(group):
        raise PermissionError("Group membership required")
    members = list_group_members(group_id, user_id)["members"]
    member_ids = {member["userId"] for member in members}
    board = build_leaderboard(member_ids, group_scoring_option(group))
    board = {**board, "entries": [dict(entry) for entry in board["entries"]]}
    scored = {entry["memberId"]: entry for entry in board["entries"]}
    for member in members:
        entry = scored.get(member["userId"])
        member["hasPrediction"] = entry is not None
        if entry is None:
            entry = {"leaderboardName": member["displayName"], "hasPrediction": False,
                     "rank": None, "superBowl": "", "regularSeason": None,
                     "playoffs": None, "total": None}
            board["entries"].append(entry)
        entry["isCommissioner"] = member["isCommissioner"]
        entry.pop("memberId", None)
    return {
        **board,
        "groupId": group_id,
        "groupName": group["groupName"],
        "members": members,
        "scoringLock": group_scoring_lock(),
        "history": get_group_history(group_id),
    }


def get_group_history(group_id: str) -> dict:
    """Only called after the caller's group membership has been verified."""
    seasons = sorted((item for item in group_records(group_id, f"history#{group_id}#{SPORT.get()}#")
                      if item.get("recordType") == "groupSeason"
                      and item.get("groupId") == group_id
                      and item.get("sport") == SPORT.get()),
                     key=lambda item: item["season"], reverse=True)
    totals = {}
    public_seasons = []
    for season in seasons:
        champions = []
        for entry in season["entries"]:
            # Stable identity keeps name changes from splitting career records.
            member = totals.setdefault(entry["memberId"], {
                "leaderboardName": entry["leaderboardName"],
                "seasons": 0, "titles": 0, "total": 0,
            })
            member["seasons"] += 1
            member["total"] += entry["total"]
            if entry["champion"]:
                member["titles"] += 1
                champions.append(entry["leaderboardName"])
        public_seasons.append({"season": season["season"], "champions": champions,
                               "scoringOption": season["scoringOption"]})
    standings = sorted(totals.values(), key=lambda row: (
        -row["titles"], -row["total"], row["leaderboardName"].casefold()))
    previous = None
    for index, row in enumerate(standings, 1):
        score = (row["titles"], row["total"])
        row["rank"] = index if score != previous else standings[index - 2]["rank"]
        previous = score
    return {"seasons": public_seasons, "standings": standings}


def archive_completed_group_seasons() -> dict:
    """Scheduled, idempotent snapshots; never infer history from live standings."""
    table = groups_table()
    groups = query_all(table, IndexName="record-types",
                       KeyConditionExpression="recordType = :type",
                       ExpressionAttributeValues={":type": "group"})
    saved = 0
    for sport in ("nfl", "nba"):
        token = SPORT.set(sport)
        try:
            results = load_season_results()
            if not results.get("roundWinners", {}).get("superBowlChampion"):
                continue
            # Exclude groups/members created after the final result was recorded.
            if not results.get("updatedAt"):
                continue
            cutoff = int(datetime.fromisoformat(results["updatedAt"].replace("Z", "+00:00")).timestamp() * 1000)
            # NBA ingestion continues updating updatedAt after the Finals. Pin
            # the first final cutoff so later groups cannot inherit that season.
            cutoff_key = f"historyFinal#{sport}#{results['season']}"
            try:
                table.put_item(Item={"groupKey": cutoff_key, "recordType": "historyFinal",
                                     "cutoff": cutoff}, ConditionExpression="attribute_not_exists(groupKey)")
            except Exception as error:
                if not is_conditional_failure(error):
                    raise
            cutoff = table.get_item(Key={"groupKey": cutoff_key}, ConsistentRead=True)["Item"]["cutoff"]
            for candidate in groups:
                group = get_group(candidate["groupId"])
                if not group or not sport_eligible_at(group, sport, cutoff):
                    continue
                key = f"history#{group['groupId']}#{sport}#{results['season']}"
                if table.get_item(Key={"groupKey": key}, ConsistentRead=True).get("Item") or group.get("createdAt", cutoff + 1) > cutoff:
                    continue
                members = {item["userId"] for item in group_memberships(group["groupId"])
                           if item.get("joinedAt", cutoff + 1) <= cutoff}
                mode = group_scoring_option(group, sport)
                entries = [entry for entry in build_leaderboard(members, mode, history=True, results=results)["entries"]
                           if entry["memberId"] in members]
                if not entries:
                    continue
                best = max(scoring_result(entry) for entry in entries)
                snapshot = {
                    "groupKey": key, "recordType": "groupSeason", "groupId": group["groupId"],
                    "sport": sport, "season": results["season"], "scoringOption": mode,
                    "entries": [{"memberId": entry["memberId"], "leaderboardName": entry["leaderboardName"],
                                 "total": entry["total"], "champion": best[0] > 0 and
                                 scoring_result(entry) == best}
                                for entry in entries],
                }
                try:
                    table.put_item(Item=json.loads(json.dumps(snapshot), parse_float=Decimal),
                                   ConditionExpression="attribute_not_exists(groupKey)")
                    saved += 1
                except Exception as error:
                    if not is_conditional_failure(error):
                        raise
        finally:
            SPORT.reset(token)
    return {"archived": saved}


def list_group_members(group_id: str, user_id: str) -> dict:
    group = get_group(group_id)
    if not group or not is_group_member(group_id, user_id):
        raise PermissionError("Group membership required")

    memberships = sorted(
        (
            item
            for item in group_memberships(group_id)
            if item.get("recordType") == "membership"
            and item.get("groupId") == group_id
        ),
        key=lambda item: (item.get("joinedAt", 0), item.get("userId", "")),
    )
    commissioner_id = group_commissioner_id(group, memberships)
    profiles = {item["profileKey"]: item for item in batch_get(
        profiles_table(), "profileKey", [profile_item_key(item["userId"]) for item in memberships])}
    members = []
    unnamed_number = 0
    for membership in memberships:
        member_id = membership.get("userId")
        if not isinstance(member_id, str):
            continue
        profile = profiles.get(profile_item_key(member_id))
        if profile and profile.get("leaderboardName"):
            display_name = profile["leaderboardName"]
        else:
            unnamed_number += 1
            display_name = f"Member {unnamed_number}"
        members.append(
            {
                "userId": member_id,
                "displayName": display_name,
                "isCurrentUser": member_id == user_id,
                "isCommissioner": member_id == commissioner_id,
            }
        )
    return {"groupId": group_id, "members": members}


def transfer_group_commissioner(group_id: str, user_id: str, event: dict) -> dict:
    group = require_commissioner(group_id, user_id)
    body = parse_body(event)
    if not isinstance(body, dict) or set(body) != {"newCommissionerId"}:
        raise ValueError("Choose a new commissioner")
    replacement = body["newCommissionerId"]
    if not isinstance(replacement, str) or not replacement or replacement == user_id:
        raise ValueError("The new commissioner must be another current group member")
    if not is_group_member(group_id, replacement):
        raise ValueError("The new commissioner must be another current group member")
    table = groups_table()
    guard = commissioner_condition(group, user_id)
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"Update": {"TableName": table.name, "Key": {"groupKey": group_item_key(group_id)},
                        "UpdateExpression": "SET commissionerId = :newCommissioner",
                        "ConditionExpression": guard["ConditionExpression"],
                        "ExpressionAttributeValues": {**guard.get("ExpressionAttributeValues", {}),
                                                      ":newCommissioner": replacement}}},
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": membership_item_key(group_id, replacement)},
                                "ConditionExpression": "recordType = :membership",
                                "ExpressionAttributeValues": {":membership": "membership"}}},
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": membership_item_key(group_id, user_id)},
                                "ConditionExpression": "recordType = :membership",
                                "ExpressionAttributeValues": {":membership": "membership"}}},
        ])
    except Exception as error:
        if group_transaction_conflict(error):
            raise PermissionError("The commissioner or membership changed. Refresh and try again") from error
        raise
    return {"commissionerTransferred": True}


def leave_group(group_id: str, user_id: str, event: dict) -> dict:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    table = groups_table()
    items = group_memberships(group_id)
    memberships = [
        item
        for item in items
        if item.get("recordType") == "membership"
        and item.get("groupId") == group_id
    ]
    if not any(item.get("userId") == user_id for item in memberships):
        raise PermissionError("Group membership required")

    commissioner_id = group_commissioner_id(group, memberships)
    if commissioner_id == user_id:
        raise PermissionError("Transfer commissioner to another member before leaving this group")
    if parse_body(event):
        raise ValueError("Transfer commissioner separately before leaving")
    # A concurrent transfer must not allow the new commissioner to leave.
    try:
        table.meta.client.transact_write_items(TransactItems=[
            {"ConditionCheck": {"TableName": table.name,
                                "Key": {"groupKey": group_item_key(group_id)},
                                **commissioner_condition(group, commissioner_id)}},
            {"Delete": {"TableName": table.name,
                        "Key": {"groupKey": membership_item_key(group_id, user_id)},
                        "ConditionExpression": "recordType = :membership",
                        "ExpressionAttributeValues": {":membership": "membership"}}},
        ])
    except Exception as error:
        if group_transaction_conflict(error):
            raise PermissionError("The commissioner or membership changed. Refresh and try again") from error
        raise
    return {"left": True, "commissionerTransferred": False}


def delete_group(group_id: str, user_id: str) -> None:
    group = get_group(group_id)
    if not group:
        raise ValueError("Group not found")
    table = groups_table()
    items = group_records(group_id)
    commissioner_id = group_commissioner_id(group, items)
    if commissioner_id != user_id:
        raise PermissionError("Only the group commissioner can delete this group")

    # Check ownership before deleting any related data. A commissioner transfer
    # between the read and this write must leave the group's records intact.
    try:
        guard = commissioner_condition(group, user_id)
        guard["ConditionExpression"] += " AND normalizedName = :previousName"
        guard.setdefault("ExpressionAttributeValues", {})[":previousName"] = group["normalizedName"]
        table.delete_item(Key={"groupKey": group_item_key(group_id)},
                          **guard)
    except Exception as error:
        if is_conditional_failure(error):
            raise PermissionError("The group name or commissioner changed. Refresh and try again") from error
        raise

    for item in items:
        if item.get("recordType") in ("membership", "removedMembership", "groupSeason") and item.get("groupId") == group_id:
            table.delete_item(Key={"groupKey": item["groupKey"]})

    try:
        table.delete_item(
            Key={"groupKey": group_name_item_key(group["normalizedName"])},
            ConditionExpression="groupId = :groupId",
            ExpressionAttributeValues={":groupId": group_id},
        )
    except Exception as error:
        if not is_conditional_failure(error):
            raise


def delete_group_memberships(user_id: str) -> None:
    table = groups_table()
    items = user_memberships(user_id)
    groups = batch_get(table, "groupKey", [group_item_key(item["groupId"]) for item in items])
    owned_groups = [
        item.get("groupName", "a group")
        for item in groups
        if item.get("recordType") == "group"
        and (group_commissioner_id(item) or group_commissioner_id(item, group_memberships(item["groupId"]))) == user_id
    ]
    if owned_groups:
        raise ValueError(
            "Before deleting your account, leave each group you manage and appoint a new commissioner: "
            + ", ".join(sorted(owned_groups, key=str.casefold))
        )
    for item in items:
        if item.get("recordType") == "membership" and item.get("userId") == user_id:
            table.delete_item(Key={"groupKey": item["groupKey"]})


def authenticated_user_id(event: dict) -> str | None:
    claims = (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("jwt", {})
        .get("claims", {})
    )
    user_id = claims.get("sub")
    return user_id if isinstance(user_id, str) and user_id else None


def handler(event, context):
    if (event.get("rawPath") or "").startswith("/api/admin/analytics"):
        from admin_analytics import handler as admin_handler
        return admin_handler(event, context)
    if event.get("source") == "aws.events" and event.get("detail-type") == "Scheduled Event":
        archive = archive_completed_group_seasons()
        if os.environ.get("CACHE_TABLE") and os.environ.get("RESULTS_TABLE"):
            import forecast_tracking
            forecast_tracking.settle_finished_seasons(context)
        return archive
    sport = (event.get("queryStringParameters") or {}).get("sport", "nfl")
    if sport not in ("nfl", "nba"):
        return response(400, {"message": "Unknown sport"})
    token = SPORT.set(sport)
    try:
        return handle_request(event, context)
    finally:
        SPORT.reset(token)


def handle_request(event, context):
    del context
    method = event.get("requestContext", {}).get("http", {}).get("method")
    path = event.get("rawPath")

    if method == "POST" and path == "/api/analytics":
        if os.environ.get("ENVIRONMENT") not in {"dev", "prod"}:
            return response(404, {"message": "Not found"})
        try:
            record_analytics_event(event)
            return response(202, {"accepted": True})
        except ValueError as error:
            return response(400, {"message": str(error)})
        except Exception:
            return response(503, {"message": "Analytics is temporarily unavailable"})

    if method == "GET" and path == "/api/win-totals":
        return response(200, get_win_totals())

    if method == "GET" and path == "/api/prediction-window":
        return response(200, prediction_window())

    if method == "GET" and path == "/api/leaderboard":
        return response(200, get_leaderboard())

    public_bracket_match = re.fullmatch(
        r"/api/leaderboard/(.+)/bracket", path or ""
    )
    if public_bracket_match:
        if method != "GET":
            return response(404, {"message": "Not found"})
        bracket = get_public_bracket(unquote(public_bracket_match.group(1)))
        if not bracket:
            return response(404, {"message": "Bracket not found"})
        return response(200, bracket)

    group_leaderboard_match = re.fullmatch(
        r"/api/groups/([0-9a-f-]{36})/leaderboard", path or ""
    )
    group_invite_match = re.fullmatch(
        r"/api/groups/([0-9a-f-]{36})/invite", path or ""
    )
    group_members_match = re.fullmatch(
        r"/api/groups/([0-9a-f-]{36})/members", path or ""
    )
    group_remove_match = re.fullmatch(r"/api/groups/([0-9a-f-]{36})/members/([^/]{1,128})", path or "")
    group_membership_match = re.fullmatch(
        r"/api/groups/([0-9a-f-]{36})/membership", path or ""
    )
    group_commissioner_match = re.fullmatch(r"/api/groups/([0-9a-f-]{36})/commissioner", path or "")
    group_delete_match = re.fullmatch(r"/api/groups/([0-9a-f-]{36})", path or "")
    if path not in (
        "/api/prediction",
        "/api/profile",
        "/api/groups",
        "/api/groups/join",
        "/api/groups/join-invite",
    ) and not any(
        (
            group_leaderboard_match,
            group_invite_match,
            group_members_match,
            group_remove_match,
            group_membership_match,
            group_commissioner_match,
            group_delete_match,
        )
    ):
        return response(404, {"message": "Not found"})

    user_id = authenticated_user_id(event)
    if not user_id:
        return response(401, {"message": "Authentication required"})

    if path == "/api/groups":
        if method == "GET":
            return response(200, list_groups(user_id))
        if method == "POST":
            try:
                return response(201, create_group(user_id, event))
            except ValueError as error:
                return response(400, {"message": str(error)})
        return response(404, {"message": "Not found"})

    if path == "/api/groups/join":
        if method == "POST":
            try:
                return response(200, join_group(user_id, event))
            except ValueError as error:
                return response(400, {"message": str(error)})
            except PermissionError as error:
                return response(403, {"message": str(error)})
        return response(404, {"message": "Not found"})

    if path == "/api/groups/join-invite":
        if method == "POST":
            try:
                return response(200, join_group_by_invite(user_id, event))
            except ValueError as error:
                return response(400, {"message": str(error)})
            except PermissionError as error:
                return response(403, {"message": str(error)})
        return response(404, {"message": "Not found"})

    if group_remove_match:
        if method != "DELETE":
            return response(404, {"message": "Not found"})
        try:
            return response(200, remove_group_member(group_remove_match.group(1), user_id,
                                                     unquote(group_remove_match.group(2))))
        except ValueError as error:
            return response(400, {"message": str(error)})
        except PermissionError as error:
            return response(403, {"message": str(error)})

    if group_delete_match:
        if method == "PATCH":
            try:
                return response(200, update_group_settings(group_delete_match.group(1), user_id, event))
            except ValueError as error:
                return response(400 if str(error) != "Group not found" else 404, {"message": str(error)})
            except PermissionError as error:
                return response(403, {"message": str(error)})
        if method != "DELETE":
            return response(404, {"message": "Not found"})
        try:
            delete_group(group_delete_match.group(1), user_id)
            return response(200, {"deleted": True})
        except ValueError as error:
            return response(404, {"message": str(error)})
        except PermissionError as error:
            return response(403, {"message": str(error)})

    if group_members_match:
        if method != "GET":
            return response(404, {"message": "Not found"})
        try:
            return response(
                200,
                list_group_members(group_members_match.group(1), user_id),
            )
        except PermissionError as error:
            return response(403, {"message": str(error)})

    if group_commissioner_match:
        if method != "POST":
            return response(404, {"message": "Not found"})
        try:
            return response(200, transfer_group_commissioner(group_commissioner_match.group(1), user_id, event))
        except ValueError as error:
            return response(400, {"message": str(error)})
        except PermissionError as error:
            return response(403, {"message": str(error)})

    if group_membership_match:
        if method != "DELETE":
            return response(404, {"message": "Not found"})
        try:
            return response(
                200,
                leave_group(group_membership_match.group(1), user_id, event),
            )
        except ValueError as error:
            return response(400, {"message": str(error)})
        except PermissionError as error:
            return response(403, {"message": str(error)})

    if group_invite_match:
        if method not in ("GET", "POST"):
            return response(404, {"message": "Not found"})
        try:
            if method != "GET":
                return response(200, change_group_invite(group_invite_match.group(1), user_id))
            return response(
                200,
                get_group_invite(group_invite_match.group(1), user_id),
            )
        except PermissionError as error:
            return response(403, {"message": str(error)})
        except ValueError as error:
            return response(404, {"message": str(error)})

    if group_leaderboard_match:
        if method != "GET":
            return response(404, {"message": "Not found"})
        try:
            return response(
                200,
                get_group_leaderboard(group_leaderboard_match.group(1), user_id),
            )
        except PermissionError as error:
            return response(403, {"message": str(error)})

    if path == "/api/profile":
        if method == "GET":
            profile = get_profile(user_id)
            if not profile:
                return response(404, {"message": "Leaderboard name not found"})
            return response(200, public_profile(profile))

        if method == "PUT":
            try:
                return response(200, public_profile(put_profile(user_id, event)))
            except ValueError as error:
                return response(400, {"message": str(error)})

        if method == "DELETE":
            try:
                delete_group_memberships(user_id)
                table = predictions_table()
                for prediction in scan_all(table):
                    if prediction.get("profileKey") == user_id or prediction.get("ownerId") == user_id:
                        table.delete_item(Key={"profileKey": prediction["profileKey"]})
                delete_profile(user_id)
                return response(200, {"deleted": True})
            except ValueError as error:
                return response(409, {"message": str(error)})

        return response(404, {"message": "Not found"})

    if method == "GET":
        prediction = get_prediction(user_id)
        if not prediction:
            return response(404, {"message": "Prediction not found"})
        return response(200, {**prediction, "score": score_prediction(prediction)})

    if method == "PUT":
        try:
            window = prediction_window()
            if window["locked"]:
                return response(
                    423,
                    {
                        **window,
                        "message": (
                            "Brackets locked at the start of the regular season "
                            "and can no longer be created or changed."
                        ),
                    },
                )
            if not get_profile(user_id):
                raise ValueError("Choose a leaderboard name before saving a prediction")
            prediction = put_prediction(user_id, event)
            return response(200, {**prediction, "score": score_prediction(prediction)})
        except ValueError as error:
            return response(400, {"message": str(error)})

    if method == "DELETE":
        delete_prediction(user_id)
        return response(200, {"deleted": True})

    return response(404, {"message": "Not found"})


def load_nba_results():
    # Numeric namespace preserves the existing DynamoDB key schema and NFL rows.
    if os.environ.get("RESULTS_TABLE"):
        item = results_table().get_item(Key={"season": 100000 + NBA["season"]}, ConsistentRead=True).get("Item")
        if item:
            return {**item, "season": NBA["season"]}
    return {"season": NBA["season"], "status": "Preseason — scoring has not started",
            "updatedAt": None, "playoffTeams": {}, "seeds": {}, "divisionWinners": {},
            "roundWinners": {}}


def parse_nba_win_totals(html):
    if "2026-27" not in html and "2026–27" not in html:
        raise ValueError("NBA win-total source is for a different season")
    totals = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        cells = [unescape(re.sub(r"<[^>]+>", "", cell)).strip()
                 for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.S | re.I)]
        if len(cells) >= 2 and cells[0] in NBA["totals"]:
            total = float(cells[1])
            if not 0 < total < 82:
                raise ValueError("NBA win total is out of range")
            totals[cells[0]] = total
    if set(totals) != set(NBA["totals"]):
        raise ValueError("Incomplete NBA win-total source")
    return totals


def get_nba_win_totals():
    key = f"nba#{NBA['season']}"
    base = {"apiVersion": API_VERSION, "sourceUrl": NBA["sourceUrl"]}
    cached = None
    try:
        cached = cache_table().get_item(Key={"cacheKey": key}).get("Item")
        if cached and set(cached.get("totals", {})) != set(NBA["totals"]):
            cached = None
        if cached and time.time() - int(cached["updatedAt"]) < CACHE_TTL_SECONDS:
            return {**base, **cached, "status": "cached"}
        request = Request(NBA["sourceUrl"], headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=12) as result:
            totals = parse_nba_win_totals(result.read().decode("utf-8"))
        payload = {"cacheKey": key, "totals": {team: Decimal(str(value)) for team, value in totals.items()},
                   "source": "BetMGM season win totals", "updatedAt": int(time.time())}
        cache_table().put_item(Item=payload)
        return {**base, **payload, "status": "live"}
    except Exception:
        if cached:
            return {**base, **cached, "status": "cached"}
        return {**base, "totals": NBA["totals"], "source": NBA["source"], "status": "fallback", "updatedAt": None}
