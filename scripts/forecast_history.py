"""Download public scores and preseason totals for offline testing only."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen

CACHE = Path(__file__).resolve().parents[1] / ".backtest-cache"


def download(url):
    request = Request(url, headers={"User-Agent": "PredictPlayoffsResults/1.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=35) as response:
                return response.read().decode()
        except OSError as error:
            if getattr(error, "code", None) in (403, 404) or attempt == 2:
                raise
            time.sleep(2 ** attempt)


def scoreboard(sport, month):
    path = "football/nfl" if sport == "nfl" else "basketball/nba"
    url = f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={month}&limit=500"
    games = {}
    for event in json.loads(download(url))["events"]:
        game = event["competitions"][0]
        if not game["status"]["type"].get("completed") or event["season"]["type"] not in (2, 3, 5):
            continue
        sides = {side["homeAway"]: side for side in game["competitors"]}
        if set(sides) != {"home", "away"}:
            continue
        home, away = sides["home"], sides["away"]
        games[event["id"]] = [
            event["season"]["year"], event["season"]["type"], event["date"],
            home["team"]["displayName"], away["team"]["displayName"],
            int(home["score"]) - int(away["score"]), bool(game.get("neutralSite")),
            game.get("type", {}).get("abbreviation"), event.get("week", {}).get("number")
        ]
    return games


def totals(sport, year):
    url = (f"https://www.covers.com/sportsoddshistory/nfl-win/?y={year}&sa=nfl&t=win" if sport == "nfl"
           else f"https://www.basketball-reference.com/leagues/NBA_{year}_preseason_odds.html")
    rows = re.findall(r"<tr\b.*?</tr>", download(url), re.S)
    values = {}
    for row in rows:
        cells = [unescape(re.sub("<[^>]*>", "", cell)).strip()
                 for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S)]
        index = 1 if sport == "nfl" else 3
        if len(cells) > index and re.fullmatch(r"\d+\.?\d*", cells[index]):
            values[cells[0]] = float(cells[index])
    if len(values) != (32 if sport == "nfl" else 30):
        raise ValueError(f"Unexpected total count at {url}: {len(values)}")
    return values


def months(sport, year):
    if sport == "nfl":
        return [year * 100 + n for n in (9, 10, 11, 12, 101, 102)]
    last = {2020: 8, 2021: 7}.get(year, 6)
    return [(year - 1) * 100 + n for n in (10, 11, 12)] + [year * 100 + n for n in range(1, last + 1)]


def final_standings(sport, year):
    path = "football/nfl" if sport == "nfl" else "basketball/nba"
    url = f"https://site.web.api.espn.com/apis/v2/sports/{path}/standings?season={year}&seasontype=2"
    if sport == "nfl":
        url += "&type=3&level=2&sort=playoffseed:asc"
    field = {}
    for group in json.loads(download(url))["children"]:
        standings = group["standings"]
        if standings["season"] != year:
            raise ValueError("Wrong standings season")
        teams = {}
        for entry in standings["entries"]:
            rank = next(stat["value"] for stat in entry["stats"] if stat["name"].lower() == "playoffseed")
            teams[int(rank)] = entry["team"]["displayName"]
        field[group["abbreviation"]] = [teams[i + 1] for i in range(7 if sport == "nfl" else 10)]
    if len(field) != 2:
        raise ValueError("Missing conference")
    return field


def populate(task):
    sport, key = task
    path = CACHE / f"{sport}-{key}.json"
    if path.exists():
        return
    try:
        if sport.startswith("field-"):
            data = final_standings(sport.removeprefix("field-"), key)
        else:
            data = totals(sport, key) if key < 10000 else scoreboard(sport, key)
        path.write_text(json.dumps(data), encoding="utf-8")
    except Exception as error:
        print(f"{sport} {key}: {error}", flush=True)
        return 1


if __name__ == "__main__":
    CACHE.mkdir(exist_ok=True)
    tasks = {}
    for league in ("nfl", "nba"):
        for start in range(2016, 2026):
            season = start + (league == "nba")
            if start >= 2021:
                tasks["field-" + league, season] = None
            for date in [season, *months(league, season)]:
                tasks[league, date] = None
    with ThreadPoolExecutor(4) as workers:
        if any(list(workers.map(populate, tasks))):
            raise SystemExit("Incomplete download")
