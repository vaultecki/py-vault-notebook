# Licenses of the VaultNotebook Flatpak

VaultNotebook is free software. The package comes without any warranty.

The source code of VaultNotebook is licensed under the Apache License 2.0
(`LICENSE`). In this package it is combined with asciidoc-py, which is licensed
under the GPL. This combination is therefore distributed under the terms of the
**GNU General Public License version 3** (`GPL-3.0.txt`).

## Contents of the package

| Component | License | Source code |
|---|---|---|
| VaultNotebook | Apache-2.0 | <https://github.com/vaultecki/py-vault-notebook> |
| asciidoc-py | GPL-2.0-or-later | <https://github.com/asciidoc-py/asciidoc-py> |
| GitPython, gitdb, smmap | BSD-3-Clause | <https://github.com/gitpython-developers> |
| D3 and its modules | ISC, BSD-3-Clause, MIT, Unlicense | <https://github.com/d3/d3> |
| git, a separate program | GPL-2.0-only, parts under other licenses | attached to every release, and <https://www.kernel.org/pub/software/scm/git/> |
| PySide6, Shiboken6 | LGPL-3.0-only (`LGPL-3.0.txt`) | <https://code.qt.io/cgit/pyside/pyside-setup.git/> |
| Qt WebEngine, Qt PDF, Qt WebView | LGPL-3.0-only | <https://code.qt.io/cgit/qt/qtwebengine.git/> |
| Kerberos 5 | MIT and others (`krb5.NOTICE`) | <https://kerberos.org/dist/krb5/> |
| libevent, re2, snappy | BSD-3-Clause | <https://github.com/libevent/libevent>, <https://github.com/google/re2>, <https://github.com/google/snappy> |
| minizip, part of zlib | Zlib (`zlib.LICENSE`) | <https://zlib.net/> |
| pciutils | GPL-2.0-or-later (text: `git.COPYING`) | attached to every release, and <https://mj.ucw.cz/download/linux/pci/> |
| Chromium, part of Qt WebEngine | BSD-3-Clause and [many others](https://doc.qt.io/qt-6/qtwebengine-licensing.html) | part of the source code of Qt WebEngine |

PySide6, Qt WebEngine and the libraries listed after them come unchanged from the base apps
[io.qt.PySide.BaseApp](https://github.com/flathub/io.qt.PySide.BaseApp) and
[io.qt.qtwebengine.BaseApp](https://github.com/flathub/io.qt.qtwebengine.BaseApp),
branch 6.11. These repositories list the exact versions, addresses and patches. Qt itself is part of the KDE runtime, which is not
contained in this package.

The exact version, address and checksum of every other component is in the build
manifest, `flatpak/io.github.vaultecki.VaultNotebook.yaml` in the source code. With
it you can build the package yourself, also with changed versions of the libraries.

## License texts

- `/app/share/licenses/io.github.vaultecki.VaultNotebook`: VaultNotebook, GPL, LGPL, D3, git,
  Kerberos, zlib
- `/app/share/licenses/io.qt.qtwebengine.BaseApp`: Chromium, libevent, re2, snappy
- `/app/lib/python3.*/site-packages/*.dist-info`: Python packages
