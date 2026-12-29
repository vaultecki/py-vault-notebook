<img src="vaultnotebook/data/logo.svg" alt="" width="96">

# VaultNotebook

[![Tests](https://github.com/vaultecki/py-vault-notebook/actions/workflows/tests.yml/badge.svg)](https://github.com/vaultecki/py-vault-notebook/actions/workflows/tests.yml)

A desktop wiki for your own notes. Think of it as DokuWiki without the server. Pages are plain [AsciiDoc](https://docs.asciidoctor.org/asciidoc/latest/syntax-quick-reference/)
files in a folder of your choice, and every change is versioned with git.
There is no account and no cloud service: to sync between computers, add any
git remote.
The name comes from vaultcity.net, the home of my projects. It does not mean that notes are encrypted: they are plain text files.

![A page in VaultNotebook](vaultnotebook/data/manual/page.png)

## Features

- **Write and read** AsciiDoc pages, with templates for meetings, projects, people and how-tos
- **Rename, move and delete** pages, the links in all other pages are adapted
- **Backlinks**: which pages link to this one?
- **Version history** for every page, including a comparison of versions
- **Sync** through git remotes: pull on start, commit and push on save
- **Search** the current page, or all pages ranked by relevance
- **Graph** of all pages and their links
- **Maintenance page** that lists orphaned files and links to missing pages
- **Images and other files**: drag images into the editor, or upload any file
- **PDF export** of the current page
- **Several projects**, each in its own folder and git repository

![Graph of a project](vaultnotebook/data/manual/graph.png)

## Installation

### Flatpak (Linux)

Download `VaultNotebook-<version>-x86_64.flatpak` from the
[releases](https://github.com/vaultecki/py-vault-notebook/releases)
and install it:

```bash
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user ./VaultNotebook-*.flatpak
```

The package can access your home folder. It can read your SSH keys, but not change
anything in `~/.ssh`. So connect once to a new git server in a terminal, for example
with `ssh -T git@github.com`, to confirm its key.

For a project outside of your home folder, for example on another drive, allow the
folder:

```bash
flatpak override --user --filesystem=/path/to/folder io.github.vaultecki.VaultNotebook
```

Sync over SSH works with your existing keys. Credential helpers for HTTPS are
programs of your system, which the package cannot run.

### From source

You need Python 3.12 or newer and [git](https://git-scm.com/).

```bash
git clone https://github.com/vaultecki/py-vault-notebook.git
cd py-vault-notebook
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install .
vaultnotebook
```

On first start the app asks for a folder for your first project. If it is not a
git repository yet, one is created, together with a start page `index.asciidoc`.

## Usage

The [manual](vaultnotebook/data/manual/manual.adoc) explains everything step by
step. In the app, *Menu › Help* or `F1` opens it. This is the short version:

### Toolbar

| Button | Function |
|---|---|
| ← Back | Previous page, also `Backspace` |
| Search box | Finds text on the current page while you type. `Enter` or *Search* searches all pages |
| Edit Page | Open the current page in the editor, also `Ctrl+E` |
| Menu | Rename, move or delete the page, backlinks, PDF export, graph, maintenance page, commits, projects, git settings and help |

More shortcuts: `Ctrl+F` goes to the search box, `F2` renames or moves the page and `F1`
opens the manual.

The path above the page is clickable. A folder opens its index page, or a list
of its files if it has none.

### Editor

| Button | Function |
|---|---|
| Show Docs | Insert a link to another file of the project |
| Commits | Last 50 commits of the project |
| 📜 | Versions of this page |
| Upload File | Copy a file into the project |
| ℹ️ | AsciiDoc syntax reference |

`Ctrl+S` saves and `Esc` closes the editor.

### Links

Links are relative to the page that contains them:

```asciidoc
link:projects/garden.adoc[Garden]
image:images/plan.png[]
```

If the target of a link does not exist, a path relative to the project folder
works as well. Clicking a link to a missing page offers to create it.

### Sync and conflicts

The app commits every saved page and pushes it to all remotes in the background.
Without a connection your changes stay committed locally and are pushed
later. The status bar always shows the state. Click it to sync now or to see the
reason of a problem.

If the same page was changed on two computers, git cannot always merge the
changes. The app then undoes the pull, so your notes stay as they are, and
reports it. Resolve the conflict with git (`git pull` in the project folder).

## Configuration

Settings are stored in `~/.config/ThaNote/config.json`, on Windows in
`%LOCALAPPDATA%\ThaNote\config.json`. ThaNote is the former name of the app.
The file holds the list of projects and window positions, no notes.

## Troubleshooting

- **Notes are not synced:** click the state in the status bar. It shows the
  message of git, for example about a missing SSH key.
- **A file is missing in the search:** only files known to git are searched.
  Files over 300 KB are only found by name.

## Development

[DEVELOPMENT.md](DEVELOPMENT.md) explains how to run the tests, how the code is organized
and how a release is made. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

### Ideas

- Package for Windows (exe)
- Resolve merge conflicts in the app
- Choose the git branch in the app
- Full-text search index

## License

Copyright 2025-2026 ecki. Licensed under the [Apache License 2.0](LICENSE).

The libraries used have their own licenses, some of them GPL and LGPL. See
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md), especially before you
distribute a packaged version. The app in the Flatpak is distributed under the
[GPL version 3](flatpak/licenses/NOTICE.md).
