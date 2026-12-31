# Development guide

Start with the [README](../README.md) for what the app does. This guide explains
where to make changes and how to check them.

## Setup and checks

The supported toolchain is Windows, Node.js 24, Python 3.13, and Terraform 1.15.7.
Run setup once in each checkout or worktree:

```powershell
.\scripts\setup.ps1
```

Setup creates the local Python environment, installs email and analytics
provider dependencies, and initializes Terraform for validation without a
remote backend. Use `.venv\Scripts\python.exe` for Python commands; the Windows
Store launcher is not supported.

Choose checks based on the files you changed:

```powershell
.\scripts\check.ps1 -Scope All
.\scripts\check.ps1 -Scope Backend
.\scripts\check.ps1 -Scope Frontend,Terraform
```

| Scope | Checks |
| --- | --- |
| `Frontend` | Syntax of every top-level frontend JavaScript file and all `backend/test_*.cjs` tests |
| `Backend` | Syntax of every top-level Lambda Python file and all `backend/test_*.py` tests |
| `Email` | Custom email sender tests |
| `Terraform` | Formatting and validation of bootstrap, dev, and prod configurations; AWS-mocked analytics plan tests for both environments |
| `All` | Everything above |

`scripts/check-frontend.cjs` is shared by local checks and both deployment
workflows. Add browser regression tests as `backend/test_*.cjs`; they are
picked up automatically. Email tests remain a separate scope because they
require the email sender's dependencies. Python tests also discover new
`test_*.py` files automatically.

Some Python tests create temporary Terraform fixtures to evaluate the actual
security headers and asset versions. These tests need a writable temporary
folder and the Terraform executable. Tests do not require live AWS access.

## Frontend code map

