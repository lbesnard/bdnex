"""Send the library's metadata to a Komga server (``bdnex komga``).

Komga reads ``ComicInfo.xml`` from CBZ and CBR files, but not from a PDF: for a PDF it only reads the pages. Its API
can set the metadata of a book and of a series, so the library (which knows everything about each album) is pushed
there. A book of Komga is matched to a file of the library by its file name and size, so the two machines do not need
the same folders. Nothing here reads or changes a comic file.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any, Iterable, Optional

import requests

from bdnex import net

logger = logging.getLogger(__name__)

PAGE_SIZE = 500
ROLES = {"Writer": "writer", "Penciller": "penciller", "Inker": "inker", "Colorist": "colorist",
         "Letterer": "letterer", "CoverArtist": "cover", "Editor": "editor", "Translator": "translator",
         "Other": "other", "Storyboard": "storyboard", "Décors": "background", "Design": "design",
         "Préface": "foreword", "Adapté de": "adapted from"}
BOOK_LOCKS = {"title": "titleLock", "summary": "summaryLock", "number": "numberLock", "numberSort": "numberSortLock",
              "releaseDate": "releaseDateLock", "authors": "authorsLock", "isbn": "isbnLock", "links": "linksLock",
              "tags": "tagsLock"}
SERIES_LOCKS = {"title": "titleLock", "publisher": "publisherLock", "language": "languageLock", "genres": "genresLock",
                "summary": "summaryLock", "status": "statusLock", "totalBookCount": "totalBookCountLock",
                "links": "linksLock"}


class KomgaError(Exception):
    """Komga can not be reached, or refused: the message says what to check. ``status``: the HTTP status, when there was one."""

    def __init__(self, message: str, status: Optional[int] = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body  # what Komga answered, whole (the message holds only its start)


class Client:
    """The few calls of the Komga API that are needed. ``session`` is a ``requests.Session`` (a test passes its own)."""

    def __init__(self, config, session: Optional[requests.Session] = None):
        if not config.url:
            raise KomgaError("komga.url is not set: put the address of your Komga server in the configuration "
                             "(`bdnex config --edit`), e.g. http://localhost:25600")
        if not config.url.lower().startswith(("http://", "https://")):
            raise KomgaError(f"komga.url must start with http:// or https:// (it is {config.url!r})")
        self.base = config.url.rstrip("/")
        self.timeout = config.timeout
        self.session = session or net.session()
        if config.api_key:
            self.session.headers["X-API-Key"] = config.api_key
        elif config.username and config.password:
            self.session.auth = (config.username, config.password)
        else:
            raise KomgaError("no Komga login: set komga.api_key (Komga: account settings, API keys) or "
                             "komga.username and komga.password")

    def _call(self, method: str, path: str, **kwargs) -> Any:
        try:  # never follow a redirect: the key would go with it (to another host), and a PATCH answered by a 301 could be replayed as a GET
            response = self.session.request(method, f"{self.base}{path}", timeout=self.timeout, allow_redirects=False, **kwargs)
        except requests.RequestException as err:
            raise KomgaError(f"can not reach Komga at {self.base}: {err}") from err
        if 300 <= response.status_code < 400:
            raise KomgaError(f"Komga redirected {method} {path} to {response.headers.get('Location', 'another address')}: set komga.url to "
                             "that address (bdnex does not send your login along a redirect)", response.status_code)
        if response.status_code in (401, 403):
            raise KomgaError(f"Komga refused the login ({response.status_code}): check komga.api_key or the "
                             "username and password, and that the account may edit metadata", response.status_code)
        if response.status_code >= 400:
            raise KomgaError(f"Komga answered {response.status_code} to {method} {path}: {response.text[:200]}", response.status_code, response.text)
        return response.json() if response.content else None

    def books(self) -> Iterable[dict[str, Any]]:
        """Every book. ``POST /books/list`` is the current call; ``GET /books`` (deprecated since Komga 1.19) is the
        fallback for a server that refuses an empty search."""
        try:
            first = self._call("POST", "/api/v1/books/list", params={"page": 0, "size": PAGE_SIZE}, json={})
            fetch = lambda page: self._call("POST", "/api/v1/books/list",  # noqa: E731
                                            params={"page": page, "size": PAGE_SIZE}, json={})
        except KomgaError as err:
            if err.status not in (400, 404, 405, 415, 501):  # only "this server does not take that call": not a login, a network or a passing 500
                raise
            try:
                first = self._call("GET", "/api/v1/books", params={"page": 0, "size": PAGE_SIZE})
            except KomgaError as old:
                if old.status in (404, 410):  # Komga 2.0 no longer has the old call: what the current one said is the error to show
                    raise err from old
                raise
            fetch = lambda page: self._call("GET", "/api/v1/books",  # noqa: E731
                                            params={"page": page, "size": PAGE_SIZE})
        page, data, seen = 0, first, set()
        while True:
            for book in data["content"]:
                if book.get("id") not in seen:  # a book added or removed during the listing shifts the pages: never twice
                    seen.add(book.get("id"))
                    yield book
            page += 1
            last = data.get("last")
            if last is None:  # no `last` flag: the page count says it (never "stop after the first page" on a missing key)
                last = page >= int(data.get("totalPages") or 1)
            if last or not data["content"]:
                return
            data = fetch(page)

    def libraries(self) -> list[dict[str, Any]]:
        """The libraries of the server (`id`, `name`, `root`: the folder as Komga sees it)."""
        return self._call("GET", "/api/v1/libraries") or []

    def scan(self, library_id: str, deep: bool = False) -> None:
        """Ask Komga to scan one library. It answers at once (202) and scans in the background: there is no call to wait for its end. The
        account needs the administrator role."""
        self._call("POST", f"/api/v1/libraries/{library_id}/scan", params={"deep": "true" if deep else "false"})

    def series(self, series_id: str) -> dict[str, Any]:
        return self._call("GET", f"/api/v1/series/{series_id}")

    def patch_book(self, book_id: str, payload: dict[str, Any]) -> list[str]:
        """Send the metadata of one book; returns the fields Komga refused (left out, the rest was sent)."""
        return self._patch(f"/api/v1/books/{book_id}/metadata", payload, BOOK_LOCKS)

    def patch_series(self, series_id: str, payload: dict[str, Any]) -> list[str]:
        return self._patch(f"/api/v1/series/{series_id}/metadata", payload, SERIES_LOCKS)

    def _patch(self, path: str, payload: dict[str, Any], locks: dict[str, str]) -> list[str]:
        """Komga checks a few fields (an ISBN must be a valid one) and refuses the WHOLE request for one bad value. So the fields it names are
        taken out and the rest is sent again; when it names none, each field is tried on its own to find the bad one. Nothing valid is held back
        by one bad value, and every field left out is logged. Raises only when nothing could be sent."""
        try:
            self._call("PATCH", path, json=payload)
            return []
        except KomgaError as err:
            if err.status != 400:
                raise
            bad = refused_fields(err, payload)
            if bad:
                rest = {k: v for k, v in payload.items() if k not in bad and k not in {locks.get(b) for b in bad}}
            else:  # a 400 that names no field: find the bad one by sending the fields apart
                rest, bad = {}, []
                for name in [k for k in payload if k in locks]:
                    piece = {name: payload[name], **({locks[name]: payload[locks[name]]} if locks[name] in payload else {})}
                    try:
                        self._call("PATCH", path, json=piece)
                    except KomgaError as one:
                        if one.status != 400:
                            raise
                        bad.append(name)
                if not bad:
                    raise
                logger.warning("Komga refused %s of %s: %s", ", ".join(bad), path, err.body[:300])
                return bad
            logger.warning("Komga refused %s of %s: %s", ", ".join(bad), path, err.body[:300])
            if any(k in rest for k in locks):  # something valid is left to send
                self._call("PATCH", path, json=rest)
            return bad


def refused_fields(err: "KomgaError", payload: dict[str, Any]) -> list[str]:
    """The fields of ``payload`` that Komga named in a 400 (``{"violations": [{"fieldName": "isbn", ...}]}``)."""
    if err.status != 400:
        return []
    try:
        violations = json.loads(err.body).get("violations") or []
    except (ValueError, AttributeError):
        return []
    return sorted({v.get("fieldName") for v in violations if isinstance(v, dict) and v.get("fieldName") in payload})


def valid_isbn(text) -> Optional[str]:
    """The ISBN as Komga takes it (13 digits, no hyphens), or ``None`` when it is not a valid one (a wrong check digit, a wrong length): Komga
    refuses a whole update for one bad ISBN. An ISBN-10 is turned into its ISBN-13."""
    digits = "".join(ch for ch in str(text or "").upper() if ch.isdigit() or ch == "X")
    if len(digits) == 10 and (digits[:9].isdigit()) and (digits[9].isdigit() or digits[9] == "X"):
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(digits))
        if total % 11:
            return None
        digits = "978" + digits[:9]
        digits += str((10 - sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(digits)) % 10) % 10)
        return digits
    if len(digits) == 13 and digits.isdigit():
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(digits))
        return digits if total % 10 == 0 else None
    return None


# --------------------------------------------------------------------------------------------------- matching
def _parts(path: str) -> list[str]:
    """A path's names, last first, written the way names are compared: composed, lower case, and `\\` (a Komga server on Windows) as a separator."""
    import unicodedata

    return unicodedata.normalize("NFC", path).lower().replace("\\", "/").split("/")[::-1]


