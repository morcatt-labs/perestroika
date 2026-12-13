#!/usr/bin/env python3
"""Builds dist/Perestroika-<version>.spk. Needs Pillow only to draw the icon."""
import io
import json
import sys
import tarfile
import time
from pathlib import Path

from PIL import Image

VERSION = "1.0.0-0001"
# Until 1.0.0 is final: "Beta" in Package Center, in the DSM menu and in the app.
BETA = True
NAME = "Perestroika Beta" if BETA else "Perestroika"
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
ICON_SIZES = (16, 24, 32, 48, 64, 72, 256)
NOOP_SCRIPTS = ("preinst", "postinst", "preuninst", "postuninst", "preupgrade", "postupgrade")
NOOP = b"#!/bin/sh\nexit 0\n"
NAMESPACE = "labs.morcatt.perestroika"
INFO = {
    "package": "Perestroika",
    "version": VERSION,
    "os_min_ver": "7.0-40000",
    "displayname": NAME,
    "description": "A docker-compose.yml for every container on your NAS, even the ones you made in Container Manager's window. Pick containers, preview the files, download them or save them in a folder on the NAS. Passwords and keys can go to a separate .env file, folders can be written relative to the file, and notes say what to do first on another NAS. It only reads: your containers aren't changed.",
    "description_rum": "Un docker-compose.yml pentru fiecare container de pe NAS, chiar și pentru cele făcute din fereastra Container Manager. Alegi containerele, vezi fișierele, le descarci sau le salvezi într-un folder de pe NAS. Parolele și cheile pot merge într-un fișier .env separat, folderele se pot scrie relativ la fișier, iar notele spun ce trebuie făcut întâi pe alt NAS. Doar citește: containerele nu sunt schimbate.",
    "arch": "noarch",
    "maintainer": "Morcatt Labs",
    "maintainer_url": "https://github.com/morcatt-labs/perestroika",
    "support_url": "https://github.com/morcatt-labs/perestroika/issues",
    "thirdparty": "yes",
    "dsmuidir": "ui",
    "dsmappname": NAMESPACE + ".Instance",
    "install_dep_packages": "",
    "beta": "yes" if BETA else "no",
}


def draw_icon(size):
    """src/icon.png (a postage stamp: hard hat on stacked containers), scaled down with DSM's margin around it."""
    stamp = Image.open(ROOT / "src" / "icon.png").convert("RGBA")
    inner = size if size < 24 else round(size * 0.9)
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    image.alpha_composite(stamp.resize((inner, inner), Image.LANCZOS), ((size - inner) // 2, (size - inner) // 2))
    return image


def png(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def dsm_config():
    """DSM's list of apps for this package: one window, for administrators."""
    icon = "images/perestroika_{0}.png"
    app_class, window_class = NAMESPACE + ".Instance", NAMESPACE + ".AppWindow"
    # DSM loads perestroika.js with ?v=<version>; without it browsers keep the old code after an upgrade.
    return {
        "perestroika.js": {
            app_class: {"type": "app", "version": VERSION, "title": NAME, "desc": "A docker-compose.yml for every container",
                        "icon": icon, "allUsers": False, "allowMultiInstance": False, "appWindow": window_class, "depend": [window_class]},
            window_class: {"type": "lib", "version": VERSION, "title": NAME, "icon": icon},
        }
    }


def add_bytes(tar, name, data, mode=0o644):
    info = tarfile.TarInfo(name)
    # A real date, so browsers see that a file changed after an upgrade.
    info.size, info.mode, info.mtime = len(data), mode, int(time.time())
    tar.addfile(info, io.BytesIO(data))


def build_package_tgz():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path in sorted((SRC / "package").rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                relative = path.relative_to(SRC / "package").as_posix()
                data = path.read_bytes().replace(b"__VERSION__", VERSION.encode("ascii")).replace(b"__BETA__", b"true" if BETA else b"false")
                add_bytes(tar, relative, data, 0o755 if path.suffix == ".cgi" else 0o644)
        add_bytes(tar, "lib/version", VERSION.encode("ascii"))
        add_bytes(tar, "ui/config", json.dumps(dsm_config(), indent=2).encode("utf-8"))
        for size in ICON_SIZES:
            add_bytes(tar, "ui/images/perestroika_%d.png" % size, png(draw_icon(size)))
    return buffer.getvalue()


def build(folder=None):
    info = "".join('%s="%s"\n' % (key, value) for key, value in INFO.items()).encode("utf-8")
    out = Path(folder or ROOT / "dist") / ("Perestroika-%s.spk" % VERSION)
    out.parent.mkdir(exist_ok=True)
    with tarfile.open(out, "w") as spk:
        add_bytes(spk, "INFO", info)
        add_bytes(spk, "package.tgz", build_package_tgz())
        for name in NOOP_SCRIPTS:
            add_bytes(spk, "scripts/" + name, NOOP, 0o755)
        add_bytes(spk, "scripts/start-stop-status", (SRC / "scripts" / "start-stop-status").read_bytes(), 0o755)
        add_bytes(spk, "conf/privilege", (SRC / "conf" / "privilege").read_bytes())
        # No LICENSE inside the .spk: DSM would stop every install and update to have it accepted.
        # The GPL stays in the repository; it asks nothing of the people who install.
        add_bytes(spk, "PACKAGE_ICON.PNG", png(draw_icon(64)))
        add_bytes(spk, "PACKAGE_ICON_256.PNG", png(draw_icon(256)))
    return out


if __name__ == "__main__":
    sys.stdout.write("%s\n" % build())
