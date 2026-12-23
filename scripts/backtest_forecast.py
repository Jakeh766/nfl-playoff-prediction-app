"""Rolling, season-held-out evaluation. Run forecast_history.py first."""
import argparse
import json
import sys
import types
from collections import Counter
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path
from typing import NamedTuple

from forecast_history import CACHE, months

LAMBDA = Path(__file__).resolve().parents[1] / "backend" / "lambda"
sys.path.insert(0, str(LAMBDA))
# Import only the pure simulation and team normalization paths. No AWS client.
sys.modules.setdefault("boto3", types.SimpleNamespace())
from forecast_model import Ratings, Schedule, SAMPLES, frozen, nba, nfl, simulate
from forecast_ratings import logistic


class Game(NamedTuple):
    day: str
    home: str
    away: str
    diff: int
    neutral: bool
    phase: int


def history(sport, year):
    def read(key):
        return json.loads((CACHE / f"{sport}-{key}.json").read_text("utf-8"))

    normalize = nba.team_name if sport == "nba" else nfl.normalize_team
    totals = {normalize(name): value for name, value in read(year).items()}
    if set(totals) != set(frozen(sport)["totals"]):
        raise ValueError(f"Missing preseason totals for {sport} {year}")
    events = {key: row for month in months(sport, year) for key, row in read(month).items()}
    games = []
    for season, phase, date, home, away, diff, neutral, kind, _ in events.values():
        if season != year or kind in ("ALLSTAR", "CC") or {home, away} == {"USA", "World"}:
            continue
        # Group the full US game day, including late games on the next UTC date.
        day = (datetime.fromisoformat(date) - timedelta(hours=10)).date().isoformat()
        games.append(Game(day, normalize(home), normalize(away), diff, neutral, phase))
    counts = Counter(g.phase for g in games)
    expected = ({2020: 1059, 2021: 1080}.get(year, 1230) if sport == "nba"
                else 256 if year < 2021 else 271 if year == 2022 else 272)
    if counts[2] != expected:
        raise ValueError(f"Bad regular season count for {sport} {year}: {counts}")
    if year >= (2022 if sport == "nba" else 2021):
        if (sport == "nba" and counts[5] != 6) or (sport == "nfl" and counts[3] != 13):
            raise ValueError(f"Incomplete playoffs for {sport} {year}: {counts}")
        if sport == "nba":
            series = {}
            for g in games:
                if g.phase == 3:
                    wins = series.setdefault(frozenset((g.home, g.away)), Counter())
                    wins[g.home if g.diff > 0 else g.away] += 1
            if len(series) != 15 or any(max(w.values()) != 4 or w.total() > 7 for w in series.values()):
                raise ValueError(f"Incomplete NBA series for {year}")
    return totals, sorted(games)


def fit(rows):
    """Ridge logistic regression with nonnegative effects and no neutral-site bias."""
    names = list(rows[0][0])
    n = len(names)
    data = [(list(features.values()), result) for features, result in rows]
    weights = [0.] * n
    ridge = 2.
    for _ in range(12):
        # Newton step. Solve the small constrained quadratic by coordinate descent.
        gradient = [-ridge * w for w in weights]
        curvature = [[ridge if i == j else 0. for j in range(n)] for i in range(n)]
        for x, y in data:
            p = logistic(sum(a * b for a, b in zip(weights, x)))
            for i, a in enumerate(x):
                gradient[i] += a * (y - p)
                scaled = a * p * (1 - p)
                for j, b in enumerate(x):
                    curvature[i][j] += scaled * b
        delta = [0.] * n
        for _ in range(60):
            for i, row in enumerate(curvature):
                error = gradient[i] - sum(a * b for a, b in zip(row, delta))
                delta[i] = max(-weights[i], delta[i] + error / row[i])
        weights = [w + d for w, d in zip(weights, delta)]
        if max(map(abs, delta)) < 1e-7:
            break
    return dict(zip(names, (round(w, 8) for w in weights)))


def old_model(sport, totals, schedule):
    length, prior = (17, 6) if sport == "nfl" else (82, 24)
    odds = {}
    for team, total in totals.items():
        rate = (schedule.wins[team] + prior * total / length) / (schedule.played[team] + prior)
        odds[team] = rate / (1 - rate)

    def chance(a, b, home=True):
        adjusted = odds[a] * (1.22 if home else 1)
        return adjusted / (adjusted + odds[b])

    return chance


def new_schedule(sport, year, totals):
    length = (72 if year == 2021 else 82) if sport == "nba" else (16 if year < 2021 else 17)
    return Schedule(Ratings(sport, totals, length))


def replay(sport, year, totals, games, weights):
    schedule = new_schedule(sport, year, totals)
    training, predictions = [], []
    for day, fixtures in groupby(games, lambda game: game.day):
        batch = list(fixtures)
        if weights:
            baseline = old_model(sport, totals, schedule)
            predict = schedule.ratings.predictor(weights)
        for game in batch:
            _, a, b, diff, neutral, phase = game
            if not diff:
                continue  # Binary forecasts. Ties still update both teams' records.
            won = int(diff > 0)
            if phase == 2:
                training.append((schedule.ratings.matchup(a, b, neutral), won))
            if weights:
                bowl = sport == "nfl" and phase == 3 and game == games[-1]
                predictions.append((phase, won, baseline(a, b, not bowl), predict(a, b, not (neutral or bowl))))
        for g in batch:
            schedule.record(g.home, g.away, g.diff, g.phase == 2)
    return training, predictions


