-- Tables for the reader Worker (D1 database "reader"), for a fresh install:
--   npx wrangler d1 execute reader --remote --file schema.sql
-- Safe to re-run: everything is IF NOT EXISTS. Times are Unix milliseconds.
-- A database made from an older version of this file is upgraded by the
-- files in migrations/ instead (each one says how).

-- Unused: feeds and books both have tags now (below). The table stays
-- because feeds.folder_id and books.folder_id still point at it (SQLite
-- can't drop those columns); migrations 0003 and 0005 emptied it.
CREATE TABLE IF NOT EXISTS folders (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	name TEXT NOT NULL,
	kind TEXT NOT NULL CHECK (kind IN ('feeds', 'books')),
	parent_id INTEGER REFERENCES folders (id),
	position INTEGER NOT NULL DEFAULT 0,
	created_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS folders_unique_name ON folders (kind, COALESCE(parent_id, 0), name);

-- url is what was typed in; feed_url is the discovered feed (NULL when the
-- site has no feed and the page itself is watched, mode = 'scrape').
-- email is set on a newsletter's feed: the sender's address, or
-- "patreon:<creator>" for Patreon, which mails every creator's posts from one
-- address (mode is 'scrape', and nothing is ever fetched for these feeds).
CREATE TABLE IF NOT EXISTS feeds (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	url TEXT NOT NULL,
	feed_url TEXT,
	mode TEXT NOT NULL DEFAULT 'feed' CHECK (mode IN ('feed', 'scrape')),
	title TEXT NOT NULL DEFAULT '',
	site_url TEXT,
	folder_id INTEGER REFERENCES folders (id) ON DELETE SET NULL,
	created_at INTEGER NOT NULL,
	last_fetched_at INTEGER,
	email TEXT,
	image_url TEXT,
	-- 1 = the homelab's ad finder looks at this show's new episodes (migration 0028).
	skip_ads INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS feeds_email ON feeds (email) WHERE email IS NOT NULL;

-- Senders whose mail is dropped: removing a newsletter's feed adds its
-- feeds.email here. To take one back: DELETE FROM email_blocked WHERE address = '...';
CREATE TABLE IF NOT EXISTS email_blocked (
	address TEXT PRIMARY KEY,
	created_at INTEGER NOT NULL
);

-- content holds whatever the feed provided (or the extracted article once
-- it has been opened); NULL means "fetch the link when opened".
CREATE TABLE IF NOT EXISTS items (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	feed_id INTEGER NOT NULL REFERENCES feeds (id) ON DELETE CASCADE,
	guid TEXT NOT NULL,
	title TEXT NOT NULL DEFAULT '',
	link TEXT,
	author TEXT,
	published_at INTEGER,
	content TEXT,
	read INTEGER NOT NULL DEFAULT 0,
	saved INTEGER NOT NULL DEFAULT 0,
	created_at INTEGER NOT NULL,
	-- A podcast episode's audio (or video) file, from the feed's enclosure;
	-- media_pos/media_len are seconds listened and its length (NULL = not started).
	media_url TEXT,
	media_type TEXT,
	media_pos REAL,
	media_len REAL,
	-- Items on the same story (one feed) share the first one's id; NULL = on its own.
	story_id INTEGER,
	-- A saved article's note in wr1t3r (migration 0026), e.g. "docs/articles/2026-11-30 Title.md";
	-- its content is NULL then (see "Saved articles in wr1t3r" in src/index.js).
	article_path TEXT,
	-- An episode's chapters (JSON) and transcript, from its feed's <podcast:chapters>
	-- and <podcast:transcript> (migration 0027).
	chapters_url TEXT,
	transcript_url TEXT,
	transcript_type TEXT,
	-- Ad skipping (migration 0028): ad_state NULL, 'wait', 'work', 'done', 'fail' or
	-- 'gone'; ad_copy is the R2 key of the copy that was checked (and plays);
	-- ad_breaks is JSON [[start, end], ...] in seconds in that copy.
	ad_state TEXT,
	ad_at INTEGER,
	ad_copy TEXT,
	ad_breaks TEXT,
	ad_note TEXT,
	UNIQUE (feed_id, guid)
);

CREATE INDEX IF NOT EXISTS items_by_date ON items (COALESCE(published_at, created_at) DESC, id DESC);
CREATE INDEX IF NOT EXISTS items_by_feed ON items (feed_id, read);
CREATE INDEX IF NOT EXISTS items_saved ON items (saved) WHERE saved = 1;
CREATE INDEX IF NOT EXISTS items_media ON items (COALESCE(published_at, created_at) DESC, id DESC) WHERE media_url IS NOT NULL;
CREATE INDEX IF NOT EXISTS items_story ON items (story_id) WHERE story_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS items_unread ON items (COALESCE(published_at, created_at) DESC, id DESC) WHERE read = 0;
CREATE INDEX IF NOT EXISTS items_articles ON items (feed_id) WHERE media_url IS NULL;
CREATE INDEX IF NOT EXISTS items_feed_created ON items (feed_id, created_at);
CREATE INDEX IF NOT EXISTS items_ad_state ON items (ad_state) WHERE ad_state IS NOT NULL;

-- position is JSON text: {"f": 0.42} for .txt (fraction of the text),
-- {"page": 12, "pf": 0.3, "pages": 80, "f": 0.14} for .pdf; NULL = the start.
-- finished_at is set on reaching the end (or by hand); "Start over" keeps it.
CREATE TABLE IF NOT EXISTS books (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	title TEXT NOT NULL,
	filename TEXT NOT NULL,
	-- A .cbz comic or an .epub is saved as 'pdf'; its file name marks it (BOOK_TYPE in src/index.js).
	type TEXT NOT NULL CHECK (type IN ('txt', 'pdf')),
	size INTEGER NOT NULL,
	r2_key TEXT NOT NULL UNIQUE,
	position TEXT,
	folder_id INTEGER REFERENCES folders (id) ON DELETE SET NULL,
	created_at INTEGER NOT NULL,
	last_opened_at INTEGER,
	finished_at INTEGER,
	-- From a .txt book's YAML header (see parseFrontMatter in src/index.js).
	author TEXT,
	series TEXT,
	volume TEXT,
	-- A comic's layout (migration 0009): NULL = decided on first opening,
	-- 'pages', 'scroll' (webtoon) or 'rtl' (manga).
	layout TEXT,
	-- The book's record on the family library (migration 0014): jacket copy,
	-- page count, appeal terms (JSON), where each came from (JSON), and when
	-- it was looked up (NULL = not yet). See "Book records" in src/index.js.
	blurb TEXT,
	pages INTEGER,
	appeal TEXT,
	record_from TEXT,
	record_at INTEGER,
	-- Catalog details as JSON (migration 0016): year, publisher, language,
	-- classification, isbn, subjects. Also fed to the site's book logs (GET /api/catalog).
	catalog TEXT,
	-- Audiobooks from Audiobookshelf (migration 0017): its item id, narrator,
	-- length in seconds, when ABS last changed it, its files and chapters
	-- (JSON), and when it left ABS (hidden from family). See "Audiobooks" in src/index.js.
	abs_id TEXT,
	narrator TEXT,
	duration INTEGER,
	abs_updated INTEGER,
	abs_media TEXT,
	gone_at INTEGER,
	-- An ebook from Audiobookshelf (migration 0019): its item id, or
	-- "<item id>:<file ino>" for one issue in a folder of comics (absSyncEbooks).
	-- Its r2_key starts "absbook/", and its file is read from there, not R2.
	abs_ebook TEXT,
	-- The catalog entry this book is a copy of (migration 0031; see "Holdings
	-- and the catalog" in src/index.js).
	catalog_id INTEGER
);
CREATE INDEX IF NOT EXISTS books_catalog ON books (catalog_id);
CREATE INDEX IF NOT EXISTS books_unlinked ON books (id) WHERE catalog_id IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS books_abs_id ON books (abs_id) WHERE abs_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS books_abs_ebook ON books (abs_ebook) WHERE abs_ebook IS NOT NULL;
CREATE INDEX IF NOT EXISTS books_opened ON books (last_opened_at DESC, id DESC) WHERE last_opened_at IS NOT NULL;

-- Tags for feeds. A feed can carry any number of them, and the page filters
-- the feed and item lists by one. Names are unique ignoring case. Removing a
-- feed or a tag takes its feed_tags rows with it (D1 enforces foreign keys).
CREATE TABLE IF NOT EXISTS tags (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	name TEXT NOT NULL UNIQUE COLLATE NOCASE,
	created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS feed_tags (
	feed_id INTEGER NOT NULL REFERENCES feeds (id) ON DELETE CASCADE,
	tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
	PRIMARY KEY (feed_id, tag_id)
);

CREATE INDEX IF NOT EXISTS feed_tags_by_tag ON feed_tags (tag_id);

-- Tags for books: their own set, separate from the feed tags, so each list
-- only offers its own. Books keep their folders too.
CREATE TABLE IF NOT EXISTS book_tags (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	name TEXT NOT NULL UNIQUE COLLATE NOCASE,
	created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS book_tag_links (
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	tag_id INTEGER NOT NULL REFERENCES book_tags (id) ON DELETE CASCADE,
	abs INTEGER NOT NULL DEFAULT 0, -- 1: put on by the sync from Audiobookshelf's genres (it adds and removes these)
	PRIMARY KEY (book_id, tag_id)
);

CREATE INDEX IF NOT EXISTS book_tag_links_by_tag ON book_tag_links (tag_id);

-- Tags taken off a book in Reader: the Audiobookshelf sync doesn't put these back.
CREATE TABLE IF NOT EXISTS book_tag_drops (
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	tag_id INTEGER NOT NULL REFERENCES book_tags (id) ON DELETE CASCADE,
	PRIMARY KEY (book_id, tag_id)
);

-- Highlights in .txt books: a stretch of the text by character position
-- (into the text after any YAML header), the words themselves (so a
-- re-uploaded file can be searched for them if the positions moved), and
-- an optional note.
CREATE TABLE IF NOT EXISTS highlights (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	start_pos INTEGER NOT NULL,
	end_pos INTEGER NOT NULL,
	text TEXT NOT NULL,
	note TEXT,
	created_at INTEGER NOT NULL,
	updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS highlights_by_book ON highlights (book_id, start_pos);

-- Bookmarks and clips in audiobooks (migration 0022): a place in the whole
-- book in seconds, and an optional note. A clip also has end_t, running from
-- t to end_t.
CREATE TABLE IF NOT EXISTS audio_marks (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	t REAL NOT NULL,
	end_t REAL,
	note TEXT,
	created_at INTEGER NOT NULL,
	updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS audio_marks_by_book ON audio_marks (book_id, t);

-- Bookmarks and clips in podcast episodes (migration 0027): t is seconds into
-- the episode; a clip runs from t to end_t.
CREATE TABLE IF NOT EXISTS item_marks (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	item_id INTEGER NOT NULL REFERENCES items (id) ON DELETE CASCADE,
	t REAL NOT NULL,
	end_t REAL,
	note TEXT,
	created_at INTEGER NOT NULL,
	updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS item_marks_by_item ON item_marks (item_id, t);

-- Saved "Compare coverage" digests: how several feeds covered one story.
-- item_ids is a JSON array of the articles compared (the one it was asked
-- from first); digest is the JSON the page shows. No foreign key, so a
-- digest outlives a pruned article; digests older than 90 days are deleted
-- when the next one is saved.
CREATE TABLE IF NOT EXISTS coverage (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	item_id INTEGER NOT NULL,
	item_ids TEXT NOT NULL,
	digest TEXT NOT NULL,
	model TEXT NOT NULL,
	created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS coverage_by_item ON coverage (item_id);

-- The family library (migration 0010). A family member signs in with their
-- own token, kept in a cookie, and reaches only /api/family/. They start with
-- a single-use invite code (7 days); only hashes of the code and the token
-- are stored. token_hash NULL = not signed in anywhere (link not used yet, or
-- "New link" signed their devices out).
CREATE TABLE IF NOT EXISTS people (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	name TEXT NOT NULL,
	token_hash TEXT UNIQUE,
	invite_hash TEXT UNIQUE,
	invite_expires_at INTEGER,
	created_at INTEGER NOT NULL,
	last_seen_at INTEGER,
	-- A library card request from the /library landing page (migration 0011):
	-- when they asked (NULL once approved) and what they wrote.
	requested_at INTEGER,
	request_note TEXT,
	-- Where a request came from, as a salted hash, for 3 a day per address (migration 0012).
	request_ip TEXT,
	-- The email they gave on the request, if any, for sending their link (migration 0013).
	request_email TEXT
);

-- Each download a family member made.
CREATE TABLE IF NOT EXISTS downloads (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS downloads_by_person ON downloads (person_id, at DESC);

-- How much of a PDF each family member has been sent by its preview, which
-- stops at 40% of the file (migration 0015).
CREATE TABLE IF NOT EXISTS previews (
	person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	bytes INTEGER NOT NULL,
	PRIMARY KEY (person_id, book_id)
);

-- The family library's shelf (migration 0023). Where each family member is
-- in a book they read online or listen to (kind 'read' or 'listen'; place as
-- the page keeps it on the device; pct 0 to 1 when known), so their shelf
-- takes them back to it from any device.
CREATE TABLE IF NOT EXISTS family_places (
	person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	kind TEXT NOT NULL,
	place TEXT NOT NULL,
	pct REAL,
	updated_at INTEGER NOT NULL,
	PRIMARY KEY (person_id, book_id, kind)
);

CREATE INDEX IF NOT EXISTS family_places_recent ON family_places (person_id, updated_at DESC);

-- Reading lists a family member makes for themselves.
CREATE TABLE IF NOT EXISTS family_lists (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
	name TEXT NOT NULL,
	created_at INTEGER NOT NULL,
	updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS family_lists_by_person ON family_lists (person_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS family_list_books (
	list_id INTEGER NOT NULL REFERENCES family_lists (id) ON DELETE CASCADE,
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	added_at INTEGER NOT NULL,
	PRIMARY KEY (list_id, book_id)
);

-- Small values kept between runs: 'abs' is the fingerprint of Audiobookshelf's
-- listing at the last finished sync (the cron stops early when it matches).
CREATE TABLE IF NOT EXISTS sync_state (
	k TEXT PRIMARY KEY,
	v TEXT
);

-- The media catalog (migration 0029; "Media catalog" in src/index.js). One
-- entry per movie, TV series, album, book or comic series in the house, sent
-- by the catalog agent on Archive (catalog-agent/). source + source_id is the
-- item in its app (Plex's ratingKey). creators, genres, details and children
-- are JSON; search is the lowercased text the search box matches. seen_run is
-- the agent's last run that sent it; gone_at hides one a finished run didn't.
CREATE TABLE IF NOT EXISTS catalog_entries (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	source TEXT NOT NULL,
	source_id TEXT NOT NULL,
	source_library TEXT,
	type TEXT NOT NULL,
	title TEXT NOT NULL,
	sort_title TEXT,
	creators TEXT,
	series TEXT,
	series_no REAL,
	year INTEGER,
	genres TEXT,
	blurb TEXT,
	details TEXT,
	children TEXT,
	link TEXT,
	cover_key TEXT,
	cover_src TEXT,
	call_override TEXT,
	search TEXT,
	source_updated INTEGER,
	seen_run TEXT,
	gone_at INTEGER,
	added_at INTEGER NOT NULL,
	edited TEXT,
	origin TEXT,
	updated_at INTEGER NOT NULL,
	work_key TEXT,
	merged_into INTEGER
);

CREATE UNIQUE INDEX IF NOT EXISTS catalog_entries_source ON catalog_entries (source, source_id);
CREATE INDEX IF NOT EXISTS catalog_entries_added ON catalog_entries (added_at DESC, id DESC) WHERE gone_at IS NULL;
CREATE INDEX IF NOT EXISTS catalog_entries_updated ON catalog_entries (updated_at, id);
CREATE INDEX IF NOT EXISTS catalog_entries_work ON catalog_entries (work_key);
CREATE INDEX IF NOT EXISTS catalog_entries_merged ON catalog_entries (merged_into);

-- The Library's shelves: one row per entry, shelf and subgenre ('' for none named), kept by the Worker
-- (see "Shelves" in src/index.js).
CREATE TABLE IF NOT EXISTS catalog_shelves (
	entry_id INTEGER NOT NULL,
	shelf TEXT NOT NULL,
	sub TEXT NOT NULL DEFAULT '',
	PRIMARY KEY (entry_id, shelf, sub)
);
CREATE INDEX IF NOT EXISTS catalog_shelves_sub ON catalog_shelves (shelf, sub, entry_id);

-- Metadata edits made in the catalog, for the agent to write back to the app
-- (status 'queued', 'applied', 'failed' or 'undone'). Not used yet.
CREATE TABLE IF NOT EXISTS catalog_edits (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	entry_id INTEGER NOT NULL REFERENCES catalog_entries (id) ON DELETE CASCADE,
	field TEXT NOT NULL,
	old_value TEXT,
	new_value TEXT,
	batch_id TEXT,
	status TEXT NOT NULL,
	error TEXT,
	created_at INTEGER NOT NULL,
	applied_at INTEGER
);

CREATE INDEX IF NOT EXISTS catalog_edits_waiting ON catalog_edits (status, id);
CREATE INDEX IF NOT EXISTS catalog_edits_entry ON catalog_edits (entry_id, field, id);

-- A library card holder's access to Plex, and their request for it (status
-- 'shared', 'requested', 'invited' or 'declined'). Not used yet.
CREATE TABLE IF NOT EXISTS plex_access (
	person_id INTEGER PRIMARY KEY REFERENCES people (id) ON DELETE CASCADE,
	plex_user TEXT,
	status TEXT NOT NULL,
	libraries TEXT,
	requested_at INTEGER,
	decided_at INTEGER
);
