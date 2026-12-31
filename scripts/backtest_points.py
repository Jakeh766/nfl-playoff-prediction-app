"""Compare joint model mixtures by final bracket point error, with earlier seasons only."""
import argparse
import csv
import json
import math
import random
import statistics
from collections import Counter
from datetime import datetime
from unittest.mock import patch

from backtest_forecast import (CACHE, LAMBDA, SAMPLES, eight_weeks_out, fit, history, new_schedule,
                               nba, nfl, old_model, replay, simulate)
import forecast
import league
import predictions
import scoring

MIXES = (0, 25, 50, 75, 100)
MODES = ("classic", "vegas")
STAGES = ("middle", "playoffs")


def bracket(sport, totals, rng, index):
    """Alternate between favorite-heavy and more upset-prone preseason brackets."""
    basketball = sport == "nba"
    scale = (3 if basketball else .75) * (1 if index % 2 == 0 else 2.5)
    ranks = {t: totals[t] + rng.gauss(0, scale) for t in sorted(totals)}

    def choice(a, b):
        return a if ranks[a] + rng.gauss(0, scale * 1.5) > ranks[b] else b

    picks, seeds, divisions = {}, {}, {}
    for conf in league.conferences():
        if basketball:
            selected = sorted(league.NBA["teams"][conf], key=ranks.get, reverse=True)[:8]
            pairs = [(0, 7), (3, 4), (1, 6), (2, 5)]
        else:
            divisions[conf] = {k: max(m, key=ranks.get) for k, m in league.NFL_DIVISIONS[conf].items()}
            leaders = sorted(divisions[conf].values(), key=ranks.get, reverse=True)
            others = [t for t in ranks if nfl.TEAM_INFO[t][0] == conf and t not in leaders]
            selected = leaders + sorted(others, key=ranks.get, reverse=True)[:3]
            pairs = [(1, 6), (2, 5), (3, 4)]
        seeds[conf] = selected
        advanced = [choice(selected[x], selected[y]) for x, y in pairs]
        p = dict(zip(league.first_round_games(), advanced))
        if not basketball:
            advanced.sort(key=selected.index)
            advanced = [selected[0], advanced[-1], advanced[0], advanced[1]]
        p["div-1"] = choice(*advanced[:2])
        p["div-2"] = choice(*advanced[2:])
        p["conf"] = choice(p["div-1"], p["div-2"])
        picks[conf] = p
    picks["superBowl"] = choice(*(picks[c]["conf"] for c in league.conferences()))
    row = dict(seeds=seeds, picks=picks, divisionWinners=divisions)
    (predictions.validate_nba_bracket if basketball else predictions.validate_nfl_bracket)(row)
    return row


def results(sport, year, games):
    """Reconstruct the official playoff tree. Fail on a missing or unexpected matchup."""
    basketball = sport == "nba"
    raw = json.loads((CACHE / f"field-{sport}-{year}.json").read_text("utf-8"))
    normalize = nba.team_name if basketball else nfl.normalize_team
    seeds = {c: [normalize(t) for t in teams] for c, teams in raw.items()}
    series, opponents = {}, {}
    for g in games:
        if g.phase == 3:
            pair = frozenset((g.home, g.away))
            series.setdefault(pair, Counter())[g.home if g.diff > 0 else g.away] += 1
            opponents.setdefault(g.home, g.away)
            opponents.setdefault(g.away, g.home)

    def win(a, b):
        wins = series.pop(frozenset((a, b)))
        winner, count = wins.most_common(1)[0]
        if count != (4 if basketball else 1):
            raise ValueError("Incomplete playoff matchup")
        return winner

    divisions, first, second, finalists = {}, [], [], {}
    for c, s in seeds.items():
        if basketball:
            # The first two opponents identify the Play-In qualifiers when
            # the first-round field is locked. No playoff wins enter the forecast.
            s = s[:6] + [opponents[s[1]], opponents[s[0]]]
            if len(set(s)) != 8:
                raise ValueError("Duplicate Play-In qualifier")
            seeds[c] = s
            advanced = [win(s[i], s[j]) for i, j in [(0, 7), (3, 4), (1, 6), (2, 5)]]
            first.extend(advanced)
        else:
            divisions[c] = {nfl.TEAM_INFO[t][1]: t for t in s[:4]}
            if len(divisions[c]) != 4:
                raise ValueError("Invalid division winners")
            advanced = [win(s[i], s[j]) for i, j in [(1, 6), (2, 5), (3, 4)]]
            first.extend(advanced)
            advanced.sort(key=s.index)
            advanced = [s[0], advanced[-1], advanced[0], advanced[1]]
        winners = [win(*advanced[:2]), win(*advanced[2:])]
        second.extend(winners)
        finalists[c] = win(*winners)
    champion = win(*finalists.values())
    if series:
        raise ValueError("Unexpected postseason games")
    return dict(season=year, seeds=seeds, divisionWinners=divisions,
                roundWinners=dict(wildCard=first, divisional=second, conferenceChampions=finalists,
                                  superBowlChampion=champion))


