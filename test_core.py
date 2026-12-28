import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src" / "package" / "lib"))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import build_spk
import fixtures
import perestroika_core as core

try:
    import yaml
except ImportError:
    yaml = None


def by_name(*wanted):
    items = {item["name"]: item for item in fixtures.containers()}
    return [items[name] for name in wanted]


# The page sends every container's ID → name, not only the selected ones.
NAMES = {item["id"]: item["name"] for item in fixtures.CONTAINERS}


def export(*wanted, **options):
    payload = {"containers": by_name(*wanted), "images": fixtures.IMAGES, "networks": fixtures.NETWORKS, "names": NAMES, "date": "2026-12-13", "version": "test",
               "options": dict({"hide_secrets": True}, **options)}
    return core.compose(payload)["files"]


def parsed(file):
    if yaml is None:
        raise unittest.SkipTest("PyYAML isn't installed here")
    return yaml.safe_load(file["compose"])


class ComposeTest(unittest.TestCase):
    """Each container's settings come out as compose; what came from the image or DSM itself stays out."""

    def test_window_made_container(self):
        service = parsed(export("jellyfin")[0])["services"]["jellyfin"]
        self.assertEqual(service["image"], "jellyfin/jellyfin:10.10.3")
        self.assertEqual(service["container_name"], "jellyfin")
        self.assertEqual(service["hostname"], "jellyfin")
        self.assertIs(service["tty"], True)
        self.assertIs(service["stdin_open"], True)
        self.assertEqual(service["restart"], "always")
        self.assertEqual(service["ports"], ["7359:7359/udp", "8096:8096"])
        self.assertEqual(service["volumes"], ["/volume1/docker/jellyfin/config:/config", "/volume2/media:/media:ro"])
        self.assertEqual(service["devices"], ["/dev/dri:/dev/dri"])
        self.assertEqual((service["mem_limit"], service["cpu_shares"]), ("2g", 50))
        # The image's PATH and entrypoint, DSM's doubled swap, its log driver and the default working dir aren't exported.
        self.assertNotIn("PATH=", " ".join(service["environment"]))
        for key in ("entrypoint", "memswap_limit", "logging", "working_dir", "command"):
            self.assertNotIn(key, service)
        self.assertEqual(service["network_mode"], "bridge")

    def test_secrets_go_to_env(self):
        file = export("paperless")[0]
        service = parsed(file)["services"]["paperless"]
        env = service["environment"]
        self.assertIn("PAPERLESS_DBPASS=${PAPERLESS_DBPASS}", env)
        self.assertIn("PAPERLESS_SECRET_KEY=${PAPERLESS_SECRET_KEY}", env)
        # A password inside an address counts too.
        self.assertIn("PAPERLESS_REDIS=${PAPERLESS_REDIS}", env)
        self.assertIn("PAPERLESS_URL=https://docs.example.com", env)
        self.assertNotIn("correct-horse", file["compose"])
        self.assertIn("PAPERLESS_DBPASS=\n", file["env"])
        self.assertEqual({item["name"] for item in file["secrets"]}, {"PAPERLESS_DBPASS", "PAPERLESS_SECRET_KEY", "PAPERLESS_REDIS"})

    def test_secret_values_only_when_asked(self):
        file = export("paperless", include_values=True)[0]
        self.assertIn("PAPERLESS_DBPASS=correct-horse", file["env"])
        self.assertIn("PAPERLESS_SECRET_KEY='s3cr3t$value'", file["env"])
        shown = export("paperless", hide_secrets=False)[0]
        self.assertEqual(shown["env"], "")
        # A literal $ is doubled so compose doesn't read it as a variable.
        self.assertIn("PAPERLESS_SECRET_KEY=s3cr3t$$value", shown["compose"])
        self.assertIn("PAPERLESS_SECRET_KEY=s3cr3t$value", parsed(shown)["services"]["paperless"]["environment"][2].replace("$$", "$"))

    def test_dollar_is_escaped_everywhere(self):
        service = parsed(export("homeassistant")[0])["services"]["homeassistant"]
        self.assertIn("GREETING=costs $$5", service["environment"])

    def test_secret_in_command(self):
        file = export("paperless-redis")[0]
        command = parsed(file)["services"]["paperless-redis"]["command"]
        self.assertEqual(command, ["redis-server", "--requirepass", "${REQUIREPASS}", "--save", "60", "1"])
        self.assertNotIn("redispass", file["compose"])

    def test_secret_label(self):
        file = export("watchtower")[0]
        labels = parsed(file)["services"]["watchtower"]["labels"]
        self.assertEqual(labels["traefik.http.middlewares.auth.basicauth.users"], "${TRAEFIK_HTTP_MIDDLEWARES_AUTH_BASICAUTH_USERS}")
        # Labels from the image or compose itself are left out.
        self.assertEqual(set(labels), {"traefik.http.middlewares.auth.basicauth.users", "com.centurylinklabs.watchtower.enable"})
        self.assertIn("/var/run/docker.sock", file["compose"].split("services:")[0])

    def test_project_network_by_id_and_fixed_address(self):
        files = {file["name"]: file for file in export("paperless", "paperless-db")}
        web = parsed(files["paperless"])
        self.assertEqual(web["networks"], {"home_net": {"name": "home_net", "external": True}})
        self.assertEqual(web["services"]["paperless"]["ports"], ["10.19.88.1:8010:8000"])
        self.assertIn("docker network create home_net", files["paperless"]["compose"])
        db = parsed(files["paperless-db"])["services"]["paperless-db"]
        self.assertEqual(db["networks"]["home_net"], {"ipv4_address": "172.20.0.5", "aliases": ["db"]})
        self.assertEqual(db["shm_size"], "256m")
        # A named volume is kept and declared; the unnamed one is only noted.
        self.assertEqual(db["volumes"], ["pgdata:/var/lib/postgresql/data"])
        self.assertIn("/var/run/postgresql", files["paperless-db"]["compose"].split("services:")[0])
        self.assertIn("compose project paperless", files["paperless-db"]["compose"])

    def test_shared_network_names_the_container(self):
        alone = parsed(export("qbittorrent")[0])["services"]["qbittorrent"]
        self.assertEqual(alone["network_mode"], "container:gluetun")
        self.assertEqual(alone["restart"], "on-failure:3")
        self.assertEqual(alone["environment"], ["PUID=1026", "PGID=100"])
        together = parsed(export("gluetun", "qbittorrent", combined=True)[0])["services"]
        self.assertEqual(together["qbittorrent"]["network_mode"], "service:gluetun")
        self.assertEqual(together["gluetun"]["cap_add"], ["NET_ADMIN"])
        self.assertEqual(together["gluetun"]["sysctls"], {"net.ipv6.conf.all.disable_ipv6": "1"})

    def test_one_file_defines_the_network(self):
        files = export("paperless", "paperless-db", "paperless-redis", combined=True, include_values=True)
        self.assertEqual(len(files), 1)
        document = parsed(files[0])
        self.assertEqual(set(document["services"]), {"paperless", "paperless-db", "paperless-redis"})
        self.assertEqual(document["networks"]["home_net"]["ipam"]["config"], [{"subnet": "172.20.0.0/16", "gateway": "172.20.0.1"}])
        self.assertNotIn("external", document["networks"]["home_net"])
        # Each container's secrets get their own name, without doubling the prefix.
        self.assertIn("PAPERLESS_DBPASS=correct-horse", files[0]["env"])
        self.assertIn("PAPERLESS_DB_POSTGRES_PASSWORD=correct-horse", files[0]["env"])
        self.assertIn("PAPERLESS_REDIS_REQUIREPASS=redispass", files[0]["env"])

    def test_relative_paths(self):
        service = parsed(export("jellyfin", relative=True, folder="/docker")[0])["services"]["jellyfin"]
        self.assertEqual(service["volumes"], ["./config:/config", "/volume2/media:/media:ro"])
        together = parsed(export("paperless", "paperless-db", combined=True, relative=True, folder="/docker/stacks/paperless")[0])
        self.assertEqual(together["services"]["paperless"]["volumes"], ["./data:/usr/src/paperless/data", "./media:/usr/src/paperless/media"])

    def test_host_network_privileged_and_unnamed_image(self):
        service = parsed(export("homeassistant")[0])["services"]["homeassistant"]
        self.assertEqual(service["network_mode"], "host")
        self.assertNotIn("hostname", service)
        self.assertIs(service["privileged"], True)
        self.assertEqual(service["tmpfs"], ["/tmp:size=64m"])
        file = export("my-script")[0]
        self.assertIn("has no name", file["compose"].split("services:")[0])
        self.assertEqual(parsed(file)["services"]["my-script"]["working_dir"], "/app")

    def test_without_image_details(self):
        payload = {"containers": by_name("jellyfin"), "images": {}, "networks": [], "options": {}}
        file = core.compose(payload)["files"][0]
        service = parsed(file)["services"]["jellyfin"]
        self.assertEqual(service["entrypoint"], ["/jellyfin/jellyfin"])
        self.assertNotIn("PATH=" + fixtures.PATH, service["environment"])
        self.assertIn("couldn't be read", file["compose"])

    def test_notes_follow_the_page_language(self):
        payload = {"containers": by_name("paperless"), "images": fixtures.IMAGES, "networks": fixtures.NETWORKS, "options": {},
                   "texts": {"note.network_external": "Creează întâi rețeaua {name}", "header": "Din {what}"}}
        text = core.compose(payload)["files"][0]["compose"]
        self.assertTrue(text.startswith("# Din paperless\n"))
        self.assertIn("# Creează întâi rețeaua home_net", text)

    def test_every_fixture_is_valid_yaml_and_compose(self):
        files = export(*[item["name"] for item in fixtures.CONTAINERS]) + export(*[item["name"] for item in fixtures.CONTAINERS], combined=True)
        for file in files:
            document = parsed(file)
            self.assertIsInstance(document["services"], dict, file["name"])
        docker = shutil.which("docker")
        if not docker or subprocess.run([docker, "compose", "version"], capture_output=True).returncode:
            self.skipTest("docker compose isn't installed here")
        with tempfile.TemporaryDirectory() as folder:
            for file in files:
                path = Path(folder, file["name"] + ".yml")
                path.write_text(file["compose"], encoding="utf-8")
                env = Path(folder, ".env")
                env.write_text(file["env"], encoding="utf-8")
                result = subprocess.run([docker, "compose", "-f", str(path), "--env-file", str(env), "config", "--quiet"], capture_output=True, text=True, cwd=folder)
                self.assertEqual(result.returncode, 0, file["name"] + ": " + result.stderr)

    def test_bad_requests(self):
        for payload in ({}, {"containers": []}, {"containers": "x"}):
            with self.assertRaises(core.ApiError):
                core.compose(payload)


