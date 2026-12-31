"""Validate bracket paths and persist predictions for the active sport."""

from __future__ import annotations

import time

import league
import storage
from api_utils import parse_body
from league import NBA, NFL_DIVISIONS, SPORT, conferences, first_round_games


def require_keys(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"{label} must contain exactly the expected properties")


def validate_nfl_bracket(prediction):
    seeds = prediction["seeds"]
    picks = prediction["picks"]
    divisions = prediction["divisionWinners"]
    require_keys(divisions, NFL_DIVISIONS, "divisionWinners")
    finalists = []
    for conference, membership in NFL_DIVISIONS.items():
        selected = seeds[conference]
        teams = {team for division in membership.values() for team in division}
        if (not isinstance(selected, list) or len(selected) != 7
                or any(not isinstance(team, str) or team not in teams for team in selected)
                or len(set(selected)) != 7):
            raise ValueError(f"Choose seven different {conference} teams")
        winners = divisions[conference]
        require_keys(winners, membership, f"{conference} division winners")
        for division, members in membership.items():
            if not isinstance(winners[division], str) or winners[division] not in members:
                raise ValueError(f"Invalid {conference} {division} winner")
        if set(selected[:4]) != set(winners.values()):
            raise ValueError("Seeds 1–4 must be the four division winners")

        choices = picks[conference]
        advanced = [selected[0]]  # The first seed has a Wild Card bye.
        for game, (a, b) in zip(first_round_games(), ((2, 7), (3, 6), (4, 5))):
            winner = choices[game]
            if not isinstance(winner, str) or winner not in (selected[a-1], selected[b-1]):
                raise ValueError("Wild Card winner must be in its game")
            advanced.append(winner)
        advanced.sort(key=selected.index)
        divisional_winners = []
        # Reseed: first seed plays the lowest surviving seed; the others meet.
        for game, participants in (("div-1", (advanced[0], advanced[3])),
                                   ("div-2", (advanced[1], advanced[2]))):
            winner = choices[game]
            if not isinstance(winner, str) or winner not in participants:
                raise ValueError("Divisional winner must advance into its reseeded game")
            divisional_winners.append(winner)
        if not isinstance(choices["conf"], str) or choices["conf"] not in divisional_winners:
            raise ValueError("Conference champion must win its Divisional game")
        finalists.append(choices["conf"])
    if not isinstance(picks["superBowl"], str) or picks["superBowl"] not in finalists:
        raise ValueError("Super Bowl champion must be an AFC or NFC champion")


def validate_nba_bracket(prediction):
    seeds, picks = prediction.get("seeds"), prediction.get("picks")
    if not isinstance(seeds, dict) or not isinstance(picks, dict):
        raise ValueError("Seeds and picks must be objects")
    finalists = []
    for conference, teams in NBA["teams"].items():
        selected = seeds.get(conference)
        if (not isinstance(selected, list) or len(selected) != 8
                or any(not isinstance(team, str) or team not in teams for team in selected)
                or len(set(selected)) != 8):
            raise ValueError(f"Choose eight different {conference} teams")
        choices = picks.get(conference)
        if not isinstance(choices, dict):
            raise ValueError(f"Complete the {conference} bracket")
        winners = []
        for game, (a, b) in zip(first_round_games(), ((1, 8), (4, 5), (2, 7), (3, 6))):
            winner = choices.get(game)
            if winner not in (selected[a-1], selected[b-1]):
                raise ValueError("First-round winner must be in its series")
            winners.append(winner)
        semifinalists = []
        for index, game in enumerate(("div-1", "div-2")):
            winner = choices.get(game)
            if winner not in winners[index*2:index*2+2]:
                raise ValueError("Semifinal winner must advance from its fixed bracket")
            semifinalists.append(winner)
        if choices.get("conf") not in semifinalists:
            raise ValueError("Conference champion must win its semifinal")
        finalists.append(choices["conf"])
    if picks.get("superBowl") not in finalists:
        raise ValueError("NBA champion must be a conference champion")


def prediction_key(user_id):
    return f"nba#{NBA['season']}#{user_id}" if SPORT.get() == "nba" else user_id


def validate_prediction(user_id: str, prediction: dict) -> dict:
    require_keys(prediction, ("divisionWinners", "seeds", "picks", "bracketBuilt"), "Prediction")
    if prediction["bracketBuilt"] is not True:
        raise ValueError("Save a completed bracket")
    division_winners = prediction.get("divisionWinners")
    seeds = prediction.get("seeds")
    picks = prediction.get("picks")

    if not user_id or len(user_id) > 128:
        raise ValueError("Invalid authenticated user")
    if not isinstance(division_winners, dict):
        raise ValueError("divisionWinners must be an object")
    if not isinstance(seeds, dict):
        raise ValueError("seeds must be an object")
    if not isinstance(picks, dict):
        raise ValueError("picks must be an object")

    require_keys(seeds, conferences(), "Seeds")
    require_keys(picks, (*conferences(), "superBowl"), "Picks")
    for conference in conferences():
        require_keys(picks[conference], (*first_round_games(), "div-1", "div-2", "conf"),
                     f"{conference} picks")

    if SPORT.get() == "nba":
        # New NBA brackets use empty conference objects; reopened records use {}.
        # Neither form may carry division picks or arbitrary nested properties.
        if division_winners:
            require_keys(division_winners, conferences(), "NBA division winners")
            for conference in conferences():
                require_keys(division_winners[conference], (), f"{conference} division winners")
        validate_nba_bracket(prediction)
        seeds = {conference: seeds[conference] for conference in conferences()}
        picks = {conference: {game: picks[conference][game]
                              for game in (*first_round_games(), "div-1", "div-2", "conf")}
                 for conference in conferences()} | {"superBowl": picks["superBowl"]}
    else:
        validate_nfl_bracket(prediction)

    saved_at = int(time.time() * 1000)
    return {
        "profileKey": prediction_key(user_id),
        "ownerId": user_id,
        "sport": SPORT.get(),
        "season": NBA["season"] if SPORT.get() == "nba" else int(league.PREDICTION_LOCK_AT[:4]),
        "divisionWinners": {} if SPORT.get() == "nba" else division_winners,
        "seeds": seeds,
        "picks": picks,
        "bracketBuilt": True,
        "savedAt": saved_at,
    }


def get_prediction(user_id: str) -> dict | None:
    result = storage.predictions_table().get_item(Key={"profileKey": prediction_key(user_id)})
    return result.get("Item")


def put_prediction(user_id: str, event: dict) -> dict:
    prediction = validate_prediction(user_id, parse_body(event))
    storage.predictions_table().put_item(Item=prediction)
    storage.invalidate_leaderboards(SPORT.get())
    return prediction


def delete_prediction(user_id: str) -> None:
    storage.predictions_table().delete_item(Key={"profileKey": prediction_key(user_id)})
    storage.invalidate_leaderboards(SPORT.get())


def delete_user_predictions(user_id: str) -> None:
    """Remove all seasons and sports, including NFL rows keyed by user ID."""
    table = storage.predictions_table()
    for prediction in storage.scan_all(table):
        if prediction.get("profileKey") == user_id or prediction.get("ownerId") == user_id:
            table.delete_item(Key={"profileKey": prediction["profileKey"]})
