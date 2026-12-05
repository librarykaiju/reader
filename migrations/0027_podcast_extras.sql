/* Migration 0027: podcast chapters, transcripts and bookmarks.
     * items.chapters_url (new column): an episode's chapters file, from its
       feed's <podcast:chapters> (JSON, the Podcasting 2.0 format).
     * items.transcript_url, items.transcript_type (new columns): its
       transcript, from <podcast:transcript> (WebVTT, SRT, JSON, HTML or text).
     * item_marks (new table): bookmarks and clips in podcast episodes, the
       same as audio_marks is for audiobooks (t is seconds into the episode; a
       clip runs from t to end_t). Deleting the episode deletes its marks.
   Up next (the queue) and new-episode notifications keep what they need in
   sync_state (migration 0024), so they need nothing here.

   Run it ONCE, BEFORE deploying the Worker code that needs it: paste it into
   the D1 Console (dashboard, reader, Console) and Execute. The old Worker
   code keeps working on the upgraded tables.

   Running it a second time stops with "duplicate column name: chapters_url"
   and changes nothing. */

ALTER TABLE items ADD COLUMN chapters_url TEXT; ALTER TABLE items ADD COLUMN transcript_url TEXT; ALTER TABLE items ADD COLUMN transcript_type TEXT; CREATE TABLE IF NOT EXISTS item_marks (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL REFERENCES items (id) ON DELETE CASCADE, t REAL NOT NULL, end_t REAL, note TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL); CREATE INDEX IF NOT EXISTS item_marks_by_item ON item_marks (item_id, t);
