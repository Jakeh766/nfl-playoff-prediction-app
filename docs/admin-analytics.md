# Admin analytics

Open `/admin/analytics` in either environment with an existing Cognito user in
that environment's `admin` group. After explicitly approved production promotion,
production is at `https://predictplayoffs.com/admin/analytics`.
The unindexed static shell contains no reports, credentials or public tracking.
Every report requires API Gateway-verified Cognito claims and server-side admin
authorization. Admins can open **Trust this device** and confirm their password to remember analytics
for up to 90 days in this browser. Use **Forget this device** to revert to the regular
seven-day session. The dedicated client is accepted only on analytics API routes.

## Production preview on dev

Dev admins can select **Production data** or bookmark
`/admin/analytics?preview=production` on dev. The plain URL uses dev data.
The switch applies to all four reports, including active time and sessions.
It does not switch logins or change where the app writes player activity.
Anyone granted dev admin membership can see production summaries.

The dev backend role can start queries on the production backend log group.
The application runs a fixed aggregate query. IAM limits the group, but
cannot restrict the query text to aggregates. DynamoDB access is limited to
monthly engagement keys and scans of specific reporting fields in production
predictions and groups. Member identifiers are used in memory for deduplication.
Only the summaries are returned and cached under separate `preview:prod:` keys
in dev, with the same freshness and retry rules as ordinary reports.

The preview uses dev provider credentials with the production public paths
and Search Console host filter. The production GoatCounter start time is
2026-10-08 19:55:05 UTC. Keep that cutoff aligned with production if tracking
is reconfigured. No production SSM access or production writes are granted.
To retire the preview, remove the dev preview policy and prefix together with
the source control on the dashboard.

## Four sections

| Section | Source and coverage | Reports |
|---|---|---|
| Traffic | GoatCounter public pages in the selected environment; fixed production labels exclude dev traffic | Distinct visitors/sessions, raw pageviews, pageviews by page, daily sessions/pageviews, estimated session duration |
| PredictPlayoffs activity | The selected environment's AWS product events and aggregate active-time counters | Sign-ins, accounts created/deleted, brackets created/completed/saved by NFL/NBA type, groups created, direct joins and invite joins; each by day and selected-range total. Total active engagement time, an estimated active time per session, and active time by day, page and sport in both environments |
| Seasons | The selected environment's retained DynamoDB brackets and group competition records | Saved brackets, competing groups, unique people competing, group entries, average competitors per group and largest group, for each NFL/NBA season; current group scoring-mode counts and percentages by sport |
| Google Search | Separately configured Search Console property; production queries only production hosts | Clicks, impressions, CTR, average position, daily history, top query/page/country/device rows |

The default is 28 completed days. Today (UTC), 7/28/90 completed days and custom
ranges are available; the server accepts up to 93 inclusive days within the last
year. Traffic/activity dates are UTC; Search Console uses Pacific dates and final
web-search data, which can lag several days. Search Console measures the connected
configured property, not the dev CloudFront hostname. Production accepts
`sc-domain:predictplayoffs.com` or `https://predictplayoffs.com/`; every production
query, including totals, filters pages to HTTPS `predictplayoffs.com` and
`www.predictplayoffs.com`, excluding development or other subdomains.

Use the Traffic, Activity, Seasons, and Google Search tabs to switch sections without
reloading reports. Activity totals are grouped by accounts/access, brackets, and
groups. The Google Search breakdown selector switches among query, page, country,
and device tables.

The **Seasons** tab covers all retained seasons, independently of the date filter.
NFL seasons use the regular-season start year; NBA seasons display both years
(for example, 2026–27). A competing group has at least one member with a saved
bracket for that sport and season. People competing counts unique members with
brackets, including commissioners; group entries counts each person once per
group. Average and largest group sizes use these competitors, excluding members
without brackets. Empty groups do not compete. Completed seasons use archived
competition entries rather than today's memberships. Both-sport groups count
separately for NFL and NBA. Missing historical bracket totals show unavailable.

