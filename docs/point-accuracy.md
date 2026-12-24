# NFL and NBA point accuracy

The leaderboard estimates the final score of a submitted bracket. The model
selection target is mean absolute error (MAE), measured in final points. An
estimate of 170 for an actual score of 154 contributes 16 points of error.
Bias uses the signed difference, so positive values mean overestimation.

## Five-season replay

The experiment generated 500 legal preseason brackets per league per year,
half with more upsets. Each model saw the same 5,000 brackets over NFL
2021–2025 and NBA 2021–22 through 2025–26. At midseason we used scores
through the day before the middle fixture. At playoff start we locked the
first-round field after the NBA Play-In and before any playoff wins.
We scored all brackets with the app's final scorer using that year's frozen
preseason totals. These are simulated participants. Only five sets of real
outcomes per league underlie all those brackets.

| League and cutoff | Scoring | Previous MAE | Selected MAE | Selected bias | Within 20 points |
| --- | --- | ---: | ---: | ---: | ---: |
| NFL midseason | Classic | 23.63 | 21.62 | +9.39 | 55.96% |
| NFL midseason | Upset Edge | 18.00 | 16.67 | +7.72 | 67.32% |
| NFL playoff start | Classic | 14.80 | 13.87 | +0.19 | 79.36% |
| NFL playoff start | Upset Edge | 10.83 | 10.23 | −0.12 | 89.24% |
| NBA midseason | Classic | 18.96 | 18.62 | +3.86 | 61.52% |
| NBA midseason | Upset Edge | 14.00 | 13.80 | +1.99 | 77.48% |
| NBA playoff start | Classic | 14.98 | 14.98 | +0.46 | 75.16% |
| NBA playoff start | Upset Edge | 11.41 | 11.41 | −0.09 | 87.24% |

### Model choice

Each column after Previous gives the share of draws using the fitted model.
The remaining share uses the record model. Each cell averages the two scoring
modes and five seasons equally. Each endpoint used 10,000 simulations per
season per cutoff. Blends combine their probabilities before scoring. In
live use each draw follows one model so everyone in a group shares outcomes.

| League and cutoff | Previous | 0% | 25% | 50% | 75% | 100% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| NFL midseason | 20.815 | **19.145** | 19.450 | 19.836 | 20.295 | 20.839 |
| NFL playoff start | 12.811 | **12.049** | 12.167 | 12.341 | 12.560 | 12.821 |
| NBA midseason | 16.478 | 17.220 | 16.888 | 16.606 | 16.375 | **16.206** |
| NBA playoff start | **13.198** | 14.422 | 14.024 | 13.697 | 13.445 | 13.270 |

- The NFL record model combines actual wins with six games' worth of preseason
  expectations and multiplies home win odds by 1.22 outside neutral venues.
  The NBA uses the [fitted team model](forecast-backtest.md). The app uses
  the midseason choice until all seeds lock, then the playoff choice.
- Before seeds lock, all candidates use improved tiebreaks and team strength
  variation. Each simulated team gets a persistent log-odds adjustment of
  minus one step, zero or plus one step with probabilities 25%, 50%, 25%.
  Steps of 0.25 NFL and 0.18 NBA are assumptions. A matchup uses the
  difference in the two adjustments. Available game lines take priority.
  After seeds lock the previous model without variation remains an option
  and won for NBA. The previous model uses fitted strengths for both leagues.
- [NFL](https://www.nfl.com/standings/tie-breaking-procedures) ordering
  separates division winners from wild cards and considers head-to-head,
  division, conference and common games where applicable. [NBA](https://www.nba.com/standings)
  ordering uses division winners, head-to-head and division and conference
  records. These are approximations. Remaining ties use a seeded draw.
  Official seeds and confirmed results always take precedence.
- The table shows model selection on the same five seasons. The CSV also
  reports a rolling comparison. Each year's mix is selected using only earlier
  replay seasons, starting in year two. Across those four seasons Classic
  midseason MAE moved from 25.30 to 23.77 NFL and 19.20 to 18.89 NBA.
  The model design itself reflects these historical experiments. Future
  seasons are needed to measure how well the gains hold up.
- The replay uses the eventual fixture list and excludes historical game
  lines and futures, which can affect the live leaderboard. We do not
  know the accuracy on actual entrants until their season finishes.

## Reproduction

Use the configured checkout and run the following commands.

```powershell
.\.venv\Scripts\python.exe scripts\forecast_history.py
.\.venv\Scripts\python.exe scripts\backtest_points.py
```

Inputs include the [score and preseason sources](forecast-backtest.md) and
ESPN historical [NFL](https://site.web.api.espn.com/apis/v2/sports/football/nfl/standings?season=2021&seasontype=2&type=3&level=2&sort=playoffseed:asc)
and [NBA](https://site.web.api.espn.com/apis/v2/sports/basketball/nba/standings?season=2022&seasontype=2)
standings. The replay runs offline after download. Inspect
`.backtest-cache/points-nfl.csv` and `.backtest-cache/points-nba.csv`.
Use `--sport nfl` or `--sport nba` for one league. Use `--write-policy`
with both leagues at full size to regenerate `backend/lambda/forecast_policy.json`.
Weights for each simulated season are fitted on prior seasons alone.

## Weekly measurement on real brackets

On the first successful forecast capture each ISO week (UTC), the worker
stores compressed team award probabilities, timestamp, model and feed counts
in the existing results table. The season keys are 400000 plus NFL year and
500000 plus NBA ending year. The data preserves the effects of live prices
without storing identities, user picks or individual scores. A failed capture
leaves the published forecast intact and the next refresh can retry.

After the champion is official, the scheduled API task recomputes weekly
projections using those probabilities and the same scoring functions as the
leaderboard. It includes retained complete entries whose latest save was no
later than that forecast. Later edits, demo users and entries deleted before
settlement are excluded. Consequently cohort sizes can differ by week.

The private cache record `forecast-accuracy:v1:{sport}:{season}` contains
weekly aggregate count, MAE, signed bias, root mean squared error and the
percentages within 10 and 20 points by mode. Empty cohorts have a zero count.
Official result corrections trigger recalculation. No additional services,
keys, paid data, public endpoints or user-level history are introduced.