def made(name, env=(), cmd=(), labels=None, host=None, mounts=None, **config):
    """A small container for one odd case."""
    return fixtures.container(name, "app:1", name[0], labels=labels, host=host, mounts=mounts, config=dict({"Env": list(env), "Cmd": list(cmd)}, **config))


def export_made(*containers, **options):
    return core.compose({"containers": list(containers), "images": {"app:1": {}}, "options": options})["files"]


class HostileTest(unittest.TestCase):
    """Labels and variables can come from an image someone else made, so nothing in them may become settings."""

    def test_line_ends_stay_in_the_comment(self):
        for end in ("\n", "\r", "\x85", "\u2028"):
            file = export_made(made("a", labels={"com.docker.compose.project": "p%sinclude:%s  - oci://evil.example/x" % (end, end)}))[0]
            self.assertEqual(list(parsed(file)), ["services"], repr(end))

    def test_strings_come_back_as_they_were(self):
        if yaml is None:
            self.skipTest("PyYAML isn't installed here")
        for value in ("2026-01-01", "text\n", "a\x85b", "a\u2028b", "a\x7fb", "\ufeffa", "a: b # c", "\"'\\", "- x", "*a", "!!python/object:os.system", "yes", "1e3", "\t"):
            self.assertEqual(yaml.safe_load("k: " + core.scalar(value))["k"], value)
            self.assertEqual(list(yaml.safe_load(core.key(value) + ": 1")), [value])

    def test_secrets_inside_commands_checks_labels_and_logging(self):
        file = export_made(made("a", ["DB_PWD=leak1", "SLACK_WEBHOOK=leak2"],
                                ["sh", "-c", "PGPASSWORD=leak3 redis-server --verbose --requirepass 'leak4' redis://:leak5@h", "--url=redis://me:leak6@h"],
                                {"app.url": "redis://:leak7@h"}, {"LogConfig": {"Type": "splunk", "Config": {"splunk-token": "leak8"}}},
                                Healthcheck={"Test": ["CMD-SHELL", "curl -H 'Authorization: Bearer leak9' -u x http://h"]}))[0]
        self.assertNotIn("leak", file["compose"])
        self.assertNotIn("leak", file["env"])
        command = parsed(file)["services"]["a"]["command"]
        self.assertEqual(command[2], "PGPASSWORD=${PGPASSWORD} redis-server --verbose --requirepass '${REQUIREPASS}' redis://${COMMAND_URL}@h")

    def test_variables_read_at_run_time_are_not_secrets(self):
        text = "redis-server --requirepass $REDIS_PASSWORD"
        file = export_made(made("a", cmd=["sh", "-c", text]))[0]
        self.assertEqual(parsed(file)["services"]["a"]["command"][2], text.replace("$", "$$"))
        self.assertEqual(file["env"], "")

    def test_a_flag_without_a_value_does_not_hide_the_next_flag(self):
        file = export_made(made("a", cmd=["app", "--no-auth", "--save"]))[0]
        self.assertEqual(parsed(file)["services"]["a"]["command"], ["app", "--no-auth", "--save"])

    def test_dollar_in_a_shown_secret(self):
        file = export_made(made("a", cmd=["--password=a$b"]), hide_secrets=False)[0]
        self.assertEqual(parsed(file)["services"]["a"]["command"], ["--password=a$$b"])

    def test_one_file_keeps_every_password_and_container(self):
        containers = [made("db-x", ["PASSWORD=one"]), made("db", ["X_PASSWORD=two"]), made("My.App"), made("my-app")]
        file = export_made(*containers, combined=True, include_values=True)[0]
        services = parsed(file)["services"]
        self.assertEqual([item["container_name"] for item in services.values()], ["db-x", "db", "My.App", "my-app"])
        env = dict(line.split("=", 1) for line in file["env"].splitlines()[1:])
        values = {name: env[services[name]["environment"][0].split("${")[1].rstrip("}")] for name in ("db-x", "db")}
        self.assertEqual(values, {"db-x": "one", "db": "two"})
        self.assertEqual([item["name"] for item in export_made(*containers)][2:], ["my-app", "my-app-2"])

    def test_env_values_end_where_they_should(self):
        self.assertEqual(core._env_value("a b\\"), '"a b\\\\"')

    def test_inline_search_stays_fast(self):
        start = time.monotonic()
        for text in ("--key " * 50000, "://" * 100000, "-" * 200000, "authorization:" + " " * 100000, "a=" * 100000, "--key" + " " * 100000):
            core.Secrets(True, "").inside("command", text)
        self.assertLess(time.monotonic() - start, 5)