def eight_weeks_out(sport, year, totals, games, weights):
    """Forecast regular games with a 56-day delay on the input scores."""
    schedule = new_schedule(sport, year, totals)
    training, predictions = [], []
    regular = [g for g in games if g.phase == 2]
    index = 0
    for day, fixtures in groupby(regular, lambda g: g.day):
        cutoff = (datetime.fromisoformat(day) - timedelta(weeks=8)).date().isoformat()
        if cutoff < regular[0].day:
            continue
        while regular[index].day < cutoff:
            g = regular[index]
            schedule.record(g.home, g.away, g.diff)
            index += 1
        if weights:
            baseline = old_model(sport, totals, schedule)
            predict = schedule.ratings.predictor(weights)
        for g in fixtures:
            if g.diff:
                training.append((schedule.ratings.matchup(g.home, g.away, g.neutral), int(g.diff > 0)))
                if weights:
                    predictions.append((2, int(g.diff > 0), baseline(g.home, g.away),
                                        predict(g.home, g.away, not g.neutral)))
    return training, predictions


def playoff_field(sport, year, totals, games, weights, far_weights):
    """Replay the exact live bracket simulator at midseason, with no live lines."""
    regular = [g for g in games if g.phase == 2]
    cutoff = regular[len(regular) // 2].day
    schedule = Schedule(Ratings(sport, totals))
    for g in regular:
        if g.day < cutoff:
            schedule.record(g.home, g.away, g.diff)
    actual = {team for g in games if g.phase == 3 for team in (g.home, g.away)}
    size = 8 if sport == "nba" else 7
    if len(actual) != 2 * size:
        raise ValueError(f"Bad field for {sport} {year}")
    scores = {"field": [], "title": []}
    champion = games[-1].home if games[-1].diff > 0 else games[-1].away
    for old in (True, False):
        chance = old_model(sport, totals, schedule) if old else schedule.ratings.predictor(weights)
        # Original formula used home advantage for every regular fixture.
        distant = chance if old else schedule.ratings.predictor(far_weights)
        schedule.remaining = [(g.home, g.away, None, g.neutral and not old,
                               (datetime.fromisoformat(g.day) - datetime.fromisoformat(cutoff)).days)
                              for g in regular if g.day >= cutoff]
        hits, titles = Counter(), Counter()
        offset = 2 * size - 1
        for row in simulate(sport, {}, schedule, chance=chance, distant=distant, season=year):
            hits.update(row[:size] + row[offset:offset + size])
            titles[row[-1]] += 1
        scores["field"].append(sum((hits[t] / SAMPLES - (t in actual)) ** 2 for t in totals) / len(totals))
        scores["title"].append(sum((titles[t] / SAMPLES - (t == champion)) ** 2 for t in totals) / len(totals))
    return scores


def metrics(rows):
    output = {"games": len(rows)}
    for i, model in enumerate(("old", "new"), 2):
        output[model] = {
            "accuracy": sum((row[i] >= .5) == row[1] for row in rows) / len(rows),
            "brier": sum((row[i] - row[1]) ** 2 for row in rows) / len(rows),
        }
    return output


def calibration(rows):
    """Group by predicted favorite probability and compare with the observed win rate."""
    buckets = {}
    for _, result, _, p in rows:
        chance = max(p, 1 - p)
        floor = int(chance * 20) * 5
        buckets.setdefault(floor, []).append((chance, (p >= .5) == result))
    return {floor: {"games": len(group), "predicted": sum(p for p, _ in group) / len(group),
                    "actual": sum(won for _, won in group) / len(group)}
            for floor, group in sorted(buckets.items())}


def evaluate(sport, include_field):
    training, far_training, predictions, delayed, fields = [], [], [], [], []
    seasons = {}
    for start in range(2016, 2026):
        year = start + (sport == "nba")
        totals, games = history(sport, year)
        weights = fit(training) if start >= 2021 else None
        far_weights = fit(far_training) if start >= 2021 else None
        examples, rows = replay(sport, year, totals, games, weights)
        far_examples, far_rows = eight_weeks_out(sport, year, totals, games, far_weights)
        training.extend(examples)
        far_training.extend(far_examples)
        if weights:
            predictions.extend(rows)
            delayed.extend(far_rows)
            report = metrics(rows)
            if include_field:
                fields.append(playoff_field(sport, year, totals, games, weights, far_weights))
                report["midseason_brier"] = fields[-1]
            seasons[year] = report
            print(sport, year, report, flush=True)
    report = {"seasons": seasons, "overall": metrics(predictions),
              "calibration": calibration(predictions), "eight_week_calibration": calibration(delayed),
              "eight_weeks": metrics(delayed),
              "regular": metrics([r for r in predictions if r[0] == 2]),
              "postseason": metrics([r for r in predictions if r[0] != 2])}
    if fields:
        for category in ("field", "title"):
            pairs = [f[category] for f in fields]
            report[category + "_brier"] = [sum(values) / len(values) for values in zip(*pairs)]
    print(sport, {k: v for k, v in report.items() if k != "seasons"}, flush=True)
    model = {"trained_through": year, "games": len(training), "weights": fit(training),
             "eight_week_games": len(far_training), "eight_weeks": fit(far_training)}
    return model, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-field", action="store_true", help="Only evaluate individual games")
    parser.add_argument("--write-model", action="store_true", help="Replace the worker's coefficients")
    args = parser.parse_args()
    models, reports = {}, {}
    for league in ("nfl", "nba"):
        models[league], reports[league] = evaluate(league, not args.skip_field)
    (CACHE / "metrics.json").write_text(json.dumps(reports, indent=2) + "\n", "utf-8")
    print(json.dumps(models, indent=2))
    if args.write_model:
        (LAMBDA / "forecast_coefficients.json").write_text(json.dumps(models, indent=2) + "\n", "utf-8")
