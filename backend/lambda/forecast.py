"""Cached scenario scoring shared by the public and private standings."""
import json
import zlib
from array import array
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from struct import pack as floats, unpack

import ceiling
import league
import scoring
from scoring import frozen_odds as frozen


def result_key(results):
    # Invalidate on an override, clinch or series update, not on a routine poll.
    facts = {k: results.get(k) or {} for k in
             ("seeds", "divisionWinners", "playoffTeams", "roundWinners", "qualification", "playIn")}
    facts["games"] = {key: game.get("winner") for key, game in results.get("processedGames", {}).items()
                      if game.get("winner")}
    return json.dumps(facts, sort_keys=True)


def categories(sport):
    n = 8 if sport == "nba" else 7
    return (list(range(n)) + ["first"] * (n - 4) + ["second", "second", "conference"]) * 2 + ["title"]


def pack(sport, outcomes, markets):
    """One byte per team per slot. Fit quoted futures to *joint* scenarios."""
    teams = {t: i for i, t in enumerate(sorted(frozen(sport)["totals"]))}
    rows = [bytes(teams[t] for t in outcome) for outcome in outcomes]
    slots = categories(sport)
    weights = [1.] * len(rows)
    used = 0
    for category, prices in markets:
        positions = [i for i, slot in enumerate(slots) if slot == category or
                     (category == "division" and slot in range(4))]
        quoted = {teams[t]: p for t, p in prices.items()}
        winners = [next((row[i] for i in positions if row[i] in quoted), None) for row in rows]
        mass = defaultdict(float)
        for winner, weight in zip(winners, weights):
            mass[winner] += weight
        covered = sum(mass[k] for k in quoted)
        if not covered:
            continue
        # Partial boards leave unlisted outcomes in play. Limit leverage of rare draws.
        factors = {k: min(4., max(.25, p * covered / mass[k])) for k, p in quoted.items() if mass[k]}
        weights = [w * factors.get(k, 1.) for k, w in zip(winners, weights)]
        used += 1
    return {"samples": zlib.compress(b"".join(rows)), "weights": floats(f"<{len(rows)}f", *weights),
            "markets": used, "count": len(rows)}


@lru_cache(maxsize=2)
def index_samples(sport, count, samples, weights):
    names = sorted(frozen(sport)["totals"])
    slots = categories(sport)
    data = zlib.decompress(samples)
    if len(data) != count * len(slots) or count < 1:
        raise ValueError("Incompatible forecast")
    weights = unpack(f"<{count}f", weights)
    total = sum(weights)
    weights = [w / total for w in weights]
    hits = defaultdict(list)
    for i in range(count):
        offset = i * len(slots)
        for slot, number in zip(slots, data[offset:offset + len(slots)]):
            team = names[number]
            hits[slot, team].append(i)
            if isinstance(slot, int):
                hits["field", team].append(i)
                if slot < 4 and sport == "nfl":
                    hits["division", team].append(i)
    odds = {key: sum(weights[i] for i in indices) for key, indices in hits.items()}
    return weights, hits, odds


def awards(prediction, sport):
    """Score each pick by team and round, even when the opponent changes."""
    rules = scoring.scoring_rules(sport)
    exact = scoring.exact_seed_values(sport)
    for conf, teams in prediction.get("seeds", {}).items():
        for i, team in enumerate(teams[:len(exact)]):
            yield "field", team, rules["playoffField"]["points"]
            yield i, team, exact[i]
        for team in prediction.get("divisionWinners", {}).get(conf, {}).values():
            yield "division", team, rules["divisionWinners"]["points"]
        picks = prediction.get("picks", {}).get(conf, {})
        for game in league.first_round_games(sport):
            yield "first", picks.get(game), rules["wildCard"]["points"]
        for game in ("div-1", "div-2"):
            yield "second", picks.get(game), rules["divisional"]["points"]
        yield "conference", picks.get("conf"), rules["conferenceChampions"]["points"]
    yield "title", prediction.get("picks", {}).get("superBowl"), rules["superBowlChampion"]["points"]


def point_values(choices, sport, mode, totals):
    """Represent awards in cents for both live and replay scoring."""
    for slot, team, base in choices:
        if not team:
            continue
        points = scoring.upset_edge_points(sport, team, base, totals) if mode == "vegas" else base
        yield (slot, team), int(points * 100)


def expected_points(values, odds):
    return round(sum(odds.get(key, 0) * cents for key, cents in values) / 100, 2)


def attach(table, sport, results, entries, predictions, group):
    """Return only aggregate estimates. Never read provider APIs on a page request."""
    finished = results.get("roundWinners", {}).get("superBowlChampion")
    if finished:
        best = max((e["total"], e["regularSeason"]) for e in entries)
        leaders = [e for e in entries if (e["total"], e["regularSeason"]) == best]
        for entry in entries:
            for score in entry["scores"].values():
                score.update(projected=score["total"], ceiling=score["total"])
                if group:
                    score["winProbability"] = round(100 / len(leaders), 2) if entry in leaders else 0
        return {"final": True}
    key = (300000 if sport == "nba" else 200000) + int(results["season"])
    item = table.get_item(Key={"season": key}).get("Item")
    current = item and item.get("settled") == result_key(results)
    if current:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(item["updatedAt"])
        current = 0 <= age.total_seconds() < 86400
    if current:
        weights, hits, odds = index_samples(sport, int(item["count"]), bytes(item["samples"]), bytes(item["weights"]))
    games = {frozenset((a, b)): winner for a, b, winner in (item or {}).get("playInResults", [])}
    config = frozen(sport)
    conferences = ("East", "West") if sport == "nba" else ("AFC", "NFC")
    exact = scoring.exact_seed_values(sport)
    provisional = not all(len(s := results.get("seeds", {}).get(c, [])) == len(exact) and all(s)
                          for c in conferences)
    estimates, standings = [], []
    for entry, prediction in zip(entries, predictions):
        choices = list(awards(prediction, sport))
        for mode, score in entry["scores"].items():
            values = list(point_values(choices, sport, mode, config["totals"]))
            maximum = ceiling.maximum(sport, prediction, results, dict(values), games, config.get("teams"))
            if maximum is not None:
                score["ceiling"] = maximum
                if provisional:
                    score["ceilingProvisional"] = True
            if not current:
                continue
            if group:
                points = [0] * len(weights)
                for key, cents in values:
                    slot = key[0]
                    # Pack total then field points to preserve the official tiebreak in cents.
                    field = isinstance(slot, int) or slot in ("field", "division")
                    value = cents * (100001 if field else 100000)
                    for i in hits.get(key, ()):
                        points[i] += value
            estimate = {"projected": expected_points(values, odds)}
            estimates.append((score, estimate))
            if group:
                standings.append(array("Q", points))
    if not current:
        return None
    if group:
        equity = [0.] * len(entries)
        for weight, scores in zip(weights, zip(*standings)):
            best = max(scores)
            share = weight / scores.count(best)
            for i, score in enumerate(scores):
                if score == best:
                    equity[i] += share
        for (_, estimate), win in zip(estimates, equity):
            estimate["winProbability"] = round(100 * win, 2)
    for score, estimate in estimates:
        score.update(estimate)
    return {k: item[k] for k in ("updatedAt", "lines", "markets", "count")}
