"""Versioned schema. Each entry of MIGRATIONS upgrades the DB by one version.

Never edit a released migration: append a new one.
"""

MIGRATIONS = [
    # --- version 1 -------------------------------------------------------
    """
    CREATE TABLE publishers (
        id   INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    );

    CREATE TABLE series (
        id        INTEGER PRIMARY KEY,
        source    TEXT NOT NULL,
        source_id TEXT NOT NULL,
        name      TEXT NOT NULL,
        summary   TEXT,
        url       TEXT,
        UNIQUE (source, source_id)
    );
    CREATE INDEX idx_series_name ON series(name);

    CREATE TABLE albums (
        id               INTEGER PRIMARY KEY,
        kind             TEXT NOT NULL CHECK (kind IN ('series', 'oneshot')),
        series_id        INTEGER REFERENCES series(id) ON DELETE RESTRICT,
        title            TEXT NOT NULL,
        volume           INTEGER,
        alternate_number TEXT,
        publisher_id     INTEGER REFERENCES publishers(id),
        isbn             TEXT,
        year             INTEGER,
        month            INTEGER,
        day              INTEGER,
        pages            INTEGER,
        language         TEXT,
        format           TEXT,
        summary          TEXT,
        rating           REAL,
        cover_url        TEXT,
        url              TEXT,
        source           TEXT NOT NULL,
        source_id        TEXT NOT NULL,
        extra            TEXT NOT NULL DEFAULT '{}',
        added            TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (source, source_id),
        CHECK ((kind = 'series') = (series_id IS NOT NULL))
    );
    CREATE INDEX idx_albums_series ON albums(series_id);
    CREATE INDEX idx_albums_title ON albums(title);
    CREATE INDEX idx_albums_isbn ON albums(isbn);

    CREATE TABLE people (
        id   INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    );

    CREATE TABLE album_credits (
        album_id  INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
        role      TEXT NOT NULL,
        PRIMARY KEY (album_id, person_id, role)
    );
    CREATE INDEX idx_credits_person ON album_credits(person_id);

    CREATE TABLE genres (
        id   INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    );

    CREATE TABLE album_genres (
        album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
        genre_id INTEGER NOT NULL REFERENCES genres(id) ON DELETE RESTRICT,
        PRIMARY KEY (album_id, genre_id)
    );

    CREATE TABLE files (
        id           INTEGER PRIMARY KEY,
        path         TEXT NOT NULL UNIQUE,
        album_id     INTEGER REFERENCES albums(id) ON DELETE SET NULL,
        md5          TEXT NOT NULL,
        size         INTEGER NOT NULL,
        format       TEXT NOT NULL,
        page_count   INTEGER,
        corrupted    INTEGER NOT NULL DEFAULT 0,
        has_metadata INTEGER NOT NULL DEFAULT 0,
        mtime        REAL,
        added        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        checked      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX idx_files_md5 ON files(md5);
    CREATE INDEX idx_files_album ON files(album_id);

    CREATE TABLE source_cache (
        source  TEXT NOT NULL,
        kind    TEXT NOT NULL,          -- sitemap | album | series | cover
        url     TEXT NOT NULL,
        content BLOB,
        fetched TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (source, kind, url)
    );

    CREATE TABLE import_log (
        id       INTEGER PRIMARY KEY,
        path     TEXT NOT NULL,
        outcome  TEXT NOT NULL,         -- tagged | skipped | duplicate | failed
        score    REAL,
        album_id INTEGER REFERENCES albums(id) ON DELETE SET NULL,
        at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX idx_import_log_path ON import_log(path);
    """,
    # --- version 2 -------------------------------------------------------
    # File paths under the library root are stored relative to it (`meta.paths = relative`). An
    # older bdnex would read them as relative to the current folder, so it must refuse this file.
    """
    CREATE TABLE meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    INSERT INTO meta(key, value) VALUES ('paths', 'relative');
    """,
    # --- version 3 -------------------------------------------------------
    # spare versions of an album, the trash, files imported but not yet moved into the library,
    # and what is known of a file's cover.
    """
    ALTER TABLE files ADD COLUMN spare INTEGER NOT NULL DEFAULT 0;      -- 1: an extra version of its album
    ALTER TABLE files ADD COLUMN cover_hash TEXT;                       -- 64-bit dHash of the first page, hex
    ALTER TABLE files ADD COLUMN cover_score REAL;                      -- 0-100 similarity with the album cover

    CREATE TABLE trash (
        id         INTEGER PRIMARY KEY,
        path       TEXT NOT NULL,        -- where the file was (as stored in `files.path`)
        trash_path TEXT NOT NULL,        -- where it is now, relative to the library folder
        album_id   INTEGER REFERENCES albums(id) ON DELETE SET NULL,
        md5        TEXT,
        size       INTEGER,
        format     TEXT,
        reason     TEXT NOT NULL,
        trashed    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE staged_files (
        file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        origin  TEXT NOT NULL,           -- the full path it was imported from
        staged  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    # --- version 4 -------------------------------------------------------
    # What a series page says beyond its name and summary (its albums, and whatever else is parsed from it).
    """
    ALTER TABLE series ADD COLUMN extra TEXT NOT NULL DEFAULT '{}';
    """,
    # --- version 5 -------------------------------------------------------
    # What the file itself says (its ComicInfo.xml, as JSON), kept apart from the album it is linked to.
    """
    ALTER TABLE files ADD COLUMN embedded TEXT;
    """,
    # --- version 6 -------------------------------------------------------
    # The album's cover as a file next to the library (`cover.dir`): its path below that folder.
    # `cover_url` stays the address it came from.
    """
    ALTER TABLE albums ADD COLUMN cover_file TEXT;
    """,
    # --- version 7 -------------------------------------------------------
    # A file whose match should be looked at by hand (`bdnex review`): why, in words. NULL: nothing to review.
    """
    ALTER TABLE files ADD COLUMN review TEXT;
    """,
    # --- version 8 -------------------------------------------------------
    # Files that were moved or renamed by `move`, per run (`batch`), so that `bdnex undo` can put them back.
    # Paths are stored the way `files.path` is.
    """
    CREATE TABLE operations (
        id       INTEGER PRIMARY KEY,
        batch    TEXT NOT NULL,
        old_path TEXT NOT NULL,
        new_path TEXT NOT NULL,
        at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        undone   INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_operations_batch ON operations(batch);
    """,
    # --- version 9 -------------------------------------------------------
    # Import sources (folders whose files are copied or moved into the collection). A file under one is stored as
    # `@<alias>/<path below it>`: moving the folder is one UPDATE of `roots.path` (`bdnex relocate`). `origins`
    # remembers where a copied file came from, so a second import of the source skips what was already copied.
    """
    CREATE TABLE roots (
        alias TEXT PRIMARY KEY,
        path  TEXT NOT NULL UNIQUE,
        added TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE origins (
        file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        origin  TEXT NOT NULL,           -- the path it was copied from, stored like `files.path`
        size    INTEGER,                 -- of the source file when it was copied
        mtime   REAL,
        copied  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX idx_origins_origin ON origins(origin);
    """,
    # --- version 10 ------------------------------------------------------
    # Your own marks on files and albums (`bdnex mark`): a name and a text value, no schema change per use.
    # They follow the file or album: deleting one deletes its marks.
    """
    CREATE TABLE file_attrs (
        file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        key     TEXT NOT NULL,
        value   TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (file_id, key)
    );

    CREATE TABLE album_attrs (
        album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
        key      TEXT NOT NULL,
        value    TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (album_id, key)
    );
    CREATE INDEX idx_file_attrs_key ON file_attrs(key, value);
    CREATE INDEX idx_album_attrs_key ON album_attrs(key, value);
    """,
    # --- version 11 ------------------------------------------------------
    # Stored album and series pages are compressed (zlib, about a tenth of their size). No table changes: the upgrade compresses the
    # pages stored before in Python (`Library._compress_stored_pages`). The version bump is what makes an older bdnex, which cannot
    # read a compressed page, refuse this library instead of failing on each page.
    """
    SELECT 1;
    """,
    # --- version 12 ------------------------------------------------------
    # The letter index of a source (`bdnex init`): every series of the site by name, without reading any series page.
    # `series_id` is the site's own number, the one in the album pages' series link, so a row can be joined to `series.source_id`.
    """
    CREATE TABLE series_index (
        source    TEXT NOT NULL,
        series_id TEXT NOT NULL,
        name      TEXT NOT NULL,         -- as listed, the article put in front (`Les Nains`)
        folded    TEXT NOT NULL,         -- the name without its disambiguation, accents and case folded: what a search compares
        url       TEXT NOT NULL,
        country   TEXT NOT NULL DEFAULT '',
        letter    TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (source, series_id)
    );
    CREATE INDEX idx_series_index_folded ON series_index(source, folded);
    """,
    # --- version 13 ------------------------------------------------------
    # The series pages of a second site (bdtheque.com), read for the albums a person gives by address: kept as received, compressed
    # (zlib), apart from `source_cache` (Bédéthèque's).
    """
    CREATE TABLE bdtheque_pages (
        url     TEXT PRIMARY KEY,        -- the canonical address of the series page
        content BLOB NOT NULL,           -- the page, zlib-compressed
        fetched TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    # --- version 14 ------------------------------------------------------
    # A hand-set subfolder inside its series (`$subseries`), for an album the site does not list (a documentary, an extra) that
    # should still sit next to the series it belongs to, instead of being treated as a spare version of another album.
    """
    ALTER TABLE albums ADD COLUMN subseries TEXT;
    """,
    # --- version 15 ------------------------------------------------------
    # A hand-set override of the site's own "Collection" and "Cycle" (`extra.edition_fields`), for an edition that has neither
    # (an intégrale, say) or whose site value is wrong. Wins over a `paths.collections` rule and over the site's own value.
    """
    ALTER TABLE albums ADD COLUMN collection TEXT;
    ALTER TABLE albums ADD COLUMN cycle TEXT;
    """,
    # --- version 16 ------------------------------------------------------
    # `category`: a hand-set kind of publication (BD, Manga, Comics...), apart from `kind` (series or one-shot): `$category` in the path
    # templates puts Manga and Comics in their own folders. `parent_id` + `relation`: an album that is another version of `parent_id`
    # (a black and white scan, an older edition the site does not list) or a child of it; a `version` goes to the spare versions folder.
    # The parent is kept when the child is the one left (SET NULL): a child never takes the parent down with it.
    """
    ALTER TABLE albums ADD COLUMN category TEXT;
    ALTER TABLE albums ADD COLUMN parent_id INTEGER REFERENCES albums(id) ON DELETE SET NULL;
    ALTER TABLE albums ADD COLUMN relation TEXT CHECK (relation IS NULL OR relation IN ('version', 'child'));
    CREATE INDEX idx_albums_parent ON albums(parent_id);
    """,
    # --- version 17 ------------------------------------------------------
    # Indexes only, for the Library's filters (category, collection, genre, publisher, spare, flagged, damaged files): every one is a
    # lookup of the facet's value to its albums or files, instead of a scan of all of them. No table changes.
    """
    CREATE INDEX idx_albums_category ON albums(category) WHERE category IS NOT NULL;
    CREATE INDEX idx_albums_collection ON albums(collection) WHERE collection IS NOT NULL;
    CREATE INDEX idx_albums_kind ON albums(kind);
    CREATE INDEX idx_albums_publisher ON albums(publisher_id);
    CREATE INDEX idx_albums_relation ON albums(relation) WHERE relation IS NOT NULL;
    CREATE INDEX idx_album_genres_genre ON album_genres(genre_id, album_id);
    CREATE INDEX idx_files_spare ON files(spare) WHERE spare = 1;
    CREATE INDEX idx_files_review ON files(review) WHERE review IS NOT NULL;
    CREATE INDEX idx_files_corrupted ON files(corrupted) WHERE corrupted = 1;
    """,
    # --- version 18 ------------------------------------------------------
    # `files.dpi`: how sharp the file is, in dots per inch (a PDF's real one; a CBZ / CBR's estimated from its page height, see
    # `bdnex/quality.py`). NULL = not measured yet (`bdnex check --quality` fills it for the files already in the library).
    """
    ALTER TABLE files ADD COLUMN dpi INTEGER;
    CREATE INDEX idx_files_dpi ON files(dpi) WHERE dpi IS NOT NULL;
    """,
    # --- version 19 ------------------------------------------------------
    # `operations` also remembers what `write` and a conversion did, not only a move, so that `bdnex undo` takes back a whole run:
    # `kind` (move | write | convert); `before` / `after`: the ComicInfo.xml a `write` replaced and the one it wrote (a file changed since
    # is left alone); `trash_id`: the trash entry holding the original of a `convert`.
    """
    ALTER TABLE operations ADD COLUMN kind TEXT NOT NULL DEFAULT 'move';
    ALTER TABLE operations ADD COLUMN before BLOB;
    ALTER TABLE operations ADD COLUMN after BLOB;
    ALTER TABLE operations ADD COLUMN trash_id INTEGER;
    """,
    # --- version 20 ------------------------------------------------------
    # `undo_log`: the library's own edits (a form for many files, a link, a confirm...) as the rows they changed, so that the page and the review
    # screen can take the last one back and do it again (`bdnex/library/journal.py`). `ops`: zlib-compressed JSON, what each changed row was before
    # and after; `state`: `done` (can be undone) or `undone` (can be redone). The last 50 are kept. Comic files are never part of it.
    """
    CREATE TABLE undo_log (
        id    INTEGER PRIMARY KEY,
        at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        label TEXT NOT NULL,
        ops   BLOB NOT NULL,
        state TEXT NOT NULL DEFAULT 'done' CHECK (state IN ('done', 'undone'))
    );
    """,
    # --- version 21 ------------------------------------------------------
    # `files.edition`: which edition of its album a file is (the site's number of the edition: the original, a reprint with its own cover,
    # publisher, ISBN and page count). NULL = not chosen: the album's own facts, which are the original's. It belongs to the file, not to the
    # album: two files of one album can be two editions. It is cleared when the file is linked to another album.
    """
    ALTER TABLE files ADD COLUMN edition TEXT;
    """,
    # --- version 22 ------------------------------------------------------
    # `person_aliases`: a name that now stands for another person. Merging two spellings of one author (`Serpieri` into `Serpieri, Paolo Eleuteri`) or
    # renaming one remembers the old name here, so that the next import or reparse, which finds the old spelling in the album page, credits the person
    # you chose instead of making the old name again. `alias` is compared without regard to case.
    """
    CREATE TABLE person_aliases (
        alias     TEXT PRIMARY KEY COLLATE NOCASE,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE
    );
    CREATE INDEX idx_person_aliases_person ON person_aliases(person_id);
    """,
    # --- version 23 ------------------------------------------------------
    # Which files need their tags written, or their book in Komga updated. `albums.changed_at`: when what the tags and Komga say about the album last
    # changed (the fields that go into ComicInfo.xml, its credits and genres, its series' name and summary, a person's name: kept by the triggers
    # below, so every way of changing them is seen; it is NOT moved by a fetch that brings the same values). `files.changed_at`: the same for what
    # belongs to the file (its album, its edition). `files.written_at`: when `bdnex write` / `move` / an import last made the file's tags what the
    # library says; `files.komga_at`: when `bdnex komga push` last made its book what the library says. A file needs one of the two when its album or
    # it changed after that (or it was never done since). NULL `changed_at` = nothing changed since this version: a library moved here owes nothing.
    # (UTC, to the millisecond, `YYYY-MM-DD HH:MM:SS.SSS`.)
    """
    ALTER TABLE albums ADD COLUMN changed_at TEXT;
    ALTER TABLE files ADD COLUMN changed_at TEXT;
    ALTER TABLE files ADD COLUMN written_at TEXT;
    ALTER TABLE files ADD COLUMN komga_at TEXT;

    CREATE TRIGGER albums_new AFTER INSERT ON albums
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = NEW.id; END;
    CREATE TRIGGER albums_changed AFTER UPDATE OF kind, series_id, title, volume, alternate_number, publisher_id, isbn, year, month, day, pages, language, format, summary, rating, url, subseries, collection, cycle, category ON albums
    WHEN OLD.kind IS NOT NEW.kind OR OLD.series_id IS NOT NEW.series_id OR OLD.title IS NOT NEW.title OR OLD.volume IS NOT NEW.volume OR OLD.alternate_number IS NOT NEW.alternate_number OR OLD.publisher_id IS NOT NEW.publisher_id OR OLD.isbn IS NOT NEW.isbn OR OLD.year IS NOT NEW.year OR OLD.month IS NOT NEW.month OR OLD.day IS NOT NEW.day OR OLD.pages IS NOT NEW.pages OR OLD.language IS NOT NEW.language OR OLD.format IS NOT NEW.format OR OLD.summary IS NOT NEW.summary OR OLD.rating IS NOT NEW.rating OR OLD.url IS NOT NEW.url OR OLD.subseries IS NOT NEW.subseries OR OLD.collection IS NOT NEW.collection OR OLD.cycle IS NOT NEW.cycle OR OLD.category IS NOT NEW.category
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = NEW.id; END;

    CREATE TRIGGER credits_added AFTER INSERT ON album_credits
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = NEW.album_id; END;
    CREATE TRIGGER credits_removed AFTER DELETE ON album_credits
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = OLD.album_id; END;
    CREATE TRIGGER credits_moved AFTER UPDATE OF person_id, role ON album_credits
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = NEW.album_id; END;
    CREATE TRIGGER genres_added AFTER INSERT ON album_genres
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = NEW.album_id; END;
    CREATE TRIGGER genres_removed AFTER DELETE ON album_genres
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = OLD.album_id; END;

    CREATE TRIGGER people_renamed AFTER UPDATE OF name ON people WHEN OLD.name IS NOT NEW.name
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id IN (SELECT album_id FROM album_credits WHERE person_id = NEW.id); END;
    CREATE TRIGGER publishers_renamed AFTER UPDATE OF name ON publishers WHEN OLD.name IS NOT NEW.name
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE publisher_id = NEW.id; END;
    CREATE TRIGGER series_changed AFTER UPDATE OF name, summary ON series WHEN OLD.name IS NOT NEW.name OR OLD.summary IS NOT NEW.summary
    BEGIN UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE series_id = NEW.id; END;

    CREATE TRIGGER files_changed AFTER UPDATE OF album_id, edition ON files WHEN OLD.album_id IS NOT NEW.album_id OR OLD.edition IS NOT NEW.edition
    BEGIN UPDATE files SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id = NEW.id; END;
    """,
    # --- version 24 ------------------------------------------------------
    # `person_splits`: a name that stands for SEVERAL people. Splitting one person who was really two (`Moebius, Giraud`, two names typed with a comma) into
    # the two they are remembers the old name here, with each of the people, so that the next import, reparse or edit that finds it credits both again.
    # (`person_aliases` holds a name that stands for ONE person; its primary key is the name.) `alias` is compared without regard to case.
    """
    CREATE TABLE person_splits (
        alias     TEXT NOT NULL COLLATE NOCASE,
        person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
        PRIMARY KEY (alias, person_id)
    );
    CREATE INDEX idx_person_splits_person ON person_splits(person_id);
    """,
    # --- version 25 ------------------------------------------------------
    # The wishlist: an album you want, and have no file for, carries the album mark `wanted` (its value is the day it was added), kept in `album_attrs`
    # like every mark (so `attr:wanted` finds them, and an album that carries a mark is never swept away as unused). Once a file is linked to the album
    # the wish is granted and the mark goes by itself: the triggers do it, whatever code linked the file (an import, the page, a review).
    """
    CREATE TRIGGER wanted_got_a_file AFTER INSERT ON files WHEN NEW.album_id IS NOT NULL
    BEGIN DELETE FROM album_attrs WHERE album_id = NEW.album_id AND key = 'wanted'; END;
    CREATE TRIGGER wanted_got_an_album AFTER UPDATE OF album_id ON files WHEN NEW.album_id IS NOT NULL
    BEGIN DELETE FROM album_attrs WHERE album_id = NEW.album_id AND key = 'wanted'; END;
    """,
    # --- version 26 ------------------------------------------------------
    # `series.complete`: you say a series is complete (you have what you want of it: no integrale, no special, a series the site lists more of than exists).
    # Nothing reads or writes it but you; a series page read again never touches it (`add_series` does not name the column).
    """
    ALTER TABLE series ADD COLUMN complete INTEGER NOT NULL DEFAULT 0;
    """,
    # --- version 27 ------------------------------------------------------
    # `import_log.note`: why the import decided what it did about a file, in words (the reason a file was skipped or rejected, which kind of duplicate it was).
    # The Imports page shows it; a file rejected as damaged is remembered by it (not read again until the file changes).
    """
    ALTER TABLE import_log ADD COLUMN note TEXT;
    """,
    # --- version 28 ------------------------------------------------------
    # `files.original_name`: the file name as bdnex first saw it, never changed by a move or a rename: what a name looked like before bdnex tidied it, beside
    # the album it turned out to be (to improve the matching). Set when a file is registered; for the files already there it is worked out once from the
    # records that remember an earlier path (`database._fill_original_names`), NULL where they do not say.
    """
    ALTER TABLE files ADD COLUMN original_name TEXT;
    """,
    # --- version 29 ------------------------------------------------------
    # `people.bedetheque_id`: the person's id on the site (the number in `auteur-416-BD-...html`), read from the credits of an album page. NULL for a person
    # no page named (a name from a file's tags, a hand edit). Not unique: the site renamed some authors (`Vincent`, `Vincent (1)`), and two spellings of
    # one person can both be in the library. The upgrade fills it once from the album pages already stored (`database._fill_author_ids`), no request.
    """
    ALTER TABLE people ADD COLUMN bedetheque_id INTEGER;
    CREATE INDEX idx_people_bedetheque ON people(bedetheque_id);
    """,
    # --- version 30 ------------------------------------------------------
    # `import_log.file_id`: the file a line of the import log is about, whatever its path is now. The log keeps the path a file had when it was imported (that is how
    # an import remembers what it skipped), and the file leaves it for the holding folder, then for its place in the collection: its score was lost on the way.
    # NULL: a file that was never recorded, or is gone. `trash.import_id`: the newest line of a file put in the trash (its record goes), given back when it is restored.
    # The lines written under the path a file still has are linked here; the others by the records that remember an earlier path (`database._fill_import_files`).
    """
    ALTER TABLE import_log ADD COLUMN file_id INTEGER REFERENCES files(id) ON DELETE SET NULL;
    CREATE INDEX idx_import_log_file ON import_log(file_id);
    ALTER TABLE trash ADD COLUMN import_id INTEGER REFERENCES import_log(id) ON DELETE SET NULL;
    UPDATE import_log SET file_id = (SELECT f.id FROM files f WHERE f.path = import_log.path);
    """,
]
IMPORT_FILES_IN = 30  # the upgrade that links the import log to the files that moved since, once
ORIGINAL_NAMES_IN = 28  # the upgrade that fills `files.original_name` once, from the library's own records
AUTHOR_IDS_IN = 29  # the upgrade that fills `people.bedetheque_id` once, from the album pages already stored
