# bdnex

**bdnex** tags and organises your French comics (*bandes dessinées*). It looks
albums up on [Bédéthèque](https://www.bedetheque.com), keeps everything in a
searchable library database and writes standard `ComicInfo.xml` metadata that
readers such as [Komga](https://komga.org/) understand.

It is inspired by [beets](https://beets.io), the music library manager.

```{warning}
bdnex is under active development (pre-1.0). The commands, the configuration file and the library database
change often, **with breaking changes at any time**. Back up your library database before upgrading, and pin
the version you use. See the [roadmap](roadmap.md) for what exists and what is planned.
```

## The short way in

New here? The [Quick start](guides/quickstart.md) takes you from an empty library to tagged files, in the web page or in a terminal.
[The workflow](guides/workflow.md) explains each step, [How do I…?](guides/cookbook.md) answers the common tasks, and
[Features by tool](guides/features.md) says what the command line and the web page can each do.

```{toctree}
:maxdepth: 1
:caption: Get started

guides/install
guides/docker
guides/quickstart
guides/workflow
guides/concepts
```

```{toctree}
:maxdepth: 1
:caption: Use it

guides/webapp
guides/features
guides/cookbook
guides/safe-workflows
```

```{toctree}
:maxdepth: 1
:caption: Import and check

guides/importing
guides/checking-matches
guides/versions
guides/queries
```

```{toctree}
:maxdepth: 1
:caption: Write, maintain, connect

guides/writing
guides/maintaining
guides/komga
guides/opds
guides/comicvine
guides/api
```

```{toctree}
:maxdepth: 1
:caption: Reference

guides/configuration
reference/commands
reference/options
reference/import
changelog
roadmap
dev/first-plugin
dev/plugins
dev/library
dev/ai-tests
```

bdnex is free software under the GNU Affero General Public License, version 3 or later (see `LICENSE` in the repository).
