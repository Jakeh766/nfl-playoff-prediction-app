# Frontend modules and sharing

The frontend keeps its plain HTML/CSS/JavaScript architecture and clean routes.
`app.js` now owns the shared state and DOM references. Existing deferred scripts
retain their global interfaces for an incremental migration; the new sharing
implementation uses native ES modules loaded only when someone opens a card.

## Responsibilities and loading

Home covers both the NFL and NBA homepages. Main pages include every page
except admin analytics.

| File | Responsibility | Pages |
| --- | --- | --- |
| `sports.js`, `shell.js` | Sport context, routes, navigation, shared dialog markup | Main pages |
| `auth-config.js` | Environment-specific sign-in configuration | All pages |
| `teams.js` | Team data, colors, logos, empty division selections, environment flags | Main pages |
| `app.js` | Shared state and DOM references | Main pages |
| `ui.js` | Account modal focus, password visibility, toast, field validation | Main pages |
| `auth.js` | Cognito sessions, account flows, public profile | Main pages |
| `api.js` | Public/protected requests, sport overrides, expired-session handling | Main pages |
| `group-navigation.js` | Membership count and Groups navigation | Main pages |
| `group-actions.js` | Create/join group and private invitations | Home, Groups |
| `groups.js` | Group directory, standings and history | Groups |
| `group-members.js` | Member list, removal, commissioner transfer, and leaving | Groups |
| `group-settings.js` | Settings panel, competition rules, invitations and deletion | Groups |
| `prediction-window.js` | Lock state, local deadline and lock timer | Home, My Picks |
| `bracket.js` | NFL reseeding and NBA fixed bracket rules shared by editable/public brackets | Home, My Picks, Leaderboard, Groups |
| `standings.js` | Shared ranking, sorting, score formatting and season status | Home, My Picks, Leaderboard, Groups |
| `leaderboard-table.js` | Shared public/private standings table | Home, Leaderboard, Groups |
| `public-bracket.js` | Read-only bracket rendering and public links | Home, Leaderboard, Groups |
| `leaderboard.js` | Public leaderboard fetching, page rendering and local fixtures | Home, Leaderboard |
| `scoring.js` | Sport-specific scoring rules and examples | Scoring |
| `admin-analytics.js` | Admin authentication, source selection, requests, and retries | Admin analytics |
| `admin-report-data.js` | Report calculations, trend scales, and retry decisions | Admin analytics |
| `admin-reports.js`, `admin-charts.js` | Provider panels, tables, and interactive charts | Admin analytics |
| `picks.js` | Editor actions, navigation, and saving predictions | My Picks |
| `editor-state.js` | Seed edits, validation, downstream winners and snapshot comparison | My Picks |
| `seed-picker.js` | Seed menus, keyboard navigation, and drag controls | My Picks |
| `bracket-view.js` | Editable game cards and championship rendering | My Picks |
| `editor-history.js` | Undo, browser drafts and saved bracket recovery | My Picks |
| `share-entry.js` | Small adapter that fetches public data and lazily loads sharing | Home, My Picks, Leaderboard, Groups |
| `sharing.js` | Accessible preview dialog, native sharing, download, link copy | On demand |
| `share-model.js` | Public-field allowlist, shared bracket-rule adapter, public URL, share capability fallback | On demand |
| `share-card.js` | Full bracket 2400×1260 canvas/PNG renderer | On demand |
| `monitoring.js`, `goatcounter.js`, `engagement.js` | Guarded analytics collection | Main pages |
| `bootstrap.js` | Page-aware event binding and initialization | Main pages |

Admin analytics keeps its separate authentication and page entry point. No
framework, bundler, dependency installation, or build step was added.

## Stylesheets

Every page loads `styles.css` first for theme variables, navigation, dialogs,
shared controls, and the footer. Keep responsive and dark mode rules alongside
the component they affect.

| Stylesheet | Pages |
| --- | --- |
| `bracket.css` | Shared team labels and conference headers on Home, My Picks, Leaderboard, and Groups |
| `editor.css` | Seed controls and editable bracket on My Picks |
| `standings.css`, `public-bracket.css` | Standings and read-only brackets on Home, Leaderboard, and Groups |
| `home.css` | Season opener and personal standings on both homepages |
| `groups.css` | Group directory, settings, members, and history on Groups |
| `scoring.css` | Scoring tabs and points tables on Scoring |
| `admin-analytics.css` | Private reports on Admin analytics |

Link new stylesheets and scripts in the relevant HTML with a numeric `?v=`
suffix and register them in `terraform/modules/app/main.tf`. Deployment replaces
the number with the release version.

## Editor recovery and standings

Open NFL picks on dev start blank. **Load saved bracket** opens the submitted
version. **Resume draft** restores local work for the same sport, season and
account if the submitted version has not changed. The editor keeps guest drafts
in session storage and signed-in drafts in local storage. Starting new picks
replaces the previous draft. Only an explicit save submits a prediction.

The homepage previews three ranked players and up to three memberships for the
selected sport. Its primary action opens a draft or saved bracket only when
the player selects that action. A regular dev NFL visit still starts blank.

