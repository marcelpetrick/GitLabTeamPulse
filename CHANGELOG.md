# Changelog

Release commits bump the patch version, or the minor version for major features.
See `git log --oneline` for the full commit history.

## Unreleased

- Correct the Docker Compose token setup for the non-root container user.
- Synchronize development, deployment, sync and release documentation with the current code.
- Make coverage of the contribution backfill date boundary independent of generated fixture dates.

## 0.5.11 (2026-12-16): strengthen browser regression tests

- Cover the browser API client, date and duration formatting, and DOM text and link handling.
- Record the partial mutation results and confirm independent 100% line and branch coverage
  as release gates.

## 0.5.10 (2026-12-16): fix Playwright startup in GitLab CI

- Install the atomic operations library required by Playwright's bundled Node on Debian slim.
- Keep the GitLab CI dependency and browser caches out of linting and image builds.

## 0.5.9 (2026-12-16): require full line and branch coverage

- Require 100% line coverage and 100% branch coverage independently in local and CI checks.
- Run the full GitHub pipeline on version tags and publish measured coverage even when a gate fails.

## 0.5.8 (2026-12-16): refresh dependencies

- Update FastAPI, Uvicorn, Playwright, Ruff, and uv.
- Refresh the transitive Python lockfile.

## 0.5.7 (2026-12-10): maintenance, coverage gates, dashboard after a selection change

- **Dashboard:** after people are added or removed on the People view, opening the dashboard
  shows the loading state until the new selection is loaded, never the previous people; if that
  reload fails, the last data stays visible and the next poll tries again.
- **Quality gate:** line and branch coverage are each gated at 99 % (`tools/coverage_gate.py`,
  run by the local pipeline and `make test`); both are 100 % now. CI publishes the measured
  values to the README badges through the `badges` branch.
- **Dependencies:** FastAPI 0.166.0, Uvicorn 0.56.0, SQLAlchemy 2.1.10, pydantic-settings
  2.16.4, HTTPX2 2.18.1, Playwright 1.65.3, uv 0.13.13, setup-uv v10.4.2. Dependabot no longer
  proposes the Python 3.15 base image (the project stays on 3.14).
- **Docs:** `VISION.md`, `plan.md`, `ideas20261015.md` and `SECURITY.md` moved into
  [`docs/`](docs/); the docs test now checks every Markdown file there.
- Removed the unused `SyncService.contributions_due` helper.

## 0.5.6 (2026-11-27): documentation refresh, outage recovery

- **Sync:** an outage or rate limit during the milestone sync now also retries it on the next
  run (as a rejected token already did), so the warning clears as soon as GitLab is back.

- README: FastAPI badge shows the pinned version; the document index lists the contribution
  graph notes and the November review.
- AGENTS.md lists `meeting.py`, `meeting.js` and `theme-init.js`; SECURITY.md names the
  supported `0.5.x` line; ARCHITECTURE.md explains the milestone retry after a rejected token.

## 0.5.5 (2026-11-27): dependency update and token recovery

- Update HTTPX, Ruff, uv and the `setup-uv` action.
- **Sync:** when GitLab rejects the token, milestone progress is retried on the next run
  instead of an hour later, so a new token clears the warning within minutes.

## 0.5.4 (2026-11-19): refresh dependencies

- Update FastAPI, Gunicorn, Pydantic, Pydantic Settings and SQLAlchemy.
- Update HTTPX2, Playwright, pytest-asyncio, Ruff, uv and the Docker registry login action.
- Refresh the Python lockfile and keep Python 3.14 for local and container runs.

## 0.5.3 (2026-11-07): full review fixes

From a review of the whole code base ([docs/review-2026-11.md](docs/review-2026-11.md)):

- **Security:** writes sent by a browser from another site are refused (CSRF), and unknown
  `Host` names are refused when bound to localhost (DNS rebinding; new
  `TEAMPULSE_ALLOWED_HOSTS`). Secrets are redacted from logged tracebacks too.
- **One sync owner per database:** an advisory lock file next to the database; a second
  server only serves the cache and takes over when the owner stops, `refresh` refuses to run
  while a server owns the sync.
- **Sync:** a passing epic failure keeps the stored epics instead of failing the person's
  issues and merge requests; timelog paging fails at the page cap instead of storing missing
  hours as zero; a busy `VACUUM` no longer reports a committed cleanup as failed.
