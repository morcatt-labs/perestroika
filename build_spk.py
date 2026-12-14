#!/usr/bin/env python3
"""Builds dist/Perestroika-<version>.spk. Needs Pillow only to draw the icon."""
import io
import json
import sys
import tarfile
import time
from pathlib import Path

from PIL import Image

VERSION = "1.0.0-0008"
# Until 1.0.0 is final: "Beta" in Package Center, in the DSM menu and in the app.
BETA = False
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
    "os_min_ver": "7.2-64561",
    "displayname": NAME,
    "description": "Perestroika writes a docker-compose.yml for any container on your NAS, including the ones created in Container Manager. It only reads, so your containers stay as they are.",
    "description_rum": "Perestroika scrie un docker-compose.yml pentru orice container de pe NAS, inclusiv pentru cele create în Container Manager. Doar citește, așa că containerele rămân neschimbate.",
    "description_chs": "Perestroika 可为 NAS 上的任何容器生成 docker-compose.yml，包括在 Container Manager 中创建的容器。它只读取信息，因此您的容器保持原样。",
    "description_cht": "Perestroika 可為 NAS 上的任何容器產生 docker-compose.yml，包括在 Container Manager 中建立的容器。它只會讀取資訊，因此您的容器會維持原樣。",
    "description_csy": "Perestroika vytvoří soubor docker-compose.yml pro libovolný kontejner na vašem NAS, včetně těch vytvořených v Container Manageru. Pouze čte, takže vaše kontejnery zůstanou beze změny.",
    "description_dan": "Perestroika skriver en docker-compose.yml til enhver container på din NAS, også dem, der er oprettet i Container Manager. Den læser kun, så dine containere forbliver, som de er.",
    "description_fre": "Perestroika crée un docker-compose.yml pour chaque conteneur de votre NAS, y compris ceux créés dans Container Manager. Il se contente de lire, vos conteneurs restent donc tels quels.",
    "description_ger": "Perestroika schreibt eine docker-compose.yml für jeden Container auf deinem NAS, auch für die in Container Manager erstellten. Es liest nur, deine Container bleiben also unverändert.",
    "description_hun": "A Perestroika docker-compose.yml fájlt készít a NAS bármelyik konténeréhez, a Container Managerben létrehozottakhoz is. Csak olvas, így a konténereid változatlanok maradnak.",
    "description_ita": "Perestroika scrive un docker-compose.yml per ogni container del tuo NAS, compresi quelli creati in Container Manager. Legge soltanto, quindi i tuoi container restano come sono.",
    "description_jpn": "Perestroika は、NAS 上のあらゆるコンテナの docker-compose.yml を作成します。Container Manager で作成したコンテナも対象です。読み取りのみを行うため、コンテナはそのまま変わりません。",
    "description_krn": "Perestroika는 Container Manager에서 만든 컨테이너를 포함해 NAS의 모든 컨테이너에 대한 docker-compose.yml을 만듭니다. 읽기만 하므로 컨테이너는 그대로 유지됩니다.",
    "description_nld": "Perestroika schrijft een docker-compose.yml voor elke container op je NAS, ook voor de containers die in Container Manager zijn gemaakt. Het leest alleen, dus je containers blijven zoals ze zijn.",
    "description_nor": "Perestroika skriver en docker-compose.yml for hvilken som helst container på NAS-en din, også dem som er opprettet i Container Manager. Den bare leser, så containerne dine forblir som de er.",
    "description_plk": "Perestroika tworzy plik docker-compose.yml dla dowolnego kontenera na Twoim serwerze NAS, także dla tych utworzonych w Container Manager. Tylko odczytuje dane, więc Twoje kontenery pozostają bez zmian.",
    "description_ptb": "O Perestroika gera um docker-compose.yml para qualquer contêiner do seu NAS, incluindo os criados no Container Manager. Ele só lê, então seus contêineres continuam como estão.",
    "description_ptg": "O Perestroika gera um docker-compose.yml para qualquer contentor do seu NAS, incluindo os criados no Container Manager. Apenas lê, por isso os seus contentores ficam como estão.",
    "description_rus": "Perestroika создаёт docker-compose.yml для любого контейнера на вашем NAS, в том числе для созданных в Container Manager. Она только читает данные, поэтому ваши контейнеры остаются без изменений.",
    "description_spn": "Perestroika escribe un docker-compose.yml para cualquier contenedor de tu NAS, incluidos los creados en Container Manager. Solo lee, así que tus contenedores se quedan como están.",
    "description_sve": "Perestroika skriver en docker-compose.yml för varje behållare på din NAS, även de som har skapats i Container Manager. Det läser bara, så dina behållare förblir som de är.",
    "description_tha": "Perestroika สร้างไฟล์ docker-compose.yml ให้กับทุกคอนเทนเนอร์บน NAS ของคุณ รวมถึงคอนเทนเนอร์ที่สร้างใน Container Manager โดยจะอ่านข้อมูลเท่านั้น คอนเทนเนอร์ของคุณจึงไม่เปลี่ยนแปลง",
    "description_trk": "Perestroika, Container Manager'da oluşturulanlar dahil NAS'ınızdaki her kapsayıcı için bir docker-compose.yml yazar. Yalnızca okuma yapar, bu yüzden kapsayıcılarınız olduğu gibi kalır.",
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