def _common_tail(a: str, b: str) -> int:
    """How many trailing folders and the name two paths share (more = more likely the same file)."""
    left, right = _parts(a), _parts(b)
    count = 0
    for x, y in zip(left, right):
        if x != y:
            break
        count += 1
    return count


def _name(path: str) -> str:
    """A file name to compare: Unicode-composed (a name typed on one system and one scanned on another differ only in how `é` is written),
    lower case, whatever separator the path uses."""
    return _parts(path)[0]


def match(files: list[dict[str, Any]], books: list[dict[str, Any]]) -> dict[str, list]:
    """Pair library files with Komga books: ``{"pairs": [(file, book, how)], "no_book": [file], "ambiguous": [file]}``.

    First by file name and size; then by file name alone when that name is unique on both sides AND the folder it is in
    has the same name (a file that changed since Komga scanned it has another size, but `01.cbz` of one series is not
    `01.cbz` of another). When several books have the same name and size, the one whose folders
    end like the file's wins; a tie is left alone, never guessed.
    """
    by_key: dict[tuple, list] = {}
    by_name: dict[str, list] = {}
    for book in books:
        name = _name(book["url"])
        by_key.setdefault((name, book.get("sizeBytes")), []).append(book)
        by_name.setdefault(name, []).append(book)
    names = Counter(_name(f["path"]) for f in files)
    pairs, no_book, ambiguous, taken = [], [], [], set()
    for file in files:
        name = _name(file["path"])
        found, how = by_key.get((name, file.get("size")), []), "name and size"
        if not found and names[name] == 1 and len(by_name.get(name, [])) == 1 and _common_tail(file["path"], by_name[name][0]["url"]) >= 2:
            found, how = by_name[name], "name"
        if not found:
            no_book.append(file)
            continue
        if len(found) > 1:
            ranked = sorted(found, key=lambda b: _common_tail(file["path"], b["url"]), reverse=True)
            if _common_tail(file["path"], ranked[0]["url"]) == _common_tail(file["path"], ranked[1]["url"]):
                ambiguous.append(file)
                continue
            found = ranked[:1]
        book = found[0]
        if book["id"] in taken:  # two library files for one Komga book: do not let them fight over it
            ambiguous.append(file)
            continue
        taken.add(book["id"])
        pairs.append((file, book, how))
    return {"pairs": pairs, "no_book": no_book, "ambiguous": ambiguous}