**Current group scoring modes** shows Classic and Upset Edge counts and percentages
separately for NFL and NBA, with each sport's total groups in its table caption.
The denominator includes all current group records supporting that sport, even
empty groups or groups without saved brackets. A both-sport group counts once in
each sport's breakdown; membership and archived competition records do not count
as groups. Deleted groups are absent. These are current snapshots, independent
of the date filter, cached privately for up to 15 minutes.

The app stores modes as `scoringOptions[sport]`, falling back to the legacy shared
`scoringOption`, then `"classic"` when missing. The breakdown follows that same
precedence: `"vegas"` means Upset Edge; other values use Classic scoring.
`scoringMode` is the display concept, not a new stored field. Groups without
`sports` retain the app's NFL-only default. If a sport has no groups, both counts
are zero and percentages show Unavailable because there is no denominator.
The existing projected group scan supplies this data; no tracking, extra scans,
tables, IAM grants, or personal/group identifiers are added to the report.

Saved bracket totals count retained records, excluding unsaved builds and deleted
brackets; they cannot reconstruct every bracket ever created. Legacy NFL records
without season metadata belong to the configured NFL season. New saves record
their sport and season explicitly. Historical competitions exist only where
archives were retained. The report uses two paginated, projected table scans with
a shared ten-second time budget and a 100-page limit per table; incomplete scans fail instead of returning partial
totals. The normal admin policy grants `dynamodb:Scan` on its own groups table. The separate dev preview policy limits production scans to reporting fields. Its private
15-minute cache is shared across date selections. No names, account IDs, group IDs,
passwords, invite codes or picks are included in the report.

Traffic starts with sessions and pageviews. Search starts with clicks and impressions.
Select one or two metric cards to change the chart. Activity has two metric selectors.
The blue line uses the left scale and the dashed purple line uses the right scale.
Changing dates preserves the selection. The daily chart omits cumulative totals.
Hover or tap a graph for its nearest day's exact value. Focus a graph
and use Left/Right, Home/End, or Escape to explore or dismiss the readout with a
keyboard. The selected section and metric survive date updates only in
memory, without analytics storage or extra provider calls. Pageviews by page use a
pie chart with exact counts and percentages in its keyboard-accessible legend;
hovering or tapping a slice also shows its values. Percentages cover returned
pages only. The fallback report labels its counts as unique visits by page.
Session duration displays hours, minutes and seconds (4,604 seconds becomes
1 hr 16 min 44 sec). Bracket and search breakdown tables are directly visible;
there are no View data disclosures or duplicate chart tables. Missing values
remain unavailable; blank days in Search Console are unreported, not zero.
Breakdowns can omit anonymized queries and lower-ranked rows and need not sum to
totals. CTR and position use provider aggregates, never averages of row percentages.
Providers measure different audiences; do not add their totals.

Shared picks, leaderboard and scoring pages record a fixed sport path, such as
`/nba/leaderboard` or `/nfl/leaderboard`, based only on the displayed sport.
These are analytics labels, not new website routes. No raw query string is sent.
The pie legend displays “NBA leaderboard” and “NFL leaderboard”. Older shared-page
counts say “sport not recorded”; their sport cannot be reconstructed. New labels
appear as GoatCounter receives views and refreshes its hourly session export.

## Collection and interpretation

Admins can turn on **Exclude my dev visits** on dev or **Exclude my visits**
on production. The preference applies to everyone using that browser profile
on the current origin, including signed-out visits. Dev's production preview
still controls dev visits only. Repeat on each browser and site as needed.
Sign-out and forgetting a trusted device leave the preference intact.
Turning the switch off or clearing site data removes it.

