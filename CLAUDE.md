# CLAUDE.md

## The shared player and reader

The app and the family library (`FAMILY_PAGE`, served at `/library`) share one audiobook player and one set of reader parts. They live in `src/index.js` as code that knows nothing about either page and calls no API:

- `PLAYER_JS` (`RP`) and `PLAYER_CSS`: the player page (`RP.playerView`), the player bar (`RP.barView`), speed, skip times, the sleep timer, voice boost, lock screen artwork and position.
- `READER_JS` (`RR`) and `READER_CSS`: the PDF reader, the comic reader, Pages mode, read aloud and look up.

Each page gets them through the `__PLAYER__` and `__PLAYER_CSS__` lines when it loads. A change to how an audiobook plays or looks, or to how a book's pages are shown, goes in the shared code, so both pages get it. Don't copy it into one page.

The family page stays a page of its own: none of the app's code or data reaches family beyond the shared code above. So keep the shared code free of the app's feeds, books list and API, and of the family shelf. Each page hands the shared code what it needs and wires it up itself:

- **App:** `renderPlayer` and `#pbar`, `showListen` and `#listenView`, the `<audio id="pAudio">` element, and opening books (`openPdf`, `openCbzScroll`, `openCbzPages`, its own txt/EPUB rendering).
- **Family:** `previewAudio`, `paintBar` and `#lbar`, `nowPlaying`, and the previews (`previewPdf`, `previewComic`, the text pieces from the server).

Some parts are only in one page, and stay that way unless asked:

- **App only:** podcasts and videos in the bar, the Record's Player button, finishing a book, highlights and sync in the text reader.
- **Family only:** the download limit note and the Download button under the player.

The place syncs across devices in both, separately: the app through `books.position`, the family through their shelf (`family_places`, keyed per person; see "The shelf" in `src/index.js`). The family player still saves to `listen:<id>` with `store()`, which is what sends it to the shelf.

When a change touches the shared code, say in the PR that both pages get it, and update both entries in `docs/setup.md` (the app's Library entry and the family library's **Listen** or reading entries). If a change can only go in one page, say so in the PR.

## Records and items

Follow the library standard of a bibliographic record and the items attached to it. A catalog entry (`catalog_entries`) is the bibliographic record. A row in `books` linked to it by `books.catalog_id` is an item: an upload joined to it, or an audiobook or ebook from Audiobookshelf. The record governs its items:

- An item shows its record's details (title, author, series and number, description, cover) in the app and the family library, through `catalogPushToCopies` and `bookCover`. The item's own details (its file, an Audiobookshelf sync) don't override the record.
- An edit to an item's details goes to its record (`catalogForwardBookEdit`), and from there to every item attached to it.
- One work has one record. Book and audiobook records whose title (normalized, ignoring parenthetical edition notes) matches and that share an author surname (`catWorkKey` + `catAuthorSurnames`) are merged into one canonical record by `catalogConsolidateKeys` (`merged_into` on the duplicates; their copies move to the canonical record). New items join the existing record for them (`catUploadMatch`) instead of making a second one.
- A comic issue on a series record takes only the series name. The record is the series, not the issue.
- An Audiobookshelf item that is a folder of several EPUB/PDF books is not a record: each file is its own book with its own record (`absFileBook`, `catalogAbsFileSync`, source `absfile`), and the folder's ABS entry is hidden (`merged_into = -1`). Only multi-file CBZ folders stay issues.

New features that touch titles, authors, descriptions or covers should read from the record, not from the item.
