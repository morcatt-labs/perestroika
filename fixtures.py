"""Made-up containers in the shape DSM 7.4 returns them (SYNO.Docker.Container list + get, Image get, Network list).

Shared by dev_server.py and test_core.py. No real names, addresses or secrets.
"""
import copy

PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
DB_LOG = {"Type": "db", "Config": {}}


def _id(seed):
    return (seed * 64)[:64]


def container(name, image, seed, status="running", config=None, host=None, networks=None, mounts=None, labels=None, package=False):
    """One container as the page holds it: the list item merged with get's profile and details."""
    ident = _id(seed)
    config = dict({"Image": image, "Env": ["PATH=" + PATH], "Cmd": None, "Entrypoint": None, "Labels": labels or {},
                   "Hostname": ident[:12], "User": "", "WorkingDir": "", "Tty": False, "OpenStdin": False, "Healthcheck": None}, **(config or {}))
    host = dict({"Binds": [], "PortBindings": {}, "RestartPolicy": {"Name": "", "MaximumRetryCount": 0}, "NetworkMode": "bridge",
                 "Memory": 0, "MemorySwap": 0, "CpuShares": 0, "Privileged": False, "CapAdd": None, "CapDrop": None,
                 "Devices": None, "LogConfig": DB_LOG, "ShmSize": 67108864}, **(host or {}))
    return {
        "name": name, "id": ident, "image": image, "status": status, "is_package": package, "Labels": config["Labels"],
        "profile": {"name": name, "image": image, "is_package": package},
        "details": {"Id": ident, "Name": "/" + name, "Created": "2026-%02d-%02dT09:30:00Z" % (1 + ord(seed[0]) % 12, 1 + ord(seed[0]) % 28), "Config": config, "HostConfig": host, "Mounts": mounts or [],
                    "NetworkSettings": {"Networks": networks if networks is not None else {"bridge": {"IPAMConfig": None, "Aliases": None}}}},
    }


def stack(project, service):
    return {"com.docker.compose.project": project, "com.docker.compose.service": service,
            "com.docker.compose.project.config_files": "/volume1/docker/stacks/%s/compose.yaml" % project,
            "com.docker.compose.project.working_dir": "/volume1/docker/stacks/" + project, "com.docker.compose.version": "2.20.1",
            "com.docker.compose.config-hash": "abc", "com.docker.compose.oneoff": "False", "com.docker.compose.container-number": "1"}


NETWORKS = [
    {"id": _id("b"), "name": "bridge", "driver": "bridge", "subnet": "172.17.0.0/16", "gateway": "172.17.0.1", "iprange": "", "containers": []},
    {"id": _id("h"), "name": "host", "driver": "host", "subnet": "", "gateway": "", "iprange": "", "containers": []},
    {"id": _id("n"), "name": "home_net", "driver": "bridge", "subnet": "172.20.0.0/16", "gateway": "172.20.0.1", "iprange": "", "containers": []},
]
ON_HOME = {"home_net": {"IPAMConfig": None, "Aliases": None}}

