<p align="center"><img src="docs/assets/banner.png" alt="Perestroika: a docker-compose.yml for every container on your Synology NAS"></p>

<h1 align="center">Perestroika</h1>

<p align="center"><strong>A docker-compose.yml for every container on your Synology NAS.</strong><br>Even for the ones you made by hand in Container Manager.</p>

<p align="center">
  <a href="https://github.com/morcatt-labs/perestroika/releases/download/v1.0.1/Perestroika-1.0.1-0009.spk"><img src="https://img.shields.io/badge/Download-Perestroika_1.0.1-9E1B22?style=for-the-badge" alt="Download Perestroika 1.0.1"></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="https://github.com/morcatt-labs/perestroika/issues/new/choose">Report a problem</a>
</p>

> [!NOTE]
> Perestroika only reads your containers and never changes them. Works on DSM 7.2 and newer, with Container Manager. DSM 7.0 and 7.1 are [planned](#next).

Perestroika means "rebuilding" in Russian. That's what you do after moving to a new NAS or reinstalling DSM. If you set up your containers in Container Manager's window, you have no compose files to bring with you. Perestroika reads the containers you already have and writes a compose file for each one: image, ports, folders, variables, network and restart policy.

## Install

You need an administrator account.

### From Package Center

1. In DSM, open **Package Center → Settings → Package Sources** and choose **Add**.
2. Name it `Morcatt Labs` and enter this location:
   ```text
   https://morcatt-labs.github.io/packages/
   ```
   If you already added it for Cattport, skip this step. If DSM doesn't accept the address, use `https://morcatt-labs.github.io/packages/index.json`.
3. Open **Community** in Package Center, find **Perestroika** and choose **Install**.

DSM warns that the package isn't from Synology. It does that for every package that doesn't come from Synology.

### Manual install

1. Download [`Perestroika-1.0.1-0009.spk`](https://github.com/morcatt-labs/perestroika/releases/download/v1.0.1/Perestroika-1.0.1-0009.spk).
2. In DSM, open **Package Center → Manual Install**, choose the file and finish the install.

## Use it

1. Open **Perestroika** from the main menu.
2. Tick the containers you want. **Running** and **Stopped** narrow the list, and you can sort it by name, by image or with the newest first.
3. Choose **Preview** to read the files, **Download** to get them on your computer, or **Save to NAS** to write them to a folder on the NAS. If some files are already there, Perestroika lists them before writing anything: tick the ones to replace, and the rest are saved next to the old ones as `docker-compose.perestroika.yml`. Older copies are never overwritten: the next one is `docker-compose.perestroika-2.yml`.

Each container gets its own folder with a `docker-compose.yml`. Choose **One file for all** to put several containers in one file, for example an app and its database.

<p align="center"><img src="docs/assets/list-light.png" alt="The container list with three containers chosen"></p>

## See it

<table>
  <tr>
    <td><img src="docs/assets/grid.png" alt="Containers as a grid"></td>
    <td><img src="docs/assets/details.png" alt="Containers as a table with ports, network, folders, restart policy and creation date"></td>
  </tr>
  <tr>
    <td><img src="docs/assets/preview.png" alt="Previewing the compose file and its .env file"></td>
    <td><img src="docs/assets/list-dark.png" alt="The container list in the dark theme"></td>
  </tr>
</table>

## What goes in the file

- Settings you chose for the container. Defaults that come from the image, such as its `PATH` or entry point, are left out so the file stays short.
- Ports, folders, named volumes, devices, environment variables, network, restart policy, memory and CPU limits, capabilities, health check and labels.
- Notes at the top of the file for anything you need to do first on the other NAS, such as creating a network or a volume.

Containers started with docker compose are marked **Made with compose**, whether you started them from the terminal or from a Container Manager project. Container Manager lists only the projects it created itself. Preview can show you the original compose file, and **Differences** shows line by line what the original has that the running container doesn't, and the other way round.

## Passwords and keys

**Hide secrets** is on by default. Passwords, tokens and keys are replaced with `${NAME}` in the compose file and listed in a separate `.env` file next to it. This covers variables, commands, health checks, labels, log settings and addresses like `redis://:password@host`. The `.env` file has empty values unless you turn on **Put their values in .env**, in Settings or just for one preview. Keep that file private.

Perestroika finds secrets by their names, such as `DB_PASSWORD` or `--api-token`. It can miss one with an unusual name, or a short option like `-p`, so read the file before you share it.

## What isn't in the file

- The data inside your folders and volumes. Copy those yourself.
- The images. Docker downloads them again. An image without a name, one you built yourself, has to be built or saved first; the file says so.

## Good to know

- Perestroika only reads. It doesn't change containers, Docker or DSM. It writes files only where you choose.
- Only administrators can open it.
- It needs Python 3 (`/usr/bin/python3`), which DSM includes, and Container Manager.
- The interface is in every language DSM offers, plus Romanian. It follows DSM's language unless you pick one in Settings.
- Paths can be written relative to the compose file, as `./config`, so a folder can move with its file. Turn it on in **Settings**.

## Next

- **DSM 7.0 and 7.1.** These have the older Docker package instead of Container Manager, so Perestroika doesn't install there yet. It needs testing on both first. If you still use one of them, [say so in an issue](https://github.com/morcatt-labs/perestroika/issues/new/choose): it helps decide how soon.

## Build from source

Needs Python 3 and Pillow.

```bash
python3 build_spk.py
python3 -m unittest test_core
python3 dev_server.py
```

The package is written to `dist/`. `dev_server.py` previews the interface at `http://localhost:8767/index.html` with DSM's answers simulated and made-up containers.

## License

© 2026 Morcatt Labs. The code is licensed under the GNU GPL version 3, see [LICENSE](LICENSE). The Perestroika name and logo are not covered by that license.

Synology and DSM are trademarks of Synology Inc. Docker is a trademark of Docker, Inc. Perestroika is an independent project and isn't affiliated with or endorsed by either of them.