Only the dashboard writes the local preference (`pp_exclude_visits=1`).
Public pages check it before loading GoatCounter or sending pageviews,
product activity and active time. Blocked storage suppresses collection.
Open tabs running this version discard pending active time on exclusion.
The setting leaves historical data, saved records, Seasons and Google Search
unchanged. It never sends a browser identifier or the preference to the API.

There are no analytics cookies, localStorage/sessionStorage identifiers, consent
state, banners or opt-in controls. A targeted public-page migration expires legacy
analytics cookies and removes only the old analytics consent/visitor/session keys.
It creates no new storage. Cognito sign-in storage, preferences and drafts remain.
GPC/DNT disable GoatCounter and first-party collection, including signals enabled
after page load. The AWS endpoint honors `Sec-GPC: 1` and `DNT: 1` headers. No
account/email/IP/browser IDs, invite codes or picks enter product analytics logs.

First-party events are browser-reported successful actions, not database totals.
`bracket_created` means the first valid bracket build; completion is transition
to all winners selected; saves are successful save operations, including repeats.
Bracket events carry only `bracketType: nfl|nba`. Deletions are reported after
Cognito deletion succeeds. Direct group joins and invite joins are separate.
Historical `bracket_started` is counted as created; historical events without a
type are shown as historical / unknown. New deletion/type metrics cannot be
backfilled. One bounded CloudWatch query returns daily/event/type aggregates.
The old AWS traffic/daily visitor collector is removed; existing TTL items expire
under their existing settings. No new tables, schedules or IAM grants are needed.
The redundant custom CloudWatch analytics dashboard and its Terraform outputs
are removed. CloudWatch Logs, the private AWS activity reports, and standard
AWS/Lambda/API metrics remain in place.

### Active engagement time

Measurement starts automatically on configured public dev and production pages. Terraform's `active_engagement_enabled` boolean defaults to true in both environments and controls the public `activeEngagementEnabled` flag and Lambda `ACTIVE_ENGAGEMENT_ENABLED` flag. Both runtime guards fail closed when missing or disabled; unknown environments and private pages remain excluded. No SSM setting or provider credential is needed for this collector. GPC/DNT prevent
collection and discard pending time if enabled later. There is no consent UI or
state, and Cognito is not used by the collector.

Time counts while the page is visible and focused, with a trusted click, key press,
scroll or touch within the preceding **60 seconds**. The initial foreground visit
and returning focus start an active interval. No input values or coordinates are
read. A five-second timer samples time; intervals are sent about every 30 seconds
and on blur/hidden/pagehide. Pagehide stops sampling; browser-history restoration
restarts it if privacy signals permit. Delivery is best effort, without retries,
visitor IDs, credentials or referrers; missing deliveries undercount.

The existing `POST /api/analytics` accepts exactly `event: active_time`, an allowlisted
public `page`, fixed `sport`, and integer `milliseconds: 1..60000`. Environment/configuration validation
and privacy headers apply before persistence. Public browser reports can be forged;
these are approximate product insights, not billing or security measurements.

Atomic DynamoDB increments reuse each environment's own existing report-cache table and its
GetItem/UpdateItem permissions. Monthly `engagement:v1:YYYY-MM` items contain bounded
day/page/sport counters, expiring 367 days after the month ends. No individual
measurements are stored or logged. Intervals are attributed to their UTC receipt
day. Reports need at most four small reads. The
existing 15-minute cache applies; a counter-read failure leaves product activity
available and marks only active time unavailable.

**Total active engagement time** is the selected-range total across public page visits,
not an average per visitor or GoatCounter session duration. The daily chart selector
and **Active time by page** table show hours/minutes/seconds with hover, tap and
keyboard readouts. Missing days are unavailable, not zero. Choose **Today (UTC)**
for new measurements; the default completed-day range excludes today. Production history begins with deployment of this collector; missing days cannot be reconstructed. Earlier dev totals include only the former opt-in visits.

