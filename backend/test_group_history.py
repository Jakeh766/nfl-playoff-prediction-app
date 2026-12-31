"""History must persist, stay private, and never turn preseason into a title."""
import json
import time
import unittest
from unittest.mock import patch

from lambda_test import app, groups, leaderboards, scoring, storage
from test_auth import FakeGroupTable, event


class GroupHistoryTests(unittest.TestCase):
    def test_history_snapshots_use_each_sports_mode_and_keep_completed_rules(self):
        self.group["scoringOptions"] = {"nfl": "vegas", "nba": "classic"}
        groups.archive_completed_group_seasons()
        histories = [item for item in self.table.items.values() if item.get("recordType") == "groupSeason"]
        self.assertEqual({item["sport"]: item["scoringOption"] for item in histories}, {"nfl": "vegas", "nba": "classic"})
        self.group["scoringOptions"] = {"nfl": "classic", "nba": "vegas"}
        groups.archive_completed_group_seasons()
        self.assertEqual({item["sport"]: item["scoringOption"] for item in histories}, {"nfl": "vegas", "nba": "classic"})

    def setUp(self):
        self.group_id = "11111111-1111-1111-1111-111111111111"
        self.group = {"groupKey": "group#" + self.group_id, "recordType": "group",
                      "groupId": self.group_id, "groupName": "Sunday Crew",
                      "sports": ["nfl", "nba"], "createdAt": 1}
        self.table = FakeGroupTable({self.group["groupKey"]: self.group})
        for user in ("a", "b"):
            key = groups.membership_item_key(self.group_id, user)
            self.table.items[key] = {"groupKey": key, "recordType": "membership",
                                     "groupId": self.group_id, "userId": user, "joinedAt": 1}
        self.results = {"season": 2026, "updatedAt": "2027-02-10T00:00:00Z",
                        "roundWinners": {"superBowlChampion": "Winner"}}
        self.entries = [{"memberId": user, "leaderboardName": user.upper(),
                         "total": 12.5, "regularSeason": 10, "playoffs": 2.5}
                        for user in ("a", "b")]
        self.patches = [patch.object(storage, "groups_table", return_value=self.table),
                        patch.object(scoring, "load_season_results", side_effect=lambda: self.results),
                        patch.object(leaderboards, "build_leaderboard", side_effect=lambda *a, **kw: {"entries": self.entries})]
        for active in self.patches:
            active.start()
            self.addCleanup(active.stop)

    def test_empty_until_final_then_idempotent_separate_sport_archives(self):
        self.results["roundWinners"] = {}
        self.assertEqual(groups.archive_completed_group_seasons(), {"archived": 0})
        self.assertEqual(groups.get_group_history(self.group_id), {"seasons": [], "standings": []})
        self.results["roundWinners"] = {"superBowlChampion": "Winner"}
        self.assertEqual(groups.archive_completed_group_seasons(), {"archived": 2})
        self.assertEqual(groups.archive_completed_group_seasons(), {"archived": 0})
        history = groups.get_group_history(self.group_id)
        self.assertEqual(len(history["seasons"]), 1)
        self.assertEqual(history["seasons"][0]["champions"], ["A", "B"])
        self.assertEqual([row["rank"] for row in history["standings"]], [1, 1])
        self.assertNotIn("memberId", json.dumps(history, default=str))

    def test_later_members_and_groups_do_not_receive_past_titles(self):
        self.table.items[groups.membership_item_key(self.group_id, "b")]["joinedAt"] = 9999999999999
        groups.archive_completed_group_seasons()
        self.assertEqual(groups.get_group_history(self.group_id)["seasons"][0]["champions"], ["A"])
        self.results["season"] = 2027
        self.group["createdAt"] = 9999999999999
        self.assertEqual(groups.archive_completed_group_seasons(), {"archived": 0})

    def test_history_survives_membership_changes_and_merges_renamed_members(self):
        groups.archive_completed_group_seasons()
        del self.table.items[groups.membership_item_key(self.group_id, "b")]
        self.results["season"] = 2027
        self.entries[0]["leaderboardName"] = "New name"
        groups.archive_completed_group_seasons()
        standings = groups.get_group_history(self.group_id)["standings"]
        self.assertEqual(standings[0]["leaderboardName"], "New name")
        self.assertEqual(standings[0]["titles"], 2)
        self.assertEqual(standings[0]["total"], 25)
        self.assertEqual(standings[1]["seasons"], 1)

    def test_live_route_requires_membership_and_correct_sport(self):
        response = app.handler(event("GET", user_id="outsider", path=f"/api/groups/{self.group_id}/leaderboard"), None)
        self.assertEqual(response["statusCode"], 403)
        self.group["sports"] = ["nba"]
        with self.assertRaises(PermissionError):
            groups.get_group_leaderboard(self.group_id, "a")

    def test_zero_scores_have_no_champion(self):
        for entry in self.entries:
            entry.update(total=0, regularSeason=0, playoffs=0)
        groups.archive_completed_group_seasons()
        self.assertEqual(groups.get_group_history(self.group_id)["seasons"][0]["champions"], [])

    def test_final_cutoff_does_not_move_with_later_result_refreshes(self):
        self.group["createdAt"] = 9999999999999
        groups.archive_completed_group_seasons()
        self.group["createdAt"] = 1802304000001  # Just after the first final timestamp.
        self.results["updatedAt"] = "2027-03-01T00:00:00Z"
        self.assertEqual(groups.archive_completed_group_seasons(), {"archived": 0})

    def test_scheduled_handler_dispatches_archive(self):
        result = app.handler({"source": "aws.events", "detail-type": "Scheduled Event"}, None)
        self.assertEqual(result, {"archived": 2})

    def test_late_sport_enable_does_not_backfill_finished_season(self):
        cutoff = 1802217600000
        self.group["sports"] = ["nfl"]
        self.group["commissionerId"] = "a"
        with patch.object(time, "time", return_value=(cutoff + 100000000) / 1000):
            groups.update_group_settings(self.group_id, "a", event("PATCH", body={"sports": ["nfl", "nba"]}))
        groups.archive_completed_group_seasons()
        nba = [item for item in self.table.items.values() if item.get("recordType") == "groupSeason" and item["sport"] == "nba"]
        self.assertEqual(nba, [])
        self.assertEqual(len(groups.get_group_history(self.group_id)["seasons"]), 1)

    def test_disabled_interval_and_reenable_preserve_only_eligible_seasons(self):
        self.group["sportEligibility"] = {"nfl": [{"enabledAt": 1, "disabledAt": 10}, {"enabledAt": 30}],
                                          "nba": [{"enabledAt": 1}]}
        for cutoff, eligible in ((0, False), (1, True), (9, True), (10, False), (20, False), (30, True)):
            self.assertEqual(groups.sport_eligible_at(self.group, "nfl", cutoff), eligible)
        self.group["sports"] = ["nba"]
        self.group["sportEligibility"]["nfl"] = [{"enabledAt": 1, "disabledAt": 9999999999999}]
        # Removing a sport after its final cutoff must preserve that completed season.
        groups.archive_completed_group_seasons()
        self.assertEqual(len(groups.get_group_history(self.group_id)["seasons"]), 1)

    def test_sports_updates_keep_open_intervals_and_close_reenable_at_actual_time(self):
        self.group["commissionerId"] = "a"
        with patch.object(time, "time", return_value=10):
            groups.update_group_settings(self.group_id, "a", event("PATCH", body={"sports": ["nfl"]}))
        with patch.object(time, "time", return_value=20):
            groups.update_group_settings(self.group_id, "a", event("PATCH", body={"sports": ["nfl", "nba"]}))
        self.assertEqual(self.group["sportEligibility"]["nba"], [{"enabledAt": 1, "disabledAt": 10000}, {"enabledAt": 20000}])
        self.assertEqual(self.group["sportEligibility"]["nfl"], [{"enabledAt": 1}])

    def test_archive_and_history_use_queries_and_tiebreaker_matches_live_ranking(self):
        self.entries[1].update(regularSeason=9, playoffs=3.5)
        with patch.object(self.table, "scan", side_effect=AssertionError("Full-table scan")):
            groups.archive_completed_group_seasons()
            self.assertEqual(groups.get_group_history(self.group_id)["seasons"][0]["champions"], ["A"])
