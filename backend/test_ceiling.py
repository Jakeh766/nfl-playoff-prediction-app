"""Check ceiling results against the independent official bracket validator and scorer."""
from copy import deepcopy
from datetime import datetime, timezone
from itertools import product
import unittest
from unittest.mock import Mock, patch

from lambda_test import league, predictions, scoring
from test_forecast import complete, fixture, forecast, model, outcome, schedule


def finishes(prediction, conf):
    """Vary every decision in one conference and the final, fixing the other half."""
    nba = league.SPORT.get() == "nba"
    seeds = prediction["seeds"][conf]
    pairs = [(1, 8), (4, 5), (2, 7), (3, 6)] if nba else [(2, 7), (3, 6), (4, 5)]
    for bits in product((0, 1), repeat=len(pairs) + 4):
        row = deepcopy(prediction)
        winners = [seeds[pair[bit] - 1] for pair, bit in zip(pairs, bits)]
        picks = dict(zip(league.first_round_games(), winners))
        if not nba:
            winners.sort(key=seeds.index)
            winners = [seeds[0], winners.pop(), *winners]
        picks["div-1"] = winners[bits[-4]]
        picks["div-2"] = winners[2 + bits[-3]]
        picks["conf"] = picks["div-2" if bits[-2] else "div-1"]
        row["picks"][conf] = picks
        row["picks"]["superBowl"] = row["picks"][league.conferences()[bits[-1]]]["conf"]
        (predictions.validate_nba_bracket if nba else predictions.validate_nfl_bracket)(row)
        yield row


class CeilingTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(league.SPORT.reset, league.SPORT.set("nfl"))

    def scores(self, p, results, sample=None, games=()):
        sport = league.SPORT.get()
        results = dict(results, season=forecast.frozen(sport)["season"])
        table = Mock()
        item = {}
        if sample:
            item = forecast.pack(sport, [outcome(sample)], [])
            item.update(settled=forecast.result_key(results), updatedAt=datetime.now(timezone.utc).isoformat(),
                        playInResults=games, lines=0)
        table.get_item.return_value = {"Item": item}
        scores = {mode: {"total": scoring.score_prediction(p, results, mode)["total"]}
                  for mode in ("classic", "vegas")}
        for mode, score in scores.items():
            forecast.attach(table, sport, results, [{"scores": {mode: score}}], [p],
                            scoring.exact_seed_values(), league.first_round_games(), True)
        return scores

    def test_conflicting_picks_against_every_valid_finish(self):
        for sport, conf in (("nfl", "AFC"), ("nba", "East")):
            league.SPORT.set(sport)
            p = fixture(sport)
            actual = deepcopy(p)
            seeds = actual["seeds"][conf]
            # Force two predicted opening winners to play each other.
            i, j = (4, 6) if sport == "nfl" else (1, 7)
            seeds[i], seeds[j] = seeds[j], seeds[i]
            rows = list(finishes(actual, conf))
            self.assertEqual(len(rows), 128 if sport == "nfl" else 256)
            for locked in ([], [seeds[-1]]):
                results = {"seeds": actual["seeds"], "divisionWinners": actual["divisionWinners"],
                           "roundWinners": {"wildCard": locked}}
                legal = [row for row in rows if set(locked) <= set(complete(row)["roundWinners"]["wildCard"])]
                # A single, deliberately bad draw must never cap the maximum.
                worst = min(legal, key=lambda r: scoring.score_prediction(p, complete(r))["total"])
                for mode, score in self.scores(p, results, worst).items():
                    maximum = max(scoring.score_prediction(p, complete(r), mode)["total"] for r in legal)
                    self.assertEqual(score["ceiling"], maximum)
                    self.assertNotIn("ceilingProvisional", score)
                    self.assertLess(score["projected"], maximum)
                    self.assertEqual(score["winProbability"], 100)

    def test_reseeding_and_fixed_semifinals_block_conflicting_second_round_picks(self):
        for sport, conf in (("nfl", "AFC"), ("nba", "East")):
            league.SPORT.set(sport)
            p = fixture(sport)
            actual = deepcopy(p)
            seeds = actual["seeds"][conf]
            seeds[1], seeds[3] = seeds[3], seeds[1]
            # Buffalo is now the lowest surviving seed and must play Kansas City.
            winners = seeds[1:4] if sport == "nfl" else seeds[:4]
            results = {"seeds": actual["seeds"], "divisionWinners": actual["divisionWinners"],
                       "roundWinners": {"wildCard": winners}}
            legal = [row for row in finishes(actual, conf)
                     if set(winners) <= set(complete(row)["roundWinners"]["wildCard"])]
            for mode, score in self.scores(p, results).items():
                self.assertEqual(score["ceiling"], max(scoring.score_prediction(p, complete(row), mode)["total"]
                                                       for row in legal))

    def test_partial_nfl_seeding_reserves_slots_and_reassigns_bye(self):
        p = fixture("nfl")
        bills = p["seeds"]["AFC"][1]
        results = {"seeds": {"AFC": [bills]}}
        # Lose two exact seeds plus Buffalo's impossible Wild Card win.
        score = self.scores(p, results)["classic"]
        self.assertEqual(score["ceiling"], 300 - 5 - 3 - 5)
        self.assertTrue(score["ceilingProvisional"])
        results = {"playoffTeams": {"AFC": ["Denver Broncos"]}}
        # One predicted wild card and their exact seed have to give way.
        self.assertEqual(self.scores(p, results)["classic"]["ceiling"], 293)

    def test_play_in_paths_and_completed_games(self):
        league.SPORT.set("nba")
        p = fixture("nba")
        a, b, c, d = league.NBA["teams"]["East"][6:10]
        seeds = p["seeds"]["East"][:6]
        results = {"seeds": {"East": seeds}, "playIn": {"East": [a, b, c, d]}}
        self.assertEqual(self.scores(p, results)["classic"]["ceiling"], 300)
        games = [[a, b, b], [c, d, c], [a, c, c]]
        sample = deepcopy(p)
        sample["seeds"]["East"] = seeds + [b, c]
        for mode, score in self.scores(p, results, sample, games).items():
            self.assertEqual(score["ceiling"], scoring.score_prediction(p, complete(sample), mode)["total"])
        # Even without results, seeds 9 and 10 cannot both qualify.
        results["playIn"]["East"] = [c, d, a, b]
        self.assertEqual(self.scores(p, results)["classic"]["ceiling"], 292)

    def test_worker_publishes_play_in_winners_separately_from_random_draws(self):
        league.SPORT.set("nba")
        a, b = league.NBA["teams"]["East"][6:8]
        inputs = schedule("nba", play_in={frozenset((a, b)): b})
        table = Mock()
        table.get_item.return_value = {}
        with patch.object(model, "schedule_inputs", return_value=inputs), \
             patch.object(model.nfl, "fetch_json", return_value={}), \
             patch.object(model, "point_draws", return_value=[outcome(fixture("nba"))]), \
             patch("forecast_tracking.capture"):
            model.refresh("nba", lambda: {"events": []}, table)
        item = table.put_item.call_args.kwargs["Item"]
        self.assertEqual(item["playInResults"], [[*sorted((a, b)), b]])

    def test_completed_rounds_lock_advancement_even_if_champion_pick_loses(self):
        for sport in ("nfl", "nba"):
            league.SPORT.set(sport)
            p = fixture(sport)
            results = complete(p)
            rounds = results["roundWinners"]
            rounds["superBowlChampion"] = ""
            conf = next(c for c, t in rounds["conferenceChampions"].items() if t == p["picks"]["superBowl"])
            picks = p["picks"][conf]
            rounds["conferenceChampions"][conf] = next(picks[g] for g in ("div-1", "div-2")
                                                       if picks[g] != picks["conf"])
            for score in self.scores(p, results).values():
                self.assertEqual(score["ceiling"], score["total"])
