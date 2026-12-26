# NFL and NBA leaderboard forecasts

Official points set rank and group history. Open a total for the field and
playoff breakdown and a ceiling. Projected points are
the weighted average final score, including points already earned. A group's
Win % uses only submitted entries in its selected scoring mode. It compares
each member on the same simulated season, applies the official points and
field-points tiebreak, and splits any remaining ties. Display rounding can
make percentages sum to slightly more or less than 100.

## Score ceiling

With seeds fixed, the ceiling is the highest final score a single legal
bracket can produce. It includes points already earned. The calculation
checks every remaining playoff outcome against confirmed winners, independent
of the random forecast draws. Each conference has at most 64 NFL finishes
with a bye and reseeding, or 128 NBA finishes with fixed matchups. Only one
conference can earn the chosen team's title points, so its best finish can
include a title win against any finalist from the other conference. The two
conference maxima then add up to the overall maximum. A confirmed league
champion freezes the ceiling at the official total.

Before seeding is complete, the **provisional ceiling** maximizes over fields
consistent with recorded clinches, eliminations, exact seeds, NFL division
rules and NBA Play-In paths. It does not solve the remaining regular-season
schedule or standings tiebreakers, so some seedings may be unreachable.
Completed Play-In results are carried separately in the forecast snapshot
until the first-round matchups establish the last two seeds. Missing or
expired draws suppress projections and group win percentages, while the
ceiling can still use recorded results. Conflicting results that leave no
valid bracket suppress the ceiling.

## Refresh and failure handling

The existing scheduled worker runs at 04:00, 10:00, 16:00 and 22:00 UTC.
The first scheduled run after deployment populates estimates. No odds API key
or additional IAM grants are needed. The worker reuses the NFL scoreboard
across scoring and forecasting. Monthly schedules cover the configured seasons.
Each published snapshot stores compressed team indices and weights with no
player data. The numeric keys in the results table are 200000 + NFL year and
300000 + NBA ending year. The API indexes two recent snapshots in memory.
Leaderboard requests never fetch prices or run simulations. Public responses
retain the existing 60-second cache.

Failed refreshes retain the previous snapshot. The API suppresses it after
24 hours or when scoring facts have changed. A completed season uses official
scores directly. Forecast failures never block scoring or group archives.
The displayed timestamp is the fetch time. Market quotes may be older.

## Inputs and assumptions

- Read upcoming two-sided American game lines on public ESPN scoreboards for
  [NFL](https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard)
  and [NBA](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard).
  Normalize each pair of implied probabilities to sum to one.
- Use [NFL futures](https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/seasons/2026/futures?limit=100)
  and [NBA futures](https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/seasons/2027/futures?limit=100)
  for titles, conferences and NFL divisions where quoted. Ignore one-sided
  qualification prices. ESPN's public feeds have variable coverage, no
  guaranteed availability and no verified redistribution license. Review
  provider terms before commercial rollout.
- Simulate 10,000 seasons with a repeatable random seed. For games without
  prices, use the [point backtest](point-accuracy.md) selection for the league
  and stage. The [earlier game backtest](forecast-backtest.md) describes the
  individual matchup models. Simulated standings use head-to-head and other
  tiebreaks before random ordering. Future games assume a decisive winner.
  NBA schedules can be two games short pending Cup scheduling. The Cup
  final is excluded.
- Honor locked seeds and winners. NFL division leaders get the top four
  seeds, with a first-round bye and divisional reseeding. NBA uses the Play-In,
  fixed first-round pairs and best-of-seven series including wins to date.
  Normalize each complete set of quoted futures prices and adjust weights of
  entire simulations, limiting each adjustment to 0.25–4 times its prior weight.
  Unquoted teams remain eligible. The model does not guarantee an exact fit
  to all prices or measure the chance of every rare outcome.
- Both scoring modes use the same outcomes. Upset Edge keeps its frozen
  preseason multipliers. With no usable prices the UI reports model only.

## Alternative provider budget

Reviewed December 22, 2026. Prices are USD per month for data access only.

| Provider | Free | Paid | Notes |
| --- | --- | --- | --- |
| [The Odds API](https://the-odds-api.com/) | 500 credits | $30 for 20,000 or $59 for 100,000 | [Sports list](https://the-odds-api.com/sports-odds-data/sports-apis.html) includes both leagues and championship winners. Paid plans include historical data. |
| [SportsGameOdds](https://sportsgameodds.com/pricing) | 2,500 objects, 10-minute updates | $99 for 100,000 objects, 3-minute updates | Counts objects returned. Check specific market entitlements before switching. |

[The Odds API charges by region and market](https://the-odds-api.com/liveapi/guides/v4/).
For one US region, game moneylines and title futures across two leagues
use four credits per refresh. That is 124 credits daily, 248 twice daily,
496 every six hours or 2,976 hourly over 31 days per environment. Two separate
environments double usage. Twice daily for one deployment leaves room for
retries on the free tier. Neither alternative is connected or purchased.
Exact seed probabilities and group equity still require simulations.
