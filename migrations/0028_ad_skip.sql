/* Migration 0028: skipping ads in podcast episodes (see "Ad skipping" in
   src/index.js and docs/setup.md).
     * feeds.skip_ads (new column): 1 = the homelab's ad finder looks at this
       show's new episodes.
     * items.ad_state (new column): NULL (not looked at), 'wait' (asked for by
       hand), 'work' (the finder has it), 'done', 'fail' or 'gone' (its copy
       was cleared away). items.ad_at: when ad_state last changed.
     * items.ad_copy (new column): the R2 key of the copy the finder checked,
       which is what plays, so the ads are where it found them.
     * items.ad_breaks (new column): the ad breaks in that copy, JSON
       [[start, end], ...] in seconds.
     * items.ad_note (new column): why it failed, or how it went.

   Run it ONCE, BEFORE deploying the Worker code that needs it: paste it into
   the D1 Console (dashboard, reader, Console) and Execute. The old Worker
   code keeps working on the upgraded tables.

   Running it a second time stops with "duplicate column name: skip_ads"
   and changes nothing. */

ALTER TABLE feeds ADD COLUMN skip_ads INTEGER NOT NULL DEFAULT 0; ALTER TABLE items ADD COLUMN ad_state TEXT; ALTER TABLE items ADD COLUMN ad_at INTEGER; ALTER TABLE items ADD COLUMN ad_copy TEXT; ALTER TABLE items ADD COLUMN ad_breaks TEXT; ALTER TABLE items ADD COLUMN ad_note TEXT; CREATE INDEX IF NOT EXISTS items_ad_state ON items (ad_state) WHERE ad_state IS NOT NULL;