See [frontend modules and sharing](frontend-modules.md#responsibilities-and-loading)
for each script's responsibilities and the pages that load it. Most scripts
share globals such as `state`, `elements`, and sport configuration. Check the
script order in the relevant HTML before moving a function. The sharing dialog
loads its own ES modules on demand.

When adding a frontend asset, check the explicit upload manifest in
`terraform/modules/app/main.tf`. The deployment regression test verifies that
local scripts referenced by HTML are published. `auth-config.js` is generated
for each deployed environment; the checked-in copy supports local previews.

To preview the public-name dialog locally, open
`http://localhost:8000/?preview=leaderboard-name` after starting the README's
static server.

## Backend code map

| File | Responsibility |
| --- | --- |
| `app.py`, `api_utils.py` | Lambda entry point, authentication, API routes, and JSON handling |
| `league.py` | Request-local sport, conferences, division membership, and prediction deadlines |
| `predictions.py` | Bracket validation and saved predictions |
| `profiles.py` | Public profiles and unique name reservations |
| `groups.py` | Group settings, membership, commissioner actions, and season archives |
| `scoring.py` | Season results and scoring for both sports and modes |
| `leaderboards.py` | Standings, ranks, and public brackets |
| `storage.py` | DynamoDB tables, paginated reads, and leaderboard cache invalidation |
| `win_totals.py` | Win projections, caching, and fallback values |
| `results_dispatcher.py` | Runs scheduled NFL and NBA ingestion independently |
| `results_updater.py` | NFL results ingestion and guarded manual corrections |
| `nba_results_updater.py` | NBA daily game ingestion, Play-In qualifiers, and series results |
| `forecast_model.py`, `forecast_ratings.py`, `forecast_standings.py` | Season simulations, team ratings, and simulated standings |
| `forecast.py`, `ceiling.py` | Projected points, group win probabilities, and maximum attainable scores |
| `forecast_tracking.py` | Weekly forecast snapshots and end-of-season accuracy |
| `admin_analytics.py` | Admin authorization and report caching |
| `season_analytics.py` | Season summaries of saved predictions and group participation |
| `analytics_providers.py` | CloudWatch, GoatCounter, and Search Console reports |
| `goatcounter_sessions.py` | Sanitizes provider exports and estimates sessions |
| `engagement.py` | Anonymous aggregate active-time counters |

API Gateway validates Cognito JWTs. The API takes the user identity from those
verified claims, never from a submitted user ID. Brackets are validated on the
server before storage. See [browser and bracket security](browser-security.md)
for request shapes, token handling, and response headers.

`?sport=nba` selects NBA; a missing sport selects NFL. The backend's `SPORT`
context variable is reset after each request so a warm Lambda cannot carry a
sport choice into another request. Shared scoring fields retain legacy names
such as `wildCard` and `superBowl`; NBA labels are translated for display.

Cognito handles sign-in directly. Verification and password recovery stay in
the app. The Node email Lambda decrypts Cognito messages and sends them through
Resend.

Edit NFL alignment in `backend/lambda/league.py`, then run
`.\.venv\Scripts\python.exe scripts\sync_nfl_teams.py` to refresh the static
browser copy. The backend checks compare both lookup directions with the browser.

## Saved data and history

DynamoDB holds predictions, public profiles, groups, results, and caches.
Account names and group memberships are shared across sports; predictions and
results are separated. NBA uses season-specific prediction keys and a numeric
results-key namespace. See [NBA ingestion](nba-results-ingestion.md) for the
exact formats.

Group writes use conditional expressions to protect names, memberships, and
commissioner changes. `commissioner_condition()` centralizes current and legacy
ownership checks. Check ownership before deleting related group records.
Duplicate join requests keep the original membership timestamp.

Deletion still uses several DynamoDB writes. If storage fails after removing
the group record, cleanup may leave orphaned memberships or history. A durable
cleanup job or transaction would be a separate improvement; keep this failure
case in mind when changing group storage.

Group history is an immutable snapshot taken after final results, rather than
an estimate from current standings. See [group history](group-history.md).

## Analytics

The private page `/admin/analytics` combines the environment's AWS activity and
season data with separately configured Google Search Console reports. Both environments have GoatCounter traffic reports isolated by fixed page labels on
the existing site. Active-time reports remain development-only. Provider credentials
stay on the server, and access requires Cognito admin membership. See
[admin analytics](admin-analytics.md) for setup and metric definitions.

Analytics uses no cookies, browser analytics storage, consent banner, or optional
provider scripts. GPC and DNT suppress GoatCounter and first-party collection;
private admin pages do not collect it. Essential Cognito sign-in storage remains.
Product events retain coarse action and sport labels, without account IDs,
emails, visitor/session IDs, queries, invite codes, or picks. CloudWatch reports
aggregates. GoatCounter exports support traffic and estimated session duration;
missing coverage is reported as unavailable. Search Console is server-only.

## Deployment and demo data

Follow [AGENTS.md](../AGENTS.md) for Git and AWS rules. Development changes go to
`dev`, whose GitHub Actions workflow checks and deploys the development
infrastructure. Production uses `prod` and requires explicit promotion.
Routine deployments use GitHub Actions' temporary OIDC credentials.

The [production promotion checklist](production-promotion.md) tracks dev-only
behavior, including randomize picks and the reopened NFL testing window, and
the checks that keep those behaviors out of production.

Each environment serves static files from a private S3 bucket through
CloudFront, with API Gateway in front of the Python Lambda. Terraform manages
these resources; private analytics reports are served at `/admin/analytics`.
CloudWatch Logs and standard AWS/Lambda/API metrics remain available. See the
[infrastructure guide](../terraform/README.md) for bootstrap, state migration,
Resend configuration, and required GitHub environment settings.

Dev deployment seeds sixteen demo participants and two private groups:

| Group | Demo password |
| --- | --- |
| Demo Sunday Huddle | `HuddleDemo26!` |
| Demo Gridiron Rivals | `RivalsDemo26!` |

These are DynamoDB demo records, not Cognito accounts. Production is never
seeded. Local screenshots are ignored and should stay out of commits.
