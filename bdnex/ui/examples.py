"""Examples shown at the end of every command's ``--help``: what to type, and what it does.

One table, so no command's help is without examples. ``test_examples`` checks that every command named here exists and
that every option an example uses is in that command's ``--help``: an example can not drift from the program.
"""

from __future__ import annotations

EXAMPLES: dict[str, list[tuple[str, str]]] = {
    "init": [
        ("bdnex init", "download the album list that file names are matched against (once; run it again to refresh)"),
        ("bdnex init --from bootstrap.tar.gz", "start from a file someone made with `bdnex export`, or merge a newer one into your library"),
        ("bdnex init --mirror -n", "how many albums and covers are missing from the library, and about how much room they take; fetches nothing"),
        ("bdnex init --mirror --skip-list --limit 500", "fetch the next 500 albums (page, series page and cover), then stop; run it again to go on"),
        ("bdnex init --mirror", "the list, then everything it has and the library lacks (asks first; Ctrl-C stops, the next run goes on)"),
        ("bdnex init --mirror --skip-list --covers-only", "only the covers of the albums already in the library that have none saved"),
        ("bdnex init --mirror --skip-list --no-covers --workers 8", "the pages only, 8 at once (more endpoints are faster, not more polite)"),
    ],
    "import": [
        ("bdnex import --database-only --auto=all ~/comics", "bring a folder in, touching no file and asking nothing"),
        ("bdnex import -n ~/comics", "preview: what would be matched, nothing is recorded"),
        ("bdnex import --skipped --auto=all", "ask again about the files skipped earlier (run `bdnex init` first)"),
        ("bdnex import --fetch --select partial:true", "read the pages of the albums that are only matched so far"),
        ("bdnex import --album 123456 ~/comics/Nains-T01.cbz", "use this album (the number at the end of its page address) for one file"),
        ("bdnex import --album 123456 --keep-both ~/comics/Nains-T01-bis.cbz", "the album already has a file: link this one too, as a spare version"),
        ("bdnex import --match --force ~/comics/Nains-T01.cbz", "choose the album of one file again"),
        ("bdnex import --reparse --select series:nains", "rebuild some albums from the pages already stored (offline)"),
        ("bdnex import --reparse --summaries", "only fill in the series summaries and statuses an older bdnex could not read"),
    ],
    "candidates": [
        ("bdnex candidates --low", "the files whose match is in doubt, with the other albums each could be"),
        ("bdnex candidates --all --limit 3", "every file of the library (a query or --low is needed otherwise)"),
        ("bdnex candidates series:nains --limit 3", "the 3 best albums for each file of one series (any file, in doubt or not)"),
        ("bdnex candidates --low --cover --limit 3 series:saga", "also compare covers (one request per cover not saved yet)"),
        ("bdnex candidates --low --json", "the same as JSON, for a script or an assistant"),
    ],
    "review": [
        ("bdnex review", "the flagged matches one file at a time, both covers side by side"),
        ("bdnex review series:nains", "one at a time, only the files of one series"),
        ("bdnex review --list series:nains", "only list the flagged files of one series"),
        ("bdnex review --list", "only list the flagged files and why; ask nothing"),
        ("bdnex review --auto -n", "preview the rule: how many are confirmed, switched, unlinked; changes nothing"),
        ("bdnex review --ai -n", "how many files the AI of the `ai` section would look at, and about what it costs; nothing is sent"),
        ("bdnex review --ai --dry-run series:nains", "ask it about one series and see what it would link, file by file; no match is changed"),
        ("bdnex review --ai --apply", "do what the dry run said; the AI is not asked again, nothing is paid"),
        ("bdnex review --ai --only none", "only the files that have no album"),
        ("bdnex review --ai", "let it look at them: what it links is cyan, for you to confirm"),
        ("bdnex review --ai --export ai.json", "what it decided on each file and what you made of it since, in one file, to improve its search"),
        ("bdnex review --auto", "settle the doubtful matches by rule (asks once before changing anything)"),
    ],
    "ls": [
        ("bdnex ls series:nains", "the albums of a series"),
        ("bdnex ls --sitemap batman dark victory", "search the whole album list, not only your library (typos forgiven; 20 results)"),
        ("bdnex ls --sitemap --for '/comics/Yoko Tsuno/Yoko Tsuno - Integrale T02.cbr' --json", "the albums a file could be: its name, its folders and its volume, the right volume first"),
        ("bdnex ls author:uderzo year:2010..2015 ^genre:humour", "terms are ANDed; `^` negates; `a..b` is a range"),
        ("bdnex ls complete:true -c", "only count them"),
        ("bdnex ls --unmatched", "files that have no album"),
        ("bdnex ls --missing", "files the library knows that are no longer on disk"),
        ("bdnex ls series:nains --format '$series T$vol $title'", "choose what is printed"),
    ],
    "series": [
        ("bdnex series", "what you have of each series"),
        ("bdnex series --missing", "only the series that lack albums"),
        ("bdnex series nains --missing -l", "the missing albums of one series, with their address"),
        ("bdnex series nains --complete", "say a series is complete (no integrale wanted...): nothing is missing from it any more"),
    ],
    "missing": [
        ("bdnex missing", "the missing volumes of every series, with their address"),
        ("bdnex missing --as list > wanted.txt", "one line each, to print or paste"),
        ("bdnex missing nains --as markdown", "a checklist of one series"),
        ("bdnex missing --new", "what appeared in your series in the last 60 days"),
    ],
    "author": [
        ("bdnex author lepage", "what you have of Emmanuel Lepage, and (once his page was read) every series of his bibliography: complete, missing volumes, or not yours"),
        ("bdnex author 'Lepage, Emmanuel' --read", "read his page on the site first (slow: it reaches the site; kept in the library, so it is read once)"),
        ("bdnex author --id 1234 --refresh", "a person by his number in this library (the People page shows it), and ask the site again"),
        ("bdnex author lepage --all --json", "everything, other languages and documents included, as JSON"),
    ],
    "wish": [
        ("bdnex wish add 245127", "want an album: its page address or its number on the site (the record comes from the album list, offline)"),
        ("bdnex wish", "the wanted albums, with their number"),
        ("bdnex wish fetch", "read their pages and download their covers (slow: it reaches the site)"),
        ("bdnex wish top 09/2026", "the readers' favourites of a month on bdgest.com, and the albums the editors reviewed (the page is kept in the library)"),
        ("bdnex wish top 2026 --origin manga --limit 20 --add", "the 20 best Manga of the year, wished for"),
        ("bdnex wish rm 1234", "not wanted any more"),
    ],
    "stats": [
        ("bdnex stats", "how much the library holds"),
        ("bdnex stats series:nains", "the same for a query"),
        ("bdnex stats --by publisher", "the albums you own by publisher, a bar each"),
        ("bdnex stats --by decade", "a timeline of your albums"),
    ],
    "duplicates": [
        ("bdnex duplicates", "the same book in several files, found by name and size"),
        ("bdnex duplicates --covers", "also compare the first pages (reads every file: slow on a big library)"),
        ("bdnex duplicates --editions", "also the files you chose different editions for (the original and a reprint: two books, left out by default)"),
        ("bdnex duplicates --ai -n", "how many groups the AI of the `ai` section would be asked about, and about what it costs; nothing is sent"),
        ("bdnex duplicates --ai", "ask it which groups are copies of one book; it changes no file"),
        ("bdnex duplicates --ai --apply -n", "what it said: the file to keep of each group, and those for the trash"),
        ("bdnex duplicates --ai --apply", "do it: the best file stays, its copies go to the trash"),
    ],
    "edit": [
        ("bdnex edit series:nains", "change the albums in your editor"),
        ("bdnex edit series:nains --set publisher=Soleil -n", "preview a change to a field, without the editor"),
    ],
    "mark": [
        ("bdnex mark series:nains --set checked=keep", "put your own mark on the files of a query"),
        ("bdnex mark series:nains --remove checked", "take it off"),
        ("bdnex ls --files attr:checked", "find them again"),
    ],
    "reset": [
        ("bdnex reset -n", "preview: what would be deleted (the albums, files and edits; sitemaps and pages are kept)"),
        ("bdnex reset", "empty the library, after copying it to `<library>.before-reset-<date>`"),
    ],
    "backup": [
        ("bdnex backup", "make a copy of the library file now (gzipped, in backups/ beside it)"),
        ("bdnex backup --list", "the copies kept, and when the next one is due"),
        ("bdnex backup --restore bdnex-20261207-013005.sqlite.gz", "put the library back as that copy has it (it asks first)"),
    ],
    "export": [
        ("bdnex export bootstrap.tar.gz", "the album list, the downloaded pages and covers, in one file to give to someone"),
        ("bdnex export bootstrap.tar.gz --no-covers", "the same without the covers: much smaller"),
        ("bdnex export bootstrap.tar.gz -n", "say how many pages and covers would be in it, and write nothing"),
    ],
    "update": [
        ("bdnex update -n", "which files changed since they were read (after another tool changed them)"),
        ("bdnex update --all series:nains", "read every file of a series again, changed or not"),
    ],
    "check": [
        ("bdnex check", "is the library consistent with itself and the disk?"),
        ("bdnex check --only files", "only the files on disk: gone, changed, damaged (the groups: database, files, matches, albums, covers, trash)"),
        ("bdnex check --matches", "also weigh every match against its album's page"),
        ("bdnex check --matches series:nains", "the same, for one series only"),
        ("bdnex check --fix", "remove empty series, dead trash records, gone covers"),
        ("bdnex check --quality", "measure how sharp (dpi) the files already in the library are; new ones are measured on import"),
        ("bdnex check --quality --workers 4 series:nains", "the same, four files at a time, for one series"),
        ("bdnex check --inherit", "new volumes that lack the collection you set by hand on the rest of their series"),
        ("bdnex check --inherit --fix", "ask, series by series, whether to use it"),
        ("bdnex check --editions", "files whose album has several editions (the original and reprints): the one each file's cover looks like"),
        ("bdnex check --editions --fetch series:gunnm", "download the covers of those editions first (it reaches the site), for one series"),
        ("bdnex check --editions --fix", "record the editions the cover is sure of"),
    ],
    "write": [
        ("bdnex write -n", "preview: which files would get a ComicInfo.xml"),
        ("bdnex write series:nains", "write the tags into the files of one series"),
        ("bdnex write --erase-originals", "delete each converted original as soon as its new file is checked, instead of keeping it in the trash (the disk is never doubled)"),
    ],
    "move": [
        ("bdnex move -n", "preview: where each file would go in the collection"),
        ("bdnex move series:nains", "write tags and rename the files into the tree"),
        ("bdnex move --copy series:nains", "copy them in and leave the originals untouched"),
        ("bdnex move --as-is series:nains", "only put the files where the template says: no tags, no conversion, nothing rebuilt"),
    ],
    "repair": [
        ("bdnex repair -n", "preview: which archives are damaged"),
        ("bdnex repair", "rebuild them as clean CBZ files (the damaged one goes to the trash)"),
    ],
    "convert": [
        ("bdnex convert -n", "preview: which PDF files would become CBZ"),
        ("bdnex convert --from cbr", "convert CBR files instead"),
        ("bdnex convert -n", "the preview ends with the disk room the run needs, next to what is free"),
    ],
    "undo": [
        ("bdnex undo", "list the runs of `bdnex move` you can take back"),
        ("bdnex undo last -n", "preview taking back the last one"),
    ],
    "trash": [
        ("bdnex trash", "list the files that were replaced"),
        ("bdnex trash --restore 12", "put one back where it came from"),
        ("bdnex trash --empty --older-than 30 -n", "preview deleting what was trashed more than 30 days ago"),
    ],
    "relocate": [
        ("bdnex relocate /old/comics /new/comics", "your whole folder moved: tell the library"),
        ("bdnex relocate --find -n ~/comics", "files were moved by hand: find them again by their content"),
    ],
    "komga": [
        ("bdnex komga show format:pdf", "what Komga holds for these files, next to the library's values"),
        ("bdnex komga push -n", "preview what would be sent"),
        ("bdnex komga push --fields title", "send only some fields"),
        ("bdnex komga scan", "ask Komga to scan the library that holds your collection (a write or move does it for you)"),
        ("bdnex komga scan --deep --library Comics", "a deep scan of one library, by name"),
    ],
    "serve": [
        ("bdnex serve", "open the library in a browser (read-only), at http://127.0.0.1:8765"),
        ("bdnex serve --allow-changes", "let the page run tasks and change the library"),
    ],
    "config": [
        ("bdnex config", "show the configuration in use (secrets hidden)"),
        ("bdnex config --edit", "open it in your editor"),
        ("bdnex config --update", "add the options your file does not list yet, commented out"),
    ],
    "aliases": [
        ("bdnex aliases", "list the aliases at work: bdnex's own, and yours"),
        ("bdnex aliases --add \"show-unlinked = ls --unmatched  # files that have no album\"", "add one to your configuration file"),
        ("bdnex aliases --rm show-unlinked", "remove it (or switch off one of bdnex's)"),
        ("bdnex aliases --add \"x = ls\" -n", "preview a change"),
    ],
    "completion": [
        ("bdnex completion bash", "print a tab-completion script (also zsh and fish)"),
    ],
}


def text(command: str) -> str:
    """The ``Examples:`` block of a command (empty when it has none)."""
    rows = EXAMPLES.get(command)
    if not rows:
        return ""
    width = min(max(len(line) for line, _ in rows), 62)
    lines = ["", "Examples:"]
    for line, note in rows:
        lines.append(f"  {line:<{width}}  {note}" if len(line) <= width else f"  {line}\n  {'':<{width}}  {note}")
    return "\n".join(lines)
