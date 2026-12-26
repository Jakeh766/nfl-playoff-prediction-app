"""Build joint season outcomes in the scheduled worker. No player data or bets."""
import json
import logging
import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import nba_results_updater as nba
import results_updater as nfl
from forecast import frozen, pack, result_key
from forecast_ratings import Ratings, coefficients, regular_probability
from forecast_standings import Standings

SAMPLES = 10_000
POLICY = json.loads(Path(__file__).with_name("forecast_policy.json").read_text("utf-8"))
FUTURES = "https://sports.core.api.espn.com/v2/sports/{}/leagues/{}/seasons/{}/futures?limit=100"


def implied(value):
    try:
        line = float(value)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(line) or abs(line) < 100:
        return None
    return 100 / (100 + line) if line > 0 else -line / (100 - line)


def home_probability(game):
    for provider in game.get("odds") or []:
        prices = []
        for side in ("home", "away"):
            value = provider.get("moneyline", {}).get(side, {}).get("close", {}).get("odds")
            prices.append(implied(value or provider.get(side + "TeamOdds", {}).get("moneyLine")))
        if all(prices):
            return prices[0] / sum(prices)
    return None


def markets(payload, team_ids):
    """Only mutually exclusive outright markets, never single-sided yes prices."""
    for item in payload.get("items", []):
        name = item.get("displayName", "")
        if name in ("Super Bowl Winner", "NBA Championship Winner"):
            category = "title"
        elif name in ("AFC Champion", "NFC Champion", "Eastern Conference Winner", "Western Conference Winner"):
            category = "conference"
        elif re.fullmatch(r"[AN]FC (North|South|East|West) Division Winner", name):
            category = "division"
        else:
            continue
        for provider in item.get("futures", []):
            prices = {}
            books = provider.get("books", [])
            for book in books:
                ref = book.get("team", {}).get("$ref", "").split("?")[0]
                team = team_ids.get(ref.split("/")[-1])
                price = implied(book.get("value"))
                if team and price:
                    prices[team] = price
            total = sum(prices.values())
            if len(prices) == len(books) and len(prices) > 1 and 0.97 <= total <= 1.8:
                yield category, {t: p / total for t, p in prices.items()}
                break


@dataclass
class Schedule:
    ratings: Ratings
    wins: Counter = field(default_factory=Counter)
    played: Counter = field(default_factory=Counter)
    remaining: list = field(default_factory=list)
    post: dict = field(default_factory=dict)
    play_in: dict = field(default_factory=dict)
    ids: dict = field(default_factory=dict)
    completed: list = field(default_factory=list)

    def record(self, home, away, difference, regular=True):
        self.ratings.record_game(home, away, difference)
        if regular:
            self.completed.append((home, away, difference))
            self.played.update((home, away))
            self.wins[home] += 1 if difference > 0 else .5 if difference == 0 else 0
            self.wins[away] += 1 if difference < 0 else .5 if difference == 0 else 0


def schedule_inputs(events, sport):
    config = frozen(sport)
    normalize = nba.team_name if sport == "nba" else nfl.normalize_team
    inputs = Schedule(Ratings(sport, config["totals"]))
    seen = set()
    phases = (2, 3, 5) if sport == "nba" else (2, 3)
    today = datetime.now(timezone.utc).date()
    for event in sorted(events, key=lambda e: e.get("date", "")):
        season = event.get("season", {})
        regular = season.get("type") == 2
        if season.get("year") != config["season"] or season.get("type") not in phases:
            continue
        if event["id"] in seen:
            continue
        seen.add(event["id"])
        game = event["competitions"][0]
        if game.get("type", {}).get("abbreviation") == "ALLSTAR":
            continue
        if sport == "nba" and (game.get("type", {}).get("abbreviation") == "CC" or
                               "cup championship" in str(game.get("notes", "")).lower()):
            continue  # The Cup final is an extra game outside the regular standings.
        sides = {side["homeAway"]: side for side in game["competitors"]}
        try:
            home, away = [normalize(sides[s]["team"]["displayName"]) for s in ("home", "away")]
        except (KeyError, ValueError):
            if regular:
                raise
            continue  # Future playoff placeholders
        for team, side in ((home, "home"), (away, "away")):
            inputs.ids[str(sides[side]["team"]["id"])] = team
        status = game["status"]["type"]
        if status.get("completed"):
            difference = int(sides["home"]["score"]) - int(sides["away"]["score"])
            inputs.record(home, away, difference, regular)
            if sport == "nba" and season["type"] == 5:
                inputs.play_in[frozenset((home, away))] = home if difference > 0 else away
        elif regular:
            days = (datetime.fromisoformat(event["date"]).date() - today).days
            inputs.remaining.append((home, away, home_probability(game), bool(game.get("neutralSite")), days))
        elif status.get("state") == "pre":
            probability = home_probability(game)
            if probability:
                inputs.post.setdefault(frozenset((home, away)), (home, probability))
    scheduled = inputs.played.copy()
    for h, a, _, _, _ in inputs.remaining:
        scheduled.update((h, a))
    games = 82 if sport == "nba" else 17
    if any(abs(scheduled[t] - games) > (2 if sport == "nba" else 0) for t in config["totals"]):
        raise ValueError("Incomplete regular-season schedule")
    return inputs


