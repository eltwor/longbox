# Longbox

A personal comic-book catalogue and reading tracker that merges the Grand Comics Database and ComicVine into one library.

<!-- add screenshot: library view -->
<!-- add screenshot: character page -->
<!-- add screenshot: editions / reprints view -->

## Why this exists

Longbox is the second iteration of [ComicLib](https://github.com/eltwor/ComicLib), an earlier project I wrote by hand. It keeps ComicLib's visual language and some of its interaction patterns, but the scope is much wider.

It is a catalogue for one reader, not a multi-tenant social app. No single comic database covers everything I wanted: GCD is strong on issues, creators and reprint data, while ComicVine is strong on characters, covers and newer releases. Longbox combines the two, tracks what I have read, and adds the things neither site does for a personal collection: unread counts, an Up Next queue, owned editions, reading lists and new-issue notifications.

The repository contains the application code, schema and test fixtures — not the source databases or cached cover images.

## Features

**Library**
- Browse by series, volume and issue, with search and filtering
- Cover proxy with a disk cache and generated colour tints

**Reading state**
- Read/unread tracking, unread counts and an Up Next list
- Reading history grouped by month

**Editions and reprints**
- Browse collected editions and mark the ones I own
- Edition-to-volume pairing

**Characters and creators**
- Character portraits, appearance lists, stats and relations
- Creator pages

**Discovery and tracking**
- Discovery view and tracking of new and upcoming issues, including next-release dates
- Fetch queue and pending view for ComicVine data
- Reading lists

**Notifications**
- In-app notifications with an unread-count bell, read/dismiss actions and Web Push
- Scheduled weekly refresh for ongoing volumes with a digest

**Data portability and access**
- Per-volume YAML export with Obsidian frontmatter, history CSV export, and import from a ComicLib shelf CSV
- Single-user access gate with a session cookie

## Mobile, notifications and automation

- **Phone-first layout:** designed around phone widths (320px and 390px checked) first, with single-column views, compact card density, one-pane navigation and a hamburger header below 68rem; wider screens add the desktop navigation and two-column layouts.
- **Installable PWA:** standalone web-app manifest, maskable home-screen icons and theme colour, installable from Chrome on Android.
- **Web Push:** VAPID push subscriptions stored per browser, dispatched after the triggering database commit, with issue-first wording and the issue cover as the notification icon/image; tapping opens the volume. Verified on an Android phone.
- **In-app notifications:** bell with unread count (`GET /notifications/unread-count`), read and dismiss actions, stream view, and a lightweight unread-count path for ordinary navigation.
- **Automatic Wednesday refresh:** `.github/workflows/weekly-refresh.yml` fires every 15 minutes through Wednesday 09:00–14:00 UTC. `scripts/weekly_refresh.py` gates on Wednesdays 12:00–12:29 Europe/Warsaw (computed with `zoneinfo`, so CET and CEST both work), refreshes ongoing volumes through the API's plan-and-drain fetch queue, waits for the job to finish and posts a "New Comic Day" digest. A manual dispatch can run a ping-only check or a forced full refresh.

## Performance

The P0–P9 performance pass profiled payloads, request counts, SQL statements and browser timings across seven routes at desktop and 390px phone widths, then fixed the largest wins:

| Change | Before | After |
| --- | --- | --- |
| Startup no longer fetches the full shelf (P1/P6a/P8) | Library fresh load: 2.76 MB decoded JSON, 6 GETs | 84 KB, 2 GETs; every fresh route's JSON payload 93.9–99.9% smaller |
| Release-date SQL (P1a, production) | 452 ms query, 498 ms handler | 43 ms query, 89 ms handler (10.4× faster); whole-gallery query 1.2 s → 79 ms locally |
| Gallery snapshot cache (P9, local warm) | 247–331 ms foreground load, 1 DB connection | 6.8–7.2 ms cache hit, 0 DB connections |
| Library first screen (P6a live) | 758 ms median cards, 983 ms covers | 466 ms cards, 468 ms covers |
| Up Next fresh / list previews (P4/P8) | 11 GETs, 3.01 MB fresh; previews: 7 GETs, 26.8 KB, 19 SQL | 3 GETs, 85 KB fresh; previews: 1 GET, 1.6 KB, 2 SQL |
| Bulk list and edition actions (P6/P7) | One request per selected issue; 301 SQL statements for 100 edition adds | One request per action; 3 SQL statements at 1, 10 and 100 items |

Timings are from the P-series reports (hosted app and local test copies, warm-cache conditions unless noted).

## Tech stack

| Layer | Tools |
| --- | --- |
| Backend | Python 3.12+ (CI runs 3.13), FastAPI, PostgreSQL via psycopg 3 with raw SQL and versioned SQL migrations, Pillow, pywebpush (VAPID), pytest, Ruff |
| Frontend | React 19, TypeScript, Vite 8, Tailwind CSS v4, react-icons (Ionic set), hash routing, PWA manifest and service worker, Vitest, Testing Library |

## Architecture and data flow

```text
GCD offline dump ──┐
                   ├─> raw tables (one set per source) ─> matching / crosswalk ─> canonical library
ComicVine API ─────┘                                              ^
                                                                  |
                                              manual overrides (db/ YAML, seeds/ CSV)

canonical library (PostgreSQL) ─> FastAPI ─> React frontend
                                      |
                                      └─> cover proxy ─> disk cache ─> generated tints
```

- **Raw data stays separate.** GCD and ComicVine records are stored per source and never edited in place.
- **The canonical library is a projection.** It is built over the raw tables by a matching and crosswalk layer, so a bad match can be corrected and the library rebuilt without losing source data.
- **Overrides are data, not code.** Manual corrections live in YAML and CSV files under version control and are applied on top of the automatic matching.
- **Matching is regression-tested.** Golden fixtures pin expected matches, so changes to the matching logic show up as test failures.
- **The API uses raw SQL.** FastAPI talks to PostgreSQL through psycopg 3, with schema changes handled by versioned SQL migrations.
- **Covers are proxied.** The backend fetches cover images, caches them on disk and computes colour tints from the cached bytes with Pillow.
- **ComicVine fetching is queued.** Requests go through a fetch queue, which also drives the pending view in the UI.

## How it was built

Longbox was built with AI coding agents under my direction, using a spec-driven, milestone-based workflow (over 120 milestones).

- **I owned:** requirements, product decisions, design direction, architecture and decision records, prioritisation, reviewing the output, testing and verification, and deployment.
- **The agents implemented:** the application code and the tests, one scoped milestone at a time.
- **In this repo:** the resulting application and its test suite. My decision log and milestone reports are not part of the public repository.

This was an iterative process rather than a single code-generation exercise: work was broken into milestones, with each implementation reviewed and verified as the project evolved. ComicLib is the hand-written counterpart if you want to compare the two.

## Testing and CI

- **Backend:** 1,074 pytest test functions across 118 modules covering the API, matching and data logic, with golden fixtures for matching regressions and a test-database harness that keeps tests off the live data.
- **Frontend:** 106 Vitest spec files (about 690 tests) using Testing Library, including pure-logic libraries and dependency-free service-worker tests.
- **Schema:** 46 versioned SQL migrations.

GitHub Actions runs three workflows:

| Workflow | What it does |
| --- | --- |
| `ci.yml` | DB-free gate on pushes to `main` and pull requests: Ruff lint, workflow-contract test, pinned npm version, production frontend build and 10 pure frontend specs |
| `ci-db.yml` | Full pytest suite sharded across two jobs against a disposable PostgreSQL branch created and deleted per run, with cleanup guaranteed |
| `weekly-refresh.yml` | Cron every 15 minutes on Wednesdays 09:00–14:00 UTC; the gated script runs the Wednesday 12:00–12:29 Warsaw refresh and posts the digest (manual dispatch can ping or force a full run) |

## Status and what's next

Longbox is a working personal app that I use, not a finished product. It continues to change as I find gaps in my own collection and reading habits; likely next steps are further matching and override coverage, plus refinements to discovery and notifications.

## Local development

You need Python 3.12+, Node, and a PostgreSQL database.

```bash
python -m pip install -e ".[dev]"
npm ci --prefix frontend
```

Create a `.env` with at least `DATABASE_URL`, then apply the schema:

```bash
python scripts/migrate.py
```

Run the API and the frontend in separate terminals:

```bash
uvicorn longbox.api.app:app --reload     # or dev.bat on Windows
npm --prefix frontend run dev
```

Other settings, all optional for a basic run:

- `COMICVINE_API_KEY` for ComicVine fetching
- `LONGBOX_SESSION_SECRET` for the access gate
- `LONGBOX_WEB_ORIGIN` for the allowed web origin
- VAPID keys for Web Push
- `VITE_API_ORIGIN` when the frontend is hosted separately from the API

Run the tests:

```bash
python -m pytest
npm --prefix frontend run test
```

Some backend suites need a separate test database.

## Repo layout

```text
backend/longbox/   API routers, matching, ingest, ComicVine client/fetch/queue, canonical projections
frontend/src/      views, components, API client, pure logic libraries (specs co-located)
migrations/        versioned SQL migrations
db/                YAML overrides for character merge/crosswalk and edition kinds
fixtures/          golden matching cases and API response fixtures
seeds/             manual crosswalk seed CSV
tests/             pytest suite (API, matching, data logic, and frontend integration runners)
scripts/           migration, import, regression, weekly refresh and maintenance scripts
.github/workflows/ CI gate, database-backed test suite, scheduled weekly refresh
```
