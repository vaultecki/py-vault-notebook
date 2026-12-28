# Third-party licenses

The source code of VaultNotebook is licensed under the
[Apache License 2.0](LICENSE). It uses the components below.

## Included in this repository

| Component | License | Text |
|---|---|---|
| [D3](https://d3js.org) 7.8.5 (`vaultnotebook/data/d3.min.js`) | ISC; bundled modules also BSD-3-Clause, MIT and Unlicense | [d3.LICENSE](vaultnotebook/data/d3.LICENSE) |

## Installed with pip

These packages are not part of this repository. `pip` downloads them from PyPI.

| Package | License | Required by |
|---|---|---|
| [asciidoc](https://github.com/asciidoc-py/asciidoc-py) | GPL-2.0-or-later | VaultNotebook |
| [GitPython](https://github.com/gitpython-developers/GitPython) | BSD-3-Clause | VaultNotebook |
| [gitdb](https://github.com/gitpython-developers/gitdb) | BSD-3-Clause | GitPython |
| [smmap](https://github.com/gitpython-developers/smmap) | BSD-3-Clause | gitdb |
| [PySide6, shiboken6](https://doc.qt.io/qtforpython-6/) | LGPL-3.0-only, GPL-2.0-only or GPL-3.0-only | VaultNotebook |

PySide6 contains Qt, and Qt WebEngine contains Chromium. Both include further
components under their own licenses, see
[Licenses used in Qt](https://doc.qt.io/qt-6/licenses-used-in-qt.html) and
[Qt WebEngine licensing](https://doc.qt.io/qt-6/qtwebengine-licensing.html).

The app also runs [git](https://git-scm.com/) (GPL-2.0-only) as a separate
program. Only the Flatpak contains it.

## The Flatpak package

The Flatpak contains VaultNotebook, git and the Python packages listed above. It
uses PySide6 and Qt from
[io.qt.PySide.BaseApp](https://github.com/flathub/io.qt.PySide.BaseApp) and the KDE
runtime. The package as a whole is distributed under the terms of the GPL version 3.
The license texts are in `/app/share/licenses` inside the package. The
[manifest](flatpak/io.github.vaultecki.VaultNotebook.yaml) lists the exact source of
every component.

## Distributing a packaged version

This is a summary, not legal advice.

- A package such as an AppImage or exe that contains `asciidoc` has to be
  distributed as a whole under the terms of the **GPL version 3**. Version 2 is
  not an option, because it is not compatible with the Apache License 2.0. The
  source code of this repository stays under the Apache License 2.0.
- The package has to include the license texts of all components, and the
  corresponding source code has to be available.
- The Qt libraries have to stay replaceable (LGPL).