def probabilities(sport, year, totals, games, stage, final, weights, far, count):
    regular = [g for g in games if g.phase == 2]
    cutoff = regular[len(regular) // 2].day if stage == "middle" else next(g.day for g in games if g.phase == 3)
    state = {"season": year}
    if stage == "playoffs":
        state.update(seeds=final["seeds"], divisionWinners=final["divisionWinners"])
    schedule = new_schedule(sport, year, totals)
    for g in games:
        if g.day < cutoff:
            schedule.record(g.home, g.away, g.diff, g.phase == 2)
        elif g.phase == 2:
            days = (datetime.fromisoformat(g.day) - datetime.fromisoformat(cutoff)).days
            schedule.remaining.append((g.home, g.away, None, g.neutral, days))

    def sample(near, distant, improved, suffix=""):
        draws = simulate(sport, state, schedule, count, chance=near, distant=distant, season=year,
                         improved=improved, seed_suffix=suffix)
        data = forecast.pack(sport, draws, [])
        return forecast.index_samples(sport, count, data["samples"], data["weights"])[2]

    record = old_model(sport, totals, schedule)
    near = schedule.ratings.predictor(weights)
    distant = schedule.ratings.predictor(far)
    baseline = sample(near, distant, False)
    simple = sample(record, record, True, "-record")
    fitted = sample(near, distant, True)
    # Weighted mixtures of complete seasons give the same expected points
    # as mixing their award probabilities. Never combine independent picks.
    return {"previous": baseline, **{
        str(mix): {k: ((100 - mix) * simple.get(k, 0) + mix * fitted.get(k, 0)) / 100
                   for k in simple.keys() | fitted.keys()} for mix in MIXES}}


def metrics(errors):
    absolute = list(map(abs, errors))
    return {"mae": statistics.mean(absolute), "bias": statistics.mean(errors),
            "rmse": math.sqrt(statistics.mean(e * e for e in errors)),
            "within10": 100 * statistics.mean(e <= 10 for e in absolute),
            "within20": 100 * statistics.mean(e <= 20 for e in absolute)}


def select(rows, stage):
    """Minimize points missed, equally weighting both modes and each season."""
    def loss(mix):
        return statistics.mean(row["mae"] for row in rows
                               if row["stage"] == stage and row["model"] == str(mix))
    # After seeds lock, retaining the existing model is also an option.
    models = [str(m) for m in MIXES]
    if stage == "playoffs":
        models.append("previous")
    return min(models, key=loss)


def study(sport, count=SAMPLES, size=500):
    league.SPORT.set(sport)
    train, long, rows = [], [], []
    for start in range(2016, 2026):
        year = start + (sport == "nba")
        totals, games = history(sport, year)
        if start >= 2021:
            weights, far = fit(train), fit(long)
            rng = random.Random(f"point-study-{sport}-{year}")
            picks = [bracket(sport, totals, rng, i) for i in range(size)]
            final = results(sport, year, games)
            snapshot = dict(season=year, totals=totals, source="Archived preseason totals")
            # Use that season's archived multipliers in the official scorer.
            with patch.dict(league.NBA, snapshot if sport == "nba" else {}), \
                    patch.object(scoring, "frozen_nfl_odds", return_value=snapshot):
                actual = {m: [float(scoring.score_prediction(p, final, m)["total"]) for p in picks] for m in MODES}
            choices = [list(forecast.awards(p, scoring.exact_seed_values(), league.first_round_games())) for p in picks]
            for stage in STAGES:
                prior = select(rows, stage) if start > 2021 else None
                models = probabilities(sport, year, totals, games, stage, final, weights, far, count)
                if prior is not None:
                    models["rolling"] = models[str(prior)]
                for mode in MODES:
                    values = [list(forecast.point_values(c, sport, mode, totals)) for c in choices]
                    for name, odds in models.items():
                        errors = [forecast.expected_points(v, odds) - score for v, score in zip(values, actual[mode])]
                        rows.append(dict(sport=sport, year=year, stage=stage, mode=mode, model=name,
                                         prior=prior, brackets=size, draws=count, **metrics(errors)))
            print(sport, year, "completed", flush=True)
        train.extend(replay(sport, year, totals, games, None)[0])
        long.extend(eight_weeks_out(sport, year, totals, games, None)[0])
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sport", choices=("nfl", "nba"), help="Default: run both leagues")
    parser.add_argument("--draws", type=int, default=SAMPLES)
    parser.add_argument("--write-policy", action="store_true", help="Save both leagues' selected models")
    args = parser.parse_args()
    if args.draws <= 0 or (args.write_policy and (args.sport or args.draws != SAMPLES)):
        parser.error("Use positive draw counts and run both leagues at full size to write the policy")
    policy = {}
    for league in ([args.sport] if args.sport else ("nfl", "nba")):
        rows = study(league, args.draws)
        with (CACHE / f"points-{league}.csv").open("w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        policy[league] = {stage: select(rows, stage) for stage in STAGES}
    print(policy)
    if args.write_policy:
        (LAMBDA / "forecast_policy.json").write_text(json.dumps(policy, indent=2) + "\n", "utf-8")
