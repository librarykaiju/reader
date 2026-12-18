# Handoff: The Back Alley Library

Last updated 2026-12-18, at `main` = `e031cbb` (PR #199) in `librarykaiju/reader`.

The Back Alley Library is Brandon's private, invite-only library for family and friends: the audiobooks, ebooks and comics he owns (plus his Plex music), browsable, readable and playable in the browser, with limited downloads. It is not its own repo. It is one page of the Reader Worker, fed by a pipeline on the home server.

**Read these first, in this order:**

1. `CLAUDE.md` (repo root). Two binding rules: the shared player/reader code, and records vs. items. Not repeated here.
2. This file.
3. `docs/setup.md`, the section **"Family library: The Back Alley Library"** (search for that heading) and **Part 8: Audiobooks from Audiobookshelf**. It's the user-facing spec: every behavior Brandon has signed off on is written there, and PRs that change behavior update it.
4. The route table in the comment block at the top of `src/index.js` (lines ~40 to 280). Every `/api/family/*` route is listed with its request and response shape.
5. Background: the public write-up `build-your-own-back-alley-library.md` (in Brandon's project files under `blog/`) explains the design from scratch, and the merge plan [One library: merging Reader, the Back Alley Library and the catalog](https://claude.ai/artifact/DfdtVpRBCq9hbDiD6vkrYa) records the December restructuring and its decisions.

---

## 1. Project goal and architecture

### Goal

Let family borrow Brandon's books the way they would from a shelf, without store apps, DRM, accounts on his home server, or exposing that server to the internet. Family members request a library card, Brandon approves it, they get a one-time link, and from then on a cookie signs them in. They can browse, read online, listen, keep their place across devices, keep reading lists, and download a capped number of DRM-free files a day.

Ground rules that shape every feature:

- **Closed.** No public sign-up beyond the request form, no indexing, every person approved by name.
- **Read-only for family.** Browse, read, listen, download. No uploads, edits or deletes. No app code or data (feeds, highlights, Brandon's places) reaches the family page.
- **The house can be offline.** The catalog, list and covers live on Cloudflare, so the library still browses when home internet is down. Only ABS-hosted playback and downloads fail, with a plain-words message.
- **Purchases only.** Sources are Brandon's own Audible (via Libation), Libro.fm, DRM-free stores, and his own rips.

### Architecture

```
                          ┌───────────────── Cloudflare ─────────────────────────────┐
family browser ──https──► │ Worker "reader" (src/index.js)                            │
 reader.brandonj.ink/     │   FAMILY_PAGE at /library     PAGE (Brandon's app) at /   │
 library                  │   /api/family/* (cookie)      /api/* (READER_TOKEN)        │
                          │   ├─ D1 "reader": books, catalog_entries, people,         │
                          │   │   downloads, family_places, family_lists, ...         │
                          │   ├─ R2 "reader-books": uploads, covers, cached family    │
                          │   │   book list                                           │
                          │   ├─ cron */30: absSync (ABS → books), shelves, covers    │
                          │   ├─ service binding MEDIA → Worker "media-library"       │
                          │   │   (MediaLinks.album(): signed Plex track links)       │
                          │   ├─ export LibraryAdmin ◄── service binding from         │
                          │   │   start page Worker (home.brandonj.ink card panel)    │
                          │   └─ Turnstile on the card request form                   │
                          │                                                            │
                          │ Access app on abs.brandonj.ink: service token only         │
                          └───────────────┬────────────────────────────────────────────┘
                                          │ Cloudflare Tunnel (cloudflared on Archive)
                                          ▼
 Archive (Unraid, LAN 192.168.1.137)
   Audiobookshelf :13378  ◄── /mnt/user/data/media/Reads (mounted at /audiobooks)
        ▲                        ├─ Audiobooks and Radio Dramas/  ◄── libation-import.sh ◄── Libation (staging)
        │                        ├─ Libro.fm/<Author>/<Title>/   ◄── librofm-downloader
        │                        ├─ Ebooks/   ◄── Chaptarr / upload portal
        │                        └─ YouTube/ (radio dramas, readings)
   Komga :25600 (comics)
   catalog-agent container ── reads Plex, ABS, Komga on the LAN ──► POST /api/catalog-agent/* ──► catalog_entries
   Plex (music for family; video is Brandon-only)
```

**Who talks to whom**

- Family only ever talks to the Worker. When they press play, the Worker fetches from ABS through the tunnel with two credentials in series: the Cloudflare Access service token (`CF_ACCESS_CLIENT_ID/SECRET`) and an ABS API key for a read-only ABS user (`ABS_TOKEN`). `absFetch` uses `redirect: "manual"` so a bad Access token fails loudly instead of parsing a login page. `Range` headers pass through both ways so seeking works.
- **Records and items** (see CLAUDE.md): `catalog_entries` is the bibliographic record, filled by the catalog agent from ABS, Komga and Plex. `books` rows are items (an R2 upload, or an ABS audiobook/ebook synced by the Worker's cron), linked by `books.catalog_id`. The record's title, author, series, description and cover win on every item.
- **The family list** (`familyBooks` / `familyBooksBody`) is built server-side, stored as one object in R2, and rebuilt every 15 minutes or immediately after a book, tag, catalog or shelf change. Each book carries its catalog shelves for the front page.
- **Music**: `/api/family/music/*` asks the `media-library` Worker over the `MEDIA` service binding for an album's signed track links. The Plex token stays in `media-library`; plays don't scrobble to Brandon's account.
- **Admin**: Brandon manages cards from the app (Settings → Family library) or from the **Back Alley Library** panel on `home.brandonj.ink` (repo `librarykaiju/start-page`), which reaches the `LibraryAdmin` WorkerEntrypoint over a service binding and sits behind an Access login.

### Family access model

- Request form at `/library` (also on `catalog.brandonj.ink`'s sign-in screen): name, optional email and note. Guarded by a CSS honeypot, a rate limit (3 a day per salted IP hash, 25 waiting max) and Turnstile when its keys are set.
- **Approve** creates a one-time invite (7-day expiry). Redeeming it swaps `invite_hash` for `token_hash` in a single `UPDATE ... RETURNING`, so a link works exactly once. The cookie lasts a year and renews on visit.
- Only SHA-256 hashes of invite codes and tokens are stored. A D1 dump gives no way in.
- **New link** (signs out every device), **Revoke** (signs out, keeps history; **Give card back** undoes), **Remove** (deletes the person and their places and lists).
- Download caps: `DOWNLOADS_PER_DAY = 10` books and `AUDIOBOOKS_PER_DAY = 2` audiobooks per person per rolling 24 h, from the `downloads` table; the same book twice counts once. Reading online and listening don't count. The cap is about home upload bandwidth, not trust.
- Hidden from family: anything tagged `Hide from family` (`HIDE_TAG`), and comics under 100 MB (single issues, not collections).

---

## 2. Tech stack and dependencies

| Layer | What | Notes |
|---|---|---|
| Runtime | Cloudflare Worker `reader`, one file `src/index.js` (~25,500 lines, ~1.7 MB) | No build step, no npm dependencies, no framework. HTML/CSS/JS pages are inlined as `String.raw` constants. Pasteable into the dashboard editor. |
| Database | Cloudflare D1 `reader` (SQLite) | Fresh DB from `schema.sql`; live DB upgraded by hand with `migrations/NNNN_*.sql`. |
| Files | Cloudflare R2 `reader-books` (private) | Uploads, cached covers, cached family list. Never served from a public bucket URL. |
| Schedules | Cron trigger `*/30 * * * *` | ABS sync, shelf assignment, print-cover lookups, list rebuilds (plus Reader's own podcast/ad jobs). |
| AI | Workers AI binding `AI`; optional `ANTHROPIC_API_KEY` | Appeal terms and blurbs on Records when metadata has none. |
| Bot check | Cloudflare Turnstile | Site key in `wrangler.toml` `[vars]`; secret `TURNSTILE_SECRET`. |
| Path home | Cloudflare Tunnel + Access (service auth) | `abs.brandonj.ink` → ABS on Archive. Browser access is blocked by design. |
| Media server | Audiobookshelf (Docker on Archive, Unraid template) | Source of truth for audiobooks and ABS ebooks. Read-only `library-worker`-style user with Can Download. |
| Comics | Komga (Docker on Archive) | Comic series records via the catalog agent. |
| Ingest | Libation (`rmcrackan/libation`), `libation-import.sh` (Unraid User Script, hourly), `librofm-downloader` | Compose and script live in Brandon's homelab `media-stack/` folder. |
| Catalog agent | Python container `catalog-agent/` (in this repo), runs on Archive | Sends Plex, ABS and Komga records to `/api/catalog-agent/*` with `CATALOG_AGENT_TOKEN`. |
| Music | Worker `media-library` (separate), `MediaLinks` entrypoint | Its source lives in Brandon's homelab folder on Cerebro, **not in git** as of the merge plan; patches in project files `media-library/`. Verify before touching. |
| Admin panel | Worker in `librarykaiju/start-page` | Service binding to `LibraryAdmin`. Deploy `reader` first so the entrypoint exists. |
| Fonts | `src/fonts/` (Fraunces, Atkinson Hyperlegible, OFL) | Served by the Worker. |
| Front end | Plain JS, Media Session API, Wake Lock, pdf.js-style PDF rendering, EPUB/CBZ readers in `READER_JS` | Themes: Rosé Pine Dawn/Moon by default, others under Display. Landing page is Sepia. |

**Secrets** (names only; set with `npx wrangler secret put NAME`, never committed): `READER_TOKEN`, `ABS_URL`, `ABS_TOKEN`, `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`, `TURNSTILE_SECRET`, `GOOGLE_BOOKS_KEY`, `ANTHROPIC_API_KEY`, `CATALOG_AGENT_TOKEN`, `ADS_TOKEN`, `NTFY_TOPIC`. The comment block at the bottom of `wrangler.toml` documents each.

**Deploy**: merging to `main` deploys automatically (Cloudflare Workers Builds is connected to the repo). There is no staging. A migration must be run by hand **before** merging the PR that needs it:

```
npx wrangler d1 execute reader --remote --file migrations/<new>.sql
```

**Limits to respect**: D1 free tier is 5M rows read/day. Reads hit 8.07M on Dec 9 and were cut to ~2.65M with caching (PRs #159, #160, #163, #183). Budget target is under 1.5M/day. Shelf writes are capped at 25,000 rows/day (PR #170). Worker subrequests per invocation limit the ABS sync, which resumes on the next run. Free-plan request bodies cap uploads at 100 MB.

---

## 3. Key decisions made and rejected alternatives

| Decision | Why | Rejected alternative(s) |
|---|---|---|
| A Worker in front of ABS, family never touches ABS | Request-a-card sign-up, download limits, one page for ebooks and audio, browsing while the house is offline, no accounts on the home server | **ABS accounts + Access email PIN in front of `abs.`**: mobile ABS apps can't get past an Access login, and Brandon would manage accounts at home. |
| Tunnel + Access service token + read-only ABS key | Two locks in series, nothing listening on the router | Port forwarding / public ABS; ABS key alone. |
| Invite link → hashed token cookie, no passwords or email server | Nothing to remember, nothing to leak from D1 | Passwords; magic-link email (needs a mail server); Access OTP per person. |
| Libation writes to staging; an hourly script moves settled books | Avoids ABS scanning half-written files and splitting "Part 1 of 2" into two books. Replacing in place (same `[ASIN]` folder) keeps ABS item IDs, so listening progress survives re-downloads. `.libation` marker separates "mine, add to it" from "someone else's copy, replace it". Dry run by default. | Libation writing straight into the ABS library. |
| Libro.fm folders are never moved | The downloader re-downloads anything whose folder is missing | Merging them into the Audible folder layout. |
| **Merge the data, not the apps** (Dec 9) | All three screens already shared one Worker, DB and bucket. The waste was two records per book, two ABS syncs, two players. | Rewriting into one app. |
| **Family library stays its own page** (Dec 9) | Keeps app code and data away from family, keeps their UI simple. Only the player (`PLAYER_JS`) and reader (`READER_JS`) are shared. | Brandon's app with a "family role". |
| **The Worker cron owns ABS → `books`**; the catalog agent owns records (Plex, Komga, and ABS records) | The cron already handled chapters, streaming, ebooks and covers. Linked by `abs_id` = `catalog_entries.source_id`. | Moving ABS item sync into the agent. |
| Catalog record governs its items (CLAUDE.md) | One work, one record; edits flow record → items | Each item keeping its own metadata. |
| Family list cached in R2 and rebuilt on change | D1 read budget | Querying books + tags on each load. |
| Shelves from catalog genres **plus** linked books' genre and Lazy Classification tags | Only 614 of 1,610 family-visible books were on a shelf from catalog genres alone | Catalog genres only. |
| Lazy Classification: ten Dewey-style classes for nonfiction; call numbers like `FAN ABE`, `700 COR` | Feels like a library, costs nothing | Raw Audible categories. |
| Print covers for book records (Open Library, then Google Books full-size) | Square audiobook art cropped badly in the tall frame | Cropping square covers; Google's ~128 px thumbnails. |
| **Music yes, video no** for family (Dec 9–10) | Cloudflare's terms prohibit serving video over its CDN/Tunnel on Free/Pro/Business plans; family plays would also scrobble to Brandon's Plex | Streaming Plex video through the Worker (works technically; the Alexa skill does it for Brandon alone). |
| **Family video via Jellyfin**, provisioned from the library card (Dec 10) | Keeps Plex Brandon's own; Jellyfin's user API is documented; admin key stays at home | Plex friend sharing through plex.tv's undocumented API (kept as fallback). |
| Rosé Pine as the default theme (PR #176) | Matches the catalog | Sepia default (still the landing page). |
| `/* */` comments in SQL | Pasting into the D1 console flattens to one line, and `--` swallows the rest | `--` comments. |

---

## 4. Current file and folder structure

### In this repo (`librarykaiju/reader`)

```
CLAUDE.md                 Binding rules: shared player/reader, records vs. items
README.md                 Reader overview and deploy
HANDOFF-back-alley-library.md   This file
wrangler.toml             Bindings: DB, BOOKS, MEDIA (service), AI, cron, vars; secret names
schema.sql                Fresh-database schema (all tables)
migrations/               0001..0032, run by hand on the live DB before the PR that needs them
  0010_family.sql             people, downloads (family library)
  0011–0013                   card requests, rate limit, request email
  0017_audiobooks.sql         ABS audiobooks
  0019_abs_ebooks.sql         ABS ebooks
  0020/0021                   ABS tags → genre tags, tag drops
  0022_audio_marks.sql        bookmarks/clips
  0023_family_shelf.sql       family_places, family_lists, family_list_books
  0029–0032                   catalog_entries, edits, books.catalog_id links, catalog_shelves, plex_access
src/index.js              Everything. Landmarks (search by name, line numbers drift):
  route table comment         top of file
  signedIn()                  owner Bearer vs. family cookie
  HIDE_TAG, redeemInvite()    family access
  familyBooks()/familyBooksBody()  cached family list
  DOWNLOADS_PER_DAY, AUDIOBOOKS_PER_DAY  download caps
  absFetch(), absSync(), absSyncEbooks()  ABS through the tunnel
  class LibraryAdmin          entrypoint for the home.brandonj.ink panel
  CATALOG_PAGE                catalog.brandonj.ink
  PLAYER_JS / PLAYER_CSS      shared audiobook player (RP)
  READER_JS / READER_CSS      shared PDF/comic/text reader (RR)
  ART_JS                      drawn shelf cards (RA), shared
  FAMILY_PAGE                 the Back Alley Library page (/library)
  PAGE                        Brandon's Reader app
src/fonts/                Fraunces, Atkinson Hyperlegible (+ OFL licences)
catalog-agent/            Python agent on Archive: Plex, ABS, Komga → catalog
adfinder/, extension/     Reader-only (podcast ad finder, new-tab extension)
docs/setup.md             Full user-facing spec and setup; the family library section is the BAL spec
docs/build-your-own.md    Notes for building your own Reader
```

D1 tables the library uses: `books`, `tags`, `book_tags`, `book_tag_links`, `book_tag_drops`, `audio_marks`, `people`, `downloads`, `family_places`, `family_lists`, `family_list_books`, `catalog_entries`, `catalog_shelves`, `catalog_edits`, `sync_state`, `plex_access` (unused so far).

### Outside this repo

| Where | What |
|---|---|
| `librarykaiju/start-page` | home.brandonj.ink, including the Back Alley Library card panel |
| Brandon's homelab folder (`C:\Users\Brandon\homelab` on Cerebro; copy in project files) | `media-stack/docker-compose.yml` (Libation, librofm-downloader, Komga, Chaptarr…), `media-stack/libation-import.sh`, `media-stack/SETUP.md` §12–13 (Libation, Libro.fm), `abs-dupes.py`, `abs-set-series.py`, `cloudflare-tunnel/PUBLIC-ACCESS.md` |
| `media-library` Worker | Plex links for family music and the Alexa skill; source on Cerebro, not in git |
| Project files `back-alley-shelf/` | Screenshots: front page, your shelf, pages, read-aloud and lookup, car mode, gear |
| Project files `back-alley-library-icon*.png` | The app icon (library half in shadow, diagonal shaft of light) |
| Project files `blog/build-your-own-back-alley-library.md` | Public how-to; a simplified version of this system |
| Archive (Unraid) | Audiobookshelf, Komga, Plex, Libation, cloudflared, catalog agent. Library root `/mnt/user/data/media/Reads` |

---

## 5. Immediate next steps

Nothing is broken or half-merged as of this handoff. The only open PR in the repo is #191 (catalog agent playlist naming), which is catalog work, not the library. The items below are ordered by what Brandon has already decided on.

1. **Family video through Jellyfin (decided Dec 10, not started).** Nothing exists yet: no Jellyfin code in the repo and `plex_access` is unused.
   - Before building, confirm with Brandon what the family watches on (Jellyfin apps are fine on Android TV, Fire TV, Roku; Apple TV needs Swiftfin or Infuse).
   - Jellyfin container on Archive beside Plex, reading the same media folders, Quick Sync transcoding, reachable from outside via tunnel or the existing reverse proxy. Media stays where it is.
   - Request form gets a "Movies and TV too" box; the home.brandonj.ink panel marks video requests; approval can grant libraries one by one.
   - On approval, the catalog agent (which already runs at home and polls for work) creates the Jellyfin user and a policy limited to the approved libraries. The Jellyfin admin key never leaves Archive. Revoke/Remove disables/deletes the account. The person sees their Jellyfin sign-in on their card page.
   - Will need a migration (reuse or reshape `plex_access`), changes to `LibraryAdmin` (keep existing methods unchanged; start-page depends on them), and start-page panel changes.
2. **Library card access to the catalog.** `docs/setup.md` says of `catalog.brandonj.ink`: "For now only you see it… Library card access comes later." Not designed yet. Ask Brandon what family should see there before building; the rule that no app data reaches family still applies.
3. **Put `media-library` in git.** The merge plan called for moving it into a private repo before more family music work. Check whether that happened; if not, do it before any change to `MediaLinks`.
4. **Phase 5 leftovers from the merge plan (optional).** Fold `books.position` into a per-person places table with Brandon as one person, and drop dead columns. Column drops are the only irreversible step in the plan: take a D1 backup (Time Travel or export) first and get Brandon's go-ahead.
5. **Watch D1 reads.** Check `npx wrangler d1 insights reader` against the 1.5M/day budget after any feature touching the family list, shelves or the cron.

### Working rules for whoever picks this up

- Every PR to `main` ships to production immediately. Keep PRs small. Run the migration first.
- After any deploy that touches the library, run the **family check** from a test card (about five minutes): fresh invite signs in and existing devices stay signed in; list, search and series load; a `Hide from family` book and a single comic issue stay hidden even by direct link; a Record opens with details and appeal terms; Read online opens an EPUB, a PDF and a comic; an audiobook plays and its place carries to a second device; a download works and the limit note shows; shelf and reading lists work; the request form submits and shows on home.brandonj.ink.
- Shared player/reader changes go in `PLAYER_JS`/`READER_JS`, update both entries in `docs/setup.md`, and say in the PR that both pages get it (CLAUDE.md).
- Never touch invites, the family cookie, `people`, or the router's role check without a specific reason. Family data (`family_places`, `family_list_books`, `downloads`) keys on `books.id`; don't renumber books.
- Brandon approves merges by saying "merge". Don't merge on your own.
- Secrets go in with `wrangler secret put`, never in code, chat or docs.
