# Reader Setup

A private feed and ebook reader at `reader.brandonj.ink`. Add a website by URL and it finds the site's feed. If the site has no feed, it watches the page for new article links instead. Upload `.txt`, `.pdf` and DRM-free `.epub` books, and `.cbz` comics, to read in the browser. Feeds and books each get their own colored tags you can filter by, and books can be downloaded to read offline. It has Light, Dark, Sepia and Auto themes.

Everything runs on one Cloudflare Worker, a D1 database (feeds, tags, articles, books, reading positions) and a private R2 bucket (book files). The code is in the `librarykaiju/reader` repo. It all fits in the free tiers. Newsletters can also be emailed straight in (Part 6). Only you can use it: every request needs your token.

## Part 1: Make a token

Generate a long random password (32+ characters) in your password manager. The page asks for it once on each device. Use a different one from the photo upload token.

## Part 2: Create the database

1. Cloudflare dashboard → **Storage & Databases** → **D1 SQL Database** → **Create database**.
2. Name it `reader` → **Create**.
3. Open it → **Console**. Paste everything in the SQL block below → **Execute**.

```sql
CREATE TABLE IF NOT EXISTS folders (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	name TEXT NOT NULL,
	kind TEXT NOT NULL CHECK (kind IN ('feeds', 'books')),
	parent_id INTEGER REFERENCES folders (id),
	position INTEGER NOT NULL DEFAULT 0,
	created_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS folders_unique_name ON folders (kind, COALESCE(parent_id, 0), name);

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
	email TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS feeds_email ON feeds (email) WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS email_blocked (
	address TEXT PRIMARY KEY,
	created_at INTEGER NOT NULL
);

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
	media_url TEXT,
	media_type TEXT,
	media_pos REAL,
	media_len REAL,
	-- Items on the same story (one feed) share the first one's id; NULL = on its own.
	story_id INTEGER,
	UNIQUE (feed_id, guid)
);

CREATE INDEX IF NOT EXISTS items_by_date ON items (COALESCE(published_at, created_at) DESC, id DESC);
CREATE INDEX IF NOT EXISTS items_by_feed ON items (feed_id, read);
CREATE INDEX IF NOT EXISTS items_saved ON items (saved) WHERE saved = 1;
CREATE INDEX IF NOT EXISTS items_media ON items (COALESCE(published_at, created_at) DESC, id DESC) WHERE media_url IS NOT NULL;
CREATE INDEX IF NOT EXISTS items_story ON items (story_id) WHERE story_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS books (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	title TEXT NOT NULL,
	filename TEXT NOT NULL,
	type TEXT NOT NULL CHECK (type IN ('txt', 'pdf')),
	size INTEGER NOT NULL,
	r2_key TEXT NOT NULL UNIQUE,
	position TEXT,
	folder_id INTEGER REFERENCES folders (id) ON DELETE SET NULL,
	created_at INTEGER NOT NULL,
	last_opened_at INTEGER,
	finished_at INTEGER,
	author TEXT,
	series TEXT,
	volume TEXT
);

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

CREATE TABLE IF NOT EXISTS book_tags (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	name TEXT NOT NULL UNIQUE COLLATE NOCASE,
	created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS book_tag_links (
	book_id INTEGER NOT NULL REFERENCES books (id) ON DELETE CASCADE,
	tag_id INTEGER NOT NULL REFERENCES book_tags (id) ON DELETE CASCADE,
	PRIMARY KEY (book_id, tag_id)
);

CREATE INDEX IF NOT EXISTS book_tag_links_by_tag ON book_tag_links (tag_id);
```

> [!check] Checkpoint
> Run `SELECT name FROM sqlite_master WHERE type = 'table';` in the Console. You should see `folders`, `feeds`, `items`, `books`, `email_blocked`, `tags`, `feed_tags`, `book_tags` and `book_tag_links` (plus a `sqlite_sequence` table and one or two starting with `_cf_`, which you can ignore).

## Part 3: Create the bucket

1. **R2 Object Storage** → **Create bucket**.
2. Name it `reader-books` → **Create bucket**.
3. Leave public access **off**. Books are only served through the Worker, after it checks your token.

## Part 4: Deploy the Worker

The code is about 3,400 lines, too long to keep in this note. Do this part on a laptop: copying that much on a phone is painful.

1. **Workers & Pages** → **Create** → **Start with Hello World!**
2. Name it `reader` → **Deploy**.
3. Open `src/index.js` in the repo on GitHub → **Raw**. Select all and copy.
4. Back in the Worker: **Edit code**. Delete everything in `worker.js`, paste → **Deploy**.
5. **Settings** → **Bindings** → **Add binding**:
   - **D1 database**: variable name `DB`, database `reader`.
   - **R2 bucket**: variable name `BOOKS`, bucket `reader-books`.
6. **Settings** → **Variables and Secrets** → **Add**: type **Secret**, name `READER_TOKEN`, value your token → **Deploy**.
7. **Settings** → **Domains & Routes** → **Add** → **Custom domain** → `reader.brandonj.ink` → **Add domain**. Cloudflare creates the DNS record and certificate itself. It can take a few minutes before the address loads.

From a terminal instead, in the repo root:

```sh
npx wrangler d1 create reader        # paste the id it prints into wrangler.toml
npx wrangler d1 execute reader --remote --file schema.sql
npx wrangler r2 bucket create reader-books
npx wrangler deploy
npx wrangler secret put READER_TOKEN
```

Then add the custom domain as in step 7.

### Updating

Some updates change the database too. Those come with a file in `migrations/`. Run each new one once, and always before the new code:

1. Open the migration file in the repo on GitHub → **Raw**. Select all and copy.
2. D1 → `reader` → **Console**. Paste → **Execute**.
3. Then paste the new `index.js` into **Edit code** → **Deploy**.

If an update has no new migration file, only do step 3. Your feeds, books, tags and positions stay where they are.

From a terminal instead, in the repo root:

```sh
npx wrangler d1 execute reader --remote --file migrations/0001_books_nested_finished.sql   # if not run yet
npx wrangler d1 execute reader --remote --file migrations/0002_email_newsletters.sql
npx wrangler d1 execute reader --remote --file migrations/0003_feed_tags.sql
npx wrangler d1 execute reader --remote --file migrations/0004_podcasts.sql
npx wrangler d1 execute reader --remote --file migrations/0005_book_tags_and_details.sql
npx wrangler d1 execute reader --remote --file migrations/0006_stories.sql
npx wrangler d1 execute reader --remote --file migrations/0007_highlights.sql
npx wrangler d1 execute reader --remote --file migrations/0008_coverage.sql
npx wrangler d1 execute reader --remote --file migrations/0009_comic_layout.sql
npx wrangler d1 execute reader --remote --file migrations/0010_family.sql
npx wrangler d1 execute reader --remote --file migrations/0011_library_card_requests.sql
npx wrangler d1 execute reader --remote --file migrations/0012_request_limit.sql
npx wrangler d1 execute reader --remote --file migrations/0013_request_email.sql
npx wrangler d1 execute reader --remote --file migrations/0014_book_records.sql
npx wrangler d1 execute reader --remote --file migrations/0015_previews.sql
npx wrangler d1 execute reader --remote --file migrations/0016_book_catalog.sql
npx wrangler d1 execute reader --remote --file migrations/0017_audiobooks.sql
npx wrangler d1 execute reader --remote --file migrations/0018_feed_images.sql
npx wrangler d1 execute reader --remote --file migrations/0019_abs_ebooks.sql
npx wrangler d1 execute reader --remote --file migrations/0020_abs_tags.sql
npx wrangler d1 execute reader --remote --file migrations/0021_book_tag_drops.sql
npx wrangler d1 execute reader --remote --file migrations/0022_audio_marks.sql
npx wrangler d1 execute reader --remote --file migrations/0023_family_shelf.sql
npx wrangler d1 execute reader --remote --file migrations/0024_fewer_reads.sql
npx wrangler d1 execute reader --remote --file migrations/0025_feed_dates.sql
npx wrangler d1 execute reader --remote --file migrations/0026_saved_articles.sql
npx wrangler d1 execute reader --remote --file migrations/0027_podcast_extras.sql
npx wrangler d1 execute reader --remote --file migrations/0028_ad_skip.sql
npx wrangler d1 execute reader --remote --file migrations/0029_media_catalog.sql
npx wrangler deploy
```

A migration that already ran stops with an error such as "duplicate column name" or "table tags already exists" and changes nothing.

## Part 5: Put it on your Home Screen

1. Open `https://reader.brandonj.ink` in Safari.
2. Paste your token → **Continue**.
3. **Share** → **Add to Home Screen**.

An icon added before Reader had a web manifest (October 2026) can send a tap on the lock screen's Now Playing to another web app on brandonj.ink, such as wr1t3r. Delete that icon and add it again.

> [!check] Checkpoint
> Paste `https://www.theverge.com` into **Add a website or feed URL** → **Add**. The feed should appear under **Feeds** and its articles in **Unread**.

## Using it

**Feeds**
- **Adding:** paste a site's address or its feed address. The reader looks for a feed on the page, then at the usual places (`/feed`, `/rss.xml`, `/atom.xml` and so on). If there's no feed, it watches the page itself and lists its article links. Those feeds show a **page** tag.
- **Refreshing:** feeds refresh when you open the reader (any not checked in the last 5 minutes) and when you tap **Refresh**. Nothing runs in the background, so a feed that posts a lot may skip items if you don't open the reader for a long while.
- **Reading:** tap an article to open it. If the feed only gives a summary, the reader fetches the full article and keeps a copy. **Original ↗** opens the real page. Opening an article marks it read. **Save to wr1t3r** keeps it as a note in wr1t3r (below); there's no Saved list in Reader.
- **Read aloud:** on an article, **Read aloud** reads it (the title, then the text) the same way as a book: the paragraph being read is tinted, with the same bar at the bottom. Tap it again or leave the article to stop.
- **Search:** the box under **Unread**, **All** and **Top** searches the articles already in Reader: their titles, authors, feed names and text. Results come newest first, each with the line of text where a word turned up (the words marked). A search from **Unread** or **Top** looks in **All**; tap **Unread** above the results to see only the unread ones. Pick a feed or tag in the feed list first to search only there. Every word has to be in the article somewhere, in any case; put words in quotes to look for them together (`"city council"`). It matches parts of words too, so `garden` finds gardening. The search is in the page's address, so **Back** from an article comes back to the results, and clearing the box (or **Back** again) returns to the list. It's a plain scan of the database, not the web, so articles pruned after 90 days and anything never fetched aren't found. Scrolling through results never marks them read. No setup or migration.
- **Mark read as I scroll:** turn it on in **Settings** (the gear), per device. In **Unread**, a row that scrolls up past the header is marked read; it dims rather than disappearing, and its checkmark brings it back. A read mark made offline waits on the device and is sent when the connection is back, so other devices see it.
- **Clean-up:** unsaved articles older than 90 days are removed once the feed stops listing them.
- **Stories:** when a feed has several articles on the same story (AP often posts the news, a live page, photos and a profile), **Unread** and **All** show them as one entry: the newest headline, with the others listed under it. The story counts as one in the unread numbers, and opening any of its articles marks the whole story read (**Mark unread** brings it all back). If a new article on the story comes in later, the story shows as unread again with that one on top. Grouping only happens inside one feed, looks at the last three days, and goes by the words in the headlines and links, so it's approximate: now and then it will group two stories that only share a few words, or miss a match. (Update with migration 0006.)
- **Top stories:** **Top**, beside **Unread** and **All** under the RSS icon (the switcher above the list; the icon goes back to whichever of the three was open last), lists the stories the most of your feeds covered in the last 24 hours, most feeds first. Each one shows a lead headline and how many feeds ran it, with the other feeds' articles under it and whose each is. Pick a tag in the feed list to see a tag's top stories (a feed on its own has none, so a feed opens its **Unread**). It's worked out fresh each time the tab opens, by the same headline and opening-word matching as **Compare coverage**, at most one article per feed, and a story needs at least two feeds. Read and unread articles both count, so it stays the same list as you read; the checkmark marks every feed's article on the story read at once. No AI, no setup. It's an approximate match by words, so it needs feeds that cover the same news, and now and then it misses one or puts in an article on a neighboring story. The idea comes from TopStoryReview (github.com/cjtrowbridge/TopStoryReview); none of its code is used.
- **Compare coverage** (needs Part 7): when another feed has the same story from around the same time, a box above the article says **Also covered by** and names it. **Compare coverage** gets the full text of each article and asks an AI model (Llama 3.3 70B on Workers AI) for a digest: **What the sources agree on** (only facts at least two of them report, with which ones) and **What the sources are saying** (per outlet, what it reports differently or alone). Each of those points quotes its article word for word, and the quote links to that passage on the original page; a point whose quote isn't really in the article is thrown out before you see it, and the digest says how many were. A paywalled article that only gave a teaser is marked as an excerpt, so it's never counted as leaving something out. The digest is saved: opening any of its articles shows **Show coverage digest** at no cost, and **Compare again** appears if a new source turns up. Matching goes by headline and opening words, two days either side, at most one article per feed, so it needs feeds that cover the same news. The model also drops an article that turns out to be a different story.
- **Send to wr1t3r** (needs Part 7, and wr1t3r): the button beside **Share** on an article makes a draft journal post in wr1t3r for you to add your commentary to. It gets the full text of the article and of every other feed's article on the story (the ones **Also covered by** names, less any the coverage digest left out as a different story), and asks the same AI model as **Compare coverage** for the story's who, what, when, where, why and how, using only what the articles say. Then a wr1t3r tab opens and asks to make the post: a Summary callout with those six answers (one no article answers is left out), an empty line with the cursor on it for your commentary, and a Sources callout listing every article it used with its outlet and date. Each post is tagged `news-commentary`. The post goes in `journal/` with your journal template's properties, or a new note's (`publish: false`) without one, so it stays a draft until you publish it. Nothing is saved in Reader, so sending again asks the model again. It opens the first address in `NOTES_ORIGINS` (default `https://wr1t3r.brandonj.ink`), and nothing passes through a server on the way: the brief rides in the wr1t3r address, like wr1t3r's clip bookmarklet.