- **Faster and lighter:** the dashboard reloads at most every 10 s during a refresh, needless
  `data_version` bumps are gone, the work upsert uses its unique index, a failed directory call
  cancels its sibling, and status polls no longer read the token file.
- **UI:** requests time out after 20 s so polling cannot freeze, polls never overlap, window
  labels follow `TEAMPULSE_ACTIVITY_DAYS`, validation errors read as text, and the
  relative-time ticker rests in hidden tabs.
- **Docs:** every setting is in the README (now checked by a test).

## 0.5.2 (2026-11-05): refresh dependencies

- Update the Python runtime, development, and build dependency pins.
- Update uv and GitHub Actions used by the CI and container builds.
- Refresh the locked dependency graph and verify the full quality gate.

## 0.5.1 (2026-10-19): clean shutdown during cleanup

- Stopping the app while the hourly retention cleanup runs now waits for it (milliseconds)
  instead of abandoning its worker thread, which kept a database connection open after
  shutdown (seen as a ResourceWarning that failed the v0.5.0 CI run).

## 0.5.0 (2026-10-19): meeting summary, faster sync and dashboard

- **Meeting summary**: a dashboard button builds, on demand only, one crisp block per person
  for a stand-up, weekly, sprint or monthly meeting: what was **delivered** (issues closed,
  MRs merged, an MR shown with the issue it delivers), ordered by facts about the item
  (priority, incident, security or bug fix, customer, feature, milestone, due date, size, age)
  with the reasons as chips; colleagues' MRs it **unblocked**; what is **next**; what **needs
  a decision**. Without delivery it falls back to unblocked others, work in progress,
  discussion and the last delivery, or says plainly that GitLab has nothing. Hours are context
  only. Plain rules, no AI, no extra GitLab requests; *Copy as Markdown*;
  `GET /api/meeting-summary`. See `docs/features/meeting-summary.md`.
- **Faster sync, less GitLab load** (profiled against the production GitLab): the epics of all
  people share one GraphQL request per five groups, personal namespaces are skipped for a day,
  and the directory loads its pages in parallel. Regular sync 197 → 85 requests and
  14.5 → about 9 s; hourly run 250 → 138 requests.
- **Faster dashboard**: the read model uses plain rows (−25%); in the browser charts are drawn
  once without forced layouts, date formatters are reused and the first view's data is
  fetched together with the status: render 39 → 20 ms, cards visible 164 → 118 ms.
- Fixed a test that failed when run after about 20:00 UTC (the clock crossed midnight).
- Details and numbers: `docs/PERFORMANCE.md`.

## 0.4.5 (2026-10-19): dependency update, GitLab 19.5 checked

- Dependencies: fastapi 0.146.0, sqlalchemy 2.1.5, httpx2 2.14.0, ruff 0.17.1.
- GitLab 19.5 compatibility: its only removal (the `secretPermissionUpdate` and
  `secretPermissionDelete` mutations) does not affect this read-only tool, and no REST field,
  GraphQL field or argument we use is removed. Verified against a live 19.5.0 instance.

## 0.4.4 (2026-10-15): lighter epic sync

- Epics come from two small GraphQL queries per top-level group (recently updated, and open
  ones however old via the `state` filter) instead of paging through every epic ever assigned.
  Instances that reject the filter fall back to local filtering. Only Premium instances have
  epics; GitLab Free is not affected.

## 0.4.3 (2026-10-15): tooltips everywhere

- Every button, filter, select, input, link, number, status pill, badge, KPI tile, attention
  tile and reason, milestone part and table header explains itself on hover: what it is, how it
  is counted and what clicking does. Links say where they go.
- A browser test fails when any visible control or figure in the dashboard, Teams, People,
  Diagnostics, About, the team editor or the outage state has no tooltip.
- AGENTS.md: the tooltip rule and the decision to stay on Python 3.14.
- Branch review fix: tooltips state the configured thresholds (stalled days, work window)
  instead of the defaults.

## 0.4.2 (2026-10-15): reviewable alerts, one diagnostics entry, faster loads, bug fixes

- **Stalled and overdue chips open the affected items**: a click on a card's chip filters its
  work table to exactly those items (all of them), scrolls there and links each to GitLab.
  *Stalled* and *Overdue* are also work-table filters.
- **One diagnostics entry**: the status bar's "Diagnostics · …" replaces the duplicate warning
  icon in the top bar.
