"""Joint probabilities must use the same scoring and settled outcomes as standings."""
import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from lambda_test import leaderboards, league, scoring, storage


import forecast
import forecast_model as model
from forecast_ratings import logistic, regular_probability
import test_nba
import test_results_updater


def fixture(sport):
    return test_nba.prediction() if sport == "nba" else test_results_updater.prediction()


def schedule(sport, **kwargs):
    return model.Schedule(model.Ratings(sport, forecast.frozen(sport)["totals"]), **kwargs)


def outcome(picks):
    row = []
    for conference, seeds in picks["seeds"].items():
        selections = picks["picks"][conference]
        row.extend(seeds + [selections[k] for k in (*league.first_round_games(), "div-1", "div-2", "conf")])
    return row + [picks["picks"]["superBowl"]]


def complete(picks):
    teams = picks["seeds"]
    winners = picks["picks"]
    return {"season": forecast.frozen(league.SPORT.get())["season"], "seeds": teams,
            "divisionWinners": picks["divisionWinners"],
            "roundWinners": {
                "wildCard": [winners[c][game] for c in teams for game in league.first_round_games()],
                "divisional": [winners[c][game] for c in teams for game in ("div-1", "div-2")],
                "conferenceChampions": {c: winners[c]["conf"] for c in teams},
                "superBowlChampion": winners["superBowl"]}}