def record_predictor(sport, totals, schedule):
    """Original preseason and win-record model, also used in the point comparison."""
    length, prior = (17, 6) if sport == "nfl" else (82, 24)
    odds = {}
    for team, total in totals.items():
        rate = (schedule.wins[team] + prior * total / length) / (schedule.played[team] + prior)
        odds[team] = rate / (1 - rate)

    def chance(a, b, home=True):
        adjusted = odds[a] * (1.22 if home else 1)
        return adjusted / (adjusted + odds[b])

    return chance


def probability_range(p, step):
    """Five log-odds adjustments for a difference of -2 to +2 strength levels."""
    return tuple(p / (p + (1 - p) * math.exp(-i * step)) for i in range(-2, 3))


def simulate(sport, results, inputs, count=SAMPLES, *, chance=None, distant=None, season=None,
             improved=True, seed_suffix=""):
    basketball = sport == "nba"
    conferences = nba.CONFIG["teams"] if basketball else {
        c: [t for t, (conf, _) in nfl.TEAM_INFO.items() if c == conf] for c in ("AFC", "NFC")}
    rng = random.Random(f"{sport}-{season or frozen(sport)['season']}{seed_suffix}")
    chance = chance or inputs.ratings.predictor(coefficients(sport))
    distant = distant or inputs.ratings.predictor(coefficients(sport, "eight_weeks"))
    fixtures = [(a, b, p if p is not None else regular_probability(chance, distant, a, b, neutral, days))
                for a, b, p, neutral, days in inputs.remaining]
    standings = Standings(inputs, conferences, nfl.TEAM_INFO, basketball) if improved else None
    step = .18 if basketball else .25
    if improved:
        # One strength shock per team per draw, shared by its unpriced games.
        # Quoted games keep their market probability at every level.
        variable = [(a, b, probability_range(p, step) if fixture[2] is None else (p,) * 5)
                    for (a, b, p), fixture in zip(fixtures, inputs.remaining)]
        teams_in_draw = list(standings.conf)
        ranges = {}

    def adjusted(a, b, home=True):
        if not improved:
            return chance(a, b, home)
        key = (a, b, home)
        if key not in ranges:
            ranges[key] = probability_range(chance(a, b, home), step)
        return ranges[key][2 + levels[a] - levels[b]]
    known = results.get("roundWinners", {})
    clinched = [set(known.get(k, [])) for k in ("wildCard", "divisional")]
    clinched.extend([set(known.get("conferenceChampions", {}).values()), {known.get("superBowlChampion")}])
    series = defaultdict(Counter)
    for game in results.get("processedGames", {}).values():
        if basketball and game.get("winner"):
            series[frozenset(game["teams"])][game["winner"]] += 1

    def play(a, b, stage):
        if stage >= 0:
            for team in (a, b):
                if team in clinched[stage]:
                    return team
        pair = frozenset((a, b))
        if stage < 0 and pair in inputs.play_in:
            return inputs.play_in[pair]
        line = inputs.post.get(pair)
        target = 4 if basketball and stage >= 0 else 1
        scores = series.get(pair, {})
        x, y = scores.get(a, 0), scores.get(b, 0)
        while max(x, y) < target:
            if line:
                p = line[1] if line[0] == a else 1 - line[1]
                line = None  # A game line only applies to the next game of a series.
            elif target == 4 and x + y in (2, 3, 5):
                p = 1 - adjusted(b, a)
            else:
                p = adjusted(a, b, basketball or stage != 3)
            if rng.random() < p:
                x += 1
            else:
                y += 1
        return a if x > y else b

    markers = results.get("qualification", {})

    def field(conf, ranked):
        size = 8 if basketball else 7
        locked = list(results.get("seeds", {}).get(conf, []))[:size]
        locked.extend([""] * (size - len(locked)))
        if all(locked):
            return locked
        if basketball:
            a, b, c, d = results.get("playIn", {}).get(conf, ranked[6:10])
            seven = locked[6] or play(a, b, -1)
            loser = b if seven == a else a
            if locked[7] and locked[7] == seven:
                seven = b if seven == a else a
            eight = locked[7] or play(loser, play(c, d, -1), -1)
            if all(locked[:6]) and conf in results.get("playIn", {}):
                return locked[:6] + [seven, eight]
            order = ranked[:6] + [seven, eight] + ranked[6:]
            groups = [(range(8), list(dict.fromkeys(order)))]
        else:
            ranked = [t for t in ranked if markers.get(t) != "e"]
            divisions = dict(results.get("divisionWinners", {}).get(conf, {}))
            for team in locked[:4] + ranked:
                if team and markers.get(team) != "y" and team not in locked[4:]:
                    divisions.setdefault(nfl.TEAM_INFO[team][1], team)
            leaders = set(divisions.values())
            groups = [(range(4), [t for t in ranked if t in leaders]),
                      (range(4, 7), [t for t in ranked if t not in leaders])]
        guaranteed = set(results.get("playoffTeams", {}).get(conf, []))
        for slots, order in groups:
            choices = [t for t in order if t not in locked]
            n = sum(not locked[i] for i in slots)
            selected = set(sorted(choices, key=lambda t: t not in guaranteed)[:n])
            fill = iter(t for t in choices if t in selected)
            for i in slots:
                if not locked[i]:
                    locked[i] = next(fill)
        return locked

    for _ in range(count):
        final = inputs.wins.copy()
        if improved:
            levels = {t: (-1, 0, 0, 1)[rng.getrandbits(2)] for t in teams_in_draw}
            for i, (a, b, probs) in enumerate(variable, standings.start):
                winner = a if rng.random() < probs[2 + levels[a] - levels[b]] else b
                final[winner] += 1
                standings.winners[i] = winner
        else:
            for a, b, p in fixtures:
                final[a if rng.random() < p else b] += 1
        outcome, finalists = [], []
        for conf, teams in conferences.items():
            if improved and standings.winners:
                ranked = standings.ranked(conf, teams, final, rng, results)
            else:
                ranked = sorted(teams, key=lambda t: (final[t], rng.random()), reverse=True)
            seeds = field(conf, ranked)
            pairs = [(0, 7), (3, 4), (1, 6), (2, 5)] if basketball else [(1, 6), (2, 5), (3, 4)]
            first = [play(seeds[i], seeds[j], 0) for i, j in pairs]
            if basketball:
                pairs = [first[:2], first[2:]]
            else:
                ordered = sorted(first, key=seeds.index)
                pairs = [[seeds[0], ordered[2]], ordered[:2]]
            second = [play(*sorted(pair, key=seeds.index), 1) for pair in pairs]
            winner = play(*sorted(second, key=seeds.index), 2)
            finalists.append(winner)
            outcome.extend(seeds + first + second + [winner])
        if basketball:
            finalists.sort(key=final.__getitem__, reverse=True)
        yield outcome + [play(*finalists, 3)]