- **gzip responses**: the dashboard payload shrinks about 9× (714 KB to 80 KB on real data).
  Profiling results in [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md).
- Fixes from a code audit:
  - "Refresh now" during a single-person sync was dropped; it is now queued.
  - A transient error looking up a project hid its name, links and team-report scope for
    24 hours; only 404/403 are cached now.
  - Open epics untouched for 30 days dropped out of view, and stored epics could be wiped.
  - Due dates and report periods showed one day early in browsers west of UTC.
  - A slow team-report response could overwrite the selected period.

## 0.4.1 (2026-10-15): About dialog, clearer review signal, diagnostics fix

- **About dialog** (top bar): version, author and contact, license, source link, Python version
  and the runtime dependencies with their versions and licenses, read from the installed
  package (`GET /api/about`).
- **"Reviewer not monitored"** replaces the misleading "Reviewer outside the team": the signal
  only means none of the reviewers is monitored on this dashboard (usually colleagues);
  reviewers are shown with their full names.
- **Diagnostics**: open problems of people who are no longer selected or in a team are
  resolved by the hourly cleanup instead of staying forever.
- Dependencies: fastapi 0.143.2.
- Docs: README showcase of the 0.4 features with new screenshots (milestones, team editor,
  About), [`AGENTS.md`](AGENTS.md) for working in the repository, plan for 0.4.1.

## 0.4.0 (2026-10-15): steering signals, teams and team reports

- **Needs attention** on the dashboard: one filterable list across the monitored people of
  stalled items (no update for 7+ days), overdue and due-soon work, MRs waiting for review, MRs
  that can't be merged, and MRs without a reviewer in the team. Open items stay visible however
  old they are; cards show stalled/overdue chips and work items `spent / estimate`.
- **Milestones**: progress, remaining estimate, unestimated and overdue issues and a burn-up,
  computed from each milestone's issues (GitLab Free has no burndown API).
- **Teams**: named, shared groups with an optional project scope, a *Show on dashboard* switch,
  and a team report per week, month or quarter. It compares hours, merged MRs, closed issues,
  reviews, MR cycle time and estimate accuracy with the same span of the previous period, and
  shows the share of effort per project and knowledge spread. Last week's digest can be copied
  as Markdown. The per-person table is optional (`TEAMPULSE_TEAM_PERSON_BREAKDOWN`).
- History as daily aggregates and finished items (53 weeks), refreshed hourly for selected users
  and team members; migration 0004. The first sync after the upgrade refetches each person's
  year of events once.
- New settings: `TEAMPULSE_STALLED_DAYS`, `_DUE_SOON_DAYS`, `_MILESTONES_MAX`,
  `_MAX_TRACKED_USERS`, `_TEAMS_READONLY`, `_TEAM_PERSON_BREAKDOWN`.
- Branch review fixes: the milestone progress sync and the dashboard use one selection rule;
  an unreadable milestone no longer causes a refetch every run; history diagnostics map to
  their own dataset.
- Docs: [steering signals](docs/features/steering-signals.md), architecture, VISION §43.1,
  [ideas](docs/ideas20261015.md), [plan](docs/plan.md) and new screenshots.

## 0.3.2 (2026-10-15): dependency update

- Dependencies on the latest stable releases: fastapi 0.143.1, pydantic 2.14.1,
  pydantic-settings 2.16.0, SQLAlchemy 2.1.4, playwright 1.64.0, pre-commit 4.7.0, ruff 0.17.0,
  uv 0.13.1 (Docker image, GitHub Actions, GitLab CI), setup-uv v10.3.0, upload-artifact v7.0.2.
- README screenshots regenerated; the dashboard shots now include the contribution calendar.

## 0.3.1 (2026-10-06): dependency update

- Dependencies on the latest stable releases: fastapi 0.142.2, SQLAlchemy 2.1.3, uvicorn
  0.54.0, mypy 2.4.0, ruff 0.16.10, uv 0.12.23 (Docker image, GitHub Actions, GitLab CI).
  Supersedes Dependabot PRs #1 and #2.
- The contribution calendar E2E test waits for the backfill instead of counting cells once
  (failed on slower CI runners).

## 0.3.0 (2026-09-28): contribution calendar

- Contribution calendar per person for the last 12 months, computed from GitLab events with
  GitLab's contribution rule (the profile's `calendar.json` web route rejects API tokens).
