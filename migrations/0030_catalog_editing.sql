/* Migration 0030: editing the media catalog (see "Media catalog" in
   src/index.js and docs/setup.md, Part 10).
     * catalog_entries.edited: a JSON list of the fields edited in the
       catalog. The agent's next run leaves those alone instead of putting
       the app's values back. Emptying a field in the catalog unlocks it.
     * catalog_entries.origin: the top folder the item's files are in (Plex's
       "Bandcamp", "YouTube Music", "YouTube"...), for the "Needs a look"
       filter and to pick a lookup. The agent fills it in on its next run.
   catalog_edits (from 0029) now gets a row per changed field: 'waiting' until
   the agent writes it back to Plex ('applied' or 'failed'), 'local' for a
   field that stays in the catalog, 'replaced' when a later edit took over.

   Run it ONCE, BEFORE deploying the Worker code that needs it:
     npx wrangler d1 execute reader --remote --file migrations/0030_catalog_editing.sql
   (ALTER TABLE ... ADD COLUMN fails if run twice: "duplicate column name"
   means it's already done.) The old Worker code keeps working on it. */

ALTER TABLE catalog_entries ADD COLUMN edited TEXT;
ALTER TABLE catalog_entries ADD COLUMN origin TEXT;
CREATE INDEX IF NOT EXISTS catalog_edits_entry ON catalog_edits (entry_id, field, id);