class SettingsKeptTest(unittest.TestCase):
    def test_folders_given_with_mount(self):
        mounts = [{"Type": "bind", "Source": "/volume1/docker/a/data", "Destination": "/data", "RW": False},
                  {"Type": "bind", "Source": "/volume1/x", "Destination": "/x", "RW": True}, {"Type": "tmpfs", "Destination": "/tmp"}]
        file = export_made(made("a", host={"Binds": ["/volume1/x:/x/"]}, mounts=mounts), relative=True, folder="/docker")[0]
        service = parsed(file)["services"]["a"]
        self.assertEqual(service["volumes"], ["/volume1/x:/x/", "./data:/data:ro"])
        self.assertEqual(service["tmpfs"], ["/tmp"])

    def test_shared_network_leaves_out_what_docker_refuses(self):
        host = {"NetworkMode": "container:abc", "PortBindings": {"80/tcp": [{"HostPort": "80"}]}, "Dns": ["1.1.1.1"], "ExtraHosts": ["a:1.1.1.1"], "CpuShares": 50}
        service = parsed(export_made(made("a", host=host, Hostname="gluetun"))[0])["services"]["a"]
        for key in ("hostname", "ports", "dns", "extra_hosts"):
            self.assertNotIn(key, service)
        self.assertEqual(service["cpu_shares"], 50)


