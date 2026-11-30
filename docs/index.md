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

The usual way in: `bdnex init` once, `bdnex import --match --auto=all ~/comics` to link what matches well, then `bdnex`
(a screen: look, fix, confirm), then `bdnex write` or `bdnex move`. [The workflow](guides/workflow.md) walks through it, and [How do I…?](guides/cookbook.md) lists the common
tasks. [Features by tool](guides/features.md) says what the command line, the review screen (`bdnex`) and the web page (`bdnex serve`) can each do. To install: [Install](guides/install.md) or [Docker](guides/docker.md).

```{toctree}
:maxdepth: 2
:caption: Install

guides/install
guides/docker
```

```{toctree}
:maxdepth: 2
:caption: User guide

guides/workflow
guides/features
guides/concepts
guides/webapp
guides/safe-workflows
guides/cookbook
guides/importing
guides/checking-matches
guides/versions
guides/queries
guides/writing
guides/maintaining
guides/komga
guides/comicvine
guides/api
guides/configuration
```

bdnex is free software under the GNU Affero General Public License, version 3 or later (see `LICENSE` in the repository).

```{toctree}
:maxdepth: 2
:caption: Reference

reference/commands
reference/options
reference/import
changelog
roadmap
dev/plugins
dev/library
```