- **Saved articles in wr1t3r** (optional, needs wr1t3r): **Save** on an article writes it to wr1t3r as a plain Markdown note in `docs/articles/`, named `<date saved> <title>.md`, and Reader keeps only its row (title, link, read or not); there's no Saved list in Reader. The note's properties are `title`, `url`, `author`, `site` (the feed), `published`, `saved`, `tags` (the feed's tags) and `reader` (a link back); the body is the article as Reader shows it (the full page when the feed only sends a summary), with its headings, links, lists, quotes, tables and pictures (linked, not copied). A saved article opens in Reader from its page, fetched afresh. Highlights, notes and how far you got aren't kept for articles. Once it's in wr1t3r the button gives way to **In wr1t3r ↗**, so an article makes one note; delete it in wr1t3r. Podcast episodes and videos have no Save button. To turn it on, make up a long random string and give it to both Workers: in wr1t3r as `ARTICLES_TOKEN` (it opens only making a new note in `docs/articles/`: it can't read, change or delete anything), and here:

  ```sh
  npx wrangler secret put WR1T3R_ARTICLES_TOKEN
  ```

  Run `migrations/0026_saved_articles.sql` in the D1 Console first. Reader writes to the first address in `NOTES_ORIGINS` (default `https://wr1t3r.brandonj.ink`), or `WR1T3R_URL` if set; `ARTICLES_FOLDER` moves the folder (set the same in both Workers) and `TIMEZONE` (default `America/Chicago`) decides the date. Without the secret, **Save to wr1t3r** says it isn't set up.

**Newsletters by email** (needs Part 6)
- Subscribe to a newsletter with your reader address (`news@bkaijunews.org`). Each sender gets its own feed with an **email** tag, and each issue shows up as an article in **Unread** as soon as it arrives. **Refresh** doesn't touch these feeds.
- Paid posts arrive in full, since the email is the full post.
- **Patreon** sends every creator's posts from one address, so the reader splits them into one feed per creator, named after the creator. Mail it can't place (receipts, account notices) goes to a shared **Patreon** feed. Some creators' emails are only a preview; **Original ↗** opens the post on Patreon.
- The first email is usually a "confirm your subscription" message. Open it in the reader and tap the confirm link.
- **Removing** a newsletter's feed (in **Edit**) also ignores any more mail from that sender. Unsubscribe with the link at the bottom of an issue first. To let a sender back in, run `DELETE FROM email_blocked WHERE address = 'sender@example.com';` in the D1 Console.
- Unsaved issues older than 90 days are removed when the next issue from that sender arrives.

**Podcasts**
- **Tabs** atop **Podcasts**: **Subscribed** (your shows), **Browse** (find new ones), **Up next** (the queue, with its count) and **Downloaded** (what's on this device, one list). **Videos** has **Channels** and **Downloaded**, and **+ Add** for a channel's link. Inside a show, or a search, the tabs step aside.
- **Podcasts** (**Subscribed**) opens on your shows' artwork (a drawn tile where a show has none), the newest episode's show first, each with a badge for its unread episodes. Tap a show for its episodes, newest first; **Oldest first** above the list turns it around (to start a show from the beginning), and stays set on that device for every show, search and **Downloaded**. **Hide played** next to it leaves out the episodes you've played to the end (or marked played with the check), in the same places, and also stays set on that device; an episode you mark played drops out of the list right away. **Mark all read** there clears its badge. Marking an episode unplayed makes it unread again. Episodes stay out of **Unread** and **All**.
- **Search episodes** (**Search videos** under **Videos**), the box above the shows, searches the episodes already in Reader by title, show name and show notes, the same way as the articles' search (above): newest first, with the line of the notes where a word turned up. Inside a show it searches only that show. With **Downloaded** on, it searches what's on the device. To find a new podcast, use **+ Add** instead.
- **Up next** (a queue): **＋** beside an episode adds it to the end of Up next (✓ takes it off), and so does **+ Up next** on its player page. When an episode ends, the next one in Up next starts, and the one that ended leaves the queue; an episode that isn't in Up next ending starts the first one. The player page's previous and next buttons step through it: next plays the next one, and previous goes back to the start of the episode, or to the one before in Up next when it's only just begun. The player page lists what's up next under the controls, each to play now, move up or down, or remove (**×**). The **Up next** tab shows the queue as a list, with the same up and down buttons. A sleep timer set to the end of the episode stops there and doesn't start the next one. Car mode gets previous and next too while anything is up next. Up next syncs across devices (the last change wins; one made offline goes when the connection is back), and auto-download keeps the next three in it on the device.
- **Browse**: type words to search Apple's podcast directory, or paste a feed link or an Apple Podcasts page. **Or browse top shows by topic** under the search box lists the top 40 shows in a topic (from Apple's charts, with no Apple label on the page) (Comedy, History, News, Technology, True Crime and the rest); it opens on the top shows in all topics. Shows found are a grid of covers, each with **+ Add** on it; one you already follow says **✓ Added**, and its cover opens it. A podcast's feed address also works in the feed list's **Add**, like any other feed.
- **▶** plays an episode and opens the player page, as a podcast app does; ▶ on the episode already playing pauses it where you are. Leave the player page and it keeps playing in the bar at the bottom while you read, and it shows on the lock screen with skip buttons. In the bar: a slider across the episode (it moves on a drag, not a tap, so a tap meant for the buttons under it doesn't skip), back 15 seconds, forward 30, speed (tap to cycle 0.8× to 2×), and **×** to close. Tap the bar's title to get back to the player page, the same one audiobooks use: the show's artwork, a slider across the episode, back 15 / forward 30, speed, **Sleep** (15, 30, 45 minutes, an hour, or the end of the episode), **Voice** (voice boost), and **Car mode** (back 30, play/pause and forward 30 in big buttons). Episodes have no chapters or bookmarks, so those aren't there, and the **Notes** tab under the player shows the episode's notes (**⋯** → **Show notes page** opens them on their own page). The notes have **Sleep** and **Voice** too, and **Player** opens the player page for that episode (starting it from its place if something else is in the bar). With it on, an episode that isn't downloaded streams through the Worker (`/media`), since the browser only lets the boost reach files from Reader's own address.
- **Speed per show:** the speed button sets the speed for the show playing, and its episodes play at that speed from then on; a show you haven't set plays at the speed audiobooks use. It's kept on each device.
- **Chapters** (update with migration 0027): an episode whose feed has chapters (`<podcast:chapters>`, which many shows publish) gets them on the player page as audiobooks do: the chapter's name above the slider (tap for the list), the slider across the chapter, **Chapters**, and the list under the controls. Previous and next still step through Up next. A downloaded episode keeps its chapters offline once they've been shown.
- **Transcript** (migration 0027): for a show whose feed has transcripts (`<podcast:transcript>`), the player page's **Transcript** tab shows it. A timed one (WebVTT, SRT or JSON) tints the line playing and keeps it in view (unless you've just scrolled), with speakers' names where the file has them, and a tap on a line plays from there. HTML or plain text ones are just the text.
- **Skip ads** (migration 0028; needs the ad finder at home, Part 9): on a show's page, **Skip ads** turns it on for that show. Each new episode (from the last two weeks, not yet played) then goes to the ad finder, which takes a few minutes per episode. Once it's done, the episode plays from the copy the finder checked (so the ads are where it found them, even on shows that put different ads in each download), and the player jumps over each ad break with a toast that has **Undo** to hear it. Skipping back into a break from after it lands as far back before the break instead, so back 15 still works. On the player page, **⋯** shows **Find ads** for any episode (it goes first in line), **Finding ads…** while it waits, and once found **Skipping ads · 3 breaks**, which turns skipping off and on for every episode on that device. An episode the finder has checked also gets a **Transcript** tab, from its Whisper transcript. A download (or auto-download) of a checked episode is made from that copy; auto-download waits up to 12 hours for the finder on a Skip ads show. The copies are kept in the R2 bucket and cleared away 45 days after they're made, or 3 days after the episode's been played.
- **Bookmark** (migration 0027) works on episodes as on audiobooks: it marks the place playing, with **Add note** on the toast, and ✎ turns one into a clip of the last 15, 30 or 60 seconds. They sync across devices.
- **Skip silence** on the player page plays the quiet stretches of an episode at three times the speed (four at most) until the sound comes back, and the button counts the minutes it saved. Like **Voice**, it sends the episode through the Worker (`/media`) when it streams from the show's own site. It only works while Reader is in front: a phone slows a page down once the screen locks, so with the screen off it plays normally. It stays set on that device.
- **New-episode notifications** (optional): set the secret `NTFY_TOPIC` (Worker → **Settings** → **Variables and Secrets**, type Secret) to a topic name you make up, long and random since anyone who knows it can read it, and subscribe to that topic in the free **ntfy** app (or set it to a whole `https://` address on your own ntfy server). Every 30 minutes the Worker reads each podcast's feed and sends a notification for each episode it hasn't seen that came out in the last three days. The first check of a show only notes what's there. Set `APP_URL` (a plain variable) to Reader's address, such as `https://reader.example.com`, and tapping a notification opens the show. It checks up to 30 shows each half hour, taking turns if you have more. The episode itself shows up in Reader the next time Reader refreshes its feeds.
- The reader remembers where you stopped in each episode on every device, and picks up there next time. An episode played to the end shows as **Played** and is marked read.
- **⤓** downloads an episode to this device, and **✓** means it's downloaded (tap it to remove). The **Downloaded** tab shows only those, as one newest-first list (inside a show, `?tab=downloaded` narrows it to that show's).
- **Offline:** open the reader with no connection and it goes straight to your downloaded episodes, which play normally. Where you stop (and **Played**) is saved on the device and sent when you're back online. A show in the gallery says how many of its episodes are downloaded. Auto-download can keep the newest episodes for you (see **Downloads** under Books). On iPhone, add the reader to your Home Screen (Part 5), or Safari may clear downloads after about a week of not opening it.
- Video podcasts go in **Videos** instead (below).