- 2D GitLab-style calendar grid and a rotatable, zoomable 3D skyline (dependency-free canvas).
- New `contributions` dataset (backfill once, then incremental, refreshed at most hourly),
  Alembic migration 0003 and `TEAMPULSE_CONTRIBUTIONS_REFRESH_MINUTES`. The first sync
  backfills a year per person (about 70 s for 6 people on a real instance).
- Review fixes before release: the 3D view keeps its angle and zoom across refreshes; the
  calendar pill no longer flickers to "stale" every hour; a failed backfill retries on the next
  run; calendar errors show the right "last good data"; design uploads count; a truncated
  backfill fails instead of storing zeros; a changed time zone triggers a full backfill; the
  busiest day no longer shifts by a day west of UTC; 3D side walls hit-test correctly; keyboard
  inspection of the 2D grid is announced to screen readers.
- Demo: links open a page on the fake GitLab instead of a JSON 404. README: running with your
  own env file.

## 0.2.x

### 0.2.0 (2026-09-24): epics
- Assigned epics via GraphQL work items for the top-level groups the user's work lives in; when
  the instance lacks the capability, a warning diagnostic appears instead of silent omission.

### 0.2.1 – 0.2.8: review fixes
- Separate `users_version`, so People tabs refetch the directory only when it changes.
- Crashed background jobs are logged and persisted as diagnostics.
- The demo database follows `TEAMPULSE_DATABASE_PATH` (persists on the container's `/data`).
- Redirects from GitLab are reported as a base-URL configuration error.
- Copied settings never keep a stale timezone.
- Inaccessible projects are not re-requested on every run (negative cache).

### 0.2.9 – 0.2.10: documentation
- [`docs/GRAPHQL.md`](docs/GRAPHQL.md): why and how GraphQL is used (timelogs, epics).

### 0.2.11 – 0.2.22: second and third review rounds, architecture and setup docs
- GraphQL errors are classified: only schema, license and permission errors count as a missing
  capability. Transient errors fail the dataset and keep last-known-good data, and epics that
  worked before are never dropped silently.
- Only the cards a running sync covers show "refreshing".
- The first page load fetches only the routed view's data.
- Changelog version ranges corrected.
- Dependabot for Python, GitHub Actions and the Docker base image.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): C4 architecture overview with Mermaid diagrams.
- Health checks parse the migration head once; CLI `--host`/`--port` are validated; `SECURITY.md`.
- README TL;DR setup (token creation, safe token entry, troubleshooting).
- Epics that stop working mid-run keep their last known good state while issues and merge
  requests keep refreshing; after the hourly recheck window they are marked unavailable.

## 0.1.x

### 0.1.0 (2026-09-24): Dockerized prototype
- Non-root Docker image: Gunicorn with a single Uvicorn worker, an explicit migration step,
  Docker secret support, a `/data` volume and a healthcheck.
- GitHub Actions workflow that smoke-tests the container (fake GitLab, secret, restart with a
  persistent volume) and publishes multi-arch images to GHCR.
- `compose.yaml` for production-style deployments.

## 0.0.x: local product

- 0.0.21: `localPipeline.sh`, Makefile, pre-commit, GitLab CI and the GitHub Actions pipeline.
- 0.0.19: Playwright browser end-to-end tests (filter, selection, refresh, theme, auto-update, outage).
- 0.0.18: People and Dashboard UI (SVG charts, freshness states, diagnostics drawer, light/dark themes).
- 0.0.17: CLI (`serve`, `migrate`, `refresh`, `doctor`, `demo`, `fake-gitlab`).
- 0.0.16: JSON API (health, status, users, selection, dashboard, per-user data, errors, refresh).
- 0.0.14: In-process scheduler with coalesced manual refresh and immediate sync of new selections.
- 0.0.13: Selected-user sync (work, activity, timelogs), last-known-good semantics, rolling retention.
- 0.0.12: Work item, activity, timelog and project cache tables (Alembic 0002).
- 0.0.11: User-directory synchronization.
- 0.0.10: Deterministic fake GitLab for demos and tests.
- 0.0.8–0.0.9: Freshness classification; persistence of sync state, runs and deduplicated errors.
- 0.0.6–0.0.7: GitLab payload normalization; async client with pagination, retries and bounded concurrency.
- 0.0.4: SQLite models and the first Alembic migration.
- 0.0.2–0.0.3: Configuration (env, `.env`, Docker secrets) and redacting stdout logging.
- 0.0.1: Project scaffold.