def point_model(sport, results):
    size = 8 if sport == "nba" else 7
    conferences = ("East", "West") if sport == "nba" else ("AFC", "NFC")
    locked = all(len(seeds := results.get("seeds", {}).get(c, [])) == size and all(seeds)
                 for c in conferences)
    return POLICY[sport]["playoffs" if locked else "middle"]


def point_draws(sport, results, inputs, model, count=SAMPLES):
    """Allocate complete draws to each model before pricing and scoring the pool."""
    if model == "previous":
        yield from simulate(sport, results, inputs, count, improved=False)
        return
    fitted = round(count * int(model) / 100)
    if fitted < count:
        record = record_predictor(sport, frozen(sport)["totals"], inputs)
        yield from simulate(sport, results, inputs, count - fitted, chance=record, distant=record,
                            seed_suffix="-record")
    if fitted:
        yield from simulate(sport, results, inputs, fitted)


def refresh(sport, schedule, table):
    config = frozen(sport)
    key = config["season"] + (100000 if sport == "nba" else 0)
    results = table.get_item(Key={"season": key}, ConsistentRead=True).get("Item", {})
    if results.get("roundWinners", {}).get("superBowlChampion"):
        return
    inputs = schedule_inputs(schedule()["events"], sport)
    path = "basketball" if sport == "nba" else "football"
    try:
        data = nfl.fetch_json(FUTURES.format(path, sport, config["season"]))
        outright = list(markets(data, inputs.ids))
    except Exception:
        logging.warning("%s futures unavailable, using schedule only", sport)
        outright = []
    model = point_model(sport, results)
    snapshot = pack(sport, point_draws(sport, results, inputs, model), outright)
    if inputs.play_in:
        snapshot["playInResults"] = [[*sorted(pair), winner] for pair, winner in inputs.play_in.items()]
    snapshot.update(season=key + 200000, settled=result_key(results), model=f"points-v1-{model}",
                    updatedAt=datetime.now(timezone.utc).isoformat(),
                    lines=sum(bool(p) for _, _, p, _, _ in inputs.remaining) + len(inputs.post))
    table.put_item(Item=snapshot)
    try:
        from forecast_tracking import capture
        capture(table, sport, snapshot)
    except Exception:
        logging.exception("%s weekly forecast capture failed", sport)
