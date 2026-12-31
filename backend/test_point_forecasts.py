"""Point forecasts, simulated tiebreaks and weekly accuracy capture."""
import copy
import random
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from lambda_test import league, scoring, storage
from test_forecast import complete, fixture, forecast, model, outcome, schedule
import forecast_tracking as tracking
from forecast_standings import Standings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backtest_points as study


class StandingsTests(unittest.TestCase):
    def test_division_head_to_head_and_ties_count_as_half(self):
        a, b = "Denver Broncos", "Kansas City Chiefs"
        inputs = schedule("nfl")
        inputs.record(a, b, 3)
        inputs.record(b, a, 0)
        table = Standings(inputs, {"AFC": [a, b]}, model.nfl.TEAM_INFO, False)
        self.assertEqual(table.rate(a, [b]), .75)
        self.assertEqual(table.resolve([b, a]), [a, b])

    def test_simulated_winner_changes_tiebreak(self):
        a, b = "Boston Celtics", "New York Knicks"
        inputs = schedule("nba", remaining=[(a, b, None, False, 2)])
        table = Standings(inputs, {"East": [a, b]}, {}, True)
        for winner in (a, b):
            table.winners[0] = winner
            self.assertEqual(table.resolve([b, a])[0], winner)

    def test_division_leaders_are_compared_separately_from_wild_cards(self):
        a, b, c = "Denver Broncos", "Kansas City Chiefs", "Buffalo Bills"
        inputs = schedule("nfl")
        inputs.record(a, b, 7)
        inputs.record(c, a, 5)
        inputs.record(b, c, 3)
        table = Standings(inputs, {"AFC": [a, b, c]}, model.nfl.TEAM_INFO, False)
        for seed in range(10):
            order = table.ranked("AFC", [a, b, c], inputs.wins, random.Random(seed), {})
            self.assertEqual(order, [c, a, b])

    def test_nba_three_way_division_leader_precedes_head_to_head(self):
        a, b, c = "Miami Heat", "Boston Celtics", "Chicago Bulls"
        inputs = schedule("nba")
        inputs.record(a, b, 5)
        inputs.record(a, c, 8)
        table = Standings(inputs, {"East": [a, b, c]}, {}, True)
        self.assertEqual(table.resolve([a, b, c], {b})[0], b)
        self.assertEqual(table.resolve([a, b], {b})[0], a)

    def test_strength_variation_is_symmetric_and_draws_repeat(self):
        probs = model.probability_range(.5, .2)
        self.assertEqual(probs[2], .5)
        self.assertAlmostEqual(probs[0] + probs[-1], 1)
        self.assertLess(probs[0], probs[1])
        for sport in ("nfl", "nba"):
            inputs = schedule(sport)
            a, b = list(inputs.ratings.prior)[:2]
            inputs.remaining = [(a, b, None, False, 5)]
            with patch.object(model, "simulate", wraps=model.simulate) as sim:
                draws = list(model.point_draws(sport, {}, inputs, "25", 40))
                self.assertEqual([call.args[3] for call in sim.call_args_list], [30, 10])
            self.assertEqual(draws, list(model.point_draws(sport, {}, inputs, "25", 40)))
            self.assertEqual(len(draws), 40)

    def test_selection_minimizes_combined_point_error(self):
        rows = [dict(stage="middle", model=str(m), mae=abs(m-target)) for m in study.MIXES
                for target in (45, 55)]
        rows.append(dict(stage="playoffs", model="75", mae=10000))
        self.assertEqual(study.select(rows, "middle"), "50")
        for sport in ("nfl", "nba"):
            picks = fixture(sport)
            self.assertEqual(model.point_model(sport, {}), model.POLICY[sport]["middle"])
            self.assertEqual(model.point_model(sport, picks), model.POLICY[sport]["playoffs"])


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        token = league.SPORT.set("nfl")
        self.addCleanup(league.SPORT.reset, token)

    def capture(self, sport, picks):
        league.SPORT.set(sport)
        snapshot = forecast.pack(sport, [outcome(picks)], [])
        snapshot.update(updatedAt="2026-12-31T10:00:00+00:00", lines=1, model="test")
        table = Mock()
        table.get_item.return_value = {}
        tracking.capture(table, sport, snapshot)
        history = table.put_item.call_args.kwargs["Item"]
        table.get_item.return_value = {"Item": history}
        snapshot["updatedAt"] = "2027-01-01T10:00:00+00:00"
        tracking.capture(table, sport, snapshot)
        table.put_item.assert_called_once()
        self.assertEqual(len(history["weeks"]), 1)
        snapshot["updatedAt"] = "2027-01-04T10:00:00+00:00"
        tracking.capture(table, sport, snapshot)
        history = table.put_item.call_args.kwargs["Item"]
        self.assertEqual(len(history["weeks"]), 2)
        return history

    def test_live_and_replayed_points_for_retained_entries(self):
        for sport in ("nfl", "nba"):
            pick = dict(fixture(sport), sport=sport, season=forecast.frozen(sport)["season"],
                        profileKey="private-entry", savedAt=1, bracketBuilt=True)
            history = self.capture(sport, pick)
            self.assertNotIn("private-entry", str(history))
            actual = complete(pick)
            actual["roundWinners"]["superBowlChampion"] = next(
                t for t in actual["roundWinners"]["conferenceChampions"].values()
                if t != pick["picks"]["superBowl"])
            late = int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp() * 1000)
            cohort = [pick, dict(pick, savedAt=late), dict(pick, profileKey="demo-user-01"),
                      dict(pick, season=2015), dict(pick, bracketBuilt=False)]
            report = tracking.measure(sport, actual, history["weeks"], cohort)
            self.assertNotIn("private-entry", str(report))
            self.assertEqual([x["classic"]["count"] for x in report.values()], [1, 2])
            for mode in ("classic", "vegas"):
                expected = scoring.score_prediction(pick, complete(pick), mode)["total"]
                final = scoring.score_prediction(pick, actual, mode)["total"]
                for week in report.values():
                    self.assertAlmostEqual(week[mode]["mae"], expected - final)
                    self.assertAlmostEqual(week[mode]["bias"], expected - final)
                    self.assertEqual(week[mode]["within10"], 0)

    def test_settlement_is_idempotent_and_corrections_recompute(self):
        pick = dict(fixture("nfl"), savedAt=1, bracketBuilt=True)
        results = complete(pick)
        history = self.capture("nfl", pick)
        cache = Mock()
        cache.get_item.return_value = {}
        table = Mock()
        table.get_item.return_value = {"Item": history}
        with patch.object(storage, "cache_table", return_value=cache), \
             patch.object(storage, "results_table", return_value=table), \
             patch.object(storage, "predictions_table", return_value=Mock()), \
             patch.object(storage, "scan_all", return_value=[pick]) as scan:
            tracking.settle("nfl", {"season": 2026})
            scan.assert_not_called()
            tracking.settle("nfl", results)
            cache.get_item.return_value = {"Item": cache.put_item.call_args.kwargs["Item"]}
            tracking.settle("nfl", results)
            self.assertEqual(scan.call_count, 1)
            changed = copy.deepcopy(results)
            changed["roundWinners"]["wildCard"].pop()
            tracking.settle("nfl", changed)
            self.assertEqual(scan.call_count, 2)
