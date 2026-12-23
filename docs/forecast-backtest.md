# NFL and NBA forecast backtest

This report records the earlier game-level experiment. See the
[point backtest](point-accuracy.md) for the current leaderboard policy.

The new model picked **5 more NFL winners and 47 more NBA winners** across
8,022 decisive games. Its probability estimates improved overall. The old
model picked more winners eight weeks ahead and had slightly lower error for
midseason playoff qualification. These small differences could reflect chance.

## Game-day results

Each row uses scores through the previous game day. Accuracy measures how
often the team favored by the model won, with exact 50% predictions assigned
to the home team. Brier score is the mean squared difference between the
predicted home win probability and the result (1 for a home win, 0 otherwise).
Lower is better. Always predicting 50% gives 0.25.

| Season | Games | Old accuracy | New accuracy | Old Brier | New Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| NFL 2021 | 284 | 60.92% | 61.97% | 0.23476 | 0.22839 |
| NFL 2022 | 282 | 63.83% | 65.60% | 0.23080 | 0.22646 |
| NFL 2023 | 285 | 58.95% | 62.11% | 0.23833 | 0.22765 |
| NFL 2024 | 285 | 70.88% | 67.72% | 0.20889 | 0.21566 |
| NFL 2025 | 284 | 67.25% | 66.20% | 0.21675 | 0.21469 |
| **NFL overall** | **1,420** | **64.37%** | **64.72%** | **0.22590** | **0.22256** |
| NBA 2021–22 | 1,323 | 63.42% | 64.63% | 0.22483 | 0.22279 |
| NBA 2022–23 | 1,320 | 62.42% | 62.95% | 0.22895 | 0.22650 |
| NBA 2023–24 | 1,318 | 65.25% | 65.71% | 0.21098 | 0.21088 |
| NBA 2024–25 | 1,320 | 66.36% | 66.67% | 0.21518 | 0.21265 |
| NBA 2025–26 | 1,321 | 67.52% | 68.58% | 0.20872 | 0.20479 |
| **NBA overall** | **6,602** | **65.00%** | **65.71%** | **0.21773** | **0.21553** |

## By forecast horizon

Eight-week results cover the subset of regular games with a cutoff on or
after opening day. They use only results from before that cutoff. The same
games appear in the game-day results above.

| Sample | Games | Old accuracy | New accuracy | Old Brier | New Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| NFL regular season | 1,355 | 64.21% | 64.43% | 0.22671 | 0.22314 |
| NFL playoffs | 65 | 67.69% | 70.77% | 0.20905 | 0.21053 |
| NFL eight weeks out | 746 | 61.80% | 61.26% | 0.23400 | 0.23092 |
| NBA regular season | 6,150 | 65.25% | 65.69% | 0.21679 | 0.21468 |
| NBA Play-In and playoffs | 452 | 61.50% | 65.93% | 0.23056 | 0.22709 |
| NBA eight weeks out | 4,165 | 64.56% | 63.60% | 0.22162 | 0.22283 |

## What a 62% forecast meant

For favorites given at least 60% and less than 65% by the new model, compare
the average forecast with the fraction that actually won. A single matchup
can go either way. These are descriptive averages for this sample.

| Forecast | Games | Average predicted | Actual wins |
| --- | ---: | ---: | ---: |
| NFL game day | 285 | 62.47% | 65.26% |
| NFL eight weeks out | 149 | 62.48% | 57.05% |
| NBA game day | 1,150 | 62.41% | 63.39% |
| NBA eight weeks out | 741 | 62.40% | 63.43% |

## Midseason simulation

Each model ran 10,000 draws per season at the start of the day containing the
middle regular-season fixture. We compared each team's probability with its
actual playoff participation (after the NBA Play-In) and championship result.
The table averages Brier scores over teams and seasons. Only five titles per
league were observed, so the championship comparison is especially uncertain.

| Event | Old | New |
| --- | ---: | ---: |
| NFL playoff field | 0.15362 | 0.15440 |
| NFL title | 0.03084 | 0.02875 |
| NBA playoff field | 0.09789 | 0.09874 |
| NBA title | 0.02516 | 0.02420 |

The replay uses the final list of regular-season fixtures for both models.
Canceled games are absent, and some NBA Cup matchups or schedule changes
could have been unknown at the cutoff. Future scores are withheld. Simulated
standings ties use random ordering. Ratings stay fixed within each draw.

## How the estimates work

- The old model gave preseason win totals the weight of six NFL or 24 NBA
  games, then multiplied the home team's win odds by 1.22 except in the Super Bowl.
- The new model learns how preseason influence changes from the opening game
  through the end of the regular season. It blends preseason log odds with net
  wins, scoring margin, opponent strength and recent scoring margin. The
  opponent term uses only results available by the cutoff. Margins are capped
  at 28 points in either direction. Recent scores lose half their weight every
  three NFL games or eight NBA games. These caps and half-lives are design choices.
- A regularized logistic regression fits nonnegative coefficients separately
  by league. Subtract the away rating from the home rating, add the learned
  home effect unless neutral, then convert the result to a probability.
  For two equally rated teams the fitted game-day home probabilities are
  55.4% in the NFL and 57.3% in the NBA. Neutral matchups are 50%.
- For unpriced regular games, blend game-day and eight-week predictions
  linearly by days remaining. At four weeks each counts half. From eight
  weeks onward use the distant estimate alone. Playoff games use current
  ratings, including completed postseason scores. A usable game price still
  takes priority in the [live forecast](forecasts.md).
- The first experiment applied game-day weights at all distances. Eight-week
  accuracy was 60.46% for NFL and 63.65% for NBA. Midseason field Brier scores
  were 0.16036 and 0.09992. We added the second horizon after reviewing that
  experiment. The follow-up results are exploratory and need a fresh season
  for independent verification.

## Data and reproduction

The offline downloader reads public ESPN [NFL](https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates=202109&limit=500)
and [NBA](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=202110&limit=500)
scores. Preseason win totals come from [Sports Odds History by Covers](https://www.covers.com/sportsoddshistory/nfl-win/?y=2021&sa=nfl&t=win)
and [Basketball Reference](https://www.basketball-reference.com/leagues/NBA_2022_preseason_odds.html).
Only the preseason columns are used. Historical books can differ from the
current season's frozen sources. The test excludes archived game prices,
futures and player brackets. It measures the fallback model and simulator.
It cannot establish live leaderboard point accuracy or group win calibration.

Start with five seasons beginning in 2016. Fit on completed regular-season
games from earlier seasons, predict the next season and expand the training
window each year. All games sharing a game day (10:00 UTC boundary) get
predictions before any scores from that day are applied. Four held-out NFL
ties update records but are excluded from binary scoring. The canceled
2022 Buffalo–Cincinnati game, exhibitions and NBA Cup finals are excluded.
NBA season IDs use the ending year. The worker's final weights use all ten
completed seasons in each league.

From a configured checkout, run the following commands in PowerShell.

```powershell
.\.venv\Scripts\python.exe scripts\forecast_history.py
.\.venv\Scripts\python.exe scripts\backtest_forecast.py
```

The first command caches public inputs under `.backtest-cache`. The second
runs offline and writes `.backtest-cache/metrics.json`. Use `--skip-field`
for a quick game-only run. Use `--write-model` to regenerate
`backend/lambda/forecast_coefficients.json` after reviewing the inputs.
No credentials, paid data, new services or runtime dependencies are required.