**Estimated active engagement time per session** = total active engagement seconds ÷
GoatCounter **Distinct visitors / sessions** for the same selected inclusive UTC dates
and environment. The dashboard combines the two already-authorized reports in memory;
no extra provider requests, session matching, identifiers or persistent data are added.
It uses the range-wide session count, never a sum of daily sessions or per-page visits.
It is an **estimate**, not a measured average for matched sessions: page coverage,
best-effort delivery, receipt-day attribution, privacy-signal exclusions and freshness
differ between the first-party collector and GoatCounter's hourly export.
Missing active measurements, unavailable/refreshing Traffic, mismatched dates, and
zero or invalid distinct sessions leave the estimate unavailable. A measured zero
active-time total with positive sessions yields zero. Active totals and page/sport
breakdowns remain available if Traffic fails. The existing 15-minute active-time
cache and hourly session export can represent different snapshots within the range.

GoatCounter temporarily links a random cookieless session identifier in memory to
site + IP + User-Agent for up to eight hours. It estimates short-lived sessions,
not exact people or returning users. Shared networks/browser combinations can
merge people; network/browser changes can overcount. **Distinct visitors / sessions**
is one metric: each session counts once across all public pages and selected UTC
dates. Daily sessions deduplicate per day; they must not be summed for range uniques.

Raw pageviews include repeat page loads, unlike standard unique visits per page.
Session duration is mean elapsed time between first and last recorded public
pageview within selected dates, including single-page sessions as zero. It is
not engagement time: time after the last pageview is unknown and sessions at date
boundaries are clipped.

Enable **Sessions** and **Individual pageviews** in GoatCounter Settings > Data
collection. Record the actual uninterrupted collection start in `sessions_started_at`
(timezone-aware ISO 8601 UTC). If records are purged or collection disabled, update
this timestamp for the next uninterrupted start. Earlier historical ranges show
unavailable totals; measured days remain visible. First day and today are partial.
When exports are unavailable, standard per-page unique visits remain available
with an explicit fallback label; they are not raw pageviews.

## One-time development AWS setup

1. **Before the first dev deployment**, have your authorized bootstrap administrator apply `terraform/bootstrap` through the established bootstrap process. Its dev policy permits Cognito `CreateGroup`, `GetGroup`, `UpdateGroup`, and `DeleteGroup`, restricted to development-tagged pools. No local application Terraform apply is part of normal deployment.
2. Let GitHub Actions deploy `dev`, or rerun its deployment after the prerequisite is complete. Terraform manages the `admin` group and an on-demand DynamoDB report cache separately in each environment. If the dev pool already has an `admin` group, import it into `module.nfl_app.aws_cognito_user_group.admin[0]` through your established dev Terraform process (Cognito import ID: `<dev-pool-id>/admin`).
3. In the AWS console, select the **development** Cognito pool and add your existing verified user to `admin`. Terraform grants nobody membership automatically. The browser and backend cannot assign memberships. Existing JWTs can retain membership for their one-hour lifetime; the JWT authorizer does not perform a live group lookup or token revocation check on every request. Plan membership removals accordingly.
4. In Systems Manager → Parameter Store, create two **Standard SecureString** parameters in `us-east-1`, using the default AWS-managed `aws/ssm` encryption key. Enter credentials directly in the console, never in Git, frontend files, Terraform variables, deployment logs, or chat.

The existing dev group is adopted by the declarative import in `terraform/envs/dev/imports.tf`, using `us-east-1_aoY8qzW0r/admin`. GitHub Actions plans and applies the import with the existing dev OIDC role and remote dev state; no local apply is needed. The import preserves group membership and permissions. Its first plan may update the group's description in place, but must not create, replace, or delete the group. After applying, rerun the dev deployment and verify its plan refreshes the group from state without creating it. Keep the idempotent import block as a record of the adoption; it has no effect once the group is in state.

## Production setup and promotion

