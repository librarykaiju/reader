/* Migration 0031: holdings linked to the catalog (phase 1 of putting Reader,
   the family library and the catalog on one set of records; see "Holdings
   and the catalog" in src/index.js).
     * books.catalog_id (new column): the catalog entry a book is a copy of.
       Nothing reads it yet.
     * books_catalog, books_unlinked (new indexes): the books of an entry, and
       the books not linked yet (so linking new ones reads only those).
     * Books from Audiobookshelf are linked to the agent's entry for the same
       item. One issue in a folder of comics links to its folder's entry.
     * Each uploaded book gets an entry of its own (source 'reader'), linked
       to it. The Worker keeps these in step from then on.

   Run it ONCE, BEFORE deploying the Worker code that needs it:
     npx wrangler d1 execute reader --remote --file migrations/0031_catalog_links.sql
   (ALTER TABLE ... ADD COLUMN fails if run twice: "duplicate column name"
   means it's already done.) The old Worker code keeps working on it.

   Reads: about one pass over books and its tag links, a few thousand rows. */

ALTER TABLE books ADD COLUMN catalog_id INTEGER;
CREATE INDEX IF NOT EXISTS books_catalog ON books (catalog_id);
CREATE INDEX IF NOT EXISTS books_unlinked ON books (id) WHERE catalog_id IS NULL;

UPDATE books SET catalog_id = (
	SELECT c.id FROM catalog_entries c WHERE c.source = 'abs' AND c.source_id = COALESCE(books.abs_id,
		CASE WHEN instr(books.abs_ebook, ':') > 0 THEN substr(books.abs_ebook, 1, instr(books.abs_ebook, ':') - 1) ELSE books.abs_ebook END))
WHERE catalog_id IS NULL AND (abs_id IS NOT NULL OR abs_ebook IS NOT NULL);

INSERT OR IGNORE INTO catalog_entries (source, source_id, source_library, type, title, creators, series, series_no, year, genres, blurb,
	cover_key, cover_src, search, added_at, updated_at)
SELECT 'reader', CAST(b.id AS TEXT), 'Reader',
	CASE WHEN lower(b.filename) LIKE '%.cbz' THEN 'comic' ELSE 'book' END,
	b.title,
	CASE WHEN COALESCE(b.author, '') != '' THEN json_array(json_object('role', 'Author', 'name', b.author)) ELSE '[]' END,
	NULLIF(b.series, ''),
	CASE WHEN b.volume GLOB '[0-9]*' THEN CAST(b.volume AS REAL) END,
	CASE WHEN json_valid(b.catalog) AND CAST(json_extract(b.catalog, '$.year') AS INTEGER) BETWEEN 1000 AND 2999
		THEN CAST(json_extract(b.catalog, '$.year') AS INTEGER) END,
	(SELECT json_group_array(t.name) FROM book_tag_links l JOIN book_tags t ON t.id = l.tag_id
		WHERE l.book_id = b.id AND t.name != 'Hide from family' COLLATE NOCASE),
	NULLIF(b.blurb, ''),
	'book', 'reader',
	lower(b.title || ' ' || COALESCE(b.author, '') || ' ' || COALESCE(b.series, '') || ' Reader'),
	b.created_at, CAST(strftime('%s', 'now') AS INTEGER) * 1000
FROM books b WHERE b.abs_id IS NULL AND b.abs_ebook IS NULL;

UPDATE books SET catalog_id = (SELECT c.id FROM catalog_entries c WHERE c.source = 'reader' AND c.source_id = CAST(books.id AS TEXT))
WHERE catalog_id IS NULL AND abs_id IS NULL AND abs_ebook IS NULL;

/* The catalog page's kept genre and Needs a look counts: counted again on the next visit. */
DELETE FROM sync_state WHERE k = 'catalog_genres' OR k LIKE 'catalog_look:%';