My Picks uses Teams, Bracket and Review steps. The progress control jumps to
the next open pick. Edit teams reopens seeding without rebuilding the bracket.
Seed menus show only unranked teams. The last NFL division winner needs
one tap to confirm and has its own undo step. Once all four are ranked, tap two
division winners to swap them. Drag a seed by its number or use Alt + Up/Down
on a focused seed to reorder teams. A drop swaps
two teams or moves one into an empty seed. NFL division winners and wild cards
can trade places across those groups only if both teams share a division.
Escape or a drop outside the highlighted rows cancels the move.

**Undo** or Ctrl/Cmd+Z restores up to 50 previous edits in the current page,
including downstream winners cleared by a seed swap. Reloading resets undo
history. At the deadline the saved bracket takes precedence.

Public and group standings show rank, player, champion, points and projected
points. Groups also show win probability. The champion column hides on phones.
Selecting the points value expands the field, playoff and ceiling breakdown.
The info buttons beside estimates open separate popovers with refresh details
and a sport-specific link to the projection guide on Scoring. Sorting by an
estimate preserves the official ranks. See [forecast calculations](forecasts.md).

The API caches compressed public standings in the existing cache table for
up to 60 seconds per sport and season. Prediction writes invalidate that
sport. Profile changes invalidate both sports. Conditional writes prevent a
slow rebuild from replacing a newer revision. Private standings and individual
brackets bypass this cache.

## Sharing and privacy

Saving a prediction exposes a standard share icon and visible **Share bracket**
text in the bracket action row, with a matching accessible label. Sharing is
disabled before saving and while the draft has unsaved changes. There is no
separate saved-prediction card. Only the signed-in owner sees sharing controls
on a public bracket. Once scoring starts, results images include the overall
rank and score for the selected Classic or Upset Edge mode.

The image is generated locally as a PNG, with the site's trophy, colors, and
Oswald/DM Sans fonts. Both picks and results exports show the complete saved
bracket: every seeded team, matchup, chosen winner, conference champion, final,
and champion pick. Results add a compact overall-rank/score line. NFL byes and
divisional reseeding use the same `buildConferenceGames` rules as the page; NBA
keeps its fixed bracket. Connections meet matchup centers so picking a different
team does not shift the line geometry. Winning paths connect the rounds and selected winners
are highlighted. Compact franchise names and consistently sized team logos make
the bracket easier to scan, with logos repeated in the final and champion area.
Logos reuse `teamLogoUrl` and the existing ESPN CDN, with anonymous CORS,
no referrer, sport-specific allowlisted paths, deduplication, and a four-second
timeout. Failed or unavailable logos leave the team name and seed visible and
the PNG downloadable. No credentials or share parameters reach logo requests.
The image footer contains only the brand and `predictplayoffs.com`; it has no
legend, structure explanation, or public prediction URL. Supported browsers share the
image file via Web Share. When file sharing is unavailable, the dialog offers
the image download for attachment to a message or post. Sharing never creates,
copies, or sends a public bracket URL. Image generation failures prompt a retry;
native-share failures retain the download action. Cancellation leaves the preview
open without a success event. The preview displays the exact PNG bytes and supports browser save menus.
Choose Light or Dark before sharing or downloading. The dialog remembers this
choice locally and reuses decoded logos when switching themes.
See [bracket image sharing](bracket-image-sharing.md) for compatibility review
and the boundary between automated simulations and physical-device testing.
Existing anonymous read-only brackets on the
leaderboard remain available independently of this image-only sharing flow.

Sharing refetches the public bracket. Only results images request the public leaderboard.
Neither private group data nor group URLs pass to the sharing module. Sharing
from Groups exposes public picks/overall performance only, with no group rank,
group name, member identifier, password, or invite code. Email, Cognito IDs,
tokens, and internal database keys are excluded from the share model and file.

The existing public bracket API gains additive `season` and `championStatus`
fields. Champion status uses finalized playoff qualification, NFL losses, NBA
completed series, and completed rounds. Unknown status is omitted from the card.
The existing system `maximum` is deliberately not presented as a player's
maximum possible remaining score. There are no new endpoints or database changes.

Four fixed events (`share_card_opened`, `share_image_generated`,
`share_native_used`, `share_image_downloaded`) use the
existing first-party analytics endpoint and admin activity report. They carry
only event and fixed page names, honor DNT/GPC, and never contain the card,
player, share URL, or group information. `/groups` permits those same coarse
product events; its private data is never logged.

Terraform publishes every extracted file and native import. Relative ES imports
use revalidation to avoid stale dependencies after deployment; deferred page
scripts retain the existing content-derived versioning. No local Terraform apply
or production change is part of this work.

## Validation

Run `scripts/check.ps1 -Scope All`. Sharing unit tests run with the normal suite.
`backend/frontend-source.cjs` composes relocated files for existing source-section
tests; separate manifest and browser checks exercise actual page loading.

For browser checks, supply an installed Playwright package through
`PP_PLAYWRIGHT_MODULE` (or install it outside the deployment), then run
`node scripts/test-frontend-browser.cjs`. The script starts a local server, uses
headless Edge by default (`PP_BROWSER_CHANNEL` can override it), mocks API/Cognito
responses, and writes ignored screenshots under `frontend/screenshots`. It never
uses real accounts or AWS. No manual production configuration is required.