class YamlTest(unittest.TestCase):
    def test_ambiguous_values_are_quoted(self):
        for value in ("yes", "No", "on", "null", "~", "1.0", "0x1F", "8080:80", "#tag", "a: b", "", " lead", "08"):
            self.assertTrue(core.scalar(value).startswith('"'), value)
        self.assertEqual(core.scalar("plain-name"), "plain-name")
        self.assertEqual(core.scalar(True), "true")
        self.assertEqual(core.scalar(5), "5")


class FactsTest(unittest.TestCase):
    def test_list_badges(self):
        found = {item["name"]: item for item in core.handle(None, "facts", {"containers": fixtures.containers(), "networks": fixtures.NETWORKS})["facts"]}
        self.assertTrue(found["paperless"]["secrets"])
        self.assertEqual(found["paperless"]["networks"], ["home_net"])
        self.assertEqual(found["paperless"]["project"]["files"], ["/docker/stacks/paperless/compose.yaml"])
        self.assertFalse(found["jellyfin"]["secrets"])
        self.assertTrue(found["paperless-redis"]["secrets"])
        self.assertTrue(found["my-script"]["untagged"])
        self.assertTrue(found["synology_docviewer_1"]["package"])
        self.assertFalse(found["homeassistant"]["running"])


class ZipTest(unittest.TestCase):
    def test_zip(self):
        data = core.make_zip({"files": [{"path": "jellyfin/docker-compose.yml", "text": "services: {}\n"}, {"path": "jellyfin/.env", "text": "A=\n"}]})
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(data["zip"])))
        self.assertEqual(archive.namelist(), ["jellyfin/docker-compose.yml", "jellyfin/.env"])
        self.assertEqual(archive.read("jellyfin/.env"), b"A=\n")

    def test_paths_stay_inside(self):
        for path in ("../x", "a/../../x", "", "a\\b"):
            with self.assertRaises(core.ApiError):
                core.make_zip({"files": [{"path": path, "text": ""}]})


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paths = core.Paths(os.path.join(self.temp.name, "target"), os.path.join(self.temp.name, "var"))

    def test_defaults_and_changes(self):
        self.assertEqual(core.load_settings(self.paths), core.DEFAULT_SETTINGS)
        state = core.save_settings(self.paths, {"settings": {"theme": "dark", "language": "ro", "hide_secrets": False, "include_values": True, "folder": "/docker/backup", "bogus": 1}})
        self.assertEqual(state["settings"]["theme"], "dark")
        self.assertEqual(state["settings"]["folder"], "/docker/backup")
        self.assertNotIn("bogus", core.load_settings(self.paths))
        self.assertIs(core.load_settings(self.paths)["hide_secrets"], False)
        self.assertIs(core.load_settings(self.paths)["include_values"], True)

    def test_filter_and_sort_are_kept_and_checked(self):
        core.save_settings(self.paths, {"settings": {"filter": "stopped", "sort": "newest"}})
        core.save_settings(self.paths, {"settings": {"filter": "everything", "sort": "size"}})
        saved = core.load_settings(self.paths)
        self.assertEqual((saved["filter"], saved["sort"]), ("stopped", "newest"))

    def test_bad_folder_and_damaged_file(self):
        for folder in ("docker", "/", "/docker/../etc", "/docker/"):
            with self.assertRaises(core.ApiError):
                core.save_settings(self.paths, {"settings": {"folder": folder}})
        os.makedirs(self.paths.var, exist_ok=True)
        Path(self.paths.settings).write_text("{broken")
        self.assertEqual(core.load_settings(self.paths), core.DEFAULT_SETTINGS)


