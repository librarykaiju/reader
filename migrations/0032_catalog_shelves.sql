/* Migration 0032: the Library's shelves (see "Shelves" in src/index.js).
     * catalog_shelves (new table): one row per catalog entry, shelf and
       subgenre ('' when the entry is on the shelf by no named subgenre).
       The Worker fills it: the first few cron runs after deploying work out
       every entry, a few thousand a run, then only the entries that change.
     * catalog_shelves_sub (index): an entry's rows by shelf and subgenre,
       for listing a shelf.
     * catalog_entries_updated (index): the entries changed since the last
       time, so the cron reads only those.

   Run it ONCE, BEFORE deploying the Worker code that needs it:
     npx wrangler d1 execute reader --remote --file migrations/0032_catalog_shelves.sql
   (Safe to run again.) The old Worker code ignores it.

   Reads: one pass over catalog_entries to build the index, about 20,000 rows. */

CREATE TABLE IF NOT EXISTS catalog_shelves (
	entry_id INTEGER NOT NULL,
	shelf TEXT NOT NULL,
	sub TEXT NOT NULL DEFAULT '',
	PRIMARY KEY (entry_id, shelf, sub)
);
CREATE INDEX IF NOT EXISTS catalog_shelves_sub ON catalog_shelves (shelf, sub, entry_id);
CREATE INDEX IF NOT EXISTS catalog_entries_updated ON catalog_entries (updated_at, id);
