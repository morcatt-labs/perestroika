#!/usr/bin/env python3
"""Local UI preview: the real perestroika_core API, with DSM simulated from fixtures.py.

http://localhost:8767/index.html. /dev/docker/<running|stopped|missing|changed> and /dev/auth/<ok|session|not_admin> switch DSM's state;
/dev/many/<n> repeats every model container n times.
Files saved "on the NAS" stay in memory; /dev/files lists them.
"""
import atexit
import copy
import email.parser
import email.policy
import http.server
import json
import os
import shutil
import signal
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src" / "package" / "lib"))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import build_spk
import fixtures
import perestroika_core as core

WORK = Path(tempfile.mkdtemp(prefix="perestroika-dev-"))
atexit.register(shutil.rmtree, WORK, True)
# Stopping the server (Ctrl+C or a kill) still removes the temporary folder.
signal.signal(signal.SIGTERM, lambda *args: sys.exit(0))
UI = WORK / "target" / "ui"
shutil.copytree(ROOT / "src" / "package" / "ui", UI)
for path in [*UI.glob("*.js"), *UI.glob("*.html"), *UI.glob("*.css")]:
    path.write_text(path.read_text(encoding="utf-8").replace("__VERSION__", build_spk.VERSION).replace("__BETA__", "true" if build_spk.BETA else "false"), encoding="utf-8")
(UI / "images").mkdir()
for size in build_spk.ICON_SIZES:
    (UI / "images" / ("perestroika_%d.png" % size)).write_bytes(build_spk.png(build_spk.draw_icon(size)))
(WORK / "target" / "lib").mkdir()
(WORK / "target" / "lib" / "version").write_text(build_spk.VERSION)
PATHS = core.Paths(str(WORK / "target"), str(WORK / "var"))
DOCKER = os.environ.get("DOCKER", "running")
AUTH = "ok"
CONTAINERS = fixtures.containers()
FOLDERS = {"/docker", "/docker/stacks", "/docker/stacks/paperless", "/docker/jellyfin", "/media"}
FILES = dict(fixtures.STACK_FILES)
FILE_EXISTS = 414


