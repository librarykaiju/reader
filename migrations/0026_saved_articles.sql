/* Migration 0026: saved articles in wr1t3r.
     * items.article_path (new column): where a saved article's note is in
       wr1t3r (docs/articles/...), once Save has written it there. NULL = not
       saved there (kept here, as before). See "Saved articles in wr1t3r" in
       src/index.js.

   Run it ONCE, BEFORE deploying the Worker code that needs it: paste it into
   the D1 Console (dashboard, reader, Console) and Execute. The old Worker
   code keeps working on the upgraded table.

   Running it a second time stops with "duplicate column name: article_path"
   and changes nothing. */

ALTER TABLE items ADD COLUMN article_path TEXT;