# --------------------------------------------------------------------------------------------------- payloads
def release_date(album: dict[str, Any]) -> Optional[str]:
    if not album.get("year"):
        return None
    return f"{int(album['year']):04d}-{int(album.get('month') or 1):02d}-{int(album.get('day') or 1):02d}"


def authors_of(album: dict[str, Any]) -> list[dict[str, str]]:
    from bdnex.organizer.comicinfo import person  # the same names as the ComicInfo.xml says: `Jean-Marc Rochette`, not the site's `Rochette, Jean-Marc`

    return [{"name": person(name), "role": ROLES[role]} for role in ROLES for name in album["credits"].get(role, [])]


def link_label(url: str) -> str:
    """The name of the site a page address belongs to, for a Komga link."""
    return "BDTheque" if "bdtheque.com" in (url or "") else "Bédéthèque"


def book_fields(album: dict[str, Any], current: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """What the library knows of an album, in the fields of a Komga book (only those it knows).

    The genres become the book's tags, added to the tags Komga already has (yours are never removed), and the authors keep the roles
    Komga holds that the library has no names for."""
    fields: dict[str, Any] = {"title": album["title"]}
    if album.get("summary"):
        fields["summary"] = album["summary"]
    if album.get("volume") is not None:
        volume = float(album["volume"])
        fields["number"] = str(int(volume)) if volume.is_integer() else str(volume)  # `1`, not `1.0`: Komga's own number is `1`
        fields["numberSort"] = volume
    if release_date(album):
        fields["releaseDate"] = release_date(album)
    if authors_of(album):
        mine = authors_of(album)
        said = {a["role"].lower() for a in mine}
        # the roles the library has names for are replaced; the other roles Komga holds (a colorist someone added there) are kept
        fields["authors"] = mine + [a for a in (current or {}).get("authors") or [] if str(a.get("role", "")).lower() not in said]
    if valid_isbn(album.get("isbn")):  # an invalid one would make Komga refuse the whole update
        fields["isbn"] = valid_isbn(album["isbn"])
    if album.get("url"):
        fields["links"] = [{"label": link_label(album["url"]), "url": album["url"]}]
    if album["genres"]:
        tags = {t.lower(): t for t in album["genres"]}
        tags.update({t.lower(): t for t in (current or {}).get("tags") or []})  # Komga's own spelling wins
        fields["tags"] = sorted(tags.values(), key=str.lower)
    return fields


STATUSES = (("ONGOING", ("en cours", "continu")), ("ENDED", ("termin", "fini", "complet")),
            ("ABANDONED", ("abandon", "interrompu", "arrete")), ("HIATUS", ("suspendu", "pause", "hiatus")))


def status_of(text: Optional[str]) -> Optional[str]:
    """Komga's series status from Bédéthèque's words (``Terminée``, ``En cours``...); ``None`` when not recognised."""
    import unicodedata
    import re

    folded = "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower()) if not unicodedata.combining(c))
    if re.search(r"\b(?:non|pas)\s+(?:termin|fini|complet)", folded):  # `Non terminée` is not "ended"
        return "ONGOING"
    if "discontinu" in folded or re.search(r"\bnon\s+continu", folded):  # nor is `discontinuée` "ongoing"
        return "ABANDONED"
    return next((status for status, words in STATUSES if any(w in folded for w in words)), None)


def series_fields(albums: list[dict[str, Any]], current: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """The fields of a Komga series from the albums of the library that are in it (names: the commonest wins). The genres are added
    to the genres Komga already has (Komga's spelling wins), as the tags of a book are: yours are never removed.

    The series' own record (``album["series_record"]``, read by the command) adds its summary, page link, status and
    the number of numbered albums the source lists."""
    names = Counter((a["series"] or a["title"]) for a in albums)
    fields: dict[str, Any] = {"title": names.most_common(1)[0][0]}
    for key, name in (("publisher", "publisher"), ("language", "language")):
        values = Counter(a[key] for a in albums if a.get(key))
        if values:
            fields[name] = values.most_common(1)[0][0]
    genres = {g.lower(): g for a in albums for g in a["genres"]}
    if genres:
        genres.update({g.lower(): g for g in (current or {}).get("genres") or []})
        fields["genres"] = sorted(genres.values(), key=str.lower)
    record = next((a["series_record"] for a in albums if a.get("series_record")), None)
    if record:
        if record.get("summary"):
            fields["summary"] = record["summary"]
        if record.get("url"):
            fields["links"] = [{"label": link_label(record["url"]), "url": record["url"]}]
        extra = record.get("extra") or {}
        if status_of(extra.get("status")):
            fields["status"] = status_of(extra["status"])
        numbered = [a for a in extra.get("albums") or [] if a.get("volume") is not None]
        if numbered:  # integrals and special issues have no number: they are not counted
            fields["totalBookCount"] = len(numbered)
    return fields


def _same(key: str, mine: Any, theirs: Any) -> bool:
    if key == "authors":
        return {(a["name"], a["role"].lower()) for a in mine} == {(a["name"], a["role"].lower()) for a in theirs or []}
    if key == "links":
        return {(x["label"], x["url"]) for x in mine} == {(x.get("label"), x.get("url")) for x in theirs or []}
    if key in ("genres", "tags"):
        return {g.lower() for g in mine} == {g.lower() for g in theirs or []}
    if key == "totalBookCount":
        return theirs is not None and int(mine) == int(theirs)
    if key == "numberSort":
        return theirs is not None and abs(float(mine) - float(theirs)) < 1e-9
    return (mine or "") == (theirs or "")


def changes(fields: dict[str, Any], current: dict[str, Any], locks: dict[str, str],
            lock: bool, respect_locks: bool = True, locked_out: Optional[list[str]] = None) -> tuple[dict[str, Any], list[str]]:
    """``(payload, differing)``: what to send, and which fields really differ from what Komga holds.

    Nothing differing and nothing to lock sends nothing, so a second run is a no-op. A field that is the same but not
    locked yet is still sent when ``lock`` is on, so the lock is set once.

    ``respect_locks``: a field that differs and is **already locked in Komga** is left alone (someone locked it there on purpose, or an earlier
    push did and it was changed since): it is added to ``locked_out`` instead of being sent. ``False`` overwrites it (``--overwrite-locked``).
    """
    payload, differing = {}, []
    for key, value in fields.items():
        different = not _same(key, value, current.get(key))
        if different and respect_locks and key in locks and current.get(locks[key]):
            if locked_out is not None:
                locked_out.append(key)
            continue
        unlocked = lock and key in locks and not current.get(locks[key])
        if different:
            differing.append(key)
        if different or unlocked:
            payload[key] = value
            if lock and key in locks:
                payload[locks[key]] = True
    return payload, differing


# --------------------------------------------------------------------------------------------------- scanning
def _related(root: str, collection: str) -> bool:
    """Whether a Komga library folder and the collection folder look like the same place. Komga often sees the folder under another path (a
    container mount), so what is compared is the names, root first: the same path, one inside the other, or the same last folder name."""
    a, b = _parts(root.rstrip("/\\"))[::-1], _parts(collection.rstrip("/\\"))[::-1]
    if not any(a) or not any(b):
        return False
    return a == b or a[:len(b)] == b or b[:len(a)] == a or a[-1] == b[-1]


def libraries_of_files(libraries: list[dict[str, Any]], books: Iterable[dict[str, Any]], paths: Iterable[str]) -> list[dict[str, Any]]:
    """The Komga libraries the collection is in, told by the files themselves. ``paths``: the library's files, relative to the collection. A file
    that is `Series/Nains/T01.cbz` here and `/books/french/Series/Nains/T01.cbz` in Komga says that the collection is `/books/french` over there:
    every library inside that folder (one with no book yet too: the first manga) or around one of those books is of the collection.
    Empty when no file is found in Komga."""
    known: dict[str, list[list[str]]] = {}
    for path in paths:
        parts = _parts(path)
        if len(parts) >= 2 and not path.startswith(("@", "/")):  # in a folder of the collection: a bare name says nothing about where
            known.setdefault(parts[0], []).append(parts)
    votes: Counter = Counter()
    holding: dict[tuple, set[str]] = {}
    for book in books:
        parts = _parts(str(book.get("url") or ""))
        for rel in known.get(parts[0], ()):
            if parts[:len(rel)] == rel:
                there = tuple(parts[len(rel):][::-1])
                votes[there] += 1
                holding.setdefault(there, set()).add(str(book.get("libraryId")))
                break
    if not votes:
        return []
    top = max(votes.values())
    places = [place for place, count in votes.items() if count * 20 >= top]  # (a handful of files that happen to exist elsewhere too is not the collection)
    ids = set().union(*(holding[place] for place in places))

    def inside(library) -> bool:
        root = tuple(_parts(str(library.get("root") or "").rstrip("/\\"))[::-1])
        return any(root[:len(place)] == place for place in places)

    return [lib for lib in libraries if str(lib.get("id")) in ids or inside(lib)]


def libraries_for(client: "Client", settings, wanted=()) -> tuple[list[dict[str, Any]], str]:
    """:func:`libraries_to_scan` with what it needs: the server's libraries and, only when there is a choice to make, its books and our files."""
    libraries = client.libraries()
    if not wanted and len(libraries) > 1:
        paths = []
        try:
            from bdnex.library import Library

            with Library.for_settings(settings, readonly=True) as library:
                paths = library.stored_paths()
        except Exception as err:  # no library file yet, or it can not be read: the folder names are left
            logger.debug("the Komga libraries are picked by name: %s", err)
        if paths:
            try:
                found = libraries_of_files(libraries, client.books(), paths)
            except KomgaError as err:
                logger.debug("the Komga libraries are picked by name: %s", err)
                found = []
            if found:
                return found, ""
    return libraries_to_scan(libraries, str(settings.collection_path), wanted)


def libraries_to_scan(libraries: list[dict[str, Any]], collection: str, wanted=()) -> tuple[list[dict[str, Any]], str]:
    """``(the libraries to scan, why none)``. ``wanted`` (`komga.scan_libraries`, `--library`): names or ids, exactly those. Else the only
    library; else the ones whose folder looks like the collection (only used when :func:`libraries_of_files` found nothing: names mislead, two
    folders called `Comics` are not one place). No match scans nothing and says so. A name that matches nothing is said too, even when the others are found."""
    if wanted:
        names = {w.strip().lower() for w in wanted if w.strip()}
        picked = [lib for lib in libraries if str(lib.get("id", "")).lower() in names or str(lib.get("name", "")).lower() in names]
        known = {str(lib.get("id", "")).lower() for lib in picked} | {str(lib.get("name", "")).lower() for lib in picked}
        missing = sorted(n for n in names if n not in known)
        return picked, (f"no Komga library is named or numbered {', '.join(missing)}" if missing else "")  # (the others are still scanned)
    if len(libraries) == 1:
        return list(libraries), ""
    picked = [lib for lib in libraries if _related(str(lib.get("root") or ""), collection)]
    if picked:
        return picked, ""
    names = ", ".join(str(lib.get("name")) for lib in libraries) or "none"
    return [], (f"none of the Komga libraries ({names}) looks like your collection ({collection}): "
                "name the ones to scan in komga.scan_libraries")


def scan_after(settings, changed: int, command: str, stream=None, session=None) -> int:
    """After a `write` / `move` task (once, not per file): ask Komga to scan. Nothing happens when no file changed, `komga.scan` is off, or
    Komga is not set up. Komga being down, refusing, or not telling which library never makes the task fail: one line says so.
    Returns how many libraries were asked."""
    import sys

    config = settings.komga
    if not changed or not config.scan or not config.url or not (config.api_key or (config.username and config.password)):
        return 0
    stream = stream or sys.stderr
    try:
        client = Client(config, session=session)
        picked, why = libraries_for(client, settings, config.scan_libraries)
        if why:
            print(f"Komga: {why}", file=stream)
        if not picked:
            print("Komga was not scanned.", file=stream)
            return 0
        for library in picked:
            client.scan(str(library["id"]))
    except KomgaError as err:
        print(f"Komga was not scanned: {err}", file=stream)
        return 0
    print(f"Komga: a scan of {', '.join(str(lib.get('name')) for lib in picked)} was asked for after the {command} (it runs in Komga: the new files appear there in a moment).",
          file=stream)
    return len(picked)
