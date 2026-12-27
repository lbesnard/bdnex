# Testing the AI on a real library

How to measure `bdnex review --ai` on a library that is **in use**, without any risk for it. What is measured, and what each number means, is at the top of
`tools/eval_reviewer.py`.

Three rules make it safe:

1. **The library file is never opened.** The test works on a copy, made from the newest backup bdnex already
   made. Not even to make a fresh backup: an older one is good enough for a test.
2. **Comics and covers are mounted read-only** (`:ro`), so nothing can write to them, whatever the code does.
3. **Everything that is written goes in one test folder**, on its own: the copy, the configuration, the downloads and the results.

Do not run `bdnex` itself on the machine for this, with or without `BDNEX_CONFIG`: a command that misses its configuration opens the real library, and *upgrades* it. Do not
touch the container that is running, its `compose.yaml` or its volumes, and do not use the tag of its image.

## Set up

Run this from a clone of the repository. Fill in the first lines: `docker inspect CONTAINER --format '{{json .Mounts}}'` shows the folders of the running container
(it only reads).

```bash
DATA=$HOME/.local/share/bdnex      # the folder that holds the real library file: only read here
COMICS=/path/to/comics             # the collection, on this machine
COVERS=$DATA/covers                # the saved covers, on this machine
INSIDE=/comics                     # where the running container sees the collection (`collection_path` of its configuration)
TEST=$HOME/bdnex-ai-test           # new, and outside of all of the above and of the repository

mkdir -p "$TEST/home"
ls -t "$DATA"/backups/bdnex-*.sqlite.gz | head -1                     # is it recent enough? `bdnex serve` makes them by itself
gunzip -c "$(ls -t "$DATA"/backups/bdnex-*.sqlite.gz | head -1)" > "$TEST/library.sqlite"
cat > "$TEST/bdnex.yaml" <<YAML
config_version: 2
collection_path: $INSIDE
library: /test/library.sqlite
cover: {dir: /covers}
ai: {provider: openai, open_pages: false}
YAML
docker build -t bdnex:ai-test .
```

No backup there? Look at `backup.folder` in the configuration. Never copy the `.sqlite` file of a running bdnex: a copy of a file in use can be damaged.

Write that configuration by hand as above, do not copy the real one: it holds passwords, the page fetcher, and the paths to write to. If the real one changes the
thresholds of `match:`, add those lines only.

One command runs everything, in a container of its own that is removed after it:

```bash
run() { docker run --rm -it --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" \
  -e HOME=/test/home -e BDNEX_CONFIG=/test/bdnex.yaml -e OPENAI_API_KEY \
  -v "$TEST:/test" -v "$COMICS:$INSIDE:ro" -v "$COVERS:/covers:ro" -v "$PWD/tools:/repo/tools:ro" \
  --entrypoint "$1" bdnex:ai-test "${@:2}"; }

run sh -c 'touch /covers/x; touch "$0/x"; touch /test/x && rm /test/x && echo test folder ok' "$INSIDE"   # both first ones must say "Read-only file system"
run python -c 'from bdnex.config import load_config; from bdnex.library import Library; Library.for_settings(load_config().settings).close()'   # upgrades the copy when it is older
run bdnex stats                                                                                          # it opens, and its numbers are yours
```

From a script or an agent, with no terminal, leave `-it` out of `run`, and add `-y` to the paid steps (`ask`, `red`): they cannot ask there. `--max-cost` still stops them.

Files that came from an import source and are still there have another folder: add it the same way, `:ro`, at the path the running container gives it. A file that is not
found is counted as "could not be read" and left out.

## Run the tests

```bash
run python /repo/tools/eval_reviewer.py prepare /test/try --files 20        # free: a first small try
run python /repo/tools/eval_reviewer.py report /test/try

run python /repo/tools/eval_reviewer.py prepare /test/full                  # free: 300 files; the missing covers are requested with pauses, so up to an hour
run python /repo/tools/eval_reviewer.py report /test/full                   # covers, searches and OCR
run python /repo/tools/eval_reviewer.py ask /test/full --model gpt-6-luna --max-cost 1    # paid: says how much and asks first
run python /repo/tools/eval_reviewer.py report /test/full
```

`ask --no-pictures` sends no first page. The answers are kept: `ask` run again pays only for what is missing. A second model goes in the same folder, beside the first.

### The same red files, run after run

To improve the search, look at files it could not match. This one costs a few cents, and is the one to repeat:

```bash
run python /repo/tools/eval_reviewer.py red /test/red --model gpt-6-luna --max-cost 0.5
```

The first time it takes 20 red files (doubtful, or with no album) of the automatic import's folder (`import.unsorted`; `--import-folder /comics/OTHER` names another) and 20 from
elsewhere, at random, and keeps the list in `red-files.json`: the next runs use the same 40. Each run writes `red-run-N.md`, a table with the name of each file, its old match, the
proposed album with its link, the scores, the other likely albums and what changed since the run before. Nobody confirmed these files, so the owner says which proposals are
right. Nothing is linked.

An answer is kept by the exact words of its question. After a change of the code or of a prompt, build the image again and run the same line: only the questions that
are new are paid for.

Then a dry run of the command itself, on the copy. It asks for real, and changes no match:

```bash
run bdnex review --ai -n series:NAME                 # free: how many files
run bdnex review --ai --dry-run series:NAME          # paid
```

Even on the copy, leave out the runs that link (`--ai` alone, `--apply`): they read pages of the site, and nothing in a copy is worth that.

## The API key

- It is only in the environment: `read -rs OPENAI_API_KEY; export OPENAI_API_KEY` in the terminal that runs the tests. Not in the configuration, a script, or a file of the repository.
- When the key is already in a file (`OPENAI_API_KEY=...`), put `--env-file THAT_FILE` in place of `-e OPENAI_API_KEY` in `run`. Do not print the file or copy it into the test folder.
- `docker run -e OPENAI_API_KEY`, without a value, hands it over without writing it in the command.
- bdnex sends it to the provider in the header of the request and nowhere else: it is taken out of the provider's error messages, and the results hold none.

## The results

`send-me.json` in the folder of the test (and `red-run-N`) holds the report and the answers behind it: names of files (with their folder's name) and of albums, no path, no picture. Those names
say what is in the collection, so the file is never committed, nor put in an issue or a pull request. The tool refuses to work inside the repository.

When it is over: `rm -r "$TEST"` and `docker image rm bdnex:ai-test`.
