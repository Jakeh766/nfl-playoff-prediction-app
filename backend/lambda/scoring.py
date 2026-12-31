"""Official results and scoring rules for Classic and Upset Edge."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path

import storage
from league import NBA, SPORT, conferences, first_round_games

RESULTS_PATH = Path(__file__).with_name("season_results.json")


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


def exact_seed_values(sport=None):
    return NBA_EXACT_SEED_POINTS if (sport or SPORT.get()) == "nba" else EXACT_SEED_POINTS


def scoring_rules(sport=None):
    if (sport or SPORT.get()) != "nba":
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


def load_season_results() -> dict:
    if SPORT.get() == "nba":
        return load_nba_results()
    if os.environ.get("RESULTS_TABLE"):
        try:
            item = storage.results_table().get_item(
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


def load_nba_results():
    # Numeric namespace preserves the existing DynamoDB key schema and NFL rows.
    if os.environ.get("RESULTS_TABLE"):
        item = storage.results_table().get_item(Key={"season": 100000 + NBA["season"]}, ConsistentRead=True).get("Item")
        if item:
            return {**item, "season": NBA["season"]}
    return {"season": NBA["season"], "status": "Preseason — scoring has not started",
            "updatedAt": None, "playoffTeams": {}, "seeds": {}, "divisionWinners": {},
            "roundWinners": {}}


@lru_cache(maxsize=2)
def frozen_odds(sport):
    if sport == "nba":
        return NBA
    return json.loads(Path(__file__).with_name("scoring_odds.json").read_text(encoding="utf-8"))


def settled_picks(prediction: dict, results: dict, rules: dict) -> Iterator[tuple[str, str, bool, int]]:
    """Yield category, team, hit and base points for each settled scoring opportunity."""
    predicted_seeds = prediction.get("seeds", {})
    actual_seeds = results.get("seeds", {})
    predicted_field = {team for conf in conferences() for team in predicted_seeds.get(conf, [])}
    # A team can clinch a berth before its exact seed is known.
    actual_field = {
        team
        for conf in conferences()
        for source in (results.get("playoffTeams", {}), actual_seeds)
        for team in source.get(conf, [])
        if team
    }
    for team in actual_field:
        yield "playoffField", team, team in predicted_field, rules["playoffField"]["points"]

    for conf in conferences():
        seeds = predicted_seeds.get(conf, [])
        for index, (team, base) in enumerate(zip(actual_seeds.get(conf, []), exact_seed_values())):
            if team:
                yield "exactSeeds", team, index < len(seeds) and seeds[index] == team, base

        divisions = prediction.get("divisionWinners", {}).get(conf, {})
        for division, team in results.get("divisionWinners", {}).get(conf, {}).items():
            if team:
                hit = divisions.get(division) == team
                yield "divisionWinners", team, hit, rules["divisionWinners"]["points"]

    # A correct team earns credit even if its opponent or earlier results differ.
    picks = prediction.get("picks", {})
    winners = results.get("roundWinners", {})
    for category, games in (("wildCard", first_round_games()), ("divisional", ("div-1", "div-2"))):
        selected = {picks.get(conf, {}).get(game) for conf in conferences() for game in games}
        for team in set(filter(None, winners.get(category, []))):
            yield category, team, team in selected, rules[category]["points"]

    for conf in conferences():
        team = winners.get("conferenceChampions", {}).get(conf)
        if team:
            hit = picks.get(conf, {}).get("conf") == team
            yield "conferenceChampions", team, hit, rules["conferenceChampions"]["points"]
    team = winners.get("superBowlChampion")
    if team:
        hit = picks.get("superBowl") == team
        yield "superBowlChampion", team, hit, rules["superBowlChampion"]["points"]


def upset_edge_points(sport: str, team: str, base: int, totals: dict) -> Decimal:
    """Round each award before summing it, using the frozen preseason market."""
    if team not in totals:
        raise ValueError(f"Missing frozen Vegas win total for {team}")
    if sport == "nba":
        midpoint, rate = Decimal("41"), Decimal("0.02")
    else:
        midpoint, rate = Decimal("8.5"), Decimal("0.10")
    multiplier = 1 + rate * (midpoint - Decimal(str(totals[team])))
    return (base * multiplier).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def score_prediction(prediction: dict, results: dict | None = None, scoring_option: str = "classic") -> dict:
    results = results or load_season_results()
    snapshot = None
    if scoring_option == "vegas":
        snapshot = frozen_odds(SPORT.get())
        if snapshot["season"] != results.get("season"):
            raise ValueError("Upset Edge scoring needs a market snapshot for this season")
    elif scoring_option != "classic":
        raise ValueError("Unknown scoring option")

    rules = scoring_rules()
    breakdown = {
        key: {
            "label": rule["label"],
            "hits": 0,
            "settled": 0,
            "points": 0,
            "possible": 0,
            "maximum": rule["maximum"],
        }
        for key, rule in rules.items()
    }
    for category, team, hit, base in settled_picks(prediction, results, rules):
        points = upset_edge_points(SPORT.get(), team, base, snapshot["totals"]) if snapshot else base
        item = breakdown[category]
        item["settled"] += 1
        item["possible"] += points
        if hit:
            item["hits"] += 1
            item["points"] += points

    regular_season = sum(breakdown[key]["points"] for key in (
        "playoffField", "divisionWinners", "exactSeeds",
    ))
    playoffs = sum(breakdown[key]["points"] for key in (
        "wildCard", "divisional", "conferenceChampions", "superBowlChampion",
    ))
    score = {
        "season": results.get("season"),
        "status": results.get("status", "Results unavailable"),
        "updatedAt": results.get("updatedAt"),
        "breakdown": breakdown,
        "regularSeason": regular_season,
        "playoffs": playoffs,
        "total": regular_season + playoffs,
        "possible": sum(item["possible"] for item in breakdown.values()),
        "maximum": maximum_score(),
    }
    if snapshot:
        # Convert to JSON numbers only after all decimal sums are complete.
        score.update(scoringOption="vegas", oddsSource=snapshot["source"],
                     classicMaximum=score["maximum"], maximum=None)
        for key in ("regularSeason", "playoffs", "total", "possible"):
            score[key] = float(score[key])
        for item in breakdown.values():
            item.update(classicMaximum=item["maximum"], maximum=None)
            item["points"] = float(item["points"])
            item["possible"] = float(item["possible"])
    return score
