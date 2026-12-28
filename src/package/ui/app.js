"use strict";
(function () {
  const VERSION = "__VERSION__";
  const BETA = __BETA__;
  const $ = (id) => document.getElementById(id);
  const TEXT = window.PERESTROIKA_TEXT;
  const REPORT_URL = "https://github.com/morcatt-labs/perestroika/issues/new";
  const WORKERS = 6;
  // DSM's language codes, mapped to the text files in text/.
  const DSM_LANGUAGES = { enu: "en", chs: "zh-Hans", cht: "zh-Hant", csy: "cs", dan: "da", fre: "fr", ger: "de", hun: "hu", ita: "it", jpn: "ja", krn: "ko", nld: "nl", nor: "nb", plk: "pl", ptb: "pt-BR", ptg: "pt-PT", rus: "ru", spn: "es", sve: "sv", tha: "th", trk: "tr" };
  const LANGUAGE_NAMES = { en: "English", ro: "Română", "zh-Hans": "简体中文", "zh-Hant": "繁體中文", cs: "Čeština", da: "Dansk", fr: "Français", de: "Deutsch", hu: "Magyar", it: "Italiano", ja: "日本語", ko: "한국어", nl: "Nederlands", nb: "Norsk", pl: "Polski", "pt-BR": "Português (Brasil)", "pt-PT": "Português (Portugal)", ru: "Русский", es: "Español", sv: "Svenska", th: "ไทย", tr: "Türkçe" };
  // File Station: a file that is already there.
  const FILE_EXISTS = 414;

  let synoToken = "";
  let state = { settings: {}, version: VERSION };
  let lang = "en";
  let containers = [];
  let facts = {};
  let images = {};
  let networks = [];
  let names = {};
  let selected = new Set();
  let showPackages = false;
  let mode = "each";
  let dockerState = "loading";
  let preview = null;
  let saving = null;
  let previewRun = 0;
  let settingsQueue = Promise.resolve();
  let fsRun = 0;
  let statusTimer = null;
  let diagnostics = [];

  /* Text */

  function t(key, values) {
    let text = (TEXT[lang] && TEXT[lang][key]) || TEXT.en[key] || key;
    Object.entries(values || {}).forEach(([name, value]) => { text = text.split("{" + name + "}").join(String(value)); });
    return text;
  }

  function loadLanguage() {
    const chosen = state.settings.language || "auto";
    const code = chosen === "auto" ? dsmLanguage() : chosen;
    if (TEXT[code] || !LANGUAGE_NAMES[code]) return Promise.resolve();
    return new Promise((resolve) => {
      document.head.append(el("script", { src: "text/" + code + ".js?v=" + VERSION, onload: resolve, onerror: resolve }));
    });
  }

  function applyLanguage() {
    const chosen = state.settings.language || "auto";
    lang = chosen === "auto" ? dsmLanguage() : chosen;
    if (!TEXT[lang]) lang = "en";
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach((node) => { node.textContent = t(node.dataset.i18n); });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((node) => { node.placeholder = t(node.dataset.i18nPlaceholder); });
    document.querySelectorAll("[data-i18n-label]").forEach((node) => { node.setAttribute("aria-label", t(node.dataset.i18nLabel)); });
    $("version").textContent = t("about.version", { v: state.version || VERSION }) + (BETA ? " · " + t("about.beta") : "");
    document.querySelectorAll(".beta-badge").forEach((badge) => { badge.hidden = !BETA; });
    document.querySelectorAll(".report-link").forEach((link) => { link.href = REPORT_URL + "?" + new URLSearchParams({ body: "Perestroika " + (state.version || VERSION) + "\n\n" }); });
  }

  function dsmLanguage() {
    try {
      const value = window.top._S && window.top._S("lang");
      if (DSM_LANGUAGES[value]) return DSM_LANGUAGES[value];
    } catch (ignored) { /* another origin */ }
    const browser = (navigator.language || "en").toLowerCase();
    return Object.keys(LANGUAGE_NAMES).find((code) => code.toLowerCase() === browser)
      || Object.keys(LANGUAGE_NAMES).find((code) => code.split("-")[0] === browser.split("-")[0]) || "en";
  }

  // What the page sends with each export, so the notes inside the files are in this language.
  function fileTexts() {
    const keys = Object.keys(TEXT.en).filter((key) => key.startsWith("note.") || ["header", "headerMany", "envHeader"].includes(key));
    return Object.fromEntries(keys.map((key) => [key, t(key)]));
  }

  function applyTheme() {
    const chosen = state.settings.theme || "auto";
    const dark = chosen === "dark" || (chosen === "auto" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }

  /* Calls */

  function el(tag, props, children) {
    const node = document.createElement(tag);
    Object.assign(node, props || {});
    (children || []).forEach((child) => node.append(child));
    return node;
  }

  function errorText(error) {
    return TEXT.en["error." + error.message] ? t("error." + error.message) : t("error.internal");
  }

  async function loadToken() {
    try {
      const inherited = window.top.SYNO.SDS.Session.SynoToken;
      if (inherited) { synoToken = decodeURIComponent(inherited); return; }
    } catch (ignored) { /* opened on its own */ }
    const response = await fetch("/webman/login.cgi", { credentials: "same-origin" });
    const match = (await response.text()).match(/"SynoToken"\s*:\s*"([^"]+)"/);
    if (match) synoToken = match[1];
  }

  async function api(action, payload) {
    const response = await fetch("api.cgi", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-SYNO-TOKEN": synoToken },
      body: JSON.stringify(Object.assign({ action: action }, payload || {})),
    });
    let result;
    try { result = await response.json(); } catch (ignored) { throw new Error("internal"); }
    if (!result.success) throw new Error(result.error || "internal");
    return result.data;
  }

  async function webapi(params) {
    const response = await fetch("/webapi/entry.cgi", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/x-www-form-urlencoded", "X-SYNO-TOKEN": synoToken },
      body: new URLSearchParams(params),
    });
    const result = await response.json();
    if (!result.success) {
      const failure = new Error("dsm");
      failure.code = result.error && result.error.code;
      throw failure;
    }
    return result.data;
  }

  async function pool(items, work) {
    let next = 0;
    const worker = async () => {
      while (next < items.length) {
        const index = next++;
        await work(items[index], index);
      }
    };
    await Promise.all(Array.from({ length: Math.min(WORKERS, items.length) }, worker));
  }

  function showStatus(text, sticky) {
    $("status-text").textContent = text;
    $("status").hidden = false;
    clearTimeout(statusTimer);
    if (!sticky) statusTimer = setTimeout(() => { $("status").hidden = true; }, 3500);
  }

  /* Docker: read through DSM's API with the administrator's session. Perestroika itself has no Docker access. */

  async function dockerAvailability() {
    let packageStatus = null;
    try {
      const data = await webapi({ api: "SYNO.Core.Package", version: "1", method: "list", additional: JSON.stringify(["status"]) });
      const item = (data.packages || []).find((pkg) => pkg.id === "ContainerManager" || pkg.id === "Docker");
      if (!item) return "missing";
      packageStatus = item.additional && item.additional.status;
      if (packageStatus && packageStatus !== "running") return "stopped";
    } catch (ignored) { /* keep going with the Docker API */ }
    try {
      await webapi({ api: "SYNO.Docker.Container", version: "1", method: "list", limit: "1", offset: "0", type: "all" });
      return "running";
    } catch (error) {
      return packageStatus === "running" || packageStatus === null ? "changed" : "stopped";
    }
  }

  async function loadDocker() {
    dockerState = "loading";
    renderList();
    dockerState = await dockerAvailability();
    if (dockerState !== "running") { renderList(); return; }
    try {
      const list = (await webapi({ api: "SYNO.Docker.Container", version: "1", method: "list", limit: "-1", offset: "0", type: "all" })).containers || [];
      const read = new Array(list.length);
      await pool(list, async (item, index) => {
        const merged = Object.assign({}, item);
        // DSM sometimes drops one of many requests made at once, so each container gets three tries.
        for (let attempt = 1; attempt <= 3 && !merged.details; attempt += 1) {
          try {
            const detail = await webapi({ api: "SYNO.Docker.Container", version: "1", method: "get", name: item.name });
            merged.profile = detail.profile || {};
            merged.details = detail.details || {};
          } catch (ignored) {
            await new Promise((resolve) => setTimeout(resolve, 400 * attempt));
          }
        }
        read[index] = merged;
      });
      containers = read;
      names = {};
      containers.forEach((item) => {
        const id = String((item.details && item.details.Id) || item.id || "");
        if (id) { names[id] = item.name; names[id.slice(0, 12)] = item.name; }
      });
      try { networks = (await webapi({ api: "SYNO.Docker.Network", version: "1", method: "list" })).network || []; } catch (ignored) { networks = []; }
      // The image's own variables and command, so only what was set for the container is exported.
      images = {};
      const refs = Array.from(new Set(containers.map(imageOf).filter((ref) => ref && !ref.startsWith("sha256:"))));
      await pool(refs, async (ref) => {
        try { images[ref] = await webapi({ api: "SYNO.Docker.Image", version: "1", method: "get", image: ref }); } catch (ignored) { /* exported without subtracting */ }
      });
      const found = (await api("facts", { containers: containers, networks: networks })).facts;
      facts = Object.fromEntries(found.map((item) => [item.name, item]));
      containers.sort((a, b) => a.name.localeCompare(b.name));
      selected = new Set(Array.from(selected).filter((name) => facts[name]));
    } catch (error) {
      dockerState = error.message === "dsm" ? "changed" : "error";
      if (error.message === "session") return block("session");
    }
    renderList();
  }

  function imageOf(item) {
    return String((item.details && item.details.Config && item.details.Config.Image) || item.image || "");
  }

  /* The list */

  function visible() {
    const query = $("search").value.trim().toLowerCase();
    const show = state.settings.filter || "all";
    const rows = containers.filter((item) => {
      const fact = facts[item.name] || {};
      if (fact.package && !showPackages) return false;
      if (show !== "all" && !!fact.running !== (show === "running")) return false;
      return !query || item.name.toLowerCase().includes(query) || String(fact.image || "").toLowerCase().includes(query);
    });
    const sort = state.settings.sort || "name";
    const key = (item) => {
      const fact = facts[item.name] || {};
      return sort === "newest" ? String(fact.created || "") : sort === "image" ? String(fact.image || imageOf(item) || "").toLowerCase() : "";
    };
    return rows.sort((a, b) => {
      const order = sort === "newest" ? key(b).localeCompare(key(a)) : key(a).localeCompare(key(b));
      return order || a.name.localeCompare(b.name);
    });
  }

  function badge(text, kind) {
    return el("span", { className: "badge" + (kind ? " " + kind : ""), textContent: text });
  }

  function renderList() {
    const message = { missing: "missing", stopped: "off", changed: "broken", error: "broken" }[dockerState];
    $("docker-message").hidden = !message;
    if (message) {
      $("docker-title").textContent = t("docker." + message + "Title");
      $("docker-text").textContent = t("docker." + message + "Text");
      $("open-center").hidden = message === "broken";
    }
    $("loading").hidden = dockerState !== "loading";
    const rows = dockerState === "running" ? visible() : [];
    $("no-results").hidden = dockerState !== "running" || rows.length > 0;
    $("no-results").textContent = containers.length ? t("list.noResults") : t("list.none");
    const view = state.settings.view || "list";
    $("list").className = "rows containers view-" + view;
    $("view").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.value === view)));
    $("filter").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.value === (state.settings.filter || "all"))));
    $("sort").value = state.settings.sort || "name";
    const head = view === "details" && rows.length ? [el("li", { className: "table-head" }, [el("span", { className: "box" }),
      ...["details.container", "details.state", "details.ports", "details.network", "details.folders", "details.restart", "details.created"].map((key) => el("span", { textContent: t(key) }))])] : [];
    $("list").replaceChildren(...head, ...rows.map((item) => {
      const fact = facts[item.name] || {};
      const box = el("input", { type: "checkbox", checked: selected.has(item.name) });
      box.setAttribute("aria-label", item.name);
      box.addEventListener("change", () => { if (box.checked) selected.add(item.name); else selected.delete(item.name); renderActions(); box.closest("label").classList.toggle("on", box.checked); });
      const stateBadge = () => badge(t(fact.running ? "badge.running" : "badge.stopped"), fact.running ? "running" : "stopped");
      const meta = el("span", { className: "meta" }, [stateBadge()]);
      if (fact.secrets) meta.append(badge(t("badge.secrets"), "warn"));
      if (view !== "details") (fact.networks || []).forEach((name) => meta.append(badge(t("badge.network", { name: name }), "info")));
      if (fact.project) {
        const mark = badge(t("badge.project", { name: fact.project.name }), "info");
        mark.title = t("badge.projectHint", { file: (fact.project.files || []).join(", ") });
        meta.append(mark);
      }
      if (fact.untagged) meta.append(badge(t("badge.untagged"), "warn"));
      if (fact.unread) meta.append(badge(t("badge.unread"), "warn"));
      if (fact.package) meta.append(badge(t("badge.package")));
      const name = el("span", { className: "grow" }, [el("b", { textContent: item.name }), el("span", { className: "image", textContent: fact.image || imageOf(item) })]);
      if (view !== "details") {
        name.append(meta);
        return el("li", {}, [el("label", { className: selected.has(item.name) ? "on" : "" }, [box, name])]);
      }
      // One row of facts; the running badge becomes its own column.
      meta.firstChild.remove();
      name.append(meta);
      const cell = (text, label) => el("span", { className: "cell", textContent: text || t("details.none"), title: label });
      return el("li", {}, [el("label", { className: selected.has(item.name) ? "on" : "" }, [box, name,
        el("span", { className: "cell" }, [stateBadge()]),
        cell((fact.ports || []).join("\n"), t("details.ports")),
        cell(fact.network === "container" ? t("details.shared") : fact.network, t("details.network")),
        cell(fact.mounts ? String(fact.mounts) : "", t("details.folders")),
        cell(fact.restart === "no" ? t("details.never") : fact.restart, t("details.restart")),
        cell(fact.created, t("details.created"))])]);
    }));
    $("select-all").textContent = rows.length && rows.every((item) => selected.has(item.name)) ? t("list.selectNone") : t("list.selectAll");
    renderActions();
  }

  function renderActions() {
    const count = selected.size;
    // The bar belongs to the Containers screen; a change made in Settings redraws the list but must not bring it up there.
    $("actions").hidden = count === 0 || $("screen-containers").hidden;
    $("selected-count").textContent = t("actions.selected", { n: count });
    $("mode").hidden = count < 2;
    $("mode").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.value === mode)));
  }

  function chosen() {
    return containers.filter((item) => selected.has(item.name));
  }

  // "One file for all" stays chosen while its switch is hidden, but with one container there is nothing to join.
  function together() {
    return mode === "one" && selected.size > 1;
  }

  /* Building files: the NAS turns the containers into compose text; the page only shows and moves it. */

  async function build(list, options) {
    const used = {};
    list.forEach((item) => { const ref = imageOf(item); if (images[ref]) used[ref] = images[ref]; });
    return (await api("compose", {
      containers: list, images: used, networks: networks, names: names, texts: fileTexts(),
      date: new Date().toISOString().slice(0, 10), version: state.version || VERSION,
      options: Object.assign({ hide_secrets: state.settings.hide_secrets !== false, include_values: state.settings.hide_secrets !== false && !!state.settings.include_values, relative: !!state.settings.relative, folder: state.settings.folder, combined: together() }, options || {}),
    })).files;
  }

  // Where each file goes, in a zip or on the NAS: one folder per container, or everything together.
  function filesToWrite(files) {
    const out = [];
    files.forEach((file) => {
      const folder = !together() ? file.name + "/" : "";
      out.push({ path: folder + "docker-compose.yml", text: file.compose });
      if (file.env) out.push({ path: folder + ".env", text: file.env });
    });
    return out;
  }

  function saveBlob(blob, name) {
    const link = el("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(link);
    link.click();
    setTimeout(() => { URL.revokeObjectURL(link.href); link.remove(); }, 1000);
  }

  async function download(files) {
    try {
      const date = new Date().toISOString().slice(0, 10);
      if (files.length === 1 && !files[0].env) {
        const name = together() ? "docker-compose.yml" : files[0].name + "-docker-compose.yml";
        saveBlob(new Blob([files[0].compose], { type: "text/yaml" }), name);
      } else {
        const data = await api("zip", { files: filesToWrite(files) });
        const bytes = Uint8Array.from(atob(data.zip), (c) => c.charCodeAt(0));
        saveBlob(new Blob([bytes], { type: "application/zip" }), "perestroika-" + date + ".zip");
        // Say why a zip came down when only one compose file was asked for.
        if (files.length === 1) { showStatus(t("status.downloadedZip")); return; }
      }
      showStatus(t("status.downloaded"));
    } catch (error) {
      showStatus(errorText(error), true);
    }
  }

  /* Preview */

  async function openPreview() {
    if (!selected.size) return;
    preview = { hide: state.settings.hide_secrets !== false, values: state.settings.hide_secrets !== false && !!state.settings.include_values, relative: !!state.settings.relative, index: 0, source: "rebuilt", files: [], original: {} };
    $("opt-hide").checked = preview.hide;
    $("opt-values").checked = preview.values;
    $("opt-relative").checked = preview.relative;
    $("preview-sheet").showModal();
    await refreshPreview();
  }

  // Until the new files are here nothing can be copied, downloaded or saved: the old ones may still show what was just hidden.
  function previewReady(ready) {
    ["preview-copy", "preview-download", "preview-save"].forEach((id) => { $(id).disabled = !ready; });
  }

  async function refreshPreview() {
    const run = ++previewRun;
    previewReady(false);
    preview.files = [];
    $("code").textContent = t("list.loading");
    $("env-box").hidden = true;
    $("opt-values-line").hidden = !preview.hide;
    let files;
    try {
      files = await build(chosen(), { hide_secrets: preview.hide, include_values: preview.values, relative: preview.relative });
    } catch (error) {
      if (run === previewRun) $("code").textContent = errorText(error);
      return;
    }
    // A later change of the options has its own answer on the way.
    if (run !== previewRun) return;
    preview.files = files;
    previewReady(true);
    if (preview.index >= preview.files.length) preview.index = 0;
    const select = $("preview-file");
    select.hidden = preview.files.length < 2;
    select.replaceChildren(...preview.files.map((file, index) => el("option", { value: String(index), textContent: file.name })));
    select.value = String(preview.index);
    showPreviewFile();
  }

  async function showPreviewFile() {
    const file = preview.files[preview.index];
    if (!file) return;
    $("preview-title").textContent = !together() ? file.name : t("preview.titleMany", { n: selected.size });
    const fact = file.container ? facts[file.container] : null;
    const original = fact && fact.project && fact.project.files[0];
    $("preview-source").hidden = !original;
    if (!original) preview.source = "rebuilt";
    $("preview-source").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.value === preview.source)));
    const source = preview.source;
    const showingOriginal = source !== "rebuilt";
    $("preview-options").hidden = showingOriginal;
    $("preview-original-note").hidden = source !== "original";
    $("preview-diff-note").hidden = source !== "diff";
    $("preview-download").hidden = $("preview-save").hidden = showingOriginal;
    if (showingOriginal) {
      $("env-box").hidden = true;
      const shown = preview;
      if (shown.original[original] === undefined) {
        $("code").textContent = t("list.loading");
        shown.original[original] = await readNasFile(original);
      }
      // Another file, another tab or a new preview was opened meanwhile.
      if (preview !== shown || shown.source !== source || shown.files[shown.index] !== file) return;
      const text = shown.original[original];
      if (text === null) $("code").textContent = t("preview.originalFailed", { file: original });
      else if (source === "original") paintYaml($("code"), text);
      else paintDiff($("code"), text, file.compose, fact.project.service || file.container);
      return;
    }
    paintYaml($("code"), file.compose);
    $("env-box").hidden = !file.env;
    if (file.env) paintYaml($("env-code"), file.env);
  }

  // One service's lines from a compose file: what sits under "services:" -> "<name>:", without comments, blanks or quotes.
  function serviceLines(text, name) {
    const lines = text.split("\n");
    const indent = (line) => line.length - line.trimStart().length;
    const top = lines.findIndex((line) => /^services:\s*(#.*)?$/.test(line));
    if (top < 0) return null;
    let start = -1;
    let depth = -1;
    for (let i = top + 1; i < lines.length; i += 1) {
      const line = lines[i];
      if (!line.trim() || line.trim().startsWith("#")) continue;
      if (indent(line) === 0) break;
      if (depth < 0) depth = indent(line);
      if (indent(line) === depth && line.trim().replace(/^["']|["']?:.*$/g, "") === name) { start = i; break; }
    }
    if (start < 0) return null;
    const out = [];
    for (let i = start + 1; i < lines.length; i += 1) {
      const line = lines[i];
      if (!line.trim() || line.trim().startsWith("#")) continue;
      if (indent(line) <= depth) break;
      out.push(line.replace(/\s+#.*$/, "").replace(/"([^"]*)"|'([^']*)'/g, "$1$2").trimEnd().slice(depth));
    }
    return out;
  }

  // The original service next to the rebuilt one, line by line: "-" only in the original, "+" only in Perestroika's.
  function paintDiff(box, originalText, rebuiltText, service) {
    const before = serviceLines(originalText, service);
    const rebuiltName = (rebuiltText.match(/^services:\s*\n\s+["']?([^"':\s]+)/m) || [])[1] || service;
    const after = serviceLines(rebuiltText, rebuiltName) || [];
    if (!before) { box.textContent = t("preview.diffNoService", { name: service }); return; }
    const n = before.length;
    const m = after.length;
    const same = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
    for (let i = n - 1; i >= 0; i -= 1) {
      for (let j = m - 1; j >= 0; j -= 1) {
        same[i][j] = before[i] === after[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
      }
    }
    const rows = [];
    let i = 0;
    let j = 0;
    while (i < n || j < m) {
      if (i < n && j < m && before[i] === after[j]) { rows.push([" ", before[i]]); i += 1; j += 1; }
      else if (j < m && (i >= n || same[i][j + 1] >= same[i + 1][j])) { rows.push(["+", after[j]]); j += 1; }
      else { rows.push(["-", before[i]]); i += 1; }
    }
    if (rows.every((row) => row[0] === " ")) { box.textContent = t("preview.diffSame"); return; }
    box.replaceChildren(...rows.map(([mark, line]) => el("span", { className: mark === "+" ? "add" : mark === "-" ? "del" : "same", textContent: mark + " " + line })));
  }

  // Comments, keys and values in their own colour; built from text nodes, never from markup.
  function paintYaml(box, text) {
    box.replaceChildren(...text.split("\n").flatMap((line) => {
      const parts = [];
      const comment = line.match(/^(\s*)(#.*)$/);
      const pair = line.match(/^(\s*-?\s*)([^\s"'#][^:]*?|"[^"]*")(:)(\s.*)?$/);
      if (comment) parts.push(comment[1], el("span", { className: "c", textContent: comment[2] }));
      else if (pair) parts.push(pair[1], el("span", { className: "k", textContent: pair[2] }), pair[3], pair[4] ? el("span", { className: "v", textContent: pair[4] }) : "");
      else parts.push(line);
      parts.push("\n");
      return parts;
    }));
  }

  async function readNasFile(path) {
    const query = new URLSearchParams({ api: "SYNO.FileStation.Download", version: "2", method: "download", mode: "open", path: JSON.stringify([path]), SynoToken: synoToken });
    try {
      const response = await fetch("/webapi/entry.cgi?" + query, { credentials: "same-origin" });
      if (!response.ok || /json/i.test(response.headers.get("Content-Type") || "")) return null;
      return await response.text();
    } catch (ignored) {
      return null;
    }
  }

  function copyText(text) {
    const area = el("textarea", { value: text });
    document.body.append(area);
    area.select();
    // navigator.clipboard needs HTTPS, which many DSM addresses don't use.
    document.execCommand("copy");
    area.remove();
  }

  /* Saving on the NAS: File Station, with the administrator's rights; Perestroika itself can't write there. */

  // options: what the preview showed (secrets, relative paths); empty means the settings.
  function openFolderPicker(purpose, options) {
    saving = { purpose: purpose, options: options || {}, folder: state.settings.folder || "", files: null, conflicts: [], existing: new Map(), answers: new Map(), written: new Set(), busy: false, cancelled: false };
    $("save-title").textContent = purpose === "default" ? t("save.chooseTitle") : t("save.title");
    $("save-text").textContent = purpose === "default" ? t("save.chooseText") : t(together() ? "save.textOne" : "save.textEach");
    $("save-here").textContent = purpose === "default" ? t("save.useFolder") : t("save.here");
    $("conflict").hidden = true;
    $("save-sheet").classList.remove("asking");
    $("save-foot").hidden = false;
    $("save-progress").textContent = "";
    $("save-sheet").showModal();
    listFolder(saving.folder);
  }

  function renderCrumbs(path) {
    const crumbs = [el("button", { type: "button", textContent: t("save.shared"), onclick: () => listFolder("") })];
    let current = "";
    path.split("/").filter(Boolean).forEach((part) => {
      current += "/" + part;
      const target = current;
      crumbs.push(el("button", { type: "button", textContent: part, onclick: () => listFolder(target) }));
    });
    $("fs-path").replaceChildren(...crumbs);
  }

  async function listFolder(path) {
    // The folder stays put while files are being written to it.
    if (saving.busy) return;
    const run = ++fsRun;
    saving.folder = path;
    $("save-here").disabled = !path;
    renderCrumbs(path);
    const note = (text) => $("fs-list").replaceChildren(el("li", { className: "note", textContent: text }));
    note(t("save.loading"));
    try {
      const rows = path
        ? (await webapi({ api: "SYNO.FileStation.List", version: "2", method: "list", folder_path: path, filetype: "dir", sort_by: "name", limit: "2000", offset: "0" })).files
        : (await webapi({ api: "SYNO.FileStation.List", version: "2", method: "list_share", sort_by: "name", limit: "1000", offset: "0" })).shares;
      if (run !== fsRun) return;
      const folders = (rows || []).filter((row) => row.isdir !== false);
      if (!folders.length) { note(t("save.noFolders")); return; }
      $("fs-list").replaceChildren(...folders.map((row) => el("li", {}, [el("button", { type: "button", className: "folder", textContent: row.name, onclick: () => listFolder(row.path) })])));
    } catch (error) {
      if (run !== fsRun) return;
      if (path) listFolder(""); else note(errorText(error));
    }
  }

  // DSM's overwrite: "true" replaces, "false" silently skips an existing file, and left out it answers 414.
  async function upload(folder, name, text, replace) {
    const query = new URLSearchParams({ api: "SYNO.FileStation.Upload", version: "2", method: "upload", SynoToken: synoToken });
    const form = new FormData();
    form.append("path", folder);
    form.append("create_parents", "true");
    if (replace) form.append("overwrite", "true");
    form.append("file", new Blob([text], { type: "application/octet-stream" }), name);
    const response = await fetch("/webapi/entry.cgi?" + query, { method: "POST", credentials: "same-origin", body: form });
    const result = await response.json().catch(() => ({ success: false }));
    return result.success ? "ok" : (result.error && result.error.code) === FILE_EXISTS ? "exists" : "failed";
  }

  // The files already in a folder. A folder that isn't there yet has none.
  async function namesIn(folder) {
    try {
      const rows = (await webapi({ api: "SYNO.FileStation.List", version: "2", method: "list", folder_path: folder, filetype: "file", limit: "5000", offset: "0" })).files || [];
      return new Set(rows.map((row) => row.name));
    } catch (error) {
      return new Set();
    }
  }

  function placeOf(job, file) {
    const slash = file.path.lastIndexOf("/");
    return { folder: job.folder + (slash > 0 ? "/" + file.path.slice(0, slash) : ""), name: file.path.slice(slash + 1) };
  }

  // Each save works on its own job: closing the window and opening it again starts another one, and the old one still stops.
  async function saveHere() {
    const job = saving;
    if (!job.folder || job.busy) return;
    if (job.purpose === "default") {
      await saveSettings({ folder: job.folder });
      $("save-sheet").close();
      return;
    }
    $("save-here").disabled = true;
    job.busy = true;
    try {
      // Built again for this folder, so relative paths point the right way.
      const files = await build(chosen(), Object.assign({}, job.options, { folder: job.folder }));
      if (job.cancelled) return;
      job.files = filesToWrite(files);
      // A second try after a failed file starts over; what is already there comes up in the list.
      [job.existing, job.answers, job.written].forEach((kept) => kept.clear());
      await checkAndWrite(job);
    } catch (error) {
      job.busy = false;
      if (job.cancelled) return;
      $("save-progress").textContent = errorText(error);
      $("save-here").disabled = false;
    }
  }

  // Asks before anything is written: first look at what is already in the folders.
  async function checkAndWrite(job) {
    $("save-progress").textContent = t("save.checking");
    const folders = [...new Set(job.files.map((file) => placeOf(job, file).folder))];
    await pool(folders, async (folder) => { job.existing.set(folder, await namesIn(folder)); });
    if (job.cancelled) return;
    job.conflicts = job.files.filter((file) => { const place = placeOf(job, file); return job.existing.get(place.folder).has(place.name); });
    if (job.conflicts.length) showConflicts();
    else await writeFiles(job);
  }

  // docker-compose.yml → docker-compose.perestroika.yml, then .perestroika-2.yml when that is taken too.
  function copyName(name, taken) {
    for (let n = 1; ; n += 1) {
      const mark = ".perestroika" + (n > 1 ? "-" + n : "");
      const copy = name === ".env" ? name + mark : name.replace(/\.yml$/, mark + ".yml");
      if (!taken.has(copy)) return copy;
    }
  }

  // The files already there, each with a box: ticked ones are replaced, the rest get a copy next to them.
  function showConflicts() {
    $("conflict-title").textContent = t("save.conflictTitle", { n: saving.conflicts.length });
    $("conflict-list").replaceChildren(...saving.conflicts.map((file, index) => {
      const box = el("input", { type: "checkbox" });
      box.dataset.index = String(index);
      box.addEventListener("change", countConflicts);
      return el("li", {}, [el("label", {}, [box, el("span", { className: "path", textContent: file.path })])]);
    }));
    $("conflict-all").checked = false;
    countConflicts();
    $("conflict").hidden = false;
    $("save-sheet").classList.add("asking");
    $("save-foot").hidden = true;
    $("save-progress").textContent = "";
  }

  function tickedConflicts() {
    return Array.from($("conflict-list").querySelectorAll("input:checked")).map((box) => saving.conflicts[Number(box.dataset.index)]);
  }

  function countConflicts() {
    const ticked = tickedConflicts().length;
    const total = saving.conflicts.length;
    $("conflict-all").checked = ticked === total;
    $("conflict-all").indeterminate = ticked > 0 && ticked < total;
    $("conflict-count").textContent = t("save.selectedCount", { n: ticked, total: total });
    $("conflict-replace").textContent = t("save.replaceSelected", { n: ticked });
    $("conflict-replace").disabled = ticked === 0;
  }

  // The answer to the conflict list: ticked files are replaced, the others get a copy next to them.
  function answerConflicts(how) {
    const job = saving;
    const ticked = new Set(how === "replace" ? tickedConflicts() : []);
    job.conflicts.forEach((file) => job.answers.set(file, ticked.has(file) ? "replace" : "keep"));
    writeFiles(job);
  }

  async function writeFiles(job) {
    $("conflict").hidden = true;
    $("save-sheet").classList.remove("asking");
    $("save-foot").hidden = false;
    $("save-here").disabled = true;
    const total = job.files.length;
    for (const file of job.files) {
      if (job.written.has(file)) continue;
      if (job.cancelled) {
        showStatus(t("save.stopped", { n: job.written.size, total: total }), true);
        return;
      }
      $("save-progress").textContent = t("save.saving", { n: job.written.size + 1, total: total });
      const place = placeOf(job, file);
      const taken = job.existing.get(place.folder);
      const answer = job.answers.get(file);
      let name;
      let result;
      do {
        name = answer === "keep" ? copyName(place.name, taken) : place.name;
        result = await upload(place.folder, name, file.text, answer === "replace").catch(() => "failed");
        taken.add(name);
      } while (result === "exists" && answer === "keep" && !job.cancelled);
      if (result === "ok") { job.written.add(file); continue; }
      if (job.cancelled) {
        showStatus(t("save.stopped", { n: job.written.size, total: total }), true);
        return;
      }
      if (result === "exists") {
        // Appeared after the check: ask again rather than skip it quietly.
        job.conflicts = [file];
        showConflicts();
        return;
      }
      if (!answer) taken.delete(name);
      job.busy = false;
      $("save-progress").textContent = t("save.failed", { file: place.folder + "/" + name });
      $("save-here").disabled = false;
      return;
    }
    job.busy = false;
    if (saving === job) $("save-sheet").close();
    showStatus(t("save.done", { folder: job.folder }));
  }

  /* Screens */

  function showScreen(name) {
    document.querySelectorAll(".screen").forEach((node) => { node.hidden = node.id !== "screen-" + name; });
    document.querySelectorAll(".nav").forEach((node) => {
      if (node.dataset.screen === name) node.setAttribute("aria-current", "page");
      else node.removeAttribute("aria-current");
    });
    $("actions").hidden = name !== "containers" || selected.size === 0;
    if (name === "diagnostics") runDiagnostics();
  }

  function renderSettings() {
    $("theme").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.value === state.settings.theme)));
    const select = $("language");
    select.replaceChildren(el("option", { value: "auto", textContent: t("settings.languageAuto") }),
      ...Object.keys(LANGUAGE_NAMES).map((code) => el("option", { value: code, textContent: LANGUAGE_NAMES[code] })));
    select.value = state.settings.language || "auto";
    $("set-hide").setAttribute("aria-checked", String(state.settings.hide_secrets !== false));
    $("set-relative").setAttribute("aria-checked", String(!!state.settings.relative));
    // Values only go somewhere when secrets are moved to .env.
    $("set-values-line").hidden = state.settings.hide_secrets === false;
    $("set-values").setAttribute("aria-checked", String(!!state.settings.include_values));
    $("set-folder-text").textContent = state.settings.folder || "";
  }

  // One at a time: with two on the way, the older answer could come last and undo the newer choice on screen.
  function saveSettings(change) {
    settingsQueue = settingsQueue.then(() => sendSettings(change));
    return settingsQueue;
  }

  async function sendSettings(change) {
    try {
      state = await api("save_settings", { settings: change });
    } catch (error) {
      showStatus(errorText(error), true);
      return;
    }
    await loadLanguage();
    applyTheme();
    applyLanguage();
    renderSettings();
    renderList();
  }

  async function runDiagnostics() {
    const box = $("checks");
    const show = (rows) => box.replaceChildren(...rows.map((row) => el("div", { className: "check-line" }, [
      el("span", { className: "dot " + row.level }), el("b", { textContent: row.name }), el("span", { textContent: row.value }),
    ])));
    show(["diag.dsm", "diag.docker", "diag.containers"].map((key) => ({ name: t(key), value: t("diag.checking"), level: "" })));
    let dsm = "?";
    try { dsm = String((await webapi({ api: "SYNO.Core.System", version: "1", method: "info" })).firmware_ver || "?").replace(/^DSM\s*/, ""); } catch (ignored) { /* unknown */ }
    const docker = await dockerAvailability().catch(() => "changed");
    const row = { running: ["diag.running", "ok"], missing: ["diag.missing", "warn"], stopped: ["diag.stopped", "warn"], changed: ["diag.changed", "bad"] }[docker];
    const read = containers.filter((item) => item.details).length;
    diagnostics = [
      { id: "dsm", name: t("diag.dsm"), value: dsm, level: "ok" },
      { id: "docker", name: t("diag.docker"), value: t(row[0]), level: row[1] },
      { id: "containers", name: t("diag.containers"), value: t("diag.read", { n: read + "/" + containers.length }), level: read === containers.length ? "ok" : "warn" },
    ];
    show(diagnostics);
  }

  function block(kind) {
    $("shell").hidden = true;
    $("blocked").hidden = false;
    $("blocked-title").textContent = t("blocked." + kind + "Title");
    $("blocked-text").textContent = t("blocked." + kind + "Text");
  }

  function wire() {
    document.querySelectorAll(".nav").forEach((button) => button.addEventListener("click", () => showScreen(button.dataset.screen)));
    $("search").addEventListener("input", renderList);
    $("select-all").addEventListener("click", () => {
      const rows = visible();
      const all = rows.every((item) => selected.has(item.name));
      rows.forEach((item) => { if (all) selected.delete(item.name); else selected.add(item.name); });
      renderList();
    });
    $("show-packages").addEventListener("click", () => {
      showPackages = !showPackages;
      $("show-packages").setAttribute("aria-pressed", String(showPackages));
      if (!showPackages) containers.forEach((item) => { if ((facts[item.name] || {}).package) selected.delete(item.name); });
      renderList();
    });
    $("docker-retry").addEventListener("click", loadDocker);
    $("open-center").addEventListener("click", () => { try { window.top.labs.morcatt.perestroika.openPackageCenter(); } catch (ignored) { /* opened on its own */ } });
    $("mode").querySelectorAll("button").forEach((button) => button.addEventListener("click", () => { mode = button.dataset.value; renderActions(); }));
    $("preview").addEventListener("click", openPreview);
    $("download").addEventListener("click", async () => {
      try { await download(await build(chosen())); } catch (error) { showStatus(errorText(error), true); }
    });
    $("save").addEventListener("click", () => openFolderPicker("save"));

    $("preview-file").addEventListener("change", () => { preview.index = Number($("preview-file").value); preview.source = "rebuilt"; showPreviewFile(); });
    $("preview-source").querySelectorAll("button").forEach((button) => button.addEventListener("click", () => { preview.source = button.dataset.value; showPreviewFile(); }));
    $("opt-hide").addEventListener("change", () => { preview.hide = $("opt-hide").checked; if (!preview.hide) { preview.values = false; $("opt-values").checked = false; } refreshPreview(); });
    $("opt-values").addEventListener("change", () => { preview.values = $("opt-values").checked; refreshPreview(); });
    $("opt-relative").addEventListener("change", () => { preview.relative = $("opt-relative").checked; refreshPreview(); });
    $("preview-copy").addEventListener("click", () => { copyText($("code").textContent); showStatus(t("preview.copied")); });
    $("preview-download").addEventListener("click", () => download(preview.files));
    $("preview-save").addEventListener("click", () => {
      const options = { hide_secrets: preview.hide, include_values: preview.values, relative: preview.relative };
      $("preview-sheet").close();
      openFolderPicker("save", options);
    });

    $("save-here").addEventListener("click", saveHere);
    $("conflict-replace").addEventListener("click", () => answerConflicts("replace"));
    $("conflict-all").addEventListener("change", () => {
      $("conflict-list").querySelectorAll("input").forEach((box) => { box.checked = $("conflict-all").checked; });
      countConflicts();
    });
    $("conflict-keep").addEventListener("click", () => answerConflicts("keep"));
    // Closing the dialog (Cancel, ×, Esc) stops a save between two files.
    $("save-sheet").addEventListener("close", () => { if (saving && saving.busy) saving.cancelled = true; });

    $("theme").querySelectorAll("button").forEach((button) => button.addEventListener("click", () => saveSettings({ theme: button.dataset.value })));
    $("view").querySelectorAll("button").forEach((button) => button.addEventListener("click", () => {
      state.settings.view = button.dataset.value;
      renderList();
      saveSettings({ view: button.dataset.value });
    }));
    $("filter").querySelectorAll("button").forEach((button) => button.addEventListener("click", () => {
      state.settings.filter = button.dataset.value;
      renderList();
      saveSettings({ filter: button.dataset.value });
    }));
    $("sort").addEventListener("change", () => {
      state.settings.sort = $("sort").value;
      renderList();
      saveSettings({ sort: $("sort").value });
    });
    $("language").addEventListener("change", () => saveSettings({ language: $("language").value }));
    $("set-hide").addEventListener("click", () => saveSettings({ hide_secrets: state.settings.hide_secrets === false }));
    $("set-relative").addEventListener("click", () => saveSettings({ relative: !state.settings.relative }));
    $("set-values").addEventListener("click", () => saveSettings({ include_values: !state.settings.include_values }));
    $("set-folder").addEventListener("click", () => openFolderPicker("default"));
    $("recheck").addEventListener("click", runDiagnostics);
    $("copy-report").addEventListener("click", () => {
      copyText(["Perestroika " + (state.version || VERSION)].concat(diagnostics.map((row) => row.id + ": " + row.level + " (" + row.value + ")")).join("\n"));
      showStatus(t("diag.copied"));
    });
    document.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => button.closest("dialog").close()));
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
  }

  (async function start() {
    applyTheme();
    wire();
    try {
      await loadToken();
      state = await api("state");
    } catch (error) {
      await loadLanguage();
      applyLanguage();
      block(error.message === "not_admin" ? "admin" : "session");
      return;
    }
    await loadLanguage();
    applyTheme();
    applyLanguage();
    renderSettings();
    $("shell").hidden = false;
    showScreen("containers");
    loadDocker();
  })();
})();