def folder_rows(path, kind="dir"):
    rows = []
    if kind in ("dir", "all"):
        rows += [{"name": os.path.basename(item), "path": item, "isdir": True} for item in sorted(FOLDERS) if os.path.dirname(item) == path]
    if kind in ("file", "all"):
        rows += [{"name": os.path.basename(item), "path": item, "isdir": False} for item in sorted(FILES) if os.path.dirname(item) == path]
    return rows


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(UI), **kwargs)

    def log_message(self, *args):
        pass

    def send_json(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        global DOCKER, AUTH, CONTAINERS
        url = urllib.parse.urlsplit(self.path)
        if url.path.startswith("/dev/"):
            parts = url.path.split("/")
            if parts[2] == "docker":
                DOCKER = parts[3]
            elif parts[2] == "auth":
                AUTH = parts[3]
            elif parts[2] == "many":
                # /dev/many/<n>: n copies of every model container, to see how a long list behaves.
                CONTAINERS = [dict(copy.deepcopy(item), name="%s-%02d" % (item["name"], n)) for n in range(1, int(parts[3]) + 1) for item in fixtures.containers()]
                for item in CONTAINERS:
                    item["profile"]["name"] = item["name"]
                    item["details"]["Name"] = "/" + item["name"]
            elif parts[2] == "files":
                return self.send_json({path: len(text) for path, text in sorted(FILES.items())})
            return self.send_json({"ok": True})
        if url.path.startswith("/webman/login.cgi"):
            return self.send_json({"SynoToken": "dev"})
        if url.path == "/webapi/entry.cgi":
            query = dict(urllib.parse.parse_qsl(url.query))
            if query.get("api") == "SYNO.FileStation.Download":
                path = json.loads(query.get("path", "[]"))[0]
                if path not in FILES:
                    return self.send_json({"success": False, "error": {"code": 408}})
                data = FILES[path].encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                return self.wfile.write(data)
        return super().do_GET()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/webapi/entry.cgi" and "SYNO.FileStation.Upload" in url.query:
            return self.upload(body)
        if url.path.startswith("/webapi/"):
            return self.send_json(self.webapi(dict(urllib.parse.parse_qsl(body.decode()))))
        if AUTH != "ok":
            return self.send_json({"success": False, "error": AUTH})
        request = json.loads(body)
        try:
            return self.send_json({"success": True, "data": core.handle(PATHS, request["action"], request)})
        except core.ApiError as error:
            return self.send_json({"success": False, "error": str(error)})

    def webapi(self, form):
        api, method = form.get("api"), form.get("method")
        ok = lambda data: {"success": True, "data": data}
        if api == "SYNO.Core.Package":
            packages = [] if DOCKER == "missing" else [{"id": "ContainerManager", "additional": {"status": "running" if DOCKER == "changed" else DOCKER}}]
            return ok({"packages": packages})
        if api == "SYNO.Core.System":
            return ok({"firmware_ver": "DSM 7.4.1-90080", "model": "DS000+"})
        if api.startswith("SYNO.Docker.") and DOCKER != "running":
            return {"success": False, "error": {"code": 102}}
        if api == "SYNO.Docker.Container" and method == "list":
            items = [fixtures.list_item(item) for item in CONTAINERS]
            return ok({"containers": items[: int(form.get("limit", -1))] if form.get("limit") not in (None, "-1") else items, "total": len(items)})
        if api == "SYNO.Docker.Container" and method == "get":
            found = next((item for item in CONTAINERS if item["name"] == form.get("name")), None)
            return ok({"profile": found["profile"], "details": found["details"]}) if found else {"success": False, "error": {"code": 114}}
        if api == "SYNO.Docker.Network":
            return ok({"network": fixtures.NETWORKS})
        if api == "SYNO.Docker.Image":
            image = fixtures.IMAGES.get(form.get("image"))
            return ok(dict(image, image=form.get("image"))) if image else {"success": False, "error": {"code": 114}}
        if api == "SYNO.FileStation.List" and method == "list_share":
            return ok({"shares": folder_rows("/")})
        if api == "SYNO.FileStation.List":
            if form.get("folder_path") not in FOLDERS:
                return {"success": False, "error": {"code": 408}}
            return ok({"files": folder_rows(form.get("folder_path"), form.get("filetype", "all"))})
        return ok({})

    def upload(self, body):
        message = email.parser.BytesParser(policy=email.policy.default).parsebytes(
            b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
        fields, name, data = {}, None, b""
        for part in message.iter_parts():
            if part.get_filename():
                name, data = part.get_filename(), part.get_payload(decode=True)
            else:
                fields[part.get_param("name", header="content-disposition")] = part.get_content().strip()
        folder = fields.get("path", "")
        path = folder + "/" + name
        # Like DSM: "true" replaces, "false" skips quietly, and without it an existing file is error 414.
        if path in FILES and fields.get("overwrite") == "false":
            return self.send_json({"success": True, "data": {}})
        if path in FILES and fields.get("overwrite") != "true":
            return self.send_json({"success": False, "error": {"code": FILE_EXISTS}})
        time.sleep(0.25)
        while folder and folder != "/":
            FOLDERS.add(folder)
            folder = os.path.dirname(folder)
        FILES[path] = data.decode("utf-8")
        return self.send_json({"success": True, "data": {}})


if __name__ == "__main__":
    print("http://localhost:8767/index.html", flush=True)
    # The page reads containers six at a time; the default queue of 5 would drop some of them.
    http.server.ThreadingHTTPServer.request_queue_size = 64
    http.server.ThreadingHTTPServer(("127.0.0.1", 8767), Handler).serve_forever()
