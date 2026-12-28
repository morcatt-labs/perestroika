"""Perestroika: turns what DSM reports about containers into docker-compose files. Standard library only (Python 3.8).

The page reads Docker through DSM's web API with the administrator's session and sends the answers here;
this module never talks to Docker, so it can't change a container.
"""
import base64
import fcntl
import io
import json
import os
import posixpath
import re
import tempfile
import zipfile

PACKAGE = "Perestroika"
LANGUAGES = ("auto", "en", "ro", "cs", "da", "de", "es", "fr", "hu", "it", "ja", "ko", "nb", "nl", "pl", "pt-BR", "pt-PT", "ru", "sv", "th", "tr", "zh-Hans", "zh-Hant")
DEFAULT_SETTINGS = {"language": "auto", "theme": "auto", "view": "list", "filter": "all", "sort": "name", "hide_secrets": True, "include_values": False, "relative": False, "folder": "/docker", "welcomed": False}
VIEWS = ("list", "grid", "details")
FILTERS = ("all", "running", "stopped")
SORTS = ("name", "newest", "image")
MAX_FOLDER = 1024
MAX_FILES = 2000
MAX_ZIP_BYTES = 32 * 1024 * 1024

SECRET_NAME = re.compile(r"pass|secret|token|api_?key|private|credential|auth|salt|cookie|session|webhook|jwt|_pwd|pwd_|dbpwd|(^|_)key($|_)|users", re.I)
SECRET_FLAG = re.compile(r"pass|secret|token|key|auth|credential", re.I)
# A user or password inside an address: redis://:pass@host, telegram://token@telegram.
URL_WITH_PASSWORD = re.compile(r"://[^/\s@]+@")
# The same things inside one longer text, such as sh -c "redis-server --requirepass x": what comes before the value, then the value.
INLINE_SECRET = re.compile(
    r"""(?P<lead>://|(?:^|(?<=[\s;&|("']))(?:(?P<flag>--?[\w.-]+)(?:=|\s+)|(?P<name>[A-Za-z_]\w*)=|(?P<header>authorization):\s*(?:(?:bearer|basic)\s+)?))"""
    r"""(?P<value>(?<=://)[^/\s@"']+(?=@)|(?<!://)(?:"[^"]*"|'[^']*'|[^\s"';&|)]+))""", re.I)
# Characters that end a line or that YAML doesn't allow as they are.
CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff\ud800-\udfff]+")
DROPPED_LABELS = re.compile(r"^(org\.opencontainers\.|org\.label-schema\.|com\.docker\.compose\.|com\.docker\.desktop\.|desktop\.docker\.io|maintainer$|build_version$)")
# DSM's own log driver keeps logs in its database; on another system it doesn't exist.
DSM_LOG_DRIVERS = ("db",)
DEFAULT_SHM = 64 * 1024 * 1024
ANONYMOUS_VOLUME = re.compile(r"^[0-9a-f]{64}$")
SAFE_PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./@-]*\Z")
YAML_WORDS = re.compile(r"^(y|n|yes|no|true|false|on|off|null|~)$", re.I)
NUMBER_LIKE = re.compile(r"^[-+]?(\d[\d_]*)?(\.\d*)?([eE][-+]?\d+)?$|^0[xob]|^\d{4}-\d", re.I)
SIZE_UNITS = (("g", 1024 ** 3), ("m", 1024 ** 2), ("k", 1024))
NETWORK_DEFAULTS = ("bridge", "default", "host", "none")
# English, used when the page doesn't send its own language's text.
DEFAULT_TEXTS = {
    "header": "Exported by Perestroika {version} from {what} on {date}.",
    "headerMany": "{n} containers",
    "envHeader": "Secrets for docker-compose.yml. Keep this file private and next to it.",
    "note.network_external": "Create the network {name} first: docker network create {name}",
    "note.named_volume": "These Docker volumes must exist (their data isn't in this file): {names}",
    "note.anonymous_volume": "{path} used an unnamed Docker volume; its data isn't kept here.",
    "note.docker_socket": "This container controls Docker through {path}.",
    "note.untagged_image": "The image {image} has no name: build or save it before using this file elsewhere.",
    "note.container_network": "Uses the network of the container {name}, which must exist first.",
    "note.image_unknown": "The image {image} couldn't be read, so its own variables may be listed too.",
    "note.project": "Made by the compose project {project}; its original file is {file}.",
    "note.privileged": "Runs with full access to the NAS (privileged).",
}


