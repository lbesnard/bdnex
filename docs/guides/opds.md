# Read on a tablet (OPDS)

`bdnex serve` has a catalogue for reading apps at `/opds`. Add it once to the app, and you can browse your comics from the tablet
and download the ones you want to read, or read them page by page without downloading if the app can. It is read-only.

The address is the one you open bdnex at, with `/opds` at the end, for example `http://192.168.1.20:8787/opds`. User name and password
are the ones of the bdnex login (`api.username` / `api.password`). Better, make an [API key](api.md#api-keys) for the tablet on the Settings page
(*Reading app*: only the **OPDS** box) and type it as the password, with any user name: it opens the catalogue and nothing else, and you can revoke it if the tablet is lost.

## KOReader

1. Open the search menu (the magnifying glass), then **OPDS catalog**.
2. Press **+**, give it a name, the address above, your user name and password.
3. Open it, pick an album, press the download button.

## Panels (iPad, iPhone)

Add a new connection of type **OPDS**, with the same address, user name and password.

## What is in it

- **Recently added**, **Series** (in volume order), **One-shots**, **Authors**
- **Categories**, if you gave your albums one
- **Folders**: your collection folder by folder, as on the disk
- Search, by series, title, author or file name

## Reading without downloading

An app that knows *page streaming* (OPDS-PSE) can open an album at once: it asks for one page at a time, at the width of its screen. A page that is
already that small is sent as it is in the file; a bigger one is made smaller, and a page of a PDF is drawn at that width. Files whose number of pages is not
known can only be downloaded.

Spare versions of an album are only in Folders. Files are sent as they are on the disk, nothing is converted: a CBR or a PDF needs an
app that reads CBR or PDF.

The tablet has to be able to reach the server: at home on the same network, or from outside the same way you reach the web page. If
`api.allowed_hosts` is set, the name the tablet uses has to be in it.