1. A separately authenticated bootstrap administrator must plan and apply
   `terraform/bootstrap` before production promotion; see
   [the bootstrap process](../terraform/bootstrap/README.md). The production
   OIDC role needs the four Cognito group lifecycle operations against pools
   tagged `Project=nfl-playoff-predictor`, `Environment=prod`, plus table
   lifecycle/read-metadata operations on exactly
   `nfl-playoff-predictor-admin-analytics-cache`. No group-membership, SSM-value,
   DynamoDB-data, or additional dev-resource permissions are added to it.
   Existing API, S3, Lambda-role and log permissions cover the other additions.
2. Review a refreshed production Terraform plan using the existing authorized
   deployment process and production remote state before applying. The constrained
   `codex-audit` role cannot read production state or inspect IAM policies; mocked
   test plans are configuration checks, not live plans. Stop if a plan destroys or
   replaces the Cognito pool, databases, API, distribution, or any unrelated
   resource. Expect the group, cache, runtime policy, two JWT routes, three
   admin frontend objects, Lambda configuration/code and related asset versions.
   The shared Lambda archive also updates the results-updater's code hash.
   Public HTML updates reflect the shared asset version without changing guards.
   If production already has an unmanaged `admin` group, adopt it with a
   production-specific declarative import using `<production-pool-id>/admin`;
   never copy the dev import or membership into production.
3. Promote only when explicitly authorized, using
   [production promotion](production-promotion.md). Production GitHub Actions
   packages the same Linux/Python 3.12 Google dependencies as dev and applies
   only the production root. Pushing `dev` does not deploy production.
4. Create/populate the two production parameters listed below privately.
   Terraform manages their names and read permissions, not secret values.
   Missing config/credentials shows Google Search as setup needed; AWS reports
   remain available. Do not copy dev service-account keys or provider tokens.
5. After deployment, in the AWS Console select **US East (N. Virginia)**, open
   **Amazon Cognito → User pools**, and select production pool
   `nfl-playoff-predictor-users` (confirm its ID against production Terraform's
   `cognito_user_pool_id` output). Choose **Groups → admin → Add users**,
   select your existing production user, and choose **Add**. Terraform creates
   an empty group and never assigns users. No IAM role needs to be attached to
   the group. Sign out and back in at `predictplayoffs.com` for new group claims,
   then open `/admin/analytics`. Do not select the `-dev-` pool.