class ApiError(Exception):
    """The message is a code; the page translates it."""


class Paths:
    def __init__(self, target=None, var=None):
        self.target = target or os.environ.get("SYNOPKG_PKGDEST") or "/var/packages/%s/target" % PACKAGE
        self.var = var or os.environ.get("SYNOPKG_PKGVAR") or "/var/packages/%s/var" % PACKAGE
        self.settings = os.path.join(self.var, "settings.json")
        self.version = os.path.join(self.target, "lib", "version")


# Settings: the only thing Perestroika keeps.

def _write_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_settings(paths):
    try:
        with open(paths.settings, encoding="utf-8") as handle:
            saved = json.load(handle)
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return dict(DEFAULT_SETTINGS, **{key: saved[key] for key in DEFAULT_SETTINGS if key in saved})


def valid_folder(value):
    return isinstance(value, str) and 1 < len(value) <= MAX_FOLDER and value.startswith("/") and "\x00" not in value \
        and ".." not in value.split("/") and not value.endswith("/")


def save_settings(paths, payload):
    """Two saves at the same time wait for each other, so neither loses the other's change."""
    os.makedirs(paths.var, exist_ok=True)
    with open(os.path.join(paths.var, ".settings.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _save_settings(paths, payload)


def _save_settings(paths, payload):
    settings = load_settings(paths)
    raw = payload.get("settings") or {}
    if raw.get("language") in LANGUAGES:
        settings["language"] = raw["language"]
    if raw.get("theme") in ("auto", "light", "dark"):
        settings["theme"] = raw["theme"]
    if raw.get("view") in VIEWS:
        settings["view"] = raw["view"]
    if raw.get("filter") in FILTERS:
        settings["filter"] = raw["filter"]
    if raw.get("sort") in SORTS:
        settings["sort"] = raw["sort"]
    for key in ("hide_secrets", "include_values", "relative"):
        if isinstance(raw.get(key), bool):
            settings[key] = raw[key]
    if "folder" in raw:
        if not valid_folder(raw["folder"]):
            raise ApiError("invalid_folder")
        settings["folder"] = raw["folder"]
    if raw.get("welcomed") is True:
        settings["welcomed"] = True
    _write_atomic(paths.settings, json.dumps(settings, indent=2).encode("utf-8"))
    return public_state(paths, settings)


def version(paths):
    try:
        with open(paths.version, encoding="ascii") as handle:
            return handle.read().strip()
    except OSError:
        return "dev"


def public_state(paths, settings=None):
    return {"settings": settings or load_settings(paths), "version": version(paths)}


# YAML: written by hand, since DSM's Python has no PyYAML. Every string that could be read as something else is quoted.

class Raw(str):
    """A value that already has its ${VARIABLE}: it isn't escaped again."""


def _escape_dollars(text):
    # Compose reads $NAME and ${NAME} as variables; a literal $ is written $$.
    return text if isinstance(text, Raw) else text.replace("$", "$$")


def _join(*parts):
    """One value from pieces, where only the ${VARIABLE} pieces stay unescaped."""
    return Raw("".join(_escape_dollars(part) for part in parts))


def _quoted(text):
    """A double-quoted YAML string. JSON leaves some characters as they are that YAML refuses or reads as a line end."""
    return CONTROL.sub(lambda found: "".join("\\ufffd" if "\ud800" <= c <= "\udfff" else "\\u%04x" % ord(c) for c in found.group()),
                       json.dumps(text, ensure_ascii=False))


def scalar(value):
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    text = value if isinstance(value, Raw) else _escape_dollars(str(value))
    if SAFE_PLAIN.match(text) and not YAML_WORDS.match(text) and not NUMBER_LIKE.match(text):
        return text
    return _quoted(text)


def key(name):
    name = str(name)
    return name if SAFE_PLAIN.match(name) and not YAML_WORDS.match(name) and not NUMBER_LIKE.match(name) else _quoted(name)


def emit(value, indent=0):
    """Block style for maps and lists; empty ones as {} or []."""
    pad = "  " * indent
    lines = []
    if isinstance(value, dict):
        for name, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append("%s%s:" % (pad, key(name)))
                lines.extend(emit(item, indent + 1))
            elif isinstance(item, dict):
                lines.append("%s%s: {}" % (pad, key(name)))
            elif isinstance(item, list):
                lines.append("%s%s: []" % (pad, key(name)))
            else:
                lines.append("%s%s: %s" % (pad, key(name), scalar(item)))
    else:
        for item in value:
            if isinstance(item, dict) and item:
                inner = emit(item, indent + 1)
                lines.append("%s- %s" % (pad, inner[0].lstrip()))
                lines.extend(inner[1:])
            else:
                lines.append("%s- %s" % (pad, scalar(item)))
    return lines


# Reading DSM's answers.

def _d(container, *path):
    """details (docker inspect) → nested field, or None."""
    value = container.get("details") or {}
    for part in path:
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def container_name(container):
    return str(container.get("name") or _d(container, "Name") or "").lstrip("/")


def service_key(name):
    clean = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")
    if not clean or not clean[0].isalnum():
        clean = "service-" + clean
    return clean


def service_keys(containers):
    """Container name → its own service key: "my.app" and "my-app" are two containers, but both would become my-app."""
    keys = {}
    for container in containers:
        name = container_name(container)
        base = unique = service_key(name)
        n = 2
        while unique in keys.values():
            unique = "%s-%d" % (base, n)
            n += 1
        keys[name] = unique
    return keys


def env_name(text):
    clean = re.sub(r"[^A-Z0-9]+", "_", str(text).upper()).strip("_")
    return clean if clean and not clean[0].isdigit() else "V_" + clean


def size(value):
    for unit, factor in SIZE_UNITS:
        if value >= factor and value % factor == 0:
            return "%d%s" % (value // factor, unit)
    return str(value)


def duration(nanos):
    seconds = nanos / 1e9
    return ("%ds" % seconds) if seconds == int(seconds) else ("%gs" % seconds)


def share_path(real):
    """/volume1/docker/x → /docker/x, the form File Station uses."""
    return re.sub(r"^/volume(USB)?\d+(?=/)", "", real)


def is_secret_value(value):
    return bool(URL_WITH_PASSWORD.search(str(value)))


def image_ref(container):
    return str(_d(container, "Config", "Image") or container.get("image") or "")


def project_of(container):
    labels = _d(container, "Config", "Labels") or container.get("Labels") or {}
    name = labels.get("com.docker.compose.project")
    if not name:
        return None
    files = [item for item in str(labels.get("com.docker.compose.project.config_files", "")).split(",") if item]
    return {"name": name, "files": [share_path(item) for item in files], "service": labels.get("com.docker.compose.service", "")}


def network_name(value, networks):
    for item in networks or []:
        if item.get("id") == value or (value and len(value) >= 12 and str(item.get("id", "")).startswith(value)):
            return item.get("name") or value
    return value


def facts(container, networks=None):
    """What the list shows next to each container, before anything is exported."""
    # The same search as the export's, so the badge and the .env file agree.
    secret = bool(service_for(container, None, {}, {}, set(), set(), set())[2].found)
    mode = network_name(str(_d(container, "HostConfig", "NetworkMode") or ""), networks)
    own = [name for name in (_d(container, "NetworkSettings", "Networks") or {}) if name not in NETWORK_DEFAULTS]
    image = image_ref(container)
    return {
        "name": container_name(container),
        "image": image,
        "running": container.get("status") == "running",
        "package": bool(container.get("is_package") or (container.get("profile") or {}).get("is_package")),
        "secrets": secret,
        "networks": own or ([mode] if mode and mode not in NETWORK_DEFAULTS and not mode.startswith("container:") else []),
        # Only the list item came back, not DSM's details: the export would miss most settings.
        "unread": not container.get("details"),
        "project": project_of(container),
        "untagged": image.startswith("sha256:") or not image,
        # For the details view.
        "ports": [] if mode == "host" else _ports(container),
        "network": "container" if mode.startswith("container:") else mode or "bridge",
        "mounts": len({str(item).split(":")[1] if ":" in str(item) else str(item) for item in _d(container, "HostConfig", "Binds") or []}
                      | {mount.get("Destination") for mount in _d(container, "Mounts") or [] if isinstance(mount, dict)}),
        "restart": restart_policy(container) or "no",
        "created": str(_d(container, "Created") or "")[:10],
    }


def restart_policy(container):
    restart = _d(container, "HostConfig", "RestartPolicy") or {}
    policy = restart.get("Name") or ""
    if policy == "on-failure" and restart.get("MaximumRetryCount"):
        return "on-failure:%d" % restart["MaximumRetryCount"]
    return policy if policy in ("always", "unless-stopped", "on-failure") else ""


# One container → one compose service.

class Secrets:
    """Collects values that go to .env; each gets a unique variable name."""

    def __init__(self, hide, prefix, values=None):
        self.hide = hide
        self.prefix = prefix
        # Containers in one file share one .env, so they also share this.
        self.values = {} if values is None else values
        self.found = []

    def take(self, kind, name, value):
        self.found.append({"kind": kind, "name": name})
        if not self.hide:
            return value
        own = env_name(name)
        variable = own if not self.prefix or own.startswith(env_name(self.prefix)) else env_name(self.prefix + name)
        base, n = variable, 2
        while variable in self.values and self.values[variable] != value:
            variable = "%s_%d" % (base, n)
            n += 1
        self.values[variable] = value
        return Raw("${%s}" % variable)

    def inside(self, kind, text):
        """A longer text with only its secrets taken out; text as it was when there are none."""
        parts, end, position = [], 0, 0
        while True:
            found = INLINE_SECRET.search(text, position)
            if not found:
                break
            # After a flag that isn't a secret, its value is looked at too: --verbose PASSWORD=x.
            position = found.start("value")
            name = found["flag"] or found["name"] or found["header"] or "url"
            if found["flag"] and not SECRET_FLAG.search(name) or found["name"] and not SECRET_NAME.search(name):
                continue
            start, stop = found.span("value")
            if text[start] in "\"'":
                start, stop = start + 1, stop - 1
            value = text[start:stop]
            # $PASSWORD is read when the container runs; there's no secret in the text itself.
            if not value or value.startswith("$") or ":$" in value or (found["flag"] and value.startswith("-")):
                continue
            parts += [text[end:start], self.take(kind, name.lstrip("-") if name != "url" else kind + "_url", value)]
            end = position = stop
        return _join(*parts, text[end:]) if parts else text


def _image_env(image):
    return {item.get("key"): item.get("value") for item in (image or {}).get("env") or [] if isinstance(item, dict)}


def _environment(container, image, secrets, notes):
    image_env = _image_env(image)
    out = []
    for line in _d(container, "Config", "Env") or []:
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        if image is not None and image_env.get(name) == value:
            continue
        if image is None and name in ("PATH", "HOME", "HOSTNAME"):
            continue
        if SECRET_NAME.search(name) or is_secret_value(value):
            value = secrets.take("env", name, value)
        out.append(_join(name + "=", value))
    if image is None and _d(container, "Config", "Env"):
        notes.append({"code": "image_unknown", "image": image_ref(container)})
    return out


def _command(args, secrets, label):
    out = []
    for index, arg in enumerate(args):
        arg = str(arg)
        pair = re.match(r"^(-{1,2}[^=]+)=(.+)$", arg)
        previous = str(args[index - 1]) if index else ""
        if pair and SECRET_FLAG.search(pair[1]):
            out.append(_join(pair[1] + "=", secrets.take(label, pair[1].lstrip("-"), pair[2])))
        elif re.match(r"^--?[A-Za-z][\w-]*\Z", previous) and SECRET_FLAG.search(previous) and not re.match(r"^--?[A-Za-z]", arg):
            out.append(secrets.take(label, previous.lstrip("-"), arg))
        else:
            out.append(secrets.inside(label, arg))
    return out


def _ports(container):
    out = []
    bindings = _d(container, "HostConfig", "PortBindings") or {}
    for spec in sorted(bindings, key=lambda item: (int(re.sub(r"\D", "", item.split("/")[0]) or 0), item)):
        port, _, proto = spec.partition("/")
        for binding in bindings[spec] or []:
            host_port = str(binding.get("HostPort") or "")
            host_ip = str(binding.get("HostIp") or "")
            text = port if not host_port else "%s:%s" % (host_port, port)
            if host_ip and host_ip not in ("0.0.0.0", "::"):
                text = "%s:%s" % (host_ip if ":" not in host_ip else "[%s]" % host_ip, text if host_port else ":" + port)
            if proto and proto != "tcp":
                text += "/" + proto
            out.append(text)
    return out


def _relative(source, base):
    if not base:
        return source
    shared = share_path(source)
    if shared == base:
        return "."
    if shared.startswith(base + "/"):
        return "./" + shared[len(base) + 1:]
    return source


def _volumes(container, base, notes, named):
    out = []
    for bind in _d(container, "HostConfig", "Binds") or []:
        parts = str(bind).split(":")
        if len(parts) < 2:
            continue
        source, target = parts[0], parts[1]
        options = [item for item in ",".join(parts[2:]).split(",") if item and item != "rw"]
        if source.startswith("/"):
            if source.rstrip("/").endswith("docker.sock"):
                notes.append({"code": "docker_socket", "path": source})
            source = _relative(source, base)
        else:
            named.add(source)
        out.append(":".join([source, target] + ([",".join(options)] if options else [])))
    listed = {posixpath.normpath(str(item).split(":")[1]) for item in _d(container, "HostConfig", "Binds") or [] if ":" in str(item)}
    for mount in _d(container, "Mounts") or []:
        target = str(mount.get("Destination") or "")
        if posixpath.normpath(target) in listed:
            continue
        # Folders given with --mount, or compose's long form, are only here and not in Binds.
        if mount.get("Type") == "bind" and mount.get("Source"):
            if mount["Source"].endswith("docker.sock"):
                notes.append({"code": "docker_socket", "path": mount["Source"]})
            out.append("%s:%s%s" % (_relative(mount["Source"], base), target, "" if mount.get("RW", True) else ":ro"))
        if mount.get("Type") != "volume":
            continue
        name = str(mount.get("Name") or "")
        if ANONYMOUS_VOLUME.match(name):
            notes.append({"code": "anonymous_volume", "path": mount.get("Destination")})
            continue
        named.add(name)
        out.append("%s:%s%s" % (name, mount.get("Destination"), "" if mount.get("RW", True) else ":ro"))
    return out


def _networks(container, service, names, together, notes, used):
    mode = str(_d(container, "HostConfig", "NetworkMode") or "")
    if mode in ("host", "none"):
        service["network_mode"] = mode
        return
    if mode.startswith("container:"):
        target = mode.split(":", 1)[1]
        name = names.get(target) or names.get(target[:12]) or target[:12]
        if name in together:
            service["network_mode"] = "service:" + together[name]
        else:
            service["network_mode"] = "container:" + name
            notes.append({"code": "container_network", "name": name})
        return
    attached = _d(container, "NetworkSettings", "Networks") or {}
    custom = {name: value for name, value in attached.items() if name not in NETWORK_DEFAULTS}
    if not custom:
        # Without this, compose would put the container in a new <project>_default network instead.
        service["network_mode"] = "bridge"
        return
    if len(custom) == 1 and not any((value or {}).get("IPAMConfig") for value in custom.values()) and not any(_aliases(container, value) for value in custom.values()):
        service["networks"] = list(custom)
    else:
        service["networks"] = {}
        for name, value in custom.items():
            entry = {}
            address = ((value or {}).get("IPAMConfig") or {}).get("IPv4Address")
            if address:
                entry["ipv4_address"] = address
            address6 = ((value or {}).get("IPAMConfig") or {}).get("IPv6Address")
            if address6:
                entry["ipv6_address"] = address6
            aliases = _aliases(container, value)
            if aliases:
                entry["aliases"] = aliases
            service["networks"][name] = entry
    for name in custom:
        used.add(name)


def _aliases(container, value):
    short = str(_d(container, "Id") or container.get("id") or "")[:12]
    skip = {short, container_name(container), str(_d(container, "Config", "Hostname") or "")}
    return [item for item in (value or {}).get("Aliases") or [] if item not in skip]


def _healthcheck(check, secrets):
    if not check or not check.get("Test"):
        return None
    test = list(check["Test"])
    if test == ["NONE"]:
        return {"disable": True}
    out = {"test": _command(test, secrets, "healthcheck")}
    for source, target in (("Interval", "interval"), ("Timeout", "timeout"), ("StartPeriod", "start_period"), ("StartInterval", "start_interval")):
        if check.get(source):
            out[target] = duration(check[source])
    if check.get("Retries"):
        out["retries"] = check["Retries"]
    return out


def service_for(container, image, options, names, together, named, used, own=None, values=None):
    """Returns (service, notes, secrets) for one container. own: its service key. values: the .env shared with others."""
    name = container_name(container)
    own = own or service_key(name)
    notes = []
    secrets = Secrets(options.get("hide_secrets", True), (own + "_") if options.get("combined") else "", values)
    config = _d(container, "Config") or {}
    host = _d(container, "HostConfig") or {}
    # Docker refuses a hostname, ports or DNS on a container that uses another one's network.
    shares = str(host.get("NetworkMode") or "").startswith("container:")
    own_network = not shares and host.get("NetworkMode") != "host"
    service = {}

    ref = image_ref(container)
    if ref.startswith("sha256:") or not ref:
        notes.append({"code": "untagged_image", "image": ref or "?"})
    service["image"] = ref
    service["container_name"] = name
    short_id = str(_d(container, "Id") or container.get("id") or "")[:12]
    hostname = config.get("Hostname")
    if hostname and hostname != short_id and own_network:
        service["hostname"] = hostname

    image_entry = list((image or {}).get("entrypoint") or [])
    image_cmd = list((image or {}).get("cmd") or [])
    entrypoint = list(config.get("Entrypoint") or [])
    command = list(config.get("Cmd") or [])
    if entrypoint and (image is None or entrypoint != image_entry):
        service["entrypoint"] = _command(entrypoint, secrets, "entrypoint")
    if command and (image is None or command != image_cmd or entrypoint != image_entry):
        service["command"] = _command(command, secrets, "command")

    if config.get("User"):
        service["user"] = config["User"]
    if config.get("WorkingDir") and config["WorkingDir"] != "/":
        service["working_dir"] = config["WorkingDir"]
    if config.get("Tty"):
        service["tty"] = True
    if config.get("OpenStdin"):
        service["stdin_open"] = True

    if restart_policy(container):
        service["restart"] = restart_policy(container)

    if own_network:
        ports = _ports(container)
        if ports:
            service["ports"] = ports
    base = None
    if options.get("relative") and valid_folder(options.get("folder", "")):
        base = options["folder"] if options.get("combined") else options["folder"] + "/" + own
    volumes = _volumes(container, base, notes, named)
    if volumes:
        service["volumes"] = volumes
    tmpfs = dict({mount["Destination"]: "" for mount in _d(container, "Mounts") or [] if mount.get("Type") == "tmpfs" and mount.get("Destination")},
                 **(host.get("Tmpfs") or {}))
    if tmpfs:
        service["tmpfs"] = [path + (":" + opts if opts else "") for path, opts in sorted(tmpfs.items())]

    environment = _environment(container, image, secrets, notes)
    if environment:
        service["environment"] = environment

    _networks(container, service, names, together, notes, used)
    if host.get("Links") and not shares:
        service["links"] = [_link(item) for item in host["Links"]]
    if host.get("Dns") and not shares:
        service["dns"] = list(host["Dns"])
    if host.get("DnsSearch") and not shares:
        service["dns_search"] = list(host["DnsSearch"])
    if host.get("ExtraHosts") and not shares:
        service["extra_hosts"] = list(host["ExtraHosts"])

    devices = []
    for device in host.get("Devices") or []:
        text = "%s:%s" % (device.get("PathOnHost"), device.get("PathInContainer") or device.get("PathOnHost"))
        if device.get("CgroupPermissions") and device["CgroupPermissions"] != "rwm":
            text += ":" + device["CgroupPermissions"]
        devices.append(text)
    if devices:
        service["devices"] = devices
    for source, target in (("CapAdd", "cap_add"), ("CapDrop", "cap_drop"), ("SecurityOpt", "security_opt"), ("GroupAdd", "group_add")):
        if host.get(source):
            service[target] = list(host[source])
    if host.get("Privileged"):
        service["privileged"] = True
        notes.append({"code": "privileged"})
    if host.get("Init"):
        service["init"] = True
    for source, target in (("PidMode", "pid"), ("IpcMode", "ipc")):
        if host.get(source) == "host":
            service[target] = "host"
    if host.get("Sysctls"):
        service["sysctls"] = dict(host["Sysctls"])
    ulimits = {}
    for item in host.get("Ulimits") or []:
        soft, hard = item.get("Soft"), item.get("Hard")
        ulimits[item.get("Name")] = soft if soft == hard else {"soft": soft, "hard": hard}
    if ulimits:
        service["ulimits"] = ulimits
    if host.get("ShmSize") and host["ShmSize"] != DEFAULT_SHM:
        service["shm_size"] = size(host["ShmSize"])

    memory = host.get("Memory") or 0
    if memory:
        service["mem_limit"] = size(memory)
    swap = host.get("MemorySwap") or 0
    if swap and swap != 2 * memory and swap > 0:
        service["memswap_limit"] = size(swap)
    if host.get("MemoryReservation"):
        service["mem_reservation"] = size(host["MemoryReservation"])
    cpu = host.get("CpuShares") or 0
    if cpu and cpu != 1024:
        service["cpu_shares"] = cpu
    if host.get("CpusetCpus"):
        service["cpuset"] = host["CpusetCpus"]
    if host.get("NanoCpus"):
        service["cpus"] = host["NanoCpus"] / 1e9
    if host.get("PidsLimit") and host["PidsLimit"] > 0:
        service["pids_limit"] = host["PidsLimit"]

    log = host.get("LogConfig") or {}
    if log.get("Type") and log["Type"] not in DSM_LOG_DRIVERS and (log["Type"] != "json-file" or log.get("Config")):
        service["logging"] = {"driver": log["Type"]}
        if log.get("Config"):
            service["logging"]["options"] = {
                item: secrets.take("logging", item, value) if SECRET_NAME.search(item) or is_secret_value(value) else value
                for item, value in log["Config"].items()}

    check = _healthcheck(config.get("Healthcheck"), secrets)
    if check:
        service["healthcheck"] = check

    labels = {}
    for name_, value in sorted((config.get("Labels") or {}).items()):
        if DROPPED_LABELS.match(name_):
            continue
        labels[name_] = secrets.take("label", name_, value) if SECRET_NAME.search(name_) or is_secret_value(value) else value
    if labels:
        service["labels"] = labels

    project = project_of(container)
    if project:
        notes.append({"code": "project", "project": project["name"], "file": (project["files"] or [""])[0]})
    return service, notes, secrets


def _link(item):
    source, _, alias = str(item).partition(":")
    return "%s:%s" % (source.lstrip("/"), alias.rsplit("/", 1)[-1]) if alias else source.lstrip("/")


def _top_networks(used, networks, define):
    out = {}
    for name in sorted(used):
        known = next((item for item in networks or [] if item.get("name") == name), None)
        if not define:
            out[name] = {"name": name, "external": True}
            continue
        entry = {"name": name, "driver": (known or {}).get("driver") or "bridge"}
        if known and known.get("subnet"):
            config = {"subnet": known["subnet"]}
            if known.get("gateway"):
                config["gateway"] = known["gateway"]
            if known.get("iprange"):
                config["ip_range"] = known["iprange"]
            entry["ipam"] = {"config": [config]}
        out[name] = entry
    return out


def _header(texts, values):
    template = texts.get("header") or "Exported by Perestroika {version} from {what} on {date}."
    return "# " + _fill(template, values)


def _fill(template, values):
    text = str(template)
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    # These lines are comments: a line end in a label or a name would turn the rest into settings.
    return CONTROL.sub(" ", text)


def _note_lines(notes, texts):
    lines = []
    seen = set()
    for note in notes:
        template = texts.get("note." + note["code"])
        if not template:
            continue
        line = "# " + _fill(template, {k: v for k, v in note.items() if k != "code"})
        if line not in seen:
            seen.add(line)
            lines.append(line)
    return lines


def env_file(values, texts):
    if not values:
        return ""
    lines = ["# " + _fill(texts.get("envHeader") or "Secrets for docker-compose.yml. Keep this file private.", {})]
    for name, value in values.items():
        lines.append("%s=%s" % (name, _env_value(value)))
    return "\n".join(lines) + "\n"


def _env_value(value):
    if value == "":
        return ""
    if re.fullmatch(r"[A-Za-z0-9_./:@+-]+", value):
        return value
    # A backslash at the end would escape the closing quote.
    if "'" not in value and not value.endswith("\\"):
        return "'%s'" % value
    return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")


def compose(payload):
    """Builds the files. payload: containers (list item merged with get), images {ref: get}, networks, options, texts."""
    containers = payload.get("containers")
    if not isinstance(containers, list) or not containers:
        raise ApiError("nothing_selected")
    images = payload.get("images") or {}
    networks = payload.get("networks") or []
    options = payload.get("options") or {}
    texts = dict(DEFAULT_TEXTS, **{k: v for k, v in (payload.get("texts") or {}).items() if isinstance(v, str)})
    include_values = bool(options.get("include_values"))
    date = str(payload.get("date") or "")
    ver = str(payload.get("version") or "")
    # Every container's ID → name, so network_mode container:<id> can name the container it shares.
    names = {str(k): str(v) for k, v in (payload.get("names") or {}).items()}
    for container in containers:
        ident = str(_d(container, "Id") or container.get("id") or "")
        if ident:
            names[ident] = names[ident[:12]] = container_name(container)
    combined = bool(options.get("combined")) and len(containers) > 1
    options = dict(options, combined=combined)
    keys = service_keys(containers)
    together = keys if combined else {}
    shared = {} if combined else None

    built = []
    for container in containers:
        named, used = set(), set()
        service, notes, secrets = service_for(container, images.get(image_ref(container)), options, names, together, named, used, keys[container_name(container)], shared)
        built.append((container, service, notes, secrets, named, used))

    files = []
    if combined:
        services, notes, found, named, used = {}, [], [], set(), set()
        for container, service, own_notes, secrets, own_named, own_used in built:
            services[keys[container_name(container)]] = service
            notes.extend(own_notes)
            found.extend(dict(item, container=container_name(container)) for item in secrets.found)
            named |= own_named
            used |= own_used
        files.append(_file("docker-compose", services, notes, shared, found, named, used, networks, texts, include_values, True,
                           {"version": ver, "what": _fill(texts.get("headerMany") or "{n} containers", {"n": len(built)}), "date": date}))
    else:
        for container, service, notes, secrets, named, used in built:
            name = container_name(container)
            if used:
                notes.extend({"code": "network_external", "name": item} for item in sorted(used))
            files.append(_file(keys[name], {keys[name]: service}, notes, secrets.values, secrets.found, named, used,
                               networks, texts, include_values, False, {"version": ver, "what": name, "date": date}, name))
    return {"files": files}


def _file(name, services, notes, values, found, named, used, networks, texts, include_values, define, header, container=None):
    document = {"services": services}
    if used:
        document["networks"] = _top_networks(used, networks, define)
    if named:
        document["volumes"] = {item: {"name": item, "external": True} for item in sorted(named)}
        notes.append({"code": "named_volume", "names": ", ".join(sorted(named))})
    lines = [_header(texts, header)] + _note_lines(notes, texts) + [""] + emit(document)
    env_values = values if include_values else {item: "" for item in values}
    return {
        "name": name,
        "container": container,
        "compose": "\n".join(lines) + "\n",
        "env": env_file(env_values, texts),
        "notes": notes,
        "secrets": found,
    }


def make_zip(payload):
    """files: [{path, text}] → a zip, base64. Paths stay inside the archive."""
    files = payload.get("files")
    if not isinstance(files, list) or not files or len(files) > MAX_FILES:
        raise ApiError("nothing_selected")
    buffer = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in files:
            path = str(item.get("path", ""))
            parts = [part for part in path.split("/") if part]
            if not parts or any(part in (".", "..") for part in parts) or "\\" in path:
                raise ApiError("bad_request")
            data = str(item.get("text", "")).encode("utf-8", "replace")
            total += len(data)
            if total > MAX_ZIP_BYTES:
                raise ApiError("too_large")
            info = zipfile.ZipInfo("/".join(parts), date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = (0o600 if parts[-1].startswith(".env") else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return {"zip": base64.b64encode(buffer.getvalue()).decode("ascii")}


def handle(paths, action, payload):
    if action == "state":
        return public_state(paths)
    if action == "save_settings":
        return save_settings(paths, payload)
    if action == "facts":
        return {"facts": [facts(item, payload.get("networks")) for item in payload.get("containers") or []]}
    if action == "compose":
        return compose(payload)
    if action == "zip":
        return make_zip(payload)
    raise ApiError("unknown_action")
