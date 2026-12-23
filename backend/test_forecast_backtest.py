"""Small synthetic replays to guard against leakage without downloading feeds."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from backtest_forecast import Game, eight_weeks_out, fit, replay
from forecast_ratings import coefficients


class BacktestTests(unittest.TestCase):
    def test_only_previous_game_days_enter_matchups(self):
        totals = {"a": 8, "b": 8, "c": 9}
        games = [Game("2024-09-01", "a", "b", 14, False, 2),
                 Game("2024-09-01", "a", "c", 7, False, 2),
                 Game("2024-09-09", "a", "b", 3, False, 2),
                 Game("2024-10-28", "a", "b", 10, False, 2)]
        altered = [games[0], games[1], games[2]._replace(diff=-12), games[3]]
        for function, horizon in ((replay, "weights"), (eight_weeks_out, "eight_weeks")):
            def run(fixtures):
                return function("nfl", 2024, totals, fixtures, coefficients("nfl", horizon))
            rows, original = run(games)
            _, changed = run(altered)
            if function is replay:
                self.assertEqual(rows[1][0]["margin"], 0)
                self.assertEqual(original[2][2:], changed[2][2:])
                self.assertNotEqual(original[-1][3], changed[-1][3])
            else:
                self.assertEqual(len(original), 1)
                self.assertEqual(original, changed)
                self.assertGreater(rows[0][0]["margin"], 0)

    def test_fit_is_repeatable_and_respects_sign_constraint(self):
        data = [({"home": 1, "record": 1}, 0), ({"home": 1, "record": -1}, 1),
                ({"home": 1, "record": -1}, 1)]
        weights = fit(data)
        self.assertEqual(weights, fit(data))
        self.assertEqual(weights["record"], 0)
        self.assertGreater(weights["home"], 0)
