/* Migration 0033: one bibliographic record per title/author match (see
   "Holdings and the catalog" in src/index.js).
     * catalog_entries.work_key (new column): the normalized title key of a
       book or audiobook record (punctuation, capitals and parenthetical
       edition/adaptation notes ignored). Authors are compared by shared
       surname when records are grouped. The Worker fills it in on the first
       catalog consolidation and keeps it on every agent entry, upload and
       multi-file Audiobookshelf ebook record.
     * catalog_entries.merged_into (new column): the record a duplicate entry
       belongs to. Agent rows stay in the table so Audiobookshelf keeps
       syncing them; lists, shelves and records treat only the canonical row
       (merged_into IS NULL) as visible. -1 hides an Audiobookshelf item that
       is a folder of separate EPUB/PDF books: its files have their own
       records (source 'absfile') and its folder-level entry is not a record.
     * catalog_entries_work, catalog_entries_merged (new indexes): finding a
       record by work_key and finding the duplicates of a record.

   Run it ONCE, BEFORE deploying the Worker code that needs it:
     npx wrangler d1 execute reader --remote --file migrations/0033_catalog_records.sql
   (ALTER TABLE ... ADD COLUMN fails if run twice: "duplicate column name"
   means it's already done.) The old Worker code keeps working on it.

   Reads: one pass over catalog_entries when the first consolidation runs. */

ALTER TABLE catalog_entries ADD COLUMN work_key TEXT;
ALTER TABLE catalog_entries ADD COLUMN merged_into INTEGER;
CREATE INDEX IF NOT EXISTS catalog_entries_work ON catalog_entries (work_key);
CREATE INDEX IF NOT EXISTS catalog_entries_merged ON catalog_entries (merged_into);