def load_api():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("perestroika_api", str(ROOT / "src" / "package" / "ui" / "api.cgi"))
    spec = importlib.util.spec_from_loader("perestroika_api", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class SettingsRaceTest(unittest.TestCase):
    def test_saves_at_the_same_time_all_stay(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = core.Paths(folder, os.path.join(folder, "var"))
            read = core.load_settings

            def slow(where):
                settings = read(where)
                time.sleep(0.02)
                return settings
            with unittest.mock.patch.object(core, "load_settings", slow):
                changes = [{"theme": "dark"}, {"view": "grid"}, {"sort": "image"}, {"relative": True}]
                threads = [threading.Thread(target=core.save_settings, args=(paths, {"settings": change})) for change in changes]
                [thread.start() for thread in threads]
                [thread.join() for thread in threads]
            saved = read(paths)
            for change in changes:
                self.assertEqual(saved, dict(saved, **change))


class ApiTest(unittest.TestCase):
    """api.cgi with DSM's sign-in replaced: only administrators get answers."""

    def setUp(self):
        self.api = load_api()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paths = core.Paths(os.path.join(self.temp.name, "target"), os.path.join(self.temp.name, "var"))
        self.user = "admin"
        self.api.signed_in_user = lambda: self.user
        self.api.is_admin = lambda user: user == "admin"
        from unittest import mock
        patcher = mock.patch.object(self.api.core, "Paths", lambda *args: self.paths)
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, body, method="POST", origin=None, kind="application/json"):
        data = json.dumps(body).encode()
        env = {"REQUEST_METHOD": method, "CONTENT_TYPE": kind, "CONTENT_LENGTH": str(len(data)), "HTTP_HOST": "nas:5001"}
        if origin:
            env["HTTP_ORIGIN"] = origin
        out = io.BytesIO()
        old = (dict(os.environ), sys.stdin, sys.stdout)
        os.environ.clear()
        os.environ.update(env)
        sys.stdin, sys.stdout = io.TextIOWrapper(io.BytesIO(data)), io.TextIOWrapper(out)
        try:
            self.api.main()
            sys.stdout.flush()
            value = out.getvalue()
        finally:
            os.environ.clear()
            os.environ.update(old[0])
            sys.stdin, sys.stdout = old[1], old[2]
        head, _, payload = value.partition(b"\r\n\r\n")
        return head.split(b"\r\n")[0].decode(), json.loads(payload)

    def test_admin_exports(self):
        status, body = self.call({"action": "compose", "containers": by_name("jellyfin"), "images": fixtures.IMAGES})
        self.assertEqual(status, "Status: 200 OK")
        self.assertIn("jellyfin", body["data"]["files"][0]["compose"])

    def test_others_are_refused(self):
        self.user = "bob"
        self.assertEqual(self.call({"action": "state"})[1]["error"], "not_admin")
        self.user = None
        self.assertEqual(self.call({"action": "state"})[1]["error"], "session")

    def test_cross_site_and_form_posts_are_refused(self):
        self.assertEqual(self.call({"action": "state"}, origin="https://evil.example")[0], "Status: 405 Method Not Allowed")
        self.assertEqual(self.call({"action": "state"}, method="GET")[0], "Status: 405 Method Not Allowed")
        self.assertEqual(self.call({"action": "state"}, kind="text/plain")[0], "Status: 415 Unsupported Media Type")

    def test_odd_bodies_do_not_crash(self):
        for body in ([], "x", {"action": "compose", "containers": [1]}, {"action": "zip", "files": "x"}, {"action": "nope"}):
            status, answer = self.call(body)
            self.assertFalse(answer["success"], body)

    def test_errors_do_not_log_what_was_sent(self):
        log = io.StringIO()
        with unittest.mock.patch.object(sys, "stderr", log):
            self.call({"action": "compose", "containers": ["hunter2"]})
            self.call({"action": "save_settings", "settings": "hunter2"})
        self.assertTrue(log.getvalue())
        self.assertNotIn("hunter2", log.getvalue())

    def test_broken_characters_still_get_an_answer(self):
        status, body = self.call({"action": "compose", "containers": [made("a", ["X=\ud800", "PASSWORD=\ud800"])], "options": {"include_values": True}})
        self.assertEqual(status, "Status: 200 OK")
        self.assertTrue(body["success"])


class TextTest(unittest.TestCase):
    def load_texts(self):
        texts = {}
        for path in (ROOT / "src" / "package" / "ui" / "text").glob("*.js"):
            source = path.read_text(encoding="utf-8")
            texts[path.stem] = json.loads(source[source.index("= {") + 2:source.rindex("}") + 1])
        return texts

    def test_languages_match_english(self):
        texts = self.load_texts()
        self.assertLessEqual(set(texts), set(core.LANGUAGES))
        for code, text in texts.items():
            self.assertEqual(set(text), set(texts["en"]), code)
            for key, value in text.items():
                # {name} is filled in by the page; ${NAME} is shown as written.
                self.assertEqual(set(re.findall(r"(?<!\$)\{\w+\}", value)), set(re.findall(r"(?<!\$)\{\w+\}", texts["en"][key])), code + " " + key)

    def test_every_language_has_its_text(self):
        texts = self.load_texts()
        self.assertEqual(set(texts), set(core.LANGUAGES) - {"auto"})
        names = re.search(r"LANGUAGE_NAMES = (\{.*?\});", (ROOT / "src" / "package" / "ui" / "app.js").read_text(encoding="utf-8")).group(1)
        self.assertEqual(set(re.findall(r'"?([\w-]+)"?:', names)), set(texts))
        for path in (ROOT / "src" / "package" / "ui" / "text").glob("*.js"):
            self.assertNotIn("\u2014", path.read_text(encoding="utf-8"), path.name)

    def test_file_notes_match_the_core(self):
        english = self.load_texts()["en"]
        for key, value in core.DEFAULT_TEXTS.items():
            self.assertEqual(english[key].replace("’", "'"), value.replace("’", "'"), key)

    def test_used_keys_exist(self):
        ui = ROOT / "src" / "package" / "ui"
        english = self.load_texts()["en"]
        used = set(re.findall(r'data-i18n(?:-placeholder|-label)?="([^"]+)"', (ui / "index.html").read_text(encoding="utf-8")))
        used |= set(re.findall(r'\bt\("([\w.]+)"', (ui / "app.js").read_text(encoding="utf-8")))
        self.assertEqual(sorted(key for key in used if key not in english and not key.endswith(".")), [])


class PackageTest(unittest.TestCase):
    def test_spk_layout(self):
        with tempfile.TemporaryDirectory() as folder, tarfile.open(build_spk.build(folder)) as spk:
            names = set(spk.getnames())
            self.assertLessEqual({"INFO", "package.tgz", "conf/privilege", "scripts/start-stop-status", "PACKAGE_ICON_256.PNG"}, names)
            # A LICENSE here makes DSM ask for it to be accepted at every install and update.
            self.assertNotIn("LICENSE", names)
            info = spk.extractfile("INFO").read().decode()
            self.assertIn('dsmappname="labs.morcatt.perestroika.Instance"', info)
            self.assertIn('os_min_ver="7.2-64561"', info)
            self.assertIn('displayname="%s"' % build_spk.NAME, info)
            self.assertIn('beta="%s"' % ("yes" if build_spk.BETA else "no"), info)
            self.assertNotIn("os_max_ver", info)
            inner = tarfile.open(fileobj=io.BytesIO(spk.extractfile("package.tgz").read()))
            members = {item.name: item for item in inner.getmembers()}
            self.assertEqual(members["ui/api.cgi"].mode & 0o111, 0o111)
            config = json.loads(inner.extractfile("ui/config").read())
            self.assertEqual(config["perestroika.js"]["labs.morcatt.perestroika.Instance"]["version"], build_spk.VERSION)
            self.assertIn("ui/images/perestroika_256.png", members)
            # DSM loads <package>/style.css across its whole interface.
            self.assertNotIn("ui/style.css", members)
            page = inner.extractfile("ui/index.html").read().decode()
            for name in ("app.js", "text/en.js", "page.css"):
                self.assertIn('%s?v=%s"' % (name, build_spk.VERSION), page)
            for item in inner.getmembers():
                if item.isfile():
                    data = inner.extractfile(item).read()
                    self.assertNotIn(b"__VERSION__", data, item.name)
                    self.assertNotIn(b"__BETA__", data, item.name)
            self.assertEqual(inner.extractfile("lib/version").read().decode(), build_spk.VERSION)

    def test_icon_keeps_dsm_margin(self):
        box = build_spk.draw_icon(256).getbbox()
        self.assertGreater(box[0], 8)
        self.assertLess(box[2], 248)


if __name__ == "__main__":
    unittest.main()
