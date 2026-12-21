# Admin analytics product contract

This document covers the private `/admin/analytics` surface in dev and production. It records implemented behavior, not a new roadmap. The deployment, provider configuration, and security setup guide remains [admin-analytics.md](../admin-analytics.md).

## Audience and access

The dashboard serves the developer with existing Cognito `admin` membership. Ordinary users cannot view its reports. The browser's group check is a navigation hint; the API verifies the authenticated token and admin membership before serving aggregate data. Missing access, sign-out, or lost admin membership clears rendered reports and returns to the public home page. Restoring the page from browser history triggers another access check and report load.

## Reports and interpretation

Four independently loaded sections show Traffic (GoatCounter), PredictPlayoffs activity (AWS), Seasons (DynamoDB), and Google Search (Search Console), in that order. A sticky tab bar displays one section at a time and indicates each provider's readiness. Activity and seasons cover the signed-in environment. Traffic covers only public pages in the signed-in environment, using the existing GoatCounter site with separate fixed production page labels. Active time uses each environment's own aggregate counters; search queries production hosts using server-side credentials. Selected-range totals, daily metric selectors and directly visible breakdown tables answer the main questions. Sessions and rates are not additive. Provider dates, timezone, freshness and missing coverage remain explicit.

Activity totals are grouped into accounts/access, brackets, and groups. Search has a selector for query, page, country, or device; each selection retains the full returned table without another API request. Tables scroll locally with sticky headers. The selected section and metrics survive date updates in memory; they are not written to browser storage.

Seasons also shows current group scoring modes in captioned NFL and NBA tables,
with Classic and Upset Edge group counts and percentages of all current groups
supporting that sport. Empty groups are included; both-sport groups count once
per sport. Per-sport mode overrides the legacy shared mode, with missing modes
defaulting to Classic and `vegas` meaning Upset Edge. Missing sports means NFL.
Zero-group percentages are Unavailable. Date filters do not change this snapshot;
the existing private 15-minute cache and environment-specific scan apply.

Traffic and Search present selectable totals above a two-series chart with color-coded axes and a shared tooltip. Activity supports an optional comparison metric. Trend graphs use native SVG and show the nearest day's exact date/value on pointer hover or touch. Each graph is one keyboard stop: Left/Right move by day, Home/End go to range boundaries, and Escape dismisses the tooltip. Focused values are announced politely for screen readers. Missing days show Unavailable, while measured zeroes show 0. Exact values remain accessible through chart keyboard controls, and daily charts retain gaps without inventing data. Page breakdowns use a pie chart with all valid returned pages, counts and percentages in a focusable legend; slice hover/tap and legend focus expose a readout. Percentages describe returned pages only. Session durations use hours, minutes and seconds. View data disclosures and duplicate chart tables are removed; bracket and search tables remain directly visible. Charts adapt to their visible panel width; observers are released on refresh, metric changes, and loss of access.

Only aggregates reach the browser. Analytics are cookieless and honor GPC/DNT; authentication storage is unchanged. Active-time measurement starts automatically on public dev pages, with no consent UI or state.

## Range and refresh behavior

The initial range is the last 28 completed UTC days. Presets offer 7, 28, or 90 days; editing either date selects custom dates. The server accepts both bounds together, ordered and within the past year, for at most 93 inclusive days and no later than today. Provider labels communicate the actual report timezone.

Submitting **Update reports** disables the button, clears the previous reports immediately, announces loading, and marks the report region busy. The provider requests then resolve independently. Available reports remain useful when another provider is unavailable or needs setup. Each section distinguishes ready, cached, unavailable, and setup-needed states; a final status gives the number of available providers and explains retry/cache behavior. Missing metric values display **Unavailable**, never a fabricated zero; empty tables explain that no data was reported.

## Surface commitments

Retain the Predict Playoffs header, branding, shared fonts, colors, and controls. Organize semantic metric definition lists and captioned tables by provider. Keep range controls keyboard accessible, loading updates politely announced, and table overflow local to each table. The report workspace uses blue and purple chart controls with light and dark palettes.

## Ground truth

Primary UI evidence: `frontend/admin-analytics.html`, `frontend/admin-analytics.css`, `frontend/admin-analytics.js`, and shared `frontend/styles.css`. Range/security and provider constraints are corroborated by `backend/lambda/admin_analytics.py` and `backend/lambda/analytics_providers.py`. These documents do not authorize production deployment or broaden access.

Source captions are concise: GoatCounter, First-party AWS, and Google Search Console with its domain. The dashboard footer links only to the privacy policy. Shared picks, leaderboard and scoring views receive fixed NFL/NBA analytics paths. The pie legend names each sport; historical unsplit paths explicitly say sport not recorded. No new cookies, storage or raw URL fields are introduced.

The AWS section shows total active engagement time across public page visits, a daily chart option, and a directly visible page/sport table. Hours, minutes and seconds appear in totals, tables and tooltips; chart axes use compact time units. Idle time after one minute and background tabs are excluded. This is a total, not average session duration. Estimated active engagement time per session divides the total by GoatCounter range-wide distinct sessions for matching selected dates. The estimate note explains different page coverage, delivery and freshness; no individual sessions are matched. Missing or zero sessions make the estimate unavailable while the active-time total and breakdowns remain visible. Missing measurements stay unavailable, and the note explains idle-time and privacy-signal exclusions. The Today preset includes new measurements; completed-day ranges exclude today.