Production reads `nfl-playoff-predictor-predictions`,
`nfl-playoff-predictor-groups`, `/aws/lambda/nfl-playoff-predictor-backend`, and
its own cache/pool/client/parameters. Dev retains the `nfl-playoff-predictor-dev`
prefix. GoatCounter traffic runs on allowlisted public pages in both environments,
respecting GPC/DNT without cookies, account identifiers, raw queries or invite codes.
The existing `predictplayoffs` site and read/export token are reused. Production
records fixed `/prod/...` virtual paths (`/prod` for home, matching GoatCounter's trailing-slash normalization); exports and fallback stats filter exact
environment paths. Legacy unprefixed traffic remains dev-only. Production CSP
permits only the existing GoatCounter script and count origins. First-party active-time
collection uses the same privacy behavior in both environments and each environment's own cache.

The hourly export reservation, ID, timestamp and failure code are shared in the existing dev cache.
Production has only GetItem/UpdateItem on `goatcounter-export:v1:predictplayoffs`
using a DynamoDB LeadingKeys condition; it cannot read dev reports or engagement
counters. Raw exports and session IDs stay in memory. The dev preview caches its own aggregate reports in dev. No additional site, table or schedule
is created.

Membership removal is not immediate revocation: existing JWT group claims can
last up to one hour. API Gateway validates JWTs; the backend rechecks the expected
environment's issuer/client, token times and exact `admin` claim before any
cache/provider access. It does not perform a live membership lookup.

## Server-side configuration

Use the existing Standard SecureString parameters in us-east-1:

| Parameter | Contents |
|---|---|
| `/nfl-playoff-predictor-dev/admin-analytics/config` | GoatCounter and Search Console settings |
| `/nfl-playoff-predictor-dev/admin-analytics/google-service-account` | Complete Google service account JSON key |
| `/nfl-playoff-predictor/admin-analytics/config` | GoatCounter and Search Console settings, with production collection start |
| `/nfl-playoff-predictor/admin-analytics/google-service-account` | Existing working Google service-account key reused as explicitly authorized |

Development configuration example (enter real credentials privately, never in Git or chat):

```json
{
  "goatcounter": {
    "site": "predictplayoffs",
    "token": "REPLACE_PRIVATELY",
    "sessions_started_at": "REPLACE_WITH_ACTUAL_COLLECTION_START_UTC"
  },
  "search_console": { "site_url": "sc-domain:predictplayoffs.com" }
}
```

For production, privately add the existing dev GoatCounter `site` and `token`
to the current config parameter, preserving `search_console` and other settings.
Record the production collector activation time in `sessions_started_at`, rather
than copying dev's historical start. Do not modify the Google credential parameter
or dev parameters. Production has no historical traffic before activation; use
Today (UTC) to verify new views. For overlapping dates, the dashboard reports totals from the start of tracking,
labels the partial coverage, and leaves unmeasured days blank. The active-time
estimate is suppressed for incomplete or stale traffic totals.

Create both production parameters as **Standard SecureString** in `us-east-1`
with the default AWS-managed `aws/ssm` key. The Google parameter takes the complete
Google-generated JSON key, including its `client_email` and `private_key`, entered
directly in Parameter Store. The existing working service account is reused for
production as explicitly authorized; never put credentials in Terraform, deployment variables, Git, logs, tests, docs,
frontend configuration or chat. Customer-managed encryption keys would need a
separate scoped decrypt grant; this setup uses `aws/ssm`.

For production, enable **Google Search Console API** in the production service
account's Google Cloud project. In Search Console select the verified
**predictplayoffs.com** domain property, open **Settings → Users and permissions
→ Add user**, enter the production service-account email, and grant **Restricted**
access. The already-authorized shared account requires no new Google setup. The server uses
only `webmasters.readonly`; do not grant domain delegation or project Editor.
Alternatively configure the verified `https://predictplayoffs.com/` URL-prefix
property and grant the account access to that property.

GoatCounter's shared token needs **Read statistics** and **Export**, restricted to the
connected site, without record/site/user management permissions. Google uses
`google-auth` with only `webmasters.readonly`. Enable Search Console API and add
the service account to the already verified property with performance-report
read access (Restricted is sufficient). No domain delegation or project Editor
role is needed. Obsolete provider settings are ignored and can be removed
privately from the appropriate parameter. Preserve the existing working Google setup.

The private DynamoDB cache normally uses a 15-minute freshness window, five-minute setup
cooldown and conditional refresh leases. A complete Traffic report from a snapshot
taken at least 15 minutes after the selected UTC dates ended can stay fresh until
the next UTC midnight. This avoids requesting another export for unchanged dates.
Current, partial and delayed reports never receive this extension.
Refresh errors retry after a minute.
For up to 24 hours a failed refresh can reuse the last success for that exact
report and range with its original timestamp and an explicit warning. An open
dashboard retries delayed reports twice. Traffic reads the hourly export first,
using the stats endpoints only when it needs per-page fallback data. Config reloads after five minutes.
GoatCounter builds exports in the background. On a pending export the backend
can recheck the same ID up to three times within the first four seconds,
including when the download returns HTTP 202. If the export is still running
and no previous report covers those exact dates, Traffic shows **Preparing…**
alongside unique visits per page. The dashboard retries after about 30 seconds
when all delayed reports request it. Failures use the one-minute interval.
One reservation coordinates export creation across environments, ranges and
Lambda containers. Reserving a slot leaves the current ID and timestamp intact.
The backend publishes the replacement pair together only if it still owns the
slot. A write failure allows one more conditional write of the same ID. If the
first write succeeded but its acknowledgment was lost, the backend reads back
the saved pair. If storage remains unavailable, the caller can still use the
ID it received directly from GoatCounter.

Before creating a new export, the reservation owner makes an authenticated
`GET /api/v0/me` with a two-second socket timeout. It checks only for HTTP 200
and closes the response without reading, logging or storing account or token
data. Cached reports, existing export IDs and other readers skip this check.
The [upstream investigation](https://github.com/arp242/goatcounter/issues/948#issuecomment-7789353467)
identifies a likely cause of first-request 404s. Updating a token's last-used
timestamp after 24 hours can invalidate the in-memory user lookup for that
request. The export rate limiter runs before that lookup, so making the POST
first risks spending the site's hourly opportunity without receiving an ID.

An initial 404 on the check or another GET allows one immediate read retry
unless the provider signals a delay or exhausted quota. If the check recovers,
**Definitions and coverage** records that fact. If it fails, the application
skips the POST, records a separate check failure and normally tries again
after a minute, subject to provider limits. Authentication denials and
read quota holds also pause fallback reads. A check failure alone does
not mean the export endpoint returned 404.

Each reservation sends at most one creation request with a seven-second socket timeout.
The next slot starts an hour plus five seconds after a successful response.
An uncertain outcome keeps the full reservation. The first HTTP 404 when
starting an export allows one shared retry after a minute. A second 404
within the hour restores the full hold. After waiting a full interval a
new attempt can earn one early retry again. Only the initial reservation
sets the 48-hour expiry, so its original start time can be recovered even
when a rejection changes the retry deadline. The dashboard shows both times.
A 404 when checking or downloading an existing
export never opens a creation slot. The dashboard distinguishes HTML and JSON
404 responses and flags exhausted quota without storing raw headers or bodies.

On creation, HTTP 429 requires a numeric Retry-After to shorten the wait. For both 404 and
429 the backend considers Retry-After and an exhausted quota's X-Rate-Limit-Reset,
adding five seconds to the longer delay with a one-minute minimum. An exhausted
quota without usable timing information keeps the full reservation. Other reads
retain their four-second timeout and one bounded retry for transient errors.
Requests are paced at four per second per report.

If a new ID cannot be saved, the dashboard schedules its next attempt for
the next allowed time. It can re-read the prior export for complete UTC days
when the snapshot is less than 24 hours old. A cached full report for the
exact dates takes precedence over a shorter overlap. For rolling ranges,
the dashboard can recompute totals through the last completed UTC day in
the earlier export. It identifies the covered dates, leaves later rows
unmeasured and excludes the partial report from engagement estimates.
The same CSV validation and environment filters apply. The report identifies stale data. A fixed error
code or HTTP status stays with the reservation until the next attempt so
subsequent reports can explain the failure without access to logs. An
interrupted reservation with no recorded cause is reported separately.
Exports are bounded to 2 MB compressed, 10 MB decompressed and 100,000 rows;
version, fields, row count and completion are validated. Malformed or oversized
exports never show partial counts. Raw exports/session IDs stay in server memory;
only aggregates, export metadata and the fixed diagnostic are cached. GoatCounter's
eight-hour identifying link does not delete historical random session IDs;
review its pageview retention settings separately.

Redirects are blocked, errors sanitized, responses private and no-store, and no
provider tokens reach the browser. Separate OIDC deployment, authorization
and narrowly scoped runtime permissions remain. Run `scripts/check.ps1 -Scope All`,
then push dev for GitHub Actions deployment. Verify both tabs in dev before an explicitly authorized dev → prod PR promotion; never apply locally.

References: [GoatCounter sessions](https://www.goatcounter.com/help/sessions),
[CSV exports](https://www.goatcounter.com/help/export),
[API schema](https://www.goatcounter.com/api.json),
[Search Analytics](https://developers.google.com/webmaster-tools/v1/searchanalytics/query).
