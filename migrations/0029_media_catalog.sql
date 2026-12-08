/* Migration 0029: the media catalog (see "Media catalog" in src/index.js and
   docs/setup.md, Part 10). One entry per thing a person picks off a shelf:
   a movie, a TV series, an album, a book, a comic series. The catalog agent
   on Archive (catalog-agent/) sends them from Plex first; Audiobookshelf and
   Komga come later.
     * catalog_entries: the entries. source + source_id is the item in its
       app (Plex's ratingKey). creators, genres, details and children are
       JSON. search is lowercased text the search box matches. seen_run is the
       agent's last run that sent it; gone_at is set when a finished run
       didn't, which hides it without deleting it.
     * catalog_edits: metadata edits made in the catalog, waiting for the
       agent to write them back to the app (phase 3; nothing uses it yet).
     * plex_access: library card holders' Plex access and requests for it
       (phase 4; nothing uses it yet).

   Run it ONCE, BEFORE deploying the Worker code that needs it: paste it into
   the D1 Console (dashboard, reader, Console) and Execute. The old Worker
   code keeps working on the upgraded tables.

   Running it a second time changes nothing. */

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
	updated_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS catalog_entries_source ON catalog_entries (source, source_id);
CREATE INDEX IF NOT EXISTS catalog_entries_added ON catalog_entries (added_at DESC, id DESC) WHERE gone_at IS NULL;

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

CREATE TABLE IF NOT EXISTS plex_access (
	person_id INTEGER PRIMARY KEY REFERENCES people (id) ON DELETE CASCADE,
	plex_user TEXT,
	status TEXT NOT NULL,
	libraries TEXT,
	requested_at INTEGER,
	decided_at INTEGER
);
