# Reader: Handoff

For an engineer (human or AI) picking up this repo cold. Written 2026-12-18, at `main` = `e031cbb` (PR #199).

Read these first, in this order:

1. **[`CLAUDE.md`](CLAUDE.md)**: the two rules every change must follow (the shared player/reader code, and records govern their items). This doc doesn't repeat them.
2. **[`README.md`](README.md)**: layout and deploy in one screen.
3. **[`HANDOFF-back-alley-library.md`](HANDOFF-back-alley-library.md)**: the family library in depth (`FAMILY_PAGE`, `/api/family/*`, `LibraryAdmin`, the Audiobookshelf pipeline, the Jellyfin family-video plan). This doc covers the family side only where it touches the rest of Reader.
4. **[`docs/setup.md`](docs/setup.md)**: the full setup and user guide. It's the spec for how each feature behaves, and it gets updated in the same PR as the code.

No secrets live in this repo. Secret *names* are listed below; their values are in Cloudflare (Worker → Settings → Variables and Secrets) and in `.env` files on the home server.

---

## 1. Project goal and architecture

### What it is

Reader is Brandon's private, single-user media app at `https://reader.brandonj.ink`: RSS/web feeds, email newsletters, podcasts, videos, and a book library (ebooks, PDFs, comics, audiobooks) with a full in-browser reader and audiobook player. The same Worker also serves two other front ends:

| Front end | Address | Who | Sign-in |
|---|---|---|---|
| Reader app (`PAGE`) | `reader.brandonj.ink/` | Brandon only | `READER_TOKEN` as a Bearer token, entered once per device |
| The Back Alley Library (`FAMILY_PAGE`) | `reader.brandonj.ink/library` | Family members with a "library card" | Invite link → per-person cookie (`reader_family`) |
| Media catalog (`CATALOG_PAGE`) | `catalog.brandonj.ink` (also `/catalog`) | Brandon only | `READER_TOKEN` |

A fourth consumer, the start page at `home.brandonj.ink` (separate repo `librarykaiju/start-page`), reaches the `LibraryAdmin` Worker entrypoint over a service binding to approve/revoke library cards and show activity counts.

### Shape

```
                     ┌──────────── Cloudflare ───────────────────────────────────┐
 browser ──HTTPS──▶  │ Worker "reader" (src/index.js, one file, no build step)    │
                     │   fetch()     page HTML + /api/* + /listen /media /adcopy  │
                     │   email()     newsletters from Email Routing               │
                     │   scheduled() every 30 min: ABS sync, episode alerts,      │
                     │               ad-copy cleanup, catalog shelves, covers     │
                     │   LibraryAdmin (WorkerEntrypoint) for home.brandonj.ink    │
                     │                                                            │
                     │   D1 "reader" (DB)     R2 "reader-books" (BOOKS, private)  │
                     │   Workers AI (AI)      service binding MEDIA → media-library│
                     └──────────▲───────────────────────────▲─────────────────────┘
                                │ Cloudflare Tunnel +        │ outbound HTTPS only
                                │ Access service token       │
                     ┌──────────┴──────────── home (Archive, Unraid) ─────────────┐
                     │ Audiobookshelf   Plex   Komga                              │
                     │ catalog-agent/  (container) reads Plex/ABS/Komga → /api/catalog-agent/ │
                     │ adfinder/       (container) Whisper + Ollama → /api/ads/   │
                     └────────────────────────────────────────────────────────────┘
```

Key ideas:

- **Everything is one Worker and one file.** `src/index.js` (~25,500 lines) holds the router, API, cron, email handler, and every page as inlined `String.raw` template literals. It can be pasted into the Cloudflare dashboard editor. There is no bundler, no framework, no `package.json`.
- **Three pages, shared parts.** The app and the family page share `PLAYER_JS`/`PLAYER_CSS` (`RP`), `READER_JS`/`READER_CSS` (`RR`) and `ART_JS` (`RA`, drawn shelf cards), injected at load through placeholder lines (`__PLAYER__`, `__PLAYER_CSS__`). Rules in `CLAUDE.md`.
- **Records and items.** `catalog_entries` is the bibliographic record for anything owned (book, audiobook, comic series, movie, TV, album, video). Rows in `books` are items (holdings) linked by `books.catalog_id`. The record's title/author/series/description/cover win. Rules in `CLAUDE.md`.
- **Home stays closed.** Nothing at home accepts inbound connections except Audiobookshelf behind a Cloudflare Tunnel guarded by an Access service token. The catalog agent and the ad finder only call out to the Worker.
- **Auth layers.** `READER_TOKEN` = owner. Family cookie = a `people` row, and family routes only ever see non-hidden books (tag `Hide from family`, and comics under 100 MB are treated as single issues and hidden). Narrow tokens open one path each: `ADS_TOKEN` (`/api/ads/`), `CATALOG_AGENT_TOKEN` (`/api/catalog-agent/`), `CATALOG_TOKEN` (read-only `GET /api/catalog` for the website build), `NOTES_TOKEN` (notes export for wr1t3r).

### Where things are in `src/index.js`

Search for these names rather than trusting line numbers; the file moves daily.

| Area | Anchor |
|---|---|
| Router | `export default {` → `fetch`, then `async function api(` |
| Feeds, items, tags | `TAGS`, `ITEM_LIST_COLUMNS` |
| Top stories / Compare coverage (AI) | `STORY_*`, `COVERAGE_*`, `TOP_*` |
| News brief and Save to wr1t3r | `BRIEF_*`, `ARTICLES_FOLDER` |
| Newsletters | `receiveEmail`, `PATREON_NOT_CREATOR` |
| Book upload, types, genres, Lazy Classification | `BOOK_TYPES`, `GENRES`, `LAZY_CLASSES`, `LAZY_RULES` |
| Highlights, audio bookmarks, podcast queue | `HIGHLIGHT_COLUMNS`, `MARK_COLUMNS`, `MAX_QUEUE` |
| Podcast ad skipping | `ADS_*` |
| Family library server side | `FAMILY_COOKIE`, `NOT_HIDDEN`, "The shelf", `DOWNLOADS_PER_DAY` |
| Audiobookshelf sync (cron) | `absCron`, `ABS_*` |
| Audio streaming | `LISTEN_HOURS`, `listenFile`, `AUDIO_PASS` |
| Book records (classification, appeal terms) | `APPEAL`, `CATALOG_FIELDS`, `catalogFeed` |
| Library cards | `REQUESTS_PER_IP_PER_DAY`, `class LibraryAdmin` |
| Media catalog | `CATALOG_SOURCES` … `CATALOG_PAGE`, shelves `SHELVES_READ/WATCH/HEAR`, `catalogShelvesUpdate`, `catalogPrintCovers` |
| Shared front-end parts | `PLAYER_JS`, `READER_JS`, `ART_JS`, `READER_CSS`, `PLAYER_CSS` |
| Family page | `FAMILY_PAGE` |
| Service worker (offline) | `SW` |
| Reader app page | `PAGE` (the largest block, ~12,000 lines) |

---

## 2. Tech stack and dependencies

**Runtime:** Cloudflare Workers (JavaScript, ES modules, `compatibility_date = 2026-09-01`). Vanilla JS and CSS in the pages; no frameworks.

**Cloudflare bindings** (`wrangler.toml`):

| Binding | What |
|---|---|
| `DB` | D1 database `reader` (SQLite). Free tier: 5M row reads and 100k writes a day. This limit drives a lot of design (see §3). |
| `BOOKS` | R2 bucket `reader-books`, private. Uploads, covers, cached JSON (family list, catalog feed). |
| `AI` | Workers AI. Llama 3.3 70B for coverage comparison, word lookup, appeal terms. |
| `MEDIA` | Service binding to the `media-library` Worker's `MediaLinks` entrypoint (Plex music for the family library). |
| cron | `*/30 * * * *` |
| Email Routing | Newsletters go to the `email()` handler. |
| Custom domains | `reader.brandonj.ink`, `catalog.brandonj.ink`. |

**Vars:** `OWNER_NAME`, `CATALOG_HOST`, `TURNSTILE_SITE_KEY`, `ARTICLES_FOLDER`, `APP_URL`; optional `CATALOG_LOOK_FOLDERS`, `TIMEZONE`, `NOTES_ORIGINS`.

**Secrets (names only):** `READER_TOKEN` (required); optional `ANTHROPIC_API_KEY`, `GOOGLE_BOOKS_KEY`, `YOUTUBE_API_KEY`, `ABS_URL`, `ABS_TOKEN`, `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`, `ADS_TOKEN`, `CATALOG_AGENT_TOKEN`, `CATALOG_TOKEN`, `NOTES_TOKEN`, `NTFY_TOPIC`, `TURNSTILE_SECRET`, `WR1T3R_URL`, `WR1T3R_ARTICLES_TOKEN`. Dev only: `ALLOW_PRIVATE_FETCH` in `.dev.vars`.

**Browser libraries loaded from CDNs at run time:** pdf.js 4.10.38 (cdnjs, CMaps/fonts from jsDelivr), hls.js 1.7.3 (jsDelivr). Fonts (Fraunces, Atkinson Hyperlegible) are base64-inlined and served by the Worker. EPUBs are unzipped and laid out by hand-written code.

**Outside APIs:** Open Library, Google Books, MusicBrainz / Cover Art Archive, Bandcamp pages, YouTube Data API, Apple podcast search (from the browser), ntfy (notifications), Cloudflare Turnstile, Anthropic API (fallback for AI features when no `AI` binding).

**Home-side containers (in this repo, run on Archive):**

| Folder | Language | Does |
|---|---|---|
| `catalog-agent/` | Python 3 + `requests`, Docker | Every 2 h reads Plex, Audiobookshelf and Komga, sends catalog entries and covers; polls for catalog edits every `EDIT_POLL_SECONDS` and writes them back to Plex. |
| `adfinder/` | Python 3, Whisper, Docker | Transcribes podcast episodes, asks Ollama on Cerebro where the ads are, sends Reader a playable copy plus ad breaks. Also transcribes MeTube videos into wr1t3r notes. |

**Other repos this one talks to:**

- `librarykaiju/wr1t3r`: saved articles, news briefs, book notes and highlights land there as Markdown.
- `librarykaiju/w3bz1n3`: the website build pulls `GET /api/catalog` (`scripts/pull-reader-catalog.mjs`) for its book logs. Reader originally lived in `workers/reader/` there.
- `librarykaiju/start-page`: library card admin through `LibraryAdmin`.
- `media-library` Worker (Alexa skill + `MediaLinks`): source on Forgejo at home, not on GitHub.

**Tooling:** `npx wrangler` for deploys and D1. No tests run in CI and no linter. `catalog-agent` gets its first unit tests in open PR #191.

---

## 3. Key decisions made and rejected alternatives

| Decision | Why | Rejected |
|---|---|---|
| One Worker, one JS file, pages inlined | Paste-deployable from the dashboard, nothing to build, no idle cost | A build step / framework / separate front-end hosting |
| Refresh feeds on open, not on a timer | No idle work; fresh enough | A polling cron for feeds. (The cron that exists does ABS sync, episode alerts and catalog upkeep only.) |
| Tags, not folders, for feeds and books; book tags separate from feed tags | A feed or book fits several groups | Folders: tried first for both and migrated away (the `folders` table and `folder_id` columns are leftovers in `schema.sql`) |
| Private R2, every file served through the Worker | Auth on every byte; family download limits | Public bucket URLs |
| Merge the **data**, not the apps (Dec 9 merge plan) | All three screens already shared one Worker and DB; the real duplication was two records per book, two ABS syncs, two players | Rebuilding the three screens into one app |
| Family library stays its own page | Keeps app code and data away from family; simpler screen | Family as a role inside the main app |
| Share the player and reader as code that knows nothing about either page (`RP`, `RR`) | One change reaches both pages | Two players kept in step by hand (the old CLAUDE.md rule, removed in #181) |
| Catalog entry = record, `books` row = item, record wins | Library standard; edits in one place reach every copy and both pages | Keeping `books` as its own source of truth; merging the tables (family data keys on `books.id`, so `books` stays) |
| The Worker cron owns the Audiobookshelf sync into `books` | It already handles chapters, streaming, ebooks, covers | Moving ABS sync into the catalog agent. Note: the agent still *reads* ABS to make catalog entries, and books link to those entries by ABS id. |
| D1 read budget under 1.5M rows/day | Free tier is 5M; it hit 8.07M on Dec 9 | Paying for D1. Fixes: stored genre list and counts (#163), catalog feed kept in R2 instead of the per-colo cache, ABS tags only for changed books (#183), shelf writes capped at 25k/day (#170) |
| Cached JSON in R2 for the family list and the website's catalog feed, rebuilt on change | Cache API is per data center and mostly missed | Per-colo Cache API |
| Plex music for family through `media-library` over a service binding | Plex token and signed links never reach a family browser; no scrobbles on Brandon's account | Reader holding the Plex token |
| No video for family through Cloudflare; family video via Jellyfin accounts (decided Dec 10) | Cloudflare's terms prohibit video over its CDN/Tunnel on Free–Business plans; owner-token plays would mark Brandon's Plex | Streaming Plex video through the Worker; Plex friend-sharing (kept as fallback) |
| Names: "The Back Alley Library" = the whole library incl. catalog; "Reader" = feeds, podcasts, articles, with Library as a tab | Matches how Brandon talks about it | — |
| `catalog.brandonj.ink` stays as a shortcut that opens Reader's Library | Bookmarks keep working | Retiring the address |
| Keep AI out of the running app except opt-in features (coverage, lookup, appeal terms) | Cost and footprint (`docs/build-your-own.md`, Part 5) | — |
| Ad detection runs at home (Whisper + local Ollama) | Free, private, no Worker CPU limits | Cloud transcription |
| `/library` kept, `/family` redirects | Old invite links keep working | — |

Background: the merge plan with read measurements, risks and the family test checklist is the Claude Doc "One library: merging Reader, the Back Alley Library and the catalog" (https://claude.ai/artifact/DfdtVpRBCq9hbDiD6vkrYa).

---

## 4. Current file/folder structure

```
reader/
├── CLAUDE.md               Rules for shared player/reader code and records vs items. Read first.
├── README.md               Layout and deploy summary
├── HANDOFF.md              This file
├── HANDOFF-back-alley-library.md  Family library handoff
├── wrangler.toml           Worker config, bindings, vars, cron; secret names in comments
├── schema.sql              Full schema for a fresh D1 database
├── migrations/             0001–0032, run by hand, once each, BEFORE deploying the code that needs them
│   ├── 0010_family.sql … 0013  family library, library cards
│   ├── 0017–0021           Audiobookshelf audiobooks, ebooks, tags
│   ├── 0029_media_catalog.sql  catalog_entries, sync_state, plex_access (plex_access is unused so far)
│   ├── 0030_catalog_editing.sql
│   ├── 0031_catalog_links.sql  books.catalog_id
│   └── 0032_catalog_shelves.sql
├── src/
│   ├── index.js            The whole app (see the anchor table in §1)
│   └── fonts/              Woff2 sources and OFL licenses (the Worker serves base64 copies from index.js)
├── catalog-agent/          Home container: Plex/ABS/Komga → catalog; Plex write-back
│   ├── agent.py  Dockerfile  compose.yaml
├── adfinder/               Home container: podcast ad breaks, video transcripts
│   ├── adfinder.py  Dockerfile  compose.yaml
├── extension/              Tiny browser extension: Reader in every new tab
└── docs/
    ├── setup.md            Setup, updating, and the behavior of every feature (Parts 1–10)
    └── build-your-own.md   Notes for someone building their own version
```

Main D1 tables: `feeds`, `items`, `tags`, `feed_tags`, `books`, `book_tags`, `book_tag_links`, `book_tag_drops`, `highlights`, `audio_marks`, `item_marks`, `coverage`, `previews`, `email_blocked`, `people`, `family_places`, `family_lists`, `family_list_books`, `downloads`, `catalog_entries`, `catalog_edits`, `catalog_shelves`, `sync_state`, `plex_access`, plus the legacy `folders`. Family data (`family_places`, `family_list_books`, `downloads`) keys on `books.id`, so never renumber `books`.

Related files outside the repo: screenshots of each merge phase in the Homelab project files (`reader-phase1/` … `reader-phase3/`, `reader-themes/`, `reader-music/`); raw D1 insights from Dec 9 at `C:\Users\Brandon\homelab\reader-d1-insights-20261209.json`.

---

## 5. Immediate next steps

### How to work here

- **`main` deploys on merge** (Cloudflare Workers Builds). There's no staging. Keep PRs small.
- **Migrations first.** A new migration is run by hand (`npx wrangler d1 execute reader --remote --file migrations/00NN_….sql`) before the PR that needs it merges. Use `/* */` comments in SQL, never `--` (the dashboard console flattens pastes). Add the change to `schema.sql` too.
- **Docs in the same PR.** Behavior changes go into `docs/setup.md`. Shared-code changes update both the app's and the family library's entries (see `CLAUDE.md`).
- **After any change touching the library, run the family check** from a test library card: invite link signs in; list, search and series pages load; a hidden book and a single comic issue stay hidden even by direct link; a Record page opens; Read online opens an EPUB, a PDF and a comic; an audiobook plays and its place reaches a second device; a download works and the limit note shows; shelf and reading lists work; the card request form submits and shows on `home.brandonj.ink`.
- **Watch D1 reads.** Anything that scans `books`, `book_tag_links` or `catalog_entries` per request or per cron run will blow the budget. Check `npx wrangler d1 insights reader` after shipping.
- Local dev: `npx wrangler dev` with a `.dev.vars` holding `READER_TOKEN` (and `ALLOW_PRIVATE_FETCH="1"` for local feed fixtures).

### Where the merge plan stands

| Phase | State |
|---|---|
| 0: measure, read fixes 1–4 | Done (#160, #163, #183) |
| 1: link records (`books.catalog_id`), uploads get records, ABS sync owner | Done (#165, #166, #195, #196) |
| 2: one Library for Brandon on the catalog | Done (#167–#171, #182, #192) |
| 3: shared player and reader | Done (#172, #175, #177–#181) |
| 4: family library on the catalog, Plex music | Done (#184–#187, #189). **Family video via Jellyfin not started.** |
| 5: cleanup | Partly done (#188). Column/table drops not done. |

### Next, in priority order

1. **Review and merge PR #191** (draft): the catalog agent names MeTube playlist albums after their folder. The code is already running on Archive; merging only brings `main` in line. Its unit tests run with `python -m unittest discover -s catalog-agent`.
2. **Confirm Dec 15 work held up.** PRs #192–#199 (one card per work, uploads joining records, records governing copies, print covers, Google Books full-size covers, Record layout) all merged the same morning. Run the family check above and spot-check that uploaded books joined the right records (Library → a book you also have on Audiobookshelf should be one card with both copies under **In Reader**).
3. **Check D1 reads** against the 1.5M/day budget since #192–#199 (the print-cover cron pass and the record matching are new readers).
4. **Phase 5 cleanup, the irreversible part.** List dead routes, columns and page code (the legacy `folders` table and `folder_id` columns, `plex_access` if Jellyfin replaces it, and anything the merge orphaned; check with `grep` before calling anything dead, since `books.catalog` for example still feeds the Record page and `GET /api/catalog`). Take a D1 backup (Time Travel bookmark or `wrangler d1 export`) **before** any `DROP`, and ask Brandon first. Then update `docs/setup.md` and `docs/build-your-own.md`. Optional: fold `books.position` into a per-person places table with Brandon as one of the people.
5. **Phase 4 video: Jellyfin for family** (decided Dec 10, nothing built; fuller plan in `HANDOFF-back-alley-library.md`). Jellyfin container on Archive with Quick Sync, same media folders as Plex, reached through a Tunnel or the existing reverse proxy. Card request form gets a "Movies and TV too" box; approval on `home.brandonj.ink` can approve video per library; the catalog agent creates/disables the person's Jellyfin account through Jellyfin's API so the admin key stays home; the person sees their sign-in on their library card page. `plex_access` (migration 0029) was built for this and is unused; decide whether to reuse or rename it. First check which TVs the family uses (Apple TV needs Swiftfin or Infuse).
6. **Comics on shelves.** Komga gives no genres, so comics sit on no shelf. Options: genre tags from Reader's comic books, ComicVine, or hand edits.
7. **Shelf drawings** for film, TV and music shelves (most show only a first letter).
8. **Fix-later list.** The README points to `content/_docs/Reader Fix Later.md` in `librarykaiju/w3bz1n3`, but that file no longer exists there. Ask Brandon where the list lives now and fix the README link.

### Open questions for Brandon

- Should the catalog agent stop reading Audiobookshelf entirely (records made by the Worker from `books` instead), finishing the "one ABS sync" goal, or is the current split (cron syncs files, agent makes records) the intended end state?
- Jellyfin go-ahead and which devices family watches on.
- Where the fix-later list lives now.