class ForecastTests(unittest.TestCase):
    def setUp(self):
        token = league.SPORT.set("nfl")
        self.addCleanup(league.SPORT.reset, token)

    def board(self, sport, predictions, outcomes, mode=None, markets=(), age=0, changed=False):
        league.SPORT.set(sport)
        rows = [outcome(p) for p in outcomes]
        item = forecast.pack(sport, rows, markets)
        item.update(settled=forecast.result_key({}), lines=2,
                    updatedAt=(datetime.now(timezone.utc) - timedelta(hours=age)).isoformat())
        results = {"season": forecast.frozen(sport)["season"]}
        if changed:
            results["seeds"] = predictions[0]["seeds"]
        table = Mock()
        table.get_item.return_value = {"Item": item}
        entries = [{"scores": {key: {"total": 0} for key in ([mode] if mode else ["classic", "vegas"])}}
                   for _ in predictions]
        meta = forecast.attach(table, sport, results, entries, predictions, group=mode is not None)
        table.get_item.assert_called_once_with(Key={"season": 302027 if sport == "nba" else 202026})
        return meta, [entry["scores"] for entry in entries]

    def test_frozen_awards_and_fractional_totals_share_official_rounding(self):
        for sport in ("nfl", "nba"):
            totals = scoring.frozen_odds(sport)["totals"]
            rules = scoring.scoring_rules(sport)
            bases = {rule["points"] for rule in rules.values() if rule.get("points")}
            bases.update(scoring.exact_seed_values(sport))
            for base in bases:
                choices = [("award", team, base) for team in totals]
                for (_, team), cents in forecast.point_values(choices, sport, "vegas", totals):
                    self.assertEqual(cents, 100 * scoring.upset_edge_points(sport, team, base, totals))
        # Round the award once, after applying its multiplier (5.125 -> 5.13).
        for sport, total, cents in (("nfl", 8.25, 513), ("nba", 40.75, 503)):
            values = forecast.point_values([("field", "team", 5)], sport, "vegas", {"team": total})
            self.assertEqual(list(values), [(("field", "team"), cents)])

    def test_both_modes_match_real_scorer_for_every_award(self):
        for sport in ["nfl", "nba"]:
            p = fixture(sport)
            meta, scores = self.board(sport, [p], [p])
            self.assertEqual(meta["count"], 1)
            for mode, estimate in scores[0].items():
                final = scoring.score_prediction(p, complete(p), mode)
                self.assertEqual(estimate["projected"], final["total"])
                self.assertEqual(estimate["ceiling"], final["total"])
                self.assertEqual(estimate["total"], 0)
                self.assertNotIn("winProbability", estimate)

    def test_joint_outcomes_split_ties_and_follow_futures(self):
        for sport in ["nfl", "nba"]:
            a = fixture(sport)
            b = copy.deepcopy(a)
            b["picks"]["superBowl"] = next(b["picks"][c]["conf"] for c in b["seeds"]
                                           if b["picks"][c]["conf"] != a["picks"]["superBowl"])
            prices = {a["picks"]["superBowl"]: .6, b["picks"]["superBowl"]: .4}
            for mode in ["classic", "vegas"]:
                _, scores = self.board(sport, [a, a, b], [a, b], mode, [("title", prices)])
                self.assertEqual([s[mode]["winProbability"] for s in scores], [30, 30, 40])
                expected = sum(prob * scoring.score_prediction(a, complete(x), mode)["total"]
                               for prob, x in ((.6, a), (.4, b)))
                self.assertAlmostEqual(scores[0][mode]["projected"], expected, places=2)

    def test_stale_or_incompatible_snapshot_does_not_change_scores(self):
        p = fixture("nfl")
        for options in ({"age": 25}, {"changed": True}):
            meta, scores = self.board("nfl", [p], [p], **options)
            self.assertIsNone(meta)
            score = scores[0]["classic"]
            self.assertEqual(score["total"], 0)
            self.assertNotIn("projected", score)
            self.assertEqual(score["ceiling"], 300)
            self.assertEqual(score.get("ceilingProvisional", False), not options.get("changed"))

    def test_winners_are_final_and_actual_field_breaks_ties(self):
        entries = [{"total": 90, "regularSeason": field, "scores": {"classic": {"total": 90}}}
                   for field in [70, 60, 70]]
        forecast.attach(None, "nba", {"roundWinners": {"superBowlChampion": "Miami Heat"}},
                        entries, [], group=True)
        self.assertEqual([e["scores"]["classic"]["winProbability"] for e in entries], [50, 0, 50])
        self.assertEqual([e["scores"]["classic"]["ceiling"] for e in entries], [90, 90, 90])

    def test_api_joins_only_aggregate_forecasts_and_bypasses_history(self):
        p = {**fixture("nfl"), "profileKey": "user-a"}
        profile = {"profileKey": "user#user-a", "recordType": "profile", "leaderboardName": "Alex"}
        item = forecast.pack("nfl", [outcome(p)], [])
        item.update(settled=forecast.result_key({}), lines=0, updatedAt=datetime.now(timezone.utc).isoformat())
        table = Mock()
        table.get_item.return_value = {"Item": item}
        with patch.dict("os.environ", {"RESULTS_TABLE": "test"}), \
             patch.object(storage, "results_table", return_value=table), \
             patch.object(storage, "predictions_table", return_value="predictions"), \
             patch.object(storage, "profiles_table", return_value="profiles"), \
             patch.object(storage, "scan_all", side_effect=[[profile], [p]]), \
             patch.object(storage, "batch_get", side_effect=[[profile], [p], [profile], [p]]):
            results = {"season": 2026}
            public = leaderboards.build_leaderboard(results=results)
            self.assertEqual(public["entries"][0]["scores"]["classic"]["projected"], 300)
            self.assertIsNone(public["entries"][0]["rank"])
            self.assertNotIn("samples", str(public))
            self.assertNotIn("user-a", str(public))
            private = leaderboards.build_leaderboard({"user-a"}, "vegas", results=results)
            self.assertEqual(private["entries"][0]["scores"]["vegas"]["winProbability"], 100)
            history = leaderboards.build_leaderboard({"user-a"}, include_forecast=False, results=results)
            self.assertNotIn("forecast", history)
            self.assertEqual(table.get_item.call_count, 2)

    def test_american_lines_are_normalized_and_one_sided_quotes_ignored(self):
        self.assertIsNone(model.home_probability({"odds": [{"homeTeamOdds": {"moneyLine": -125}}]}))
        game = {"odds": [{"moneyline": {side: {"close": {"odds": "-110"}} for side in ("home", "away")}}]}
        self.assertEqual(model.home_probability(game), .5)
        books = [{"team": {"$ref": f"/teams/{i}?lang=en"}, "value": "-110"} for i in ("1", "2")]
        data = {"items": [{"displayName": name, "futures": [{"books": books}]} for name in
                          ("Super Bowl Winner", "AFC Champion", "AFC North Division Winner", "To Make the Playoffs")]}
        prices = list(model.markets(data, {"1": "A", "2": "B"}))
        self.assertEqual(prices, [(k, {"A": .5, "B": .5}) for k in ("title", "conference", "division")])

    def test_samples_lock_completed_games_reseed_nfl_and_use_fixed_nba_bracket(self):
        for sport, n in (("nfl", 7), ("nba", 8)):
            p = fixture(sport)
            c = next(iter(p["seeds"]))
            first = p["seeds"][c]
            locked = {"seeds": p["seeds"], "roundWinners": {"wildCard": [first[-1]]}}
            for row in model.simulate(sport, locked, schedule(sport), 80):
                self.assertEqual(row[:n], first)
                self.assertEqual(row[n], first[-1])
                if sport == "nfl":
                    self.assertIn(row[10], (first[0], first[-1]))
                    self.assertIn(row[11], row[8:10])
                else:
                    self.assertIn(row[12], row[8:10])
                    self.assertIn(row[13], row[10:12])
                self.assertIn(row[-1], [row[(n * 2) - 2], row[-2]])

    def test_eliminated_teams_and_clinched_qualifiers(self):
        p = fixture("nfl")
        first = p["seeds"]["AFC"]
        results = {"qualification": {first[0]: "e", first[4]: "y"},
                   "playoffTeams": {"AFC": [first[4]]}, "divisionWinners": {"AFC": {"East": first[1]}}}
        for row in model.simulate("nfl", results, schedule("nfl"), 100):
            self.assertNotIn(first[0], row)
            self.assertIn(first[4], row[4:7])
            self.assertIn(first[1], row[:4])
        # Kansas City loses field, division, top seed and divisional win points.
        points = dict(forecast.point_values(forecast.awards(p, "nfl"),
                                            "nfl", "classic", {}))
        self.assertEqual(forecast.ceiling.maximum("nfl", p, results, points, {}, None), 275)

    def test_completed_play_in_games_determine_remaining_nba_slots(self):
        teams = model.nba.CONFIG["teams"]["East"]
        a, b, c, d = teams[6:10]
        results = {"seeds": {"East": teams[:6]}, "playIn": {"East": [a, b, c, d]}}
        games = {frozenset((a, b)): b, frozenset((c, d)): c, frozenset((a, c)): c}
        inputs = schedule("nba", play_in=games)
        for row in model.simulate("nba", results, inputs, 20):
            self.assertEqual(row[6:8], [b, c])

    def test_neutral_sites_have_no_home_edge_and_cutoffs_are_frozen(self):
        for sport in ("nfl", "nba"):
            ratings = model.Ratings(sport, {"a": 8, "b": 8})
            weights = model.coefficients(sport)
            before = ratings.predictor(weights)
            ratings.record_game("a", "b", 14)
            after = ratings.predictor(weights)
            self.assertEqual(before("a", "b", False), .5)
            self.assertGreater(before("a", "b"), .5)
            self.assertGreater(after("a", "b", False), .5)
            self.assertAlmostEqual(after("a", "b", False) + after("b", "a", False), 1)
            x = ratings.matchup("a", "b", False)
            self.assertAlmostEqual(after("a", "b"), logistic(sum(weights[k] * v for k, v in x.items())))

    def test_regular_forecasts_blend_by_time_and_respect_quotes(self):
        near, far = Mock(return_value=.8), Mock(return_value=.6)
        for days, expected in [(-1, .8), (28, .7), (56, .6), (120, .6)]:
            self.assertAlmostEqual(regular_probability(near, far, "a", "b", True, days), expected)
        near.assert_called_with("a", "b", False)
        far.assert_called_with("a", "b", False)
        inputs = schedule("nfl", remaining=[("Denver Broncos", "Buffalo Bills", .4, False, 7)])
        with patch.object(model, "regular_probability", side_effect=AssertionError):
            self.assertEqual(len(list(model.simulate("nfl", {}, inputs, 1))), 1)

    def test_form_margin_prior_and_schedule(self):
        ratings = model.Ratings("nfl", {"a": 8, "b": 8, "c": 12, "d": 4})
        for diff in (-10, 10):
            ratings.record_game("a", "c", diff)
            ratings.record_game("b", "d", -diff)
        a, b = ratings.features("a"), ratings.features("b")
        self.assertEqual(a["record"], b["record"])
        self.assertEqual(a["margin"], b["margin"])
        self.assertGreater(a["recent"], b["recent"])
        self.assertGreater(a["schedule"], b["schedule"])
        for _ in range(15):
            ratings.record_game("a", "b", 40)
        self.assertEqual(ratings.features("a")["preseason_start"], 0)
        self.assertAlmostEqual(ratings.margin["a"], 15 * 2.8)

    def test_play_in_feed_and_exhibitions_do_not_change_standings(self):
        year = forecast.frozen("nba")["season"]
        a, b = model.nba.CONFIG["teams"]["East"][:2]
        def event(index, phase, kind):
            game = {"type": {"abbreviation": kind}, "status": {"type": {"completed": True}},
                    "competitors": [{"homeAway": side, "team": {"displayName": team, "id": team},
                                     "score": points} for team, side, points in
                                    [(a, "home", "112"), (b, "away", "117")]]}
            return {"id": index, "season": {"year": year, "type": phase}, "competitions": [game]}

        events = [event(i, 2, "STD") for i in range(82)]
        events.extend([event(82, 2, "ALLSTAR"), event(83, 2, "CC"), event(84, 5, "STD"), events[0]])
        config = {"season": year, "totals": {a: 41, b: 41}}
        with patch.object(model, "frozen", return_value=config):
            inputs = model.schedule_inputs(events, "nba")
        self.assertEqual(inputs.play_in, {frozenset((a, b)): b})
        self.assertEqual(inputs.wins[b], 82)
        self.assertEqual(len(inputs.ratings.opponents[b]), 83)

    def test_ten_thousand_draw_snapshot_fits_both_sports(self):
        for sport in ("nfl", "nba"):
            data = forecast.pack(sport, model.simulate(sport, {}, schedule(sport)), [])
            self.assertEqual(data["count"], 10_000)
            self.assertLess(len(data["samples"]) + len(data["weights"]), 380_000)

    def test_scheduled_worker_does_not_publish_partial_schedules(self):
        table = Mock()
        table.get_item.return_value = {}
        with self.assertRaises(ValueError), patch.object(model.nfl, "fetch_json") as fetch:
            model.refresh("nba", lambda: {"events": []}, table)
        fetch.assert_not_called()
        table.put_item.assert_not_called()
