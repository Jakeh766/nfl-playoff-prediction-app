"""Cached scenario scoring shared by the public and private standings."""
import json
import zlib
from array import array
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from struct import pack as floats, unpack


@lru_cache(maxsize=2)
def frozen(sport):
    file = "nba_season.json" if sport == "nba" else "scoring_odds.json"
    return json.loads(Path(__file__).with_name(file).read_text(encoding="utf-8"))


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


def awards(prediction, results, exact, first):
    """Each pick, its points and whether official results still permit it."""
    rounds = results.get("roundWinners", {})
    markers = results.get("qualification", {})
    known = [set(rounds.get(k, [])) for k in ("wildCard", "divisional")]
    eliminated = [set(), set()]
    for game in results.get("processedGames", {}).values():
        if game.get("round") in ("wildCard", "divisional"):
            i = int(game["round"] == "divisional")
            if known[i].intersection(game["teams"]):
                eliminated[i].update(set(game["teams"]) - known[i])
    for conf, teams in prediction.get("seeds", {}).items():
        actual = results.get("seeds", {}).get(conf, [])
        field = set(actual) | set(results.get("playoffTeams", {}).get(conf, []))
        field.discard("")
        field.discard(None)
        leaders = results.get("divisionWinners", {}).get(conf, {})

        def eligible(t):
            play_in = results.get("playIn", {}).get(conf)
            return t in field or (markers.get(t) != "e" and len(field) < len(exact) and (not play_in or t in play_in))

        for i, team in enumerate(teams[:len(exact)]):
            yield "field", team, 5, eligible(team)
            same = i < len(actual) and actual[i] == team
            vacant = (i >= len(actual) or not actual[i]) and team not in actual
            if (i >= 4 and team in leaders.values()) or (i < 4 and markers.get(team) == "y"):
                vacant = False
            yield i, team, exact[i], same or (vacant and eligible(team))
        for division, team in prediction.get("divisionWinners", {}).get(conf, {}).items():
            yield "division", team, 5, eligible(team) and markers.get(team) != "y" and leaders.get(division, team) == team
        picks = prediction.get("picks", {}).get(conf, {})
        champion = rounds.get("conferenceChampions", {}).get(conf)
        bye = actual[0] if len(exact) == 7 and actual else None

        def alive(team, stage):
            if not eligible(team) or (stage == 0 and team == bye):
                return False
            for i, limit in enumerate((2 * len(first), 4)):
                if i > stage or (i == 0 and team == bye):
                    continue
                if team in eliminated[i] or (len(known[i]) == limit and team not in known[i]):
                    return False
            return stage < 2 or not champion or team == champion

        for game in first:
            t = picks.get(game)
            yield "first", t, 5, alive(t, 0)
        for game in ("div-1", "div-2"):
            t = picks.get(game)
            yield "second", t, 10, alive(t, 1)
        t = picks.get("conf")
        yield "conference", t, 20, alive(t, 2)
        if t and t == prediction.get("picks", {}).get("superBowl"):
            yield "title", t, 40, alive(t, 2) and (rounds.get("superBowlChampion") or t) == t


def point_values(choices, sport, mode, totals):
    """Represent awards in cents for both live and replay scoring."""
    for slot, team, base, possible in choices:
        if not team:
            continue
        multiplier = 100
        if mode == "vegas":
            multiplier = round(100 + ((41 - totals[team]) * 2 if sport == "nba" else (8.5 - totals[team]) * 10))
        yield (slot, team), base * multiplier, possible


def expected_points(values, odds):
    return round(sum(odds.get(key, 0) * cents for key, cents, _ in values) / 100, 2)


def attach(table, sport, results, entries, predictions, exact, first, group):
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
    if not item or item.get("settled") != result_key(results):
        return None
    age = datetime.now(timezone.utc) - datetime.fromisoformat(item["updatedAt"])
    if not 0 <= age.total_seconds() < 86400:
        return None
    weights, hits, odds = index_samples(sport, int(item["count"]), bytes(item["samples"]), bytes(item["weights"]))
    totals = frozen(sport)["totals"]
    estimates, standings = [], []
    for entry, prediction in zip(entries, predictions):
        choices = list(awards(prediction, results, exact, first))
        for mode, score in entry["scores"].items():
            values = list(point_values(choices, sport, mode, totals))
            ceiling = sum(cents for _, cents, possible in values if possible)
            if group:
                points = [0] * len(weights)
                for key, cents, _ in values:
                    slot = key[0]
                    # Pack total then field points to preserve the official tiebreak in cents.
                    field = isinstance(slot, int) or slot in ("field", "division")
                    value = cents * (100001 if field else 100000)
                    for i in hits.get(key, ()):
                        points[i] += value
            estimate = {"projected": expected_points(values, odds), "ceiling": ceiling / 100}
            estimates.append((score, estimate))
            if group:
                standings.append(array("Q", points))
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