CONTAINERS = [
    # Made in Container Manager's window: tty, hostname = name, CPU priority, memory limit with DSM's doubled swap.
    container("jellyfin", "jellyfin/jellyfin:10.10.3", "1", config={
        "Env": ["PATH=" + PATH, "TZ=Europe/Berlin", "PUID=1026", "PGID=100", "JELLYFIN_PublishedServerUrl=http://10.19.88.1:8096"],
        "Hostname": "jellyfin", "Tty": True, "OpenStdin": True, "WorkingDir": "/", "Entrypoint": ["/jellyfin/jellyfin"]},
        host={"Binds": ["/volume1/docker/jellyfin/config:/config:rw", "/volume2/media:/media:ro"],
              "PortBindings": {"8096/tcp": [{"HostIp": "", "HostPort": "8096"}], "7359/udp": [{"HostIp": "", "HostPort": "7359"}]},
              "RestartPolicy": {"Name": "always", "MaximumRetryCount": 0}, "Memory": 2147483648, "MemorySwap": 4294967296, "CpuShares": 50,
              "Devices": [{"PathOnHost": "/dev/dri", "PathInContainer": "/dev/dri", "CgroupPermissions": "rwm"}]}),
    # A stack from the command line: network given by ID, secrets in env, json-file logs, healthcheck.
    container("paperless", "ghcr.io/paperless-ngx/paperless-ngx:2.13", "2", labels=stack("paperless", "webserver"), config={
        "Env": ["PATH=" + PATH, "PAPERLESS_DBHOST=paperless-db", "PAPERLESS_DBPASS=correct-horse", "PAPERLESS_SECRET_KEY=s3cr3t$value",
                "PAPERLESS_URL=https://docs.example.com", "PAPERLESS_REDIS=redis://:redispass@paperless-redis:6379"],
        "Hostname": "paperless", "Cmd": ["/usr/local/bin/paperless_cmd.sh"], "Entrypoint": ["/sbin/docker-entrypoint.sh"],
        "Healthcheck": {"Test": ["CMD", "curl", "-fs", "http://localhost:8000"], "Interval": 30000000000, "Timeout": 10000000000, "Retries": 5}},
        host={"Binds": ["/volume1/docker/stacks/paperless/data:/usr/src/paperless/data:rw", "/volume1/docker/stacks/paperless/media:/usr/src/paperless/media:rw"],
              "PortBindings": {"8000/tcp": [{"HostIp": "10.19.88.1", "HostPort": "8010"}]}, "NetworkMode": _id("n"),
              "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}, "Memory": 1073741824, "MemorySwap": 1073741824,
              "LogConfig": {"Type": "json-file", "Config": {"max-size": "5m", "max-file": "3"}}},
        networks={"home_net": {"IPAMConfig": None, "Aliases": ["paperless", "webserver", _id("2")[:12]]}}),
    container("paperless-db", "postgres:16-alpine", "3", labels=stack("paperless", "db"), config={
        "Env": ["PATH=" + PATH, "PGDATA=/var/lib/postgresql/data", "POSTGRES_USER=paperless", "POSTGRES_PASSWORD=correct-horse"],
        "Cmd": ["postgres"], "Entrypoint": ["docker-entrypoint.sh"], "Hostname": "paperless-db"},
        host={"Binds": ["pgdata:/var/lib/postgresql/data:rw"], "NetworkMode": "home_net", "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
              "ShmSize": 268435456},
        networks={"home_net": {"IPAMConfig": {"IPv4Address": "172.20.0.5"}, "Aliases": ["paperless-db", "db"]}},
        mounts=[{"Type": "volume", "Name": "pgdata", "Source": "/volume1/@docker/volumes/pgdata/_data", "Destination": "/var/lib/postgresql/data", "RW": True},
                {"Type": "volume", "Name": _id("9"), "Source": "", "Destination": "/var/run/postgresql", "RW": True}]),
    container("paperless-redis", "redis:7-alpine", "4", labels=stack("paperless", "broker"), config={
        "Cmd": ["redis-server", "--requirepass", "redispass", "--save", "60", "1"], "Entrypoint": ["docker-entrypoint.sh"]},
        host={"NetworkMode": "home_net", "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}},
        networks=dict(ON_HOME)),
    # VPN with another container sharing its network.
    container("gluetun", "qmcgaw/gluetun:v3.39", "5", config={
        "Env": ["PATH=" + PATH, "VPN_SERVICE_PROVIDER=mullvad", "WIREGUARD_PRIVATE_KEY=AAAAkey=", "SERVER_CITIES=Königsberg"],
        "Hostname": "gluetun"},
        host={"PortBindings": {"8080/tcp": [{"HostIp": "", "HostPort": "8080"}]}, "CapAdd": ["NET_ADMIN"],
              "Devices": [{"PathOnHost": "/dev/net/tun", "PathInContainer": "/dev/net/tun", "CgroupPermissions": "rwm"}],
              "RestartPolicy": {"Name": "always", "MaximumRetryCount": 0}, "Sysctls": {"net.ipv6.conf.all.disable_ipv6": "1"}}),
    container("qbittorrent", "lscr.io/linuxserver/qbittorrent:latest", "6", config={
        "Env": ["PATH=" + PATH, "PUID=1026", "PGID=100", "WEBUI_PORT=8080", "HOME=/root"], "Entrypoint": ["/init"]},
        host={"Binds": ["/volume1/docker/qbittorrent:/config", "/volume2/downloads:/downloads"], "NetworkMode": "container:" + _id("5"),
              "RestartPolicy": {"Name": "on-failure", "MaximumRetryCount": 3}},
        networks={}),
    # Docker socket, the host's clock, a label with a hashed password.
    container("watchtower", "containrrr/watchtower", "7", config={
        "Env": ["PATH=" + PATH, "WATCHTOWER_CLEANUP=true", "WATCHTOWER_NOTIFICATION_URL=telegram://token@telegram?chats=1"],
        "Entrypoint": ["/watchtower"], "Cmd": ["--interval", "86400"]},
        host={"Binds": ["/var/run/docker.sock:/var/run/docker.sock", "/etc/localtime:/etc/localtime:ro"],
              "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}},
        labels={"traefik.http.middlewares.auth.basicauth.users": "admin:$apr1$xyz$abc", "com.centurylinklabs.watchtower.enable": "true",
                "org.opencontainers.image.version": "1.7.1", "maintainer": "someone"}),
    # Host network, privileged, stopped.
    container("homeassistant", "ghcr.io/home-assistant/home-assistant:stable", "8", status="stopped", config={
        "Env": ["PATH=" + PATH, "TZ=Europe/Berlin", "GREETING=costs $5"], "Hostname": "nas", "Entrypoint": ["/init"]},
        host={"Binds": ["/volume1/docker/homeassistant:/config", "/run/dbus:/run/dbus:ro"], "NetworkMode": "host", "Privileged": True,
              "RestartPolicy": {"Name": "", "MaximumRetryCount": 0}, "Tmpfs": {"/tmp": "size=64m"}},
        networks={"host": {"IPAMConfig": None, "Aliases": None}}),
    # Built on the NAS: the image has no name.
    container("my-script", "sha256:" + _id("f"), "9", status="stopped", config={
        "Env": ["PATH=" + PATH, "API_TOKEN=abc123"], "Cmd": ["python3", "run.py"], "WorkingDir": "/app"},
        host={"Binds": ["/volume1/docker/my-script:/app"]}),
    # Belongs to a DSM package; hidden unless asked for.
    container("synology_docviewer_1", "synology/docviewer:1.3.0.0126", "a", package=True),
]

IMAGES = {
    "jellyfin/jellyfin:10.10.3": {"env": [{"key": "PATH", "value": PATH}], "cmd": [], "entrypoint": ["/jellyfin/jellyfin"]},
    "ghcr.io/paperless-ngx/paperless-ngx:2.13": {"env": [{"key": "PATH", "value": PATH}], "cmd": ["/usr/local/bin/paperless_cmd.sh"], "entrypoint": ["/sbin/docker-entrypoint.sh"]},
    "postgres:16-alpine": {"env": [{"key": "PATH", "value": PATH}, {"key": "PGDATA", "value": "/var/lib/postgresql/data"}], "cmd": ["postgres"], "entrypoint": ["docker-entrypoint.sh"]},
    "redis:7-alpine": {"env": [{"key": "PATH", "value": PATH}], "cmd": ["redis-server"], "entrypoint": ["docker-entrypoint.sh"]},
    "qmcgaw/gluetun:v3.39": {"env": [{"key": "PATH", "value": PATH}, {"key": "SERVER_CITIES", "value": ""}], "cmd": [], "entrypoint": ["/gluetun-entrypoint"]},
    "lscr.io/linuxserver/qbittorrent:latest": {"env": [{"key": "PATH", "value": PATH}, {"key": "HOME", "value": "/root"}, {"key": "WEBUI_PORT", "value": "8080"}], "cmd": [], "entrypoint": ["/init"]},
    "containrrr/watchtower": {"env": [{"key": "PATH", "value": PATH}], "cmd": [], "entrypoint": ["/watchtower"]},
    "ghcr.io/home-assistant/home-assistant:stable": {"env": [{"key": "PATH", "value": PATH}], "cmd": [], "entrypoint": ["/init"]},
    "synology/docviewer:1.3.0.0126": {"env": [{"key": "PATH", "value": PATH}], "cmd": [], "entrypoint": []},
}

# The compose file a stack already has, as File Station returns it.
STACK_FILES = {
    "/docker/stacks/paperless/compose.yaml": (
        "name: paperless\nservices:\n  webserver:\n    image: ghcr.io/paperless-ngx/paperless-ngx:2.13\n    container_name: paperless\n"
        "    restart: unless-stopped\n    ports:\n      - 10.19.88.1:8010:8000\n    volumes:\n      - ./data:/usr/src/paperless/data\n"
        "      - ./media:/usr/src/paperless/media\n    env_file: .env\n    networks:\n      - home_net\n"
        "  db:\n    image: postgres:16-alpine\n    container_name: paperless-db\n"),
}


def containers():
    return copy.deepcopy(CONTAINERS)


def list_item(item):
    """What SYNO.Docker.Container list returns for one container."""
    return {key: item[key] for key in ("name", "id", "image", "status", "is_package", "Labels")}