**Videos**
- Add a YouTube channel, a Twitch feed, a Vimeo feed, or a video podcast like any other feed. For YouTube, paste the channel's address and the reader usually finds its feed. Twitch has no feed of its own, so use a Twitch-to-RSS service's address for the channel.
- **Videos** opens on the channels, each with its unread count, like **Podcasts**. A channel's picture comes from its feed or, for YouTube, from the channel's page. **+ Add** there takes a channel's link or its @handle. Like podcasts, videos stay out of **Unread** and **All**.
- A video plays at the top of its page. The reader remembers where you stopped on every device, starts there next time, and shows **Played** once you reach the end.
- Videos that are real files (most video podcasts) get the podcast controls under the player: back 15, forward 30, and speed. They can also be downloaded with **⤓** and watched offline.
- YouTube, Twitch and Vimeo videos play in their own player, which has its own speed setting. They can't be downloaded, because those sites don't hand out the file.

**Books**
- **⚙** (the settings menu) → **Add books** → **Upload**. It's off the Library page to keep that page to the books, and hidden while you're offline. The menu next to it puts a tag on the new books (it starts on the tag you're looking at; **New tag…** makes one). `.txt`, `.pdf`, `.epub` or `.cbz`, up to 95 MB each. A comic opens one page at a time: swipe or tap the sides to turn, tap the middle to switch between whole page and page width. CBR comics need converting to CBZ first.
- **Comic layouts:** ⋯ → **Pages / Scroll / Right to left**. **Scroll** is for webtoons: every page stacked at full width with no gaps, so strips cut into slices join up, and your place is kept to the spot within a page. **Right to left** is for manga: tap or swipe the other way, the arrow keys and the slider are mirrored, and guided view reads panels right to left. The first time a comic opens it picks one by itself: **Scroll** when its ComicInfo.xml says `<Format>Webtoon</Format>` or its pages are about twice as tall as wide, **Right to left** when it says `<Manga>YesAndRightToLeft</Manga>`, otherwise **Pages**. The choice is saved on the book, so it's the same on every device, and the family library's **Read online** uses it too. (Update with migration 0009.) The one-page view, the strip and guided view are shared with the family library (`RR.comicPages`, `RR.comicStrip` and `RR.findPanels` in the shared reader parts, `READER_JS`), so a change there reaches both.
- The reader remembers your place in each book across devices.
- **Shelf** in the Library's header opens your shelf on its own page: every book you've opened or listened to and not finished, most recent first, then **Up next**, the next volume of each series you've finished one of (and aren't part-way through another). A book you have in both formats goes by whichever you read or played last (the later of opening it and its place moving, so an audiobook you kept playing after a look at the PDF still counts as the last one), and shows **Listening** and the time left when that's the audiobook. Unread and All show only **Continue listening** at the top now, not the books.
- **EPUBs** read like a `.txt`: one long scroll in the reader's font, size and theme, with the book's italics, bold, headings and pictures kept and its own fonts and layout left out. **⋯** → **Contents** lists the chapters (the one you're in is marked), and links inside the book, such as footnotes, jump to their place. Highlights and notes work the same as in a `.txt`. The title, author and series come from the EPUB itself when you upload it; renaming the book afterwards sticks. Only DRM-free EPUBs open: a store copy with copy protection (Apple Books, Kobo, Google Play, Adobe) is turned away at upload with a message saying so.
- **Text settings:** besides theme and size, the **settings gear** has the reading font (system serif, Fraunces, or **Atkinson Hyperlegible**, the Braille Institute's font made so letters are hard to mix up, for low vision and dyslexia), **Line spacing** (Tight, Normal, Loose) and **Margins** (Narrow, Normal, Wide: the space at the sides, and how wide the column gets on a big screen). They're remembered per device and apply to articles, `.txt` and EPUB books, and changing one keeps your place.
- **Page turns** (`.txt` and `.epub`): **Settings** (the gear) → **Reading books** → **Scroll** (the default) or **Pages**, per device. In Pages the book stops scrolling by hand and moves a screen at a time: tap the right or left third, swipe sideways or up and down, or use the arrow keys, Page Up/Down or the space bar. The middle third does nothing, so you can still select text to highlight. A line cut at the bottom of a page starts the next one. **Page turn** picks **Slide** (a short slide and fade) or **Off** (the page just changes); phones set to reduce motion always get Off. Read aloud turns the page itself when it reaches the bottom. PDFs and comics keep their own page modes.
- **Read aloud** (`.txt` and `.epub`): **⋯** → **Read aloud** reads the book with the device's own voices, from the paragraph at the top of the screen. The speaking, Pages and how Look up shows what it found are shared with the family library (`RR.speaker`, `RR.pager` and `RR.lookRender` in the shared reader parts, `READER_JS`), so a change there reaches both. The paragraph being read is tinted and kept in view (unless you scroll away from it), so your place moves along as it reads. A bar at the bottom has previous and next paragraph, pause, speed (tap to cycle 0.8× to 2×) and **×** to stop. Pick the voice in **Settings** → **Read aloud voice**; the voice and speed stay set on that device. It stops when you leave the book or an audiobook or podcast starts. Phones stop speaking when the screen locks or you switch apps, so keep Reader in front. Free voices vary a lot: on an iPhone, the Enhanced and Premium voices (Settings → Accessibility → Spoken Content → Voices) sound far better than the default.
- Plain-text books with hard line breaks every ~70 characters (like Project Gutenberg files) are joined back into normal paragraphs.
- **Finished:** a book gets a **Finished** badge in the Library when you reach the end. For a `.txt` or `.epub` that's when the last line is on screen (an EPUB's end is its last chapter, not notes kept after it). For a PDF it's when the bottom of the last page is on screen. Scrolling back doesn't remove it.
- To set or clear it by hand, open the book → **⋯** → **Mark finished** or **Mark unfinished**. It's also in **Edit** on the book's row.
- **Deleting:** open the book → **⋯** → **Delete book**, or **Edit** → **Delete** on its row. The book and its file are removed for good, from every device, along with this device's download of it.
- **Furthest place and bookmark:** the reader keeps the furthest point you've read to in each book. Scroll back by accident and a **Back to furthest** button appears under the header; tap it to return (**×** hides it). Only reading on moves the furthest point: jumping well ahead (a fling of the scrollbar, a chapter from **Contents**) leaves it where it was. The bookmark button next to the page number marks your current place by hand (tap it again on the same spot to remove it), and **⋯** → **Go to bookmark** or **Go to furthest** jumps to either. Both sync across devices with your place and work offline.
- **Highlights and notes** (`.txt` and `.epub`): select some text and a bar at the bottom offers **Highlight** or **Add note**. Tap a highlight to change or delete its note. **⋯** → **Highlights** lists a book's highlights; tap one to go there, or **Export Markdown** to save them as a `.md` file.
- **Look up:** select a word, a name or a few words and the same bar also offers **Look up**: the dictionary's meanings (the Free Dictionary API, from Wiktionary, with a ▶ to hear it said) and Wikipedia's summary, for names, places and phrases. When neither knows it, as with a word or character the book made up, Workers AI (Part 7's binding) gives its reading of it from the paragraph it's in, marked as a guess. It needs a connection.
- **Start over:** **⋯** → **Start over** (or **Edit** → **Start over**) takes you back to the beginning and clears your saved place and furthest point; a bookmark stays. A finished book keeps its badge.
- **Export notes:** a book's highlights can be saved from **⋯** → **Highlights** → **Export Markdown**. For all of them at once, **Settings** (the gear) → **Export notes** saves a zip with one Markdown file per book that has highlights or audiobook bookmarks; a book you have as an ebook and an audiobook is one file. Each file starts with properties Obsidian reads (title, author, series, formats, finished or still reading, a link back to the book in Reader, the export date, and the tag `book-notes`), then the highlights as quotes with their notes, then the bookmarks with their times, chapters and notes. Each highlight and bookmark also carries a hidden comment with its id and the time it was made (`<!-- reader:h:12 … -->`), which Markdown doesn't show; wr1t3r's **Import notes from Reader** uses it to bring each one into the book's log once. Unzip it into your vault: the files are named after the books, so a later export replaces them rather than adding copies. Notes you add to those files in Obsidian are overwritten by the next export, so keep your own thoughts in a separate note that links to it. On a phone it opens the share sheet, so it can go straight to Files or Obsidian.
- **Pulling notes into wr1t3r:** wr1t3r's **Pull notes from Reader** fetches the same notes with no zip, using a read-only token that opens `GET /api/export` and nothing else. Make up a long random string and save it as a secret in Reader:

  ```sh
  npx wrangler secret put NOTES_TOKEN
  ```

  Then paste the same string into wr1t3r (Settings, **Reader notes token**). wr1t3r asks from the browser, so Reader answers its address across sites: `https://wr1t3r.brandonj.ink` by default, or the comma-separated addresses in a `NOTES_ORIGINS` variable, plus `http://localhost` for wr1t3r run locally. (wr1t3r signed in with its own token can instead ask through its Worker, with the string saved there as `READER_NOTES_TOKEN`.) Delete the secret to turn it off; without it, the export takes only your own token, as before. The same token also serves wr1t3r's **Fill book details from Reader**, which asks for every book (`GET /api/export?all=1`) and copies each one's jacket copy, page count, appeal terms, tags and catalog subjects into the matching book log where those are empty. It only has the jacket copy Reader has already looked up, so a book whose Record was never opened comes over without one: tick books in the Library and use **Look up records** first. A book that got no jacket copy is tried again by **Look up records** at once, or a day later when its Record is opened. The copy comes from the file, then Open Library (the work, else one of its editions), then Google Books; a file description that's only a short download note ("Downloaded from Z-Library", "libro.fm" and the like) is skipped, and a Record that has one is looked up again. Google Books without a key shares a daily quota with every other keyless caller and is often out of it; to use your own, make an API key for the Books API in Google Cloud and set it with `npx wrangler secret put GOOGLE_BOOKS_KEY`.
- **Offline:** **⤓** on a book's row (or **⋯** → **Download for offline** inside it) keeps the book on this device, and **✓** means it's downloaded (tap it to remove). Audiobooks download the same way, from their row or **Download audiobook** on the Record, and then play in the player bar with no connection, chapters included. A downloaded book shows a small ⤓ mark on the corner of its cover, which fills as a ring while it downloads. With no connection, the Library shows your downloaded books and they open normally, PDFs included. Your place and **Finished** are saved on the device and sent when you're back online. If you read further on another device in the meantime, the later place wins. On iPhone, add the reader to your Home Screen (Part 5), or Safari may clear downloads after about a week of not opening it.
- **Downloads** (settings gear → **Downloads**, or the ring that shows in the header while something downloads): how much space downloads take, everything on this device grouped into audiobooks, books, podcasts and videos, and **Remove** for each. **Auto-download** (on unless you turn it off) keeps what's next on the device while Reader is open: the audiobook in the player, the books on your shelf (the audiobook for one you're listening to), the newest unplayed episode of each show, and the next three episodes in Up next. Set how many episodes per show (none to 3), how many books (none, 1, 3 or 5), whether audiobooks count, and the space it may use (1, 2, 5 or 10 GB; it also leaves room on the device). It looks a few seconds after Reader opens, when the connection comes back, after an episode is played or a book finished, and every hour while it's open. What it downloaded is marked **Auto** and removed again once it's played, finished, or off the shelf; what you download yourself is **Kept** until you remove it, and one you remove yourself isn't downloaded again. An audiobook downloads in 8 MB pieces, each kept as it arrives, so one cut off (the connection drops, or the phone stops Reader in the background) carries on from where it got to the next time Reader opens; the Downloads page lists it as **Paused** with how far it got. A download that doesn't get any further waits before trying again: 30 minutes, then twice as long each time, up to 12 hours. Downloaded audiobooks and episodes play from the device a piece at a time, through the service worker, so a long book isn't loaded into memory whole. **Only on Wi-Fi** works on Android; iPhones don't tell web apps which connection they're on. A web app can't download while it's closed, so open Reader on Wi-Fi before a trip and let it catch up.
- **Offline bar:** with no connection (or one that goes nowhere, like a plane's Wi-Fi before you pay), a bar under the header says you're offline and how many changes are waiting to sync, and anything that isn't downloaded is greyed out. Places, **Played** and read marks are sent as soon as a request gets through again.
- **Book details from YAML:** a `.txt` book can start with a header like this, and the reader fills in its details when you upload it:

  ```yaml
  ---
  title: The Fifth Season
  author: N. K. Jemisin
  series: The Broken Earth
  volume: 1
  genre: [Fantasy, Science fiction]
  ---
  ```

  The title replaces the file name, the author and "Series #1" show under it in the Library, and each genre becomes a book tag (made if it's new). Every line is optional. Genres can also be one per line (`- Fantasy`) or comma-separated. The header is hidden while you read. A book uploaded before this update gets its details the first time you open it.
- **Replacing a book's file:** upload a file with the same name as a book already in the Library (the name, ignoring capitals) and it replaces that book's file instead of adding a second copy. The book keeps its place, **Finished** and tags. A YAML header in the new file updates the details, and new genres are added as tags (none are taken off). If the book was downloaded, the new file downloads in its place. This is the way to change a book's details: edit the header in the file, then upload it again.

**Tags (books)**
- Books have their own tags, separate from the feed tags: a book tag never shows on the feed list, and the other way round.
- Tags show as pills above the Library, with how many books have each, and as dots on each book's row. Tags no book has are hidden (they still show in **Edit**). Tap one to see only those books, **Untagged** for books with none, and tap it again to see everything.
- Picking a tag narrows the bar too: only the tags the shown books also carry stay, with how many of those books have each. Tap a second one to see books with both, and so on. Tap a picked tag to drop it, or **Clear** to drop them all. The link (`#/library?tag=3,7`) keeps the picks.
- **Tag several books at once:** tap **Edit**, tick the books (or **Select all**, or right-click a book → **Select**), then pick a tag from **Tag…** in the bar above the list. It goes on every ticked book, or pick **New tag…** to make one and put it on them. The same picker's **Take off** lists the tags any ticked book has, to take one off them all. Books that already have it (or don't) are skipped, and the books stay ticked, so you can add a second tag right after.
- **Edit** in the Library shows every tag under each book: tap one to put it on or take it off. **+ Tag** makes a new one and puts it on that book, and **New tag** above the list makes one without using it yet. Pick a tag in **Edit** to rename or delete it. Deleting a tag only takes it off its books.
- **Genre tags:** an uploaded `.epub`, `.cbz` or `.pdf` gets genre tags from its own details (an EPUB's subjects, a comic's ComicInfo.xml genres and tags, a PDF's keywords). Every comic also gets **Comics**. **Tag genres** does the same for books already in the Library, and when the file has none, looks the book up on Open Library by its title and author. It's in a book's right-click menu, in **Edit details** (which looks it up by the title and author as typed), and in **Edit** for every ticked book at once.
  - Subjects are matched against a fixed list of genres (Science Fiction, Fantasy, Urban Fantasy, Horror, Mystery, Thriller, Romance, Historical Fiction, Literary Fiction, Young Adult, Middle Grade, Humor, Short Fiction, Poetry, Drama, Classics, Mythology & Folklore, Fiction, Westerns, Comics, Superheroes, History, Biography & Memoir, Philosophy, Religion, Science, Self-Help, Art), so "FICTION / Fantasy / Urban" or "Fiction, fantasy, general" becomes one clean tag and noise like "Accessible book" is dropped. A book never gets both Fantasy and Science Fiction: whichever more subjects point to wins (Urban Fantasy counts for Fantasy and brings Fantasy with it). Audible's broad "Science Fiction & Fantasy" and "Mystery, Thriller & Suspense" are left out, since they don't say which. **Fiction** is general fiction: a book gets it only from a subject that says just "Fiction", and only when it has none of the main genres (Fantasy, Science Fiction, Mystery, Thriller, Romance, Horror). A subject in the file that's already the name of one of your book tags is used as well.
  - Open Library is only trusted when its match has the same title (give or take a subtitle) and the same author's surname, and it adds at most three genres. Tags are only ever added; none are taken off.
- **Folders are gone** (update with migration 0005): each book folder became a book tag of the same name, on the books that were in it or in its subfolders. Nothing else changed and no book was deleted. Folders with the same name in different places became one tag.

**Tags (feeds)**
- A feed can have any number of tags. They show as colored pills above the feed list, with unread counts, and as colored dots on each feed's row. The colors are the same pastels brandonj.ink uses for its tag pills. A tag keeps its color; with more than 8 tags, colors repeat.
- Tap a tag to see only its feeds and their articles. **Untagged** shows feeds with no tags. Tap the tag again, or **All feeds**, to see everything.
- **Edit** (on the **Feeds** row) shows every tag under each feed: tap one to put it on or take it off. **+ Tag** makes a new tag and puts it on that feed. **New tag**, next to **Edit**, makes one without using it yet.
- To rename or delete a tag, pick it above the list while in **Edit**. Deleting a tag only takes it off its feeds.
- The menu next to **Add** puts one tag on a new feed. It starts on the tag you're looking at.

**Family library: The Back Alley Library** (update with migrations 0010 and 0011)
- It lives at `reader.brandonj.ink/library` (the old `/family` address redirects there, invite links included). Anyone who opens it without a sign-in sees a landing page with the library's icon and **Request your library card**: they give their name and, if they like, their email and how you know them. Requests show at the top of the Family screen, and as a card atop Unread. **Approve** makes their link to send them; if they gave an email, it also opens a ready-to-send email with the link in your mail app (there's an **Email** button too, if it didn't open). **Decline** drops the request.
- The request form is guarded: a hidden field that only bots fill in, at most 3 requests a day from one address, and at most 25 waiting at once. For a captcha as well, set up Cloudflare Turnstile (free):
  1. Cloudflare dashboard → **Turnstile** → **Add widget**. Name it "Back Alley Library", add the hostnames `reader.brandonj.ink` and `catalog.brandonj.ink` (the catalog's sign-in screen has the same form), mode **Managed** → **Create**.
  2. Copy the **Site key** into `wrangler.toml` under `[vars]` as `TURNSTILE_SITE_KEY = "..."`.
  3. Set the **Secret key** with `npx wrangler secret put TURNSTILE_SECRET` and paste it.
  4. `npx wrangler deploy`. The check shows on the form once someone taps **Request your library card**, and usually passes by itself. Until both keys are set, the form works without it.
- When a request is waiting, the **settings gear** gets a red dot and **Family library** a count, and a request that's new to this device pops up a message with **See**. Reader checks when it opens, when you come back to it, and every 5 minutes while it's showing. The Home Screen icon shows the count too where the browser supports it; on an iPhone or iPad that needs notifications allowed for Reader, which it doesn't ask for yet.
- **Settings** (the gear) → **Family library**. Type a name → **Make link**, then **Copy** or **Share** it to them. The link works once: opening it signs that browser in (a cookie that lasts a year and renews on each visit) and changes the address to the plain `reader.brandonj.ink/library`, which is the one to bookmark. An unused link runs out after 7 days.
- **From your start page (home.brandonj.ink):** a **Back Alley Library** panel shows the same requests (Approve / Decline), how many downloads, books read online and audiobooks listened to in the last 14 days (counts only, not who or which books), and everyone's card with **New link**, **Revoke** and **Remove**. **Revoke** signs out every device and cancels an unused link but keeps them listed with their history; **Give card back** (a new link) undoes it. The start page's Worker reaches this Worker through a service binding to the `LibraryAdmin` entrypoint in `src/index.js`, which has no address of its own; only the Access login in the start page's `OWNER_EMAIL` secret sees the panel. Deploy this Worker before the start page so the entrypoint exists.
- The first time someone opens their link they get a welcome page: the plain address to keep and how to save it on their device (Home Screen or bookmark), then **Go to the library**. It's there again from **How to save this page** at the bottom. Saved to a Home Screen it's its own app, The Back Alley Library, with its own icon: a library half in shadow, lit by a diagonal shaft of light. Set your name for it with `OWNER_NAME` in `wrangler.toml`.
- Their page is in Rosé Pine colors, as in the catalog (Dawn on a light device, Moon on a dark one), unless they pick another under **Display**; the landing page a new visitor sees stays Sepia: covers (a series is one cover that opens to its volumes), search by title, author or series, and filters for format (EPUB, PDF, Comics, Text) and tag. Under the search, **Shelves** is a row of drawn cards for the catalog's reading shelves (Science Fiction & Fantasy, Mystery & Thriller, Horror, Romance, Literary & General, Classics, Short Stories, Westerns, Humor, Young Readers, Comics, Nonfiction), each with how many of their books are on it, and only the shelves that have any. They're the same shelves as the app's Library tab, worked out the same way (the catalog entry's genres plus the book's genre and Lazy Classification tags), and the same drawings (`ART_JS`, shared by both pages), so a book sits on the same shelf in both. Tapping a shelf shows its books, and tapping it again lets go. A shelf's subgenres show under it as buttons with counts (Mystery, Thriller); Nonfiction shows its Lazy Classification classes as drawn cards instead, in order, 000 to 900. Tapping one narrows to it, and tapping it again goes back to the whole shelf. The rows scroll sideways, with arrows at either end on a computer with a mouse, and take turns with the format and tag filters: tapping a shelf sets format back to **All** and tag to **All tags**, and picking a format or tag lets go of the shelf, so a shelf never shows an empty page because of a filter left on. A book the cron hasn't put on a shelf yet, or whose genres fit none, is still in the list and found by search. A book's Record shows a call number like a spine label: nonfiction by its Lazy Classification class (`700 COR`), fiction by its main genre (`FAN ABE`, `SF BRO`, `MYS COS`, `FIC TOL` for general fiction, `GN` for comics), with `YA` or `MG` in front for Young Adult and Middle Grade, and a three-letter cutter from the author's surname. Tapping a book downloads it, saved as `Title - Author.epub`. Nothing else is open to them: no feeds, places, highlights, Edit details, uploads or deletes. Put the tag **Hide from family** on any book to keep it out of their view. Comics under 100 MB are kept out of it too, since those are single issues rather than collections. They stay in your own Library.
- Each person can download 10 different books in any 24 hours (taking the same book again doesn't count twice). Their page shows how many they have left, and a tap past the limit says to come back tomorrow. The number is `DOWNLOADS_PER_DAY` in `src/index.js`; you have no limit.
- **Read online** on a book's Record opens the whole book to read on the page, the way **Listen** plays a whole audiobook, without downloading it and without counting toward the 10. An EPUB or text file comes in pieces of about 30 pages, the next loading as they near the end of the last; a PDF is drawn page by page from the parts of the file it needs, by the same reader code as the app's (`RR.pdfPages` in the shared reader parts, `READER_JS`): pages are drawn as they come near the screen, again at the new width when the window changes, and let go of far from it, and in **Dark** or Moon a page that's mostly paper turns dark while covers and colour art keep their colours (Sepia tints them), as in the app; a comic reads as in the app (the shared `RR.comicPages` and `RR.comicStrip`): one page at a time (tap or swipe the sides, or the arrow keys, to turn; the middle switches between whole page and page width; a slider under it), right to left for manga, or one long strip for a webtoon, by the layout the app has saved on the book (or, before the app has opened it, a strip when its first pages are about twice as tall as wide, else one page at a time). Each page comes from the server on its own, with the next few loaded ahead. **Display** → **Comics** → **Panel by panel** is the app's guided view; it's kept per device. The place is kept on that device and on their shelf, and the book opens there next time on any device they're signed in on, with **Start from the beginning** under the title. Hidden books can't be read. (The `previews` table from migration 0015 held the old previews' 40% limit on PDFs and isn't used any more.)
- **The list of books** family sees is kept as one stored copy in R2 and made again every 15 minutes, or straight away when you change books, tags or the catalog in the app, an Audiobookshelf sync changes something, or the cron moves books between shelves. A new cover can take up to 15 minutes to show. Each book carries its catalog shelves, which the front page's shelf cards use.
- **The heading** follows the catalog's: the library's mark (the same building as the catalog's, in Rosé Pine colors), the title and who's signed in with their downloads left, then **Your shelf**, a sun or moon button and the settings gear on the right. On a phone the title shrinks to stay beside the mark, and the three buttons fold into one **⋯** menu (Your shelf, Dark or Light theme, Settings). The sun or moon switches the page between Rosé Pine Dawn and Moon and keeps that choice on the device, like a pick in Display (pick **Auto** there to follow the device again).
- **Display** (the **gear** beside the library's heading, the **Aa Display** button over a book, or **Display** at the bottom of any page) is per device: **Auto** (Rosé Pine Dawn or Moon, following the device, and the default), **Light**, **Sepia** (the library's old colors; anyone who had picked it keeps it) or **Dark** for the whole page, and for reading online a text size, a font (**Serif**, or **Easy to read**: Atkinson Hyperlegible, made for low vision and dyslexia), line spacing and margins. Changing the text keeps your paragraph where it was on the screen. **Keep screen on** (on unless turned off) stops the phone dimming and locking while a book is open to read or listen to; car mode always keeps it on. The landing page stays in Sepia. **Reading** is **Scroll** (the default) or **Pages**, also per device and for EPUBs and text: Pages moves a screen at a time when you tap the right or left side, swipe, or press the arrow keys or space bar, with the page number at the bottom. **Page turn** is **Slide** or **Off**; phones set to reduce motion always get Off. Read aloud turns the page as it goes.
- **Read aloud** over an EPUB or text book reads it with the device's own voices from the paragraph a third of the way down the screen, tinting the paragraph being read and keeping it in view (unless you scroll away), and loading the next part of the book when it gets there. It says when it's finished, or why it stopped. The speaking is shared with the app's Read aloud (`RR.speaker` in the shared reader parts, `READER_JS`), and so is Pages (`RR.pager`). The bar at the bottom has previous and next paragraph, play/pause, speed (kept on the device) and ×. Leaving the book or playing an audiobook stops it.
- **Look up:** select a word, a name or a few words while reading an EPUB or text book, and **Look up** appears at the bottom: the dictionary's meanings, Wikipedia's summary, and when neither knows it (a made-up word, a character), an AI guess from the passage, marked as one. When the dictionary has a recording, ▶ says the word. What it shows is drawn by the same code as the app's (`RR.lookRender`). It's the same lookup as the app's.
- **Your shelf** (update with migration 0023): each family member's own page, from the **Your shelf** button at the top of the front page or `/library#shelf`. **Pick up where you left off** lists the books they're reading online or listening to, newest first, with how far along they are (time left in an audiobook; the page or percentage for a PDF, comic or text file; an EPUB just says Reading) and **Keep reading** / **Keep listening**, which open the book at their place. Places are kept on the device as before and also on the Worker, so a book started on a phone picks up at the same spot on a computer; whichever place is newer wins. Places kept on a device before this update are sent up the first time they open the page. **×** (Done with this book) takes it off the shelf on every device, and it opens at the start next time; finishing an audiobook does the same. Below that are their **Reading lists**: make one from the shelf or from any book's Record (**Add to a reading list** under the buttons, with a tick box per list and a box to make a new one), open one to see its covers, take a book off with its **×**, **Rename** or **Delete list** (two taps). Up to 50 lists, 500 books each. Lists and places are private to that person: you can't see them from Reader, and removing the person deletes them. You don't get a shelf on `/library` yourself (you have the app); your places there stay on the device.
- On the Family screen, **N downloads ›** under a person lists what they downloaded and when.
- **New link** makes a fresh link and signs them out everywhere (a lost phone, a forwarded link). **Remove** cuts them off at once. Links are shown only when made, since only a scrambled copy is stored; if one gets lost, make a new one.

**Display:** the **settings gear** switches the theme and text size, remembered per device. **Auto** is Rosé Pine, as in the catalog: Dawn when the phone is light, Moon when it's dark. **Rosé Pine Dawn** and **Rosé Pine Moon** pin one of them; **Light** and **Dark** are the old Auto colors, and Sepia, Dracula, Kanagawa, Tokyo Night, Gruvbox and Monokai are still there. In the dark themes and Sepia, PDF pages are re-tinted to match (a page that's mostly paper turns dark; covers and colour art keep their colours). How a PDF's pages are drawn is shared with the family library's **Read online** (`RR.pdfPages` in `READER_JS`), so a change there reaches both. **Keep screen on** (on unless you turn it off) keeps the screen from dimming and locking while a book or the audiobook player page is open, through the browser's Wake Lock; it lets go when you leave the book or switch apps and comes back when you return. Browsers without Wake Lock (and some older iPhones in a Home Screen app) just dim as usual.

## Part 6: Newsletters by email

This lets newsletters mail themselves straight into the reader. It uses Cloudflare Email Routing, which is free. Do the Updating steps for migration `0002` first.

> [!note] Why a separate domain
> Newsletters go to `bkaijunews.org`, a domain used only for this. Email Routing has to own a domain's MX records, and `brandonj.ink` already has MX records for another mail service, so Cloudflare refuses to turn it on there (and a subdomain needs the main domain turned on first).

1. Cloudflare dashboard → **Compute** → **Email Service** → **Email Routing**. (Older dashboards: pick `bkaijunews.org` → **Email** → **Email Routing**.)
2. Pick `bkaijunews.org` → **Enable Email Routing** → **Add records and enable**.
3. **Routing rules** → **Create address**. Custom address `news`, action **Send to a Worker**, destination `reader` → **Save**.

### Patreon through Proton

Keep your Patreon account on Proton and forward just the post emails. This needs a paid Proton plan (Mail Plus, Unlimited or similar).

1. Proton → **Settings** → **All settings** → **Forward and auto-reply** → add a forwarding rule to `news@bkaijunews.org`.
2. Add a condition so only Patreon mail goes: sender contains `patreon.com`. If your Proton version only offers subject conditions, pick one that matches Patreon's post emails.
3. If Proton sends a confirmation email to the new address, it arrives in the reader as its own feed. Open it and tap the confirm link, then remove that feed.

Forwarded Patreon mail is still recognized as Patreon even if Proton puts your address in the From line.

> [!check] Checkpoint
> From any email account, send a message to `news@bkaijunews.org`. Open the reader: a feed named after you, tagged **email**, should appear with the message in it. Remove it afterwards (that also ignores more mail from that address, see **Newsletters by email** above).

## Part 7: Compare coverage

This turns on the **Compare coverage** button. It uses Cloudflare Workers AI, which comes with your Cloudflare account: no other sign-up, no key. Do the Updating steps for migration `0008` first.

1. Cloudflare dashboard → Workers → `reader` → **Settings** → **Bindings** → **Add binding** → **Workers AI**.
2. Variable name `AI` → **Add Binding** (or **Deploy**).

(`npx wrangler deploy` adds it by itself: it's in `wrangler.toml`.)

The model is Llama 3.3 70B. Workers AI gives every account 10,000 free Neurons a day, reset at midnight UTC, and one comparison uses roughly 500 to 1,000 of them, so ten to twenty comparisons a day cost nothing. Past that the button says the allowance is used up until tomorrow; on the free Workers plan nothing is ever charged. Saved digests cost nothing to open again. Very long articles are cut to fit the model (about 56,000 characters between them) and marked as excerpts.

Expect rougher digests than Claude would write, and probably more misquotes; those points are dropped (the digest says how many). To use Claude instead, remove the `AI` binding and add an Anthropic API key with credit as the secret `ANTHROPIC_API_KEY` (about 5 to 15 cents a comparison). With both set, Workers AI is used.

## Part 8: Audiobooks from Audiobookshelf

This puts the audiobooks from your Audiobookshelf (ABS) server into the family library. Family can listen to them on the page or download them, 2 a day each on top of the 10 books. They never get ABS accounts, and ABS stays off the internet: Reader reaches it through a Cloudflare Tunnel that only Reader's service token gets through. Run migration `0017` first (Updating).

1. **A read-only ABS user.** In ABS go to Settings → **Users** → **Add User**: username `reader`, type **User**. Turn on **Can Download**, **Access all libraries**, **Access all tags** and explicit content. Turn off Update, Delete and Upload.
2. **An API key** (ABS 2.26 or later): Settings → **API Keys** → **Add API Key**, name `Reader`, never expires, acting as `reader`. Copy it; it's shown once.
3. **The tunnel.** Cloudflare dashboard → Zero Trust → Networks → **Tunnels** → **Create a tunnel** → Cloudflared, named `unraid`, and copy its token. On Unraid, install **cloudflared** from Apps with that token (or post arguments `tunnel --no-autoupdate run --token <TOKEN>`). Back on the tunnel, add a **Public Hostname**: subdomain `abs`, your domain, type HTTP, URL `<Unraid LAN IP>:13378` (or wherever ABS listens).
4. **Lock it.** Zero Trust → Access → Service Auth → **Service Tokens** → Create `reader-worker`, non-expiring; copy the Client ID and Secret. Then Access → Applications → **Add** → Self-hosted, domain `abs.<your domain>`, with one policy: action **Service Auth**, include Service Token `reader-worker`.
5. **Test it.** `https://abs.<your domain>` in a browser should be blocked. This should list your libraries:
   ```
   curl https://abs.<your domain>/api/libraries -H "CF-Access-Client-Id: <id>" -H "CF-Access-Client-Secret: <secret>" -H "Authorization: Bearer <API key>"
   ```
6. **Secrets on the Worker:** Workers → `reader` → Settings → Variables and Secrets, each as a **Secret**: `ABS_URL` (`https://abs.<your domain>`), `ABS_TOKEN` (the API key), `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`.
7. Deploy. The cron in `wrangler.toml` reads ABS every 30 minutes. To read it now:
   ```
   curl -X POST https://reader.brandonj.ink/api/audiobooks/sync -H "Authorization: Bearer <READER_TOKEN>"
   ```
   It answers with how many were added, updated and gone.

How it behaves:
- Every ABS book library is included, except ones ABS marks missing. Items with no audio come in as ebooks (below). One removed from ABS disappears from the library at the next sync, and comes back if it returns.
- Covers come from ABS once and are kept in R2. Records use ABS's description, then the usual lookups; Length is the running time, and the narrator gets a line.
- **Listen** on a Record (or an album, under **Music**: see Family music) plays the whole book on the page, laid out like your own player page: the square cover, a slider across the chapter playing, back 15 / forward 30, previous and next chapter, speed (tap to cycle 0.8×, 1×, 1.2×, 1.5×, 1.75× and 2×, the same speeds as the app; a speed of 1.25× kept from before becomes 1.2×), a sleep timer (15, 30, 45 minutes, an hour, or the end of the chapter), **Voice** (voice boost: tap for a little, again for more, again for off; it lifts the range voices are clearest in and evens out quiet and loud, and stays set on that device), every chapter to jump to, from the chapter's name or the list below, and **Bookmark** (below). The player's layout (cover, chapter, slider, controls, the row under them and the ⋯ card), its chapter lists, chapters, sleep timer, voice boost, smart rewind and lock screen cover come from the same shared player code as the app's player (`PLAYER_JS` in `src/index.js`), which holds none of the app's code or data. Its colors are the page's theme under **Display**: Rosé Pine (Dawn or Moon) unless they picked another, as in the app. The row under the controls is speed, **Sleep** (a crescent moon, with the time left or "end of chapter" beside it once set), **Bookmark** (a bookmark icon) and **⋯** (which opens **Voice** and **Car mode**), as on the app's player page, and the line between the times says which chapter and how long is left; with both chapters and bookmarks, the lists under the player are two tabs. The lock screen shows the cover and takes play, pause and skips, and tapping it there opens the library. Once it has played, it keeps going after leaving the page, in a bar at the bottom of the library, until another audiobook plays. The bar is the same as the app's (`RP.barView` in the shared player code): a slider across the chapter playing (the whole book with no chapters) that moves on a drag, not a tap, so a tap meant for the buttons doesn't skip; under it the cover (left out on a narrow phone), the title and time (tap to go back to the player), back 15, play, forward 30, speed and **×** to stop. It remembers the place, on that device and on their shelf (below), so it picks up there on any device they're signed in on, and it isn't counted. **Bookmark** marks the place playing; the **Bookmarks** list under the player plays from one, and its ✎ adds a note or makes it a **clip** (the last 15, 30 or 60 seconds up to that place, which plays and then pauses at its end). On an iPhone the bookmark's panel moves up above the keyboard while you type its note. **Car mode** fills the screen with the chapter's name in big type, the time left in it, and five big buttons (back 30, play/pause, forward 30, previous and next chapter), as in the app; it keeps the screen on, and **Exit** or leaving the book closes it. Bookmarks are kept on that device, like the place. **Pause from the lock screen or Bluetooth** with the library in the background mutes the book and keeps it running for up to 5 minutes, then play goes back to where it paused and unmutes. An iPhone won't start a home-screen web app's audio again from there once it has fully stopped (it runs with no sound). While it's muted the lock screen still shows pause, so tapping it again (or the headphones' button) plays. Muted audio that reaches the end of a file goes back a minute so the pause doesn't stop for good. Opening the library, or 5 minutes passing, makes it a real pause. A pause made in the library works the same once you leave it: if you paused in the last 5 minutes, leaving or locking starts it again muted, so play from the lock screen picks up where you paused (if the phone won't start it, it stays a real pause). **Smart rewind:** play after a pause backs up a little so the cut-off sentence is heard again: nothing under a minute, 10 seconds after up to 10 minutes, 20 after up to an hour, 30 after longer. The pause is kept on the device, so it counts across a reload, and it doesn't rewind after you've jumped somewhere else. If the home server takes the request and doesn't answer, the player says so after 15 seconds instead of sitting at the start. **Download** sends the .m4b as it is, or a zip when the book is several files.
- **Chapters** come from ABS. A book in several files with none gets a chapter per file. A single file with none (an .m4b without chapter marks) gets Audible's chapters, looked up by the ASIN in ABS or by its title and author, but only when Audible's release runs as long as the file, since another recording's chapters would land in the wrong places. To fix one by hand, set its chapters in ABS (the book's Chapters tab, where **Lookup** does the same thing); Reader picks them up the next time ABS changes it.
- While the server, the tunnel or the home internet is down, the library still browses; playing and downloading say the server is offline.
- In your own Library in the app, an audiobook with the same title and author as an ebook is one entry, as in the family library, with an open book and headphones beside it. **All formats** above the list narrows it to ebooks or audiobooks. Every entry opens its **Record**: **Read** opens the ebook, and **Listen** (or a chapter on the Record) plays the audiobook and opens the player page, whose **Record** button goes back to the Record; leave the page and it keeps going in the player bar while you read feeds. The bar is the same as the family library's (`RP.barView` in the shared player code): a slider across the chapter playing, as on the player page (the whole book when it has no chapters, the whole episode for a podcast), that moves on a drag, not a tap, so a tap meant for play doesn't skip; under it the cover (the book's, or the show's artwork; left out on a narrow phone), the title and time (for an episode, the show's name first), back 15, play, forward 30, speed and **×**. The place syncs between devices like a reading place, and the Record lists the chapters to start from. An entry with both formats keeps one place across them: open the ebook after listening and it goes to where you stopped listening, and **Listen** after reading starts where you stopped reading, each with a toast that has **Undo**. For an EPUB the two are lined up by chapter (its contents matched to the audiobook's chapters by name or number, then by how far through the chapter), so it usually lands within a page or two; a PDF, or a book whose chapters don't match up, goes by how far through the whole book, which can be a few pages off. Tap the title in the player bar (or **Player** on the Record) for the player page: the square cover, a slider across the chapter playing, back 15 / forward 30, previous and next chapter, speed (0.8× to 2×, the same speeds as the family library's player), a sleep timer (15, 30, 45 minutes, an hour, or the end of the chapter; a timer still set when a podcast starts keeps going, and the end of the chapter becomes the end of the episode), **Voice** (voice boost: tap for a little, again for more, again for off; it lifts the range voices are clearest in and evens out quiet and loud, and stays set on that device), every chapter to jump to, and **Bookmark** (update with migration 0022): it marks the place playing at once, with **Add note** on the toast. The **Bookmarks** list under the controls plays from one, and its ✎ changes the note or makes it a **clip**: the last 15, 30 or 60 seconds up to that place, which plays and then pauses at its end. On an iPhone the bookmark's panel moves up above the keyboard while you type its note. Bookmarks sync across devices. **Pause from the lock screen or Bluetooth** with the app in the background mutes the book and keeps it running for up to 5 minutes, then play goes back to where it paused and unmutes. An iPhone won't start a home-screen web app's audio again from there once it has fully stopped (it runs with no sound). While it's muted the lock screen still shows pause, so tapping it again (or the headphones' button) plays. Muted audio that reaches the end of the episode or file goes back a minute so the pause doesn't stop for good. Opening the app, or 5 minutes passing, makes it a real pause. A pause made in the app works the same once you leave it: if you paused in the last 5 minutes, leaving or locking starts it again muted, so play from the lock screen picks up where you paused (if the phone won't start it, it stays a real pause). **Layout:** under the controls is one row: speed, **Sleep** (a crescent moon, with the time left beside it once set, the same in the family library), **Bookmark** (a bookmark icon) and **⋯**. **⋯** opens a card with **Voice**, **Car mode**, and for an episode **Skip silence**, **+ Up next** and **Show notes page**, for a book **Record**, and **Player log**. Below the player, the page's sections are tabs, one at a time: **Notes**, **Transcript**, **Chapters**, **Up next** and **Bookmarks** for an episode, **Chapters** and **Bookmarks** for a book; a tab shows only when there's something in it, and with only one there are no tabs. For a book, the line between the times says which chapter and how long is left in the whole book. **Player log** (under **⋯**) lists what the player did and what the lock screen or Bluetooth told it, on that device (for now, to track down Bluetooth pause on iPhone). **Smart rewind:** play after a pause backs up a little so the cut-off sentence is heard again: nothing under a minute, 10 seconds after up to 10 minutes, 20 after up to an hour, 30 after longer. The pause is kept on the device, so it counts across a reload, and it doesn't rewind after you've jumped somewhere else. Podcast episodes in the bar get it too. The lock screen shows it too, and tapping it there opens Reader. The player page's layout (cover, chapter, slider, controls, the row under them and the ⋯ card, built by `RP.playerView`), its chapter lists, the chapters and multi-file books, sleep timer, voice boost, smart rewind and lock screen cover are shared with the family library's player (`PLAYER_JS` in `src/index.js`, written into both pages), so a change there reaches both. Its colors are the app's theme: Rosé Pine (Dawn or Moon) on **Auto**, as in the family library. Play and pause are the same icons in both, in car mode too. Audiobooks can't be deleted in the app (remove them in ABS), and their title and author come back from ABS whenever ABS changes them. **Download audiobook** on the Record (or ⤓ on its row) keeps it on this device so it plays in the bar with no connection, from the file on the device, with the same controls, chapters, bookmarks and lock screen; **Save audiobook file** saves the .m4b (or a zip) to the phone or computer instead. Online it streams even when downloaded; if the stream hasn't started 15 seconds after play (the home server or its tunnel not answering) or fails, a downloaded book plays from the device instead, from the same place, and one that isn't downloaded says the home server isn't answering.

- **Car mode** on the app's player page fills the screen with the chapter's name in big type, the time left in it, and five big buttons: back 30 seconds, play/pause, forward 30, previous and next chapter. It plays the same book as the player, keeps the screen on, and **Exit** (or leaving the page) closes it. For a podcast episode it has back 30, play/pause and forward 30, with the episode's title in big type, plus previous and next in Up next while anything is queued. The family library's Listen page has it too (**Car mode** beside **Bookmark**).

### Ebooks from Audiobookshelf

The same sync brings in ABS's ebooks, so books can live on the server instead of in R2. Run migration `0019` first (Updating). They show up in your Library and in the family library like uploaded books: they open, preview, download (counted in the 10 a day) and get records as usual.

1. **Give ABS the folder.** On Unraid: Docker → Audiobookshelf → Edit → **Add another Path**. Container path `/ebooks`, host path where the ebooks are (say `/mnt/user/media/ebooks`), access mode Read Only → Apply.
2. **One folder per book**, as for audiobooks: `ebooks/Author/Title/Title.epub`, with a series folder in between if you like. EPUB, PDF and CBZ come into Reader. ABS also takes MOBI, AZW3 and CBR, but Reader leaves those out (convert CBR to CBZ).
3. **Add it to a library.** ABS → Settings → **Libraries**: add `/ebooks` as a folder of your Books library, or make a new library with media type **Book** on `/ebooks`. Either works for Reader.
4. **Let `reader` see it.** Settings → **Users** → `reader`: **Access all libraries** (or tick the new one).
5. **Scan** the library in ABS, then sync Reader (step 7 above) or wait for the cron. A sync looks up at most 100 new or changed ebooks (fewer on the Workers free plan, which stops it at about 40), new ones first; the answer's `ebooks.waiting` says how many are left for the next one.

How they behave:
- An ebook sitting in the same folder as an audiobook's files is one ABS item, and one entry with both formats in either library. An ebook in a folder of its own pairs with its audiobook the usual way, by title and author.
- Covers come from ABS, once, and are kept in R2. An ebook in the same folder as its audiobook is the exception: ABS gives that item one cover, the audiobook's square one, so the ebook shows its own print cover from inside the EPUB or comic instead (a PDF's first page), and the square cover stays with the audiobook and both players. If the file has no cover inside, the ebook borrows the audiobook's.
- The file is read from ABS each time it's opened, a piece at a time for comics, PDFs and previews, so it's a little slower than R2. **Download for offline** in the app works as before.
- While the server is down, these books say the home server is offline; books in R2 still open.
- **Genre tags** come from ABS too, for audiobooks and ebooks: an item's tags (an audiobook's are Audible's categories), else its genres, matched against the same list as **Tag genres** (run migration `0020` first), up to six per book. To control a book's genres, give it tags in ABS named after them (`Fantasy`, `Fiction`, `Literary Fiction`, `Middle Grade` and so on). They follow ABS: change an item's tags or genres there and the next sync adds or takes off its genre tags in Reader. Tags you add in Reader stay whatever ABS says, and a tag you take off a book in Reader stays off, even if ABS still lists that genre (run migration `0021` first). Adding it back in Reader puts it back. To keep D1's reads down, the half-hourly sync only compares the books whose ABS tags or genres changed since it last looked (or that are new); a full sync (`POST /api/audiobooks/sync` with Reader's token, for example `curl -X POST -H "Authorization: Bearer $READER_TOKEN" https://reader.brandonj.ink/api/audiobooks/sync`) compares every book. A book whose genres are nonfiction (History, Biography & Memoir, Philosophy, Religion, Science, Self-Help, Art), whose ABS tags or genres fall in one of the Lazy Classification classes below (Computers & Technology, Politics & Social Sciences, Business & Careers, Travel and the like), or that ABS calls nonfiction, also gets **Nonfiction** and one **Lazy Classification** tag, which is what puts it on the Nonfiction shelf, in the app's Library and the family library. A story never gets it: not a book with a fiction genre (Science Fiction, Fantasy, Mystery, Poetry and the like) or a subject that says fiction, and not a Classic with no nonfiction genre beside it, whatever else ABS says. Books ABS has no genres for can still use **Tag genres**, which adds the class too.
- **Lazy Classification** sorts nonfiction into ten Dewey-style classes, each a tag: **000 Computers & Information**, **100 Philosophy & Psychology**, **200 Spirituality & Mythology**, **300 Social Science**, **400 Language**, **500 Natural Science**, **600 Medicine & Engineering**, **700 Arts**, **800 Literature**, **900 World & History**. Nothing in ABS needs changing: Reader reads the class from the tags and genres ABS already has (each votes for one class, and a finer one like "Language Learning" beats a broad one like "Education & Learning" when they tie). Some calls follow Dewey where it may surprise: self-help and personal development are 100, business and management 600, economics and money 300, biography and travel 900, sports and crafts 700, humor and essays 800. To set a book's class yourself, add a tag in ABS naming it (`500`, `500s`, `Natural Science` or the whole `500 Natural Science`); that wins, and makes the book Nonfiction. A book can have more than one (a history of comics tagged `700` and `900`), and it's on each of those cards in the family library. In Reader you can also take a class tag off and add another; the one you took off stays off.
- They can't be deleted in the app (remove them in ABS), uploading a file with the same name adds a separate book instead of replacing it, and their title, author, series, description and cover come from their catalog record: ABS's when you haven't edited the record, yours when you have. **Edit details** on one edits its record. A changed file gets its cover and preview made again.

### Comics from Audiobookshelf

Comics kept as a folder per series, with every issue in it (`Comics/Invincible/Invincible 001.cbz`, `Invincible 002.cbz`, …), come in too, one book per issue. ABS makes one item of a folder and lists all but one issue as extra files; Reader takes every CBZ, PDF and EPUB in an item that has no audio and more than one of them.

1. **Make a library.** ABS → Settings → **Libraries** → add one with media type **Book**, named say `Comics`, on the comics folder (it needs to be inside a path the ABS container can see). Keeping comics out of the Ebooks library keeps them apart from novels in ABS; Reader doesn't mind either way.
2. **Let `reader` see it** and **scan** it, as above. Each series folder is one lookup, so even a big collection comes in within a few syncs.

How they behave:
- Each issue is titled from its file name, without the `(2015)` and `[tags]` groups. Its series is the folder's title in ABS, and its number is the last number left in that name (`Star Wars 001` → 1).
- Its cover is its own first page, not the folder's cover.
- A folder with just one comic is one book, titled and covered the way ABS has it.
- CBR is left out, as for ebooks: convert it to CBZ (same pages, a different archive).

## Part 9: Ad skipping (the ad finder at home)

The ad finder is a small container on Archive (`adfinder/` in this repo). It asks Reader for episodes to check, downloads each one, makes the copy that will play (a mono MP3 under 95 MB, so 128 kbps for most and lower for episodes over about 1¾ hours), transcribes it with Whisper on Archive's CPU, asks the model on Cerebro (Ollama, `qwen3:8b`) which lines are ads, and sends the copy, the breaks and the transcript back to Reader. Only the copy and the results leave home, and only to Reader. When Cerebro is off it waits and tries again every 10 minutes; an episode it took and never finished goes back in line after 3 hours.

1. Run migration 0028 (Updating, above) and deploy.
2. Make the finder's token and give it to the Worker: `openssl rand -hex 32`, then `npx wrangler secret put ADS_TOKEN` and paste it. It opens `/api/ads/` and nothing else.
3. On Archive: copy `adfinder/Dockerfile`, `adfinder/adfinder.py` and `adfinder/compose.yaml` into `/mnt/user/appdata/adfinder/`, and put `ADS_TOKEN=<the token>` in `/mnt/user/appdata/adfinder/.env`.
4. Docker tab → **Add New Stack**, name `adfinder`, then **Edit Stack → Compose File** and paste `compose.yaml`; in the stack's settings set its folder to `/mnt/user/appdata/adfinder` so `build: .` finds the Dockerfile. **Compose Up**. (Or in the Unraid terminal: `cd /mnt/user/appdata/adfinder && docker compose up -d --build`.)
5. Check it: `docker logs -f adfinder` shows `ad finder: https://reader.brandonj.ink, model qwen3:8b ...`, then each episode as it goes. The first one downloads Whisper's model (about 150 MB for `base.en`) into `/mnt/user/appdata/adfinder/models`.
6. In Reader, turn on **Skip ads** for a show, or **⋯ → Find ads** on an episode.

Settings (in `compose.yaml`): `WHISPER_MODEL` (`base.en` is quick and good enough to find ads; `small.en` is better and about three times slower), `WHISPER_THREADS` and `cpus` (how much of the CPU it takes), `OLLAMA_URL` and `OLLAMA_MODEL`. It runs one episode at a time, about 5 to 10 minutes for an hour on 3 cores with `base.en`.

If an episode says **Find ads again**, the finder failed on it; `docker logs adfinder` says why (Reader keeps the reason in `items.ad_note`). If it skips something that wasn't an ad, **Undo** plays it, and **⋯ → Skipping ads** turns skipping off.

### Video transcripts into wr1t3r

The same container also turns videos you pick in MeTube into transcript notes in wr1t3r, under `content/docs/transcripts`. This part doesn't touch Reader and doesn't need Cerebro. Each note is named with the day and the video's title, has the title, link and channel at the top, and splits the transcript into paragraphs that each start with a time link back into the video. The finder deletes the video once the note is saved. One that fails goes to `failed/` in the folder, with a `.error.txt` beside it saying why.

1. In wr1t3r, make its token and give it to wr1t3r's Worker: `openssl rand -hex 32`, then `npx wrangler secret put TRANSCRIPTS_TOKEN` in the wr1t3r repo. It can only create new notes in `content/docs/transcripts`.
2. Put `TRANSCRIPTS_TOKEN=<the token>` in `/mnt/user/appdata/adfinder/.env` too.
3. In the media stack, add a destination to MeTube's volumes: `- /mnt/user/data/transcripts-inbox:/downloads/Transcripts`, then **Compose Up** the media stack. `compose.yaml` here mounts the same host folder into the finder as `/transcripts`.
4. **Compose Up** the adfinder stack again so it picks up the new settings and folder.
5. In MeTube, add a video with the **Audio** format (smaller, and all Whisper needs) and the **Transcripts** folder. A couple of minutes after it finishes downloading, `docker logs adfinder` shows `video: <channel>: <title>`, then `saved to wr1t3r as ...`.

MeTube doesn't put the video's address in the file name, so the finder looks it up by title and channel. To have it always exact, add `"writeinfojson": true` to MeTube's `YTDL_OPTIONS`; the finder reads the `.info.json` beside the file and deletes it with the video. Settings: `TRANSCRIPT_MODEL` (`small.en`; `medium.en` is better and slower) and `TRANSCRIPTS_FOLDER`.

## Part 10: The media catalog (Plex for now)

`/catalog` is one searchable catalog of everything in the house, in Rosé Pine colors (Dawn on a light device, Moon on a dark one) with the family library's fonts and record layout: one entry per movie, TV series, album, video, audiobook and comic series, each with its cover, creators, genres, blurb, seasons and episodes, tracks, chapters or issues, a call number like the library's (`FILM SF MAT`, `TV COM PAR`, `CD FOLK LAM`, `AUD SF WEI`, `GN MOO`; films and shows by title, the rest by their first creator) and an **Open in Plex** (or Audiobookshelf, or Komga) button. The genre menu under the type buttons lists only the genres of the type picked (Movies shows movie genres, with movie counts); picking another type that doesn't have the genre you'd chosen sets it back to **Every genre**. It also has its own address, `https://catalog.brandonj.ink`, which opens the same catalog. For now only you see it: sign in there once with Reader's token (each address keeps its own sign-in). It has a light/dark button beside the title that follows the device until you press it. Its sign-in screen also has **Request a library card**, the same request as the family library's landing page (same guards and Turnstile check); requests wait on the Family screen as usual. If Turnstile is on, its widget needs `catalog.brandonj.ink` among its hostnames (Family library, above). Library card access comes later.

**Print covers.** Book and audiobook records show a print book's cover, tall like a book on a shelf. When a record's cover is square (audiobook art), the catalog looks for the print edition's cover by title and author: Open Library first, then Google Books if `GOOGLE_BOOKS_KEY` is set. A hit counts only if an author's surname matches and its cover is tall. New covers from the agent are checked as they come in. Ones already in the catalog are checked on the half-hourly cron, a dozen at a time, so a large library takes a few days to get through. A record with no print cover found keeps its square cover, shown whole on the record's cloth color instead of cropped, and is tried again after a month. A cover you set in **Edit** is never replaced. Items attached to a record (see "Books uploaded to Reader") show the same cover in Reader and the family library.

**Editing.** Every record page has **Edit**: fix the title, sort title, year, creators, genres, series, call number, summary and cover. **Look up** fills them in for you to check: MusicBrainz (album, artist, year, genres, cover from the Cover Art Archive) and the album's Bandcamp page (art, tags, release date, about text) for music; YouTube for videos; Google Books (title, author, year, categories, description, cover) and Open Library for books and audiobooks. Pasting a YouTube, Bandcamp, MusicBrainz, Google Books or Open Library link works too. Google Books without a key is often refused from Cloudflare's shared addresses; set `GOOGLE_BOOKS_KEY` (the same key the Record blurbs use, above) or switch the source to Open Library, which needs none. Searching YouTube needs a free YouTube Data API key (`npx wrangler secret put YOUTUBE_API_KEY`); without it, paste the video's link, which reads its title, channel, date and description without a key. **Needs a look** (a filter beside the formats) lists what hasn't been edited yet and either came in from the Bandcamp, YouTube Music, YouTube and Vocaloid folders, or is a book or audiobook with no real description (none at all, or a short download note such as "Downloaded from Z-Library" or "libro.fm"); set `CATALOG_LOOK_FOLDERS` under `[vars]` to change the folders. An item that's already right can come off the list without an edit: **Looks fine** on its record page (and **Put it back** to undo). A save shows at once. Edits to books and audiobooks from Audiobookshelf stay in the catalog. Title, sort title, year, genres, summary and cover of Plex items go back to Plex through the agent within a minute or two (it checks every `EDIT_POLL_SECONDS`) and are locked there, so Plex's refreshes keep them; creators, series and call number stay in the catalog. Edited fields are kept when the agent sends Plex's values again. Empty a field (or **Use Plex's cover again**) to hand it back to Plex: the agent unlocks it there and has Plex refresh the item, and the catalog shows Plex's value again after the agent's next run. Run `migrations/0030_catalog_editing.sql` once before deploying this, and rebuild the agent on Archive (`docker compose up -d --build` in its folder); its first run after that resends everything once, to learn each item's folder.

The entries come from the catalog agent, a small container on Archive (`catalog-agent/` in this repo). Every 2 hours it reads Plex, Audiobookshelf and Komga over the LAN and sends Reader what's new or changed, with covers. Nothing at home is opened to the internet; the agent only calls out. Something Plex no longer has is hidden at the end of a run, never deleted; a run that fails partway, or sees less than half of what's there, hides nothing.

1. Run migration 0029 (Updating, above) and deploy.
2. Make the agent's token and give it to the Worker: `openssl rand -hex 32`, then `npx wrangler secret put CATALOG_AGENT_TOKEN` and paste it. It opens `/api/catalog-agent/` and nothing else.
3. On Archive: copy `catalog-agent/Dockerfile`, `catalog-agent/agent.py` and `catalog-agent/compose.yaml` into `/mnt/user/appdata/catalog-agent/`, and put `CATALOG_AGENT_TOKEN=<the token>` in `/mnt/user/appdata/catalog-agent/.env`.
4. The agent needs Plex's token. By default it reads it from Plex's `Preferences.xml`, mounted read-only; check the path in `compose.yaml` matches your Plex container's appdata. Or put `PLEX_TOKEN=<token>` in the `.env` instead and drop that volume.
5. Docker tab → **Add New Stack**, name `catalog-agent`, paste `compose.yaml`, set its folder to `/mnt/user/appdata/catalog-agent`, **Compose Up**. (Or: `cd /mnt/user/appdata/catalog-agent && docker compose up -d --build`.)
6. Check it: `docker logs -f catalog-agent` shows each library's count, then `sent N of M` as it goes, then `run ... done`. The first run fetches every item's details and cover, so it takes a while; later runs only send what changed.
7. Open `https://reader.brandonj.ink/catalog` on a device where Reader is signed in, or `https://catalog.brandonj.ink` and sign in with Reader's token.
8. To give it its own address (once): Cloudflare dashboard → **Workers & Pages** → **reader** → **Settings** → **Domains & Routes** → **Add** → **Custom domain**, enter `catalog.brandonj.ink`, **Add domain**. Cloudflare makes the DNS record and certificate; it can take a few minutes. `CATALOG_HOST` in `wrangler.toml` names that address, so `/` there opens the catalog instead of Reader; the catalog's **Reader** link goes to `APP_URL`, so set that too.

Audiobookshelf and Komga are read only when the agent has a key for each, in its `.env`:

- **Audiobookshelf:** Settings → **API Keys** → **Add API Key**, name `Catalog`, never expires, acting as a user who sees every library. Put `ABS_TOKEN=<key>` in `.env`. One entry per book: an audiobook (authors, narrators, series, length, chapters), or an ebook when it has no audio. Podcast libraries are left out.
- **Komga:** your account → **API Keys** → **Generate API key**, name `Catalog`. Put `KOMGA_TOKEN=<key>` in `.env`. One entry per series, with its books (issues or volumes) inside.

Then `docker compose up -d` again. Each app is its own run, so one that's down doesn't stop the others or hide anything of theirs. Edits to these entries stay in the catalog; only Plex gets edits written back.

Settings (in `compose.yaml`): `SYNC_MINUTES` (120; each run reads the whole catalog, which D1's free tier counts, so not much more often), `ABS_URL`, `KOMGA_URL` (their LAN addresses) and `ABS_PUBLIC_URL`, `KOMGA_PUBLIC_URL` (for the Open buttons), `PLEX_SKIP_LIBRARIES` (library names to leave out, comma separated), `PLEX_URL`. Plex libraries of other videos (no metadata agent) come in as **Videos**, one entry per video.

**Books uploaded to Reader** join the record of the same book when the catalog already has one from Audiobookshelf: same title (before any subtitle) and an author with the same surname. An EPUB or PDF prefers the ebook's record over the audiobook's, and a comic joins the Komga series named like its series or title. So an audiobook you also uploaded as an EPUB is one record, with both under **In Reader**. If two records fit equally, or the book has no author, nothing is joined. An upload whose record arrives later is joined after the next Audiobookshelf or Komga run. To join one by hand, open its record and use **Same book as…** to search for the right one. To undo a join, use **Keep separate** beside the upload under **In Reader**: it gets its own record again and isn't joined again (that also takes it off Needs a look). When an upload joins another record, its own record is hidden, along with any catalog edits made to it. From then on the record's details win over the file's, as for every copy attached to a record (an audiobook or ebook from Audiobookshelf too: a catalog edit to its record shows on it, and an Audiobookshelf change reaches it through the record): in Reader and the family library the book shows the record's title, author, series and number, description (unless that's only a download note) and cover, and follows the record when you edit it or Audiobookshelf changes it. A comic on a Komga series takes only the series name, and keeps its own cover. Details read from the file (an EPUB's, a YAML header, ComicInfo.xml, or a replaced file's) no longer change it. **Edit details** in Reader on a joined book edits the record instead, so the change shows in the catalog too. After **Keep separate**, the book keeps the record's details until you edit them, and Edit details changes only the book again. Uploads with no record to join have catalog entries of their own (migration 0031), marked From Reader, with **Open in Reader** on their record page. Their title, author, series, volume and tags follow the book. A field you edit in the catalog stays as you edited it. A cover set in the catalog replaces the book's own cover there. Each book in Reader is also linked to its catalog entry, including audiobooks and ebooks from Audiobookshelf, which link to the agent's entry for the same item. Comics from Audiobookshelf's Comics library link to the Komga series with the same name as their folder (or, failing that, their title), after each Komga run; a comic whose name matches no series, or two series, stays unlinked. A record's page lists what Reader has of it under **In Reader** (for example "24 issues"). Its **Listen** button opens the audiobook on Reader's player page, ready to start where you left off, and **Read** opens the ebook or comic in Reader's reader (**Read the first issue** for a series). A record with more than one copy also lists each one under **In Reader**, and each opens in Reader. They open in a new tab, signed in to Reader as usual.

**The catalog's list is the Library now.** Opening `/catalog` or `https://catalog.brandonj.ink` signed in takes you to Reader's Library tab. The catalog page keeps what the Library doesn't do: an entry's record page (`/catalog#entry-<id>`, where the Library opens movies, TV, music and videos), **Edit**, and **Needs a look** (`/catalog#look`, linked from the Library as **Needs a look (N)** while anything's on it). Signed out, the catalog's address still shows its sign-in and **Request a library card**. Leaving Needs a look, or **Back** from a record, goes to the Library.

**The Library tab opens on the catalog** (run migration `0032` first). Across the top are category cards: Books, Audiobooks, Comics, Movies, TV, Music and Videos. It starts on Books and Audiobooks, you can pick more than one, and it remembers your picks on each device. Under them, **Shelves** is a row of main-genre cards for what's picked, with arrows at either end on a computer (a phone or tablet swipes it). Reading has Science Fiction & Fantasy, Mystery & Thriller, Horror, Romance, Literary & General, Classics, Short Stories, Westerns, Humor, Young Readers, Comics and Nonfiction. Movies and TV have Action & Adventure, Sci-Fi & Fantasy, Comedy, Drama, Thriller & Mystery, Horror, Family & Animation, Music & Musicals, True Stories, Westerns and Sport. Music has 17 shelves, from Rock and Pop to Holiday and Children's, the same as the family library's **Music** (Family music, below; the order is shared through `ART_JS`). The reading shelves are drawn cards, the same drawings and the same reading shelves as the family library's front page (`ART_JS`, shared by both pages); a shelf with no drawing yet, like most of the film, TV and music ones, shows its first letter. Open a shelf and its subgenres show as buttons; Nonfiction shows the ten Lazy Classification classes as cards instead, each in its own color with its drawing. A shelf is worked out from each entry's genres: for reading, the entry's genres and the genre and Lazy Classification tags of the books Reader has for it (so **Tag genres**, ABS's tags and tags you add by hand count; changing a book's tags moves its entry at the next cron), matched against the same genre list as **Tag genres** (Audible's "Science Fiction & Fantasy" and "Mystery, Thriller & Suspense" still count) and the Lazy Classification for nonfiction; for film and TV, Plex's genres; for music, AllMusic's styles. Something whose genres fit no shelf isn't on a shelf, but search still finds it. Comics have no genres from Komga yet, so they're on no shelf. Shelves are worked out by the half-hourly cron (after migration `0032` it works through every entry, at most 25,000 rows written a day so D1's free 100,000 writes a day stay free for everything else, which takes about three days), after each catalog agent run, and right away when you edit an entry's genres.

Each work is one card, as in the family library: a book and its audiobook (two entries in the catalog, since Audiobookshelf keeps them as two items) share a card, with the open book and headphones under it, the same pairing by title and author as the Record. Tapping a card opens the work's Record, where **Read** and **Listen** are (a comic series opens its issues). Anything else opens its record on the catalog page in a new tab. **Edit**, a tag, a series, or being offline shows the list of books as before, with its sort, formats, Covers and the edit tools.

### Family music

The family library plays your Plex albums (the catalog's music entries) on its **Listen** page. **Music** beside the format buttons swaps the books for albums: the shelves become the catalog's music shelves (Rock, Pop, Jazz & Blues and the rest, each a drawn record until they get drawings of their own), with their subgenres as buttons, and search finds an album by title or artist. An album opens straight to its Listen page, the shared player in its music layout (`RP.playerView` with `music`, in the shared player code, so the app gets it too once it plays music): just previous track, play and next track, with no back 15 / forward 30, no speed (music plays at 1×) and no **Voice** (voice boost is for speech, so music never goes through it). The **Tracks** list shows each track's length, and on a compilation its artist under its name. **Bookmark** favorites the track playing (tap again to take it off), and **Favorites**, a tab beside **Tracks**, plays one; favorites are kept on that device. The lock screen shows the track, its artist and the album, and its (or the headphones') next and previous go to the next or previous track. In the bar it shows the track and its artist with previous, play and next (no speed), and car mode has previous, play/pause and next. Tracks play one after another and the sleep timer can stop at the end of the track. Smart rewind is off for music, there's nothing to download, and an album's place stays on that device (not on the shelf).

The tracks come from the media-library Worker (the Alexa skill), whose source is on Forgejo. Its `MediaLinks` entrypoint answers only for albums, so Reader can't get a movie or a show through it. Reader streams each track through media-library over a service binding, so the Plex token and the signed links never reach a family member's browser, and nothing is marked played on your Plex account. MP3, AAC and FLAC play as they are; anything else Plex sends as a 320 kbps MP3, which can't be skipped through until it's loaded.

1. Deploy media-library with `MediaLinks` first (its SETUP.md, "Music for Reader's family library").
2. Reader's `wrangler.toml` has the binding (`[[services]]`, `MEDIA`, entrypoint `MediaLinks`); deploy Reader. Without the binding the family library has no music and no **Music** button.

The album list is kept in R2 like the books list and made again with it. An album's links are kept for 6 hours in each data center; media-library signs them for 12.

## If something goes wrong

| You see | Fix |
|---|---|
| "That token didn't work." | The token doesn't match `READER_TOKEN`. Paste it again. |
| Errors mentioning `DB` or `no such table` | Check the `DB` binding points at `reader`, and that the SQL in Part 2 ran. |
| Upload fails straight away | Check the `BOOKS` binding points at `reader-books`. |
| Audiobooks: "Cloudflare Access turned Reader away" | `CF_ACCESS_CLIENT_ID` or `_SECRET` is wrong, or the Access policy isn't **Service Auth** with that token. |
| Audiobooks: "turned down Reader's API key" | `ABS_TOKEN` is wrong or expired, or the `reader` user is disabled. |
| "No feed, watching the page" but no articles show up | The site builds its pages with JavaScript or blocks servers. Delete it and try the site's feed address directly (often `/feed` or `/rss`). |
| "Couldn't load the PDF viewer" | The PDF viewer loads from cdnjs when you open a PDF. Check you're online, then reload. |
| "Couldn't find the article text on that page." | Tap **Original ↗** to read it on the site. |
| A newsletter never shows up | **Email Routing** → **Activity log** shows whether the mail arrived and what the Worker did. A sender you removed before is ignored until you take it off `email_blocked`. |
| Other errors | Worker → **Logs** in Cloudflare. |

To change the token, update `READER_TOKEN` in Cloudflare, then **Settings** (the gear) → **Forget token on this device** and enter the new one.
