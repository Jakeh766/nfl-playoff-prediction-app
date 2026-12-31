"""Request-local sport, season metadata, bracket layout and prediction deadlines."""

from __future__ import annotations

import calendar
import json
import os
import time
from contextvars import ContextVar
from pathlib import Path

PREDICTION_LOCK_AT = os.environ.get(
    "PREDICTION_LOCK_AT", "2099-12-31T23:59:59Z"
)


# Request-local league selection prevents warm Lambda invocations leaking sports.
SPORT = ContextVar("sport", default="nfl")
NBA = json.loads(Path(__file__).with_name("nba_season.json").read_text(encoding="utf-8"))

# Server-owned membership; never infer conferences or divisions from a submission.
NFL_DIVISIONS = {
    "AFC": {
        "North": ("Baltimore Ravens", "Cincinnati Bengals", "Cleveland Browns", "Pittsburgh Steelers"),
        "South": ("Houston Texans", "Indianapolis Colts", "Jacksonville Jaguars", "Tennessee Titans"),
        "East": ("Buffalo Bills", "Miami Dolphins", "New England Patriots", "New York Jets"),
        "West": ("Kansas City Chiefs", "Los Angeles Chargers", "Denver Broncos", "Las Vegas Raiders"),
    },
    "NFC": {
        "North": ("Minnesota Vikings", "Green Bay Packers", "Chicago Bears", "Detroit Lions"),
        "South": ("Tampa Bay Buccaneers", "Atlanta Falcons", "New Orleans Saints", "Carolina Panthers"),
        "East": ("Philadelphia Eagles", "Dallas Cowboys", "Washington Commanders", "New York Giants"),
        "West": ("San Francisco 49ers", "Los Angeles Rams", "Seattle Seahawks", "Arizona Cardinals"),
    },
}


def conferences():
    return ("East", "West") if SPORT.get() == "nba" else ("AFC", "NFC")


def first_round_games(sport=None):
    return ("r1-1-8", "r1-4-5", "r1-2-7", "r1-3-6") if (sport or SPORT.get()) == "nba" else ("wc-2-7", "wc-3-6", "wc-4-5")


def prediction_window(now_seconds: float | None = None) -> dict:
    lock_at = NBA["lockAt"] if SPORT.get() == "nba" else PREDICTION_LOCK_AT
    dev_nfl_unlocked = os.environ.get("ENVIRONMENT") == "dev" and SPORT.get() == "nfl"
    try:
        lock_seconds = calendar.timegm(
            time.strptime(lock_at, "%Y-%m-%dT%H:%M:%SZ")
        )
    except ValueError as error:
        raise RuntimeError("PREDICTION_LOCK_AT must be an ISO-8601 UTC timestamp") from error

    server_seconds = time.time() if now_seconds is None else now_seconds
    return {
        "lockAt": lock_at,
        "locked": server_seconds >= lock_seconds and not dev_nfl_unlocked,
        "devNflUnlocked": dev_nfl_unlocked,
        "serverTime": int(server_seconds * 1000),
        "season": NBA["season"] if SPORT.get() == "nba" else int(PREDICTION_LOCK_AT[:4]),
    }
