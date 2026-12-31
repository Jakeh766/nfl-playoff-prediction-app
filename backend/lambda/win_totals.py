"""Live win projections, cached values and preseason fallbacks."""

from __future__ import annotations

import os
import re
import statistics
import time
from decimal import Decimal
from html import unescape
from urllib.request import Request, urlopen

import storage
from league import NBA, SPORT

API_VERSION = 2
ODDS_URL = "https://www.vegasinsider.com/nfl/odds/win-totals/"
CACHE_KEY = "current"
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "21600"))


FALLBACK_TOTALS = {
    "Arizona Cardinals": 4.5,
    "Atlanta Falcons": 7.5,
    "Baltimore Ravens": 11.5,
    "Buffalo Bills": 10.5,
    "Carolina Panthers": 7.5,
    "Chicago Bears": 9.5,
    "Cincinnati Bengals": 8.5,
    "Cleveland Browns": 6.5,
    "Dallas Cowboys": 8.5,
    "Denver Broncos": 9.5,
    "Detroit Lions": 10.5,
    "Green Bay Packers": 10.5,
    "Houston Texans": 9.5,
    "Indianapolis Colts": 7.5,
    "Jacksonville Jaguars": 8.5,
    "Kansas City Chiefs": 10.5,
    "Las Vegas Raiders": 6.5,
    "Los Angeles Chargers": 10.5,
    "Los Angeles Rams": 11.5,
    "Miami Dolphins": 4.5,
    "Minnesota Vikings": 7.5,
    "New England Patriots": 9.5,
    "New Orleans Saints": 6.5,
    "New York Giants": 7.5,
    "New York Jets": 5.5,
    "Philadelphia Eagles": 10.5,
    "Pittsburgh Steelers": 8.5,
    "San Francisco 49ers": 10.5,
    "Seattle Seahawks": 11.5,
    "Tampa Bay Buccaneers": 8.5,
    "Tennessee Titans": 6.5,
    "Washington Commanders": 7.5,
}


def fetch_live_totals() -> dict[str, float]:
    request = Request(
        ODDS_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/126 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urlopen(request, timeout=12) as response:
        html = response.read().decode("utf-8", errors="ignore")

    totals: dict[str, float] = {}
    rows = re.findall(
        r'<tr[^>]*data-name="[^"]+"[^>]*>(.*?)</tr>',
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for row in rows:
        team_match = re.search(
            r'"description":"([^"]+)"',
            row,
            flags=re.IGNORECASE,
        )
        if not team_match:
            continue

        team = team_match.group(1)
        if team not in FALLBACK_TOTALS:
            continue

        book_lines = [
            float(value)
            for value in re.findall(
                r'class="data-value"[^>]*>\s*[ou](\d+(?:\.5)?)',
                row,
                flags=re.IGNORECASE,
            )
        ]
        valid_lines = [value for value in book_lines if 2.5 <= value <= 14.5]
        if valid_lines:
            totals[team] = float(statistics.median(valid_lines))

    if len(totals) < 32:
        raise ValueError(
            f"VegasInsider returned only {len(totals)} readable team win totals"
        )
    return totals


def load_cache() -> dict | None:
    response = storage.cache_table().get_item(Key={"cacheKey": CACHE_KEY})
    item = response.get("Item")
    if not item or len(item.get("totals", {})) != 32:
        return None

    return {
        "apiVersion": API_VERSION,
        "totals": {
            team: float(value) for team, value in item["totals"].items()
        },
        "source": item["source"],
        "sourceUrl": ODDS_URL,
        "status": "cached",
        "updatedAt": int(item["updatedAt"]),
    }


def save_cache(payload: dict) -> None:
    storage.cache_table().put_item(
        Item={
            "cacheKey": CACHE_KEY,
            "totals": {
                team: Decimal(str(value))
                for team, value in payload["totals"].items()
            },
            "source": payload["source"],
            "updatedAt": payload["updatedAt"],
        }
    )


def get_win_totals() -> dict:
    if SPORT.get() == "nba":
        return get_nba_win_totals()
    cached = None
    try:
        cached = load_cache()
        if cached and int(time.time()) - cached["updatedAt"] < CACHE_TTL_SECONDS:
            return cached

        payload = {
            "apiVersion": API_VERSION,
            "totals": fetch_live_totals(),
            "source": "VegasInsider sportsbook consensus",
            "sourceUrl": ODDS_URL,
            "status": "live",
            "updatedAt": int(time.time()),
        }
        save_cache(payload)
        return payload
    except Exception as error:
        if cached:
            cached["message"] = str(error)
            return cached
        return {
            "apiVersion": API_VERSION,
            "totals": FALLBACK_TOTALS,
            "source": "bundled 2026 FanDuel/DraftKings market snapshot",
            "sourceUrl": ODDS_URL,
            "status": "fallback",
            "updatedAt": None,
            "message": str(error),
        }


def parse_nba_win_totals(html):
    if "2026-27" not in html and "2026–27" not in html:
        raise ValueError("NBA win-total source is for a different season")
    totals = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        cells = [unescape(re.sub(r"<[^>]+>", "", cell)).strip()
                 for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.S | re.I)]
        if len(cells) >= 2 and cells[0] in NBA["totals"]:
            total = float(cells[1])
            if not 0 < total < 82:
                raise ValueError("NBA win total is out of range")
            totals[cells[0]] = total
    if set(totals) != set(NBA["totals"]):
        raise ValueError("Incomplete NBA win-total source")
    return totals


def get_nba_win_totals():
    key = f"nba#{NBA['season']}"
    base = {"apiVersion": API_VERSION, "sourceUrl": NBA["sourceUrl"]}
    cached = None
    try:
        cached = storage.cache_table().get_item(Key={"cacheKey": key}).get("Item")
        if cached and set(cached.get("totals", {})) != set(NBA["totals"]):
            cached = None
        if cached and time.time() - int(cached["updatedAt"]) < CACHE_TTL_SECONDS:
            return {**base, **cached, "status": "cached"}
        request = Request(NBA["sourceUrl"], headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=12) as result:
            totals = parse_nba_win_totals(result.read().decode("utf-8"))
        payload = {"cacheKey": key, "totals": {team: Decimal(str(value)) for team, value in totals.items()},
                   "source": "BetMGM season win totals", "updatedAt": int(time.time())}
        storage.cache_table().put_item(Item=payload)
        return {**base, **payload, "status": "live"}
    except Exception:
        if cached:
            return {**base, **cached, "status": "cached"}
        return {**base, "totals": NBA["totals"], "source": NBA["source"], "status": "fallback", "updatedAt": None}
