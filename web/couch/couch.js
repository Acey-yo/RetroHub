/* RetroHub Couch-Oberfläche – gleiche Bedienung wie die Fire-TV-App.
 *
 * Modi (?mode=…):
 *   stream  – im Stream (Chromium-Kiosk auf dem Server). Gamepads über die Gamepad-API,
 *             Suche über eine Bildschirmtastatur. Spiele starten direkt im laufenden Stream.
 *   browser – zum Ausprobieren am PC/Handy (Tastatur: Pfeile, Enter, Esc, M, F, Bild ↑/↓).
 *   player  – „RetroHub spielen“ unter Windows: läuft über den Player auf diesem PC, der Spiele
 *             per Moonlight vom Server holt oder sie direkt startet, wenn der Server hier läuft.
 * ?wsnav=1: zusätzlich Controller-Navigation vom ESP32 über den Server annehmen.
 */
(() => {
  "use strict";

  const params = new URLSearchParams(location.search);
  const MODE = ["stream", "player"].includes(params.get("mode")) ? params.get("mode") : "browser";
  let WSNAV = params.get("wsnav") === "1" || params.get("mode") === "app";
  // Player mit Server auf einem anderen Rechner: Controller am ESP32-Empfänger sind dort virtuelle
  // Pads, die dieser PC nicht sieht – also deren Navigation vom Server übernehmen. Läuft der Server
  // hier, kommen dieselben Controller schon über die Gamepad-API an.
  if (MODE === "player") {
    fetch("/player/api/state").then((r) => r.json()).then((s) => { WSNAV = !s.local; }).catch(() => {});
  }
  const COLS = 6;
  const RAIL_MIN = 18;
  const TAB_ALL = "all", TAB_FAV = "fav", TAB_RECENT = "recent";
  const STAR = '<svg viewBox="0 0 24 24"><path d="M12 17.27 18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z"/></svg>';

  const $ = (id) => document.getElementById(id);
  const el = {
    bgA: $("bgA"), bgB: $("bgB"), chips: $("chips"), searchBox: $("searchBox"), search: $("search"),
    settings: $("settingsBtn"), title: $("title"), dot: $("dot"), sys: $("sys"), meta: $("meta"),
    hints: $("hints"), viewport: $("viewport"), track: $("track"), rail: $("rail"), empty: $("empty"),
    bubble: $("bubble"), toast: $("toast"), launch: $("launch"), launchTile: $("launchTile"),
    launchCover: $("launchCover"), launchSys: $("launchSys"), launchTitle: $("launchTitle"),
    launchStatus: $("launchStatus"), menu: $("menu"), menuTitle: $("menuTitle"), menuSub: $("menuSub"),
    menuItems: $("menuItems"), keyboard: $("keyboard"), kbInput: $("kbInput"), kbKeys: $("kbKeys"),
  };

  const state = {
    lib: null,          // {games, systems, byId, sysById}
    shown: [],
    tab: TAB_ALL,
    query: "",
    letters: [], letterStart: [], letterOf: [],
    sel: 0,
    zone: "grid",       // top | grid | rail | menu | kb | launch
    top: 0,             // Position in der Kopfzeile
    running: null,
    menu: { items: [], index: 0 },
    kb: { index: 0 },
    pitch: 0,
    backdrop: null,
    bgFront: el.bgA,
  };
  if (MODE === "stream") document.body.classList.add("pad");

  // ------------------------------------------------------------ Hilfen
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
    });
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { detail: text }; }
    if (!res.ok) throw new Error(data.detail || `Fehler ${res.status}`);
    return data;
  }

  function normalize(s) {
    return String(s || "").toLowerCase().replace(/ß/g, "ss").normalize("NFD")
      .replace(/\p{M}+/gu, "").replace(/[^a-z0-9]+/g, " ").trim();
  }

  function letterOf(key) {
    const c = normalize(key || "").charAt(0);
    return c >= "a" && c <= "z" ? c.toUpperCase() : "#";
  }

  const coverUrl = (g) => `/api/games/${encodeURIComponent(g.id)}/cover?w=320&v=${g.c}`;
  const backdropUrl = (g) => `/api/games/${encodeURIComponent(g.id)}/backdrop?v=${g.c}`;

  let toastTimer = null;
  function toast(text, bad = false) {
    if (!text) return;
    el.toast.textContent = text;
    el.toast.classList.toggle("bad", bad);
    el.toast.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.remove("on"), bad ? 5000 : 2600);
  }

  // ------------------------------------------------------------ Bibliothek
  async function load(first) {
    try {
      const data = await api("/api/tv/library");
      applyLibrary(data);
    } catch (e) {
      if (!state.lib) showEmpty(`RetroHub-Server nicht erreichbar: ${e.message}`);
      else if (first) toast("RetroHub-Server nicht erreichbar", true);
      if (!state.lib) setTimeout(() => load(true), 5000);
    }
  }

  function applyLibrary(data) {
    const sysById = {};
    for (const s of data.systems || []) sysById[s.id] = s;
    const games = (data.games || []).map((g) => {
      const s = sysById[g.s];
      return { ...g, letter: letterOf(g.k || g.t), text: ` ${normalize(g.t)} ${normalize(s ? s.short : g.s)} ` };
    });
    const byId = {};
    for (const g of games) byId[g.id] = g;
    const keep = currentGame() ? currentGame().id : null;
    state.lib = { games, systems: data.systems || [], sysById, byId };
    if (data.session) updateSession(data.session, false);
    if ((state.tab === TAB_FAV && !games.some((g) => g.f)) || (state.tab === TAB_RECENT && !games.some((g) => g.lp))
        || (![TAB_ALL, TAB_FAV, TAB_RECENT].includes(state.tab) && !sysById[state.tab])) state.tab = TAB_ALL;
    renderTop();
    applyFilter(keep);
  }

  function topItems() {
    const items = [{ key: TAB_ALL, label: "Alle" }];
    if (state.lib.games.some((g) => g.f)) items.push({ key: TAB_FAV, label: "Favoriten" });
    if (state.lib.games.some((g) => g.lp)) items.push({ key: TAB_RECENT, label: "Zuletzt gespielt" });
    for (const s of state.lib.systems) items.push({ key: s.id, label: s.short });
    return items;
  }

  function renderTop() {
    if (!state.lib) return;
    const items = topItems();
    state.topKeys = items.map((i) => i.key).concat(["search", "settings"]);
    el.chips.innerHTML = items.map((i) => `<span class="chip" data-key="${esc(i.key)}">${esc(i.label)}</span>`).join("");
    paintTop();
  }

  function paintTop() {
    if (!state.topKeys) return;
    const focusKey = state.zone === "top" ? state.topKeys[state.top] : null;
    for (const c of el.chips.children) {
      c.classList.toggle("active", !state.query && c.dataset.key === state.tab);
      c.classList.toggle("focus", c.dataset.key === focusKey);
    }
    el.searchBox.classList.toggle("focus", focusKey === "search");
    el.settings.classList.toggle("focus", focusKey === "settings");
    const f = el.chips.querySelector(".chip.focus") || el.chips.querySelector(".chip.active");
    if (f) {
      const left = f.offsetLeft - el.chips.offsetLeft;
      const right = left + f.offsetWidth;
      if (left < el.chips.scrollLeft) el.chips.scrollLeft = left - 8;
      else if (right > el.chips.scrollLeft + el.chips.clientWidth - 30) el.chips.scrollLeft = right - el.chips.clientWidth + 40;
    }
  }

  function applyFilter(keepId) {
    if (!state.lib) return;
    const all = state.lib.games;
    let out;
    let alpha = true;
    if (state.query) {
      const tokens = normalize(state.query).split(" ").filter(Boolean);
      out = all.filter((g) => tokens.every((t) => g.text.includes(t)));
    } else if (state.tab === TAB_ALL) {
      out = all.slice();
    } else if (state.tab === TAB_FAV) {
      out = all.filter((g) => g.f);
    } else if (state.tab === TAB_RECENT) {
      out = all.filter((g) => g.lp).sort((a, b) => b.lp - a.lp).slice(0, 36);
      alpha = false;
    } else {
      out = all.filter((g) => g.s === state.tab);
    }
    state.shown = out;
    renderTiles();
    computeLetters(alpha);
    if (!out.length) {
      if (state.query) showEmpty(`Keine Treffer für „${state.query}“.`);
      else if (state.tab === TAB_FAV) showEmpty("Noch keine Favoriten. Drück auf einem Spiel Y (oder F), um es hier abzulegen.");
      else showEmpty("Noch keine Spiele da. Kopiere ROMs in den Netzwerkordner retrohub/roms und lies die Bibliothek in der Weboberfläche neu ein.");
      showGame(null);
      if (state.zone === "grid" || state.zone === "rail") setZone("top");
      return;
    }
    el.empty.hidden = true;
    let i = keepId ? out.findIndex((g) => g.id === keepId) : 0;
    if (i < 0) i = 0;
    state.sel = -1;
    setSel(i, true);
  }

  function renderTiles() {
    const sys = state.lib.sysById;
    el.track.style.transform = "translateY(0)";
    el.track.innerHTML = state.shown.map((g, i) => {
      const s = sys[g.s] || { colors: ["#3a3d4a", "#15161c"], short: g.s };
      const style = `--c1:${s.colors[0]};--c2:${s.colors[1] || s.colors[0]}`;
      return `<div class="tile" data-i="${i}" style="${style}"><div class="glow"></div>`
        + `<div class="ph"><b>${esc(g.t)}</b><small>${esc(s.short)}</small></div><img alt="" decoding="async">`
        + (g.f ? `<span class="fav">${STAR}</span>` : "")
        + (g.id === state.running ? '<span class="run">Läuft</span>' : "") + "</div>";
    }).join("");
    state.pitch = 0;
  }

  function refreshTile(id) {
    const i = state.shown.findIndex((g) => g.id === id);
    const t = i >= 0 ? el.track.children[i] : null;
    if (!t) return;
    const g = state.shown[i];
    t.querySelector(".fav")?.remove();
    t.querySelector(".run")?.remove();
    if (g.f) t.insertAdjacentHTML("beforeend", `<span class="fav">${STAR}</span>`);
    if (g.id === state.running) t.insertAdjacentHTML("beforeend", '<span class="run">Läuft</span>');
  }

  function computeLetters(alpha) {
    const n = state.shown.length;
    state.letterOf = new Array(n);
    state.letters = [];
    state.letterStart = [];
    if (alpha && n >= RAIL_MIN) {
      state.shown.forEach((g, i) => {
        if (state.letters[state.letters.length - 1] !== g.letter) {
          state.letters.push(g.letter);
          state.letterStart.push(i);
        }
        state.letterOf[i] = state.letters.length - 1;
      });
    }
    if (state.letters.length < 2) state.letters = [];
    const railHeight = el.viewport.clientHeight - 18 * unit();
    const step = Math.min(21, (railHeight / (state.letters.length || 1)) / unit());
    el.rail.style.setProperty("--step", `calc(${step.toFixed(2)} * var(--u))`);
    el.rail.innerHTML = state.letters.map((l) => `<span>${esc(l)}</span>`).join("");
    el.rail.hidden = !state.letters.length;
    renderHints();
  }

  function unit() {
    return Math.min(window.innerWidth / 960, window.innerHeight / 540);
  }

  function showEmpty(text) {
    el.empty.textContent = text;
    el.empty.hidden = false;
  }

  // ------------------------------------------------------------ Auswahl
  const currentGame = () => state.shown[state.sel] || null;

  function setSel(i, force = false) {
    const n = state.shown.length;
    if (!n) return;
    i = Math.max(0, Math.min(n - 1, i));
    if (i === state.sel && !force) return;
    const old = el.track.children[state.sel];
    if (old) old.classList.remove("sel");
    state.sel = i;
    const t = el.track.children[i];
    if (t) t.classList.add("sel");
    scrollToRow(Math.floor(i / COLS));
    showGame(state.shown[i]);
    paintRail();
    loadImages();
  }

  function scrollToRow(row) {
    const first = el.track.children[0];
    if (!first) return;
    if (!state.pitch) state.pitch = first.offsetHeight + parseFloat(getComputedStyle(el.track).rowGap || 0);
    const max = Math.max(0, el.track.scrollHeight - el.viewport.clientHeight);
    const y = Math.min(row * state.pitch, max);
    el.track.style.transform = `translateY(${-y}px)`;
  }

  function loadImages() {
    const row = Math.floor(state.sel / COLS);
    const from = Math.max(0, (row - 1) * COLS);
    const to = Math.min(state.shown.length, (row + 4) * COLS);
    for (let i = from; i < to; i++) {
      const g = state.shown[i];
      const t = el.track.children[i];
      if (!g.c || !t || t.dataset.src) continue;
      t.dataset.src = "1";
      const img = t.querySelector("img");
      img.onload = () => t.classList.add("loaded");
      img.src = coverUrl(g);
      t.querySelector(".glow").style.backgroundImage = `url("${backdropUrl(g)}")`;
    }
  }

  function showGame(g) {
    if (!g) {
      el.title.textContent = "";
      el.sys.textContent = "";
      el.meta.textContent = "";
      el.dot.style.background = "transparent";
      setBackdrop(null);
      return;
    }
    const s = state.lib.sysById[g.s];
    el.title.textContent = g.t;
    el.dot.style.background = s ? s.colors[0] : "#fff";
    el.sys.textContent = s ? s.name : g.s;
    const parts = [];
    if (g.id === state.running) parts.push("Läuft gerade");
    if (g.y) parts.push(g.y);
    if (g.g) parts.push(g.g);
    if (g.p && g.p !== "1") parts.push(`${g.p.replace("-", "–")} Spieler`);
    if (g.d) parts.push(g.d);
    el.meta.textContent = parts.join(" ");
    renderHints();
    clearTimeout(state.backdropTimer);
    state.backdropTimer = setTimeout(() => setBackdrop(g.c ? backdropUrl(g) : null), 240);
  }

  function setBackdrop(url) {
    if (url === state.backdrop) return;
    state.backdrop = url;
    const next = state.bgFront === el.bgA ? el.bgB : el.bgA;
    const swap = () => {
      if (state.backdrop !== url) return;
      next.style.backgroundImage = url ? `url("${url}")` : "none";
      next.classList.add("on");
      state.bgFront.classList.remove("on");
      state.bgFront = next;
    };
    if (!url) { swap(); return; }
    const img = new Image();
    img.onload = swap;
    img.src = url;
  }

  function renderHints() {
    const pad = document.body.classList.contains("pad");
    const g = currentGame();
    const running = g && g.id === state.running;
    const hints = [[pad ? "A" : "Enter", running ? "Fortsetzen" : "Spielen"], [pad ? "Start" : "M", "Menü"]];
    if (state.letters.length) hints.push([pad ? "L1 R1" : "Bild ↑↓", "A–Z"]);
    el.hints.innerHTML = hints.map(([k, l]) => `<span class="hint"><kbd>${esc(k)}</kbd>${esc(l)}</span>`).join("");
  }

  // ------------------------------------------------------------ A–Z
  function paintRail() {
    const cur = state.letterOf[state.sel];
    [...el.rail.children].forEach((s, i) => s.classList.toggle("cur", i === cur));
    el.rail.classList.toggle("focus", state.zone === "rail");
  }

  let bubbleTimer = null;
  function bubble(letter) {
    el.bubble.textContent = letter;
    el.bubble.classList.add("on");
    clearTimeout(bubbleTimer);
    bubbleTimer = setTimeout(() => el.bubble.classList.remove("on"), 650);
  }

  function jumpLetter(delta) {
    if (state.letters.length < 2) return;
    const cur = state.letterOf[state.sel] || 0;
    const next = Math.max(0, Math.min(state.letters.length - 1, cur + delta));
    if (next === cur) return;
    setSel(state.letterStart[next]);
    bubble(state.letters[next]);
  }

  // ------------------------------------------------------------ Zonen
  function setZone(z) {
    state.zone = z;
    document.body.classList.toggle("grid-idle", z !== "grid");
    el.track.parentElement.classList.toggle("grid-idle", z !== "grid");
    paintTop();
    paintRail();
  }

  function focusActiveChip() {
    const i = state.query ? state.topKeys.indexOf("search") : state.topKeys.indexOf(state.tab);
    state.top = Math.max(0, i);
    setZone("top");
  }

  let tabTimer = null;
  function selectTab(key) {
    const hadQuery = !!state.query;
    if (key === state.tab && !hadQuery) return;
    state.tab = key;
    if (hadQuery) { state.query = ""; el.search.value = ""; }
    applyFilter(null);
    if (state.zone === "grid" && !state.shown.length) setZone("top");
    paintTop();
  }

  function moveTop(delta) {
    state.top = Math.max(0, Math.min(state.topKeys.length - 1, state.top + delta));
    paintTop();
    const key = state.topKeys[state.top];
    clearTimeout(tabTimer);
    if (key !== "search" && key !== "settings") tabTimer = setTimeout(() => selectTab(key), 170);
  }

  function gridMove(dir) {
    const n = state.shown.length;
    const i = state.sel;
    const col = i % COLS;
    if (dir === "up") {
      if (i < COLS) focusActiveChip(); else setSel(i - COLS);
    } else if (dir === "down") {
      if (i + COLS < n) setSel(i + COLS);
      else if (Math.floor(i / COLS) < Math.floor((n - 1) / COLS)) setSel(n - 1);
    } else if (dir === "left") {
      if (col > 0) setSel(i - 1);
    } else if (dir === "right") {
      if (col < COLS - 1 && i < n - 1) setSel(i + 1);
      else if (state.letters.length) setZone("rail");
    }
  }

  // ------------------------------------------------------------ Eingaben
  function handle(action) {
    switch (state.zone) {
      case "launch":
        if (action === "back") hideLaunch();
        return;
      case "kb": return kbHandle(action);
      case "menu": return menuHandle(action);
      case "top": return topHandle(action);
      case "rail": return railHandle(action);
      default: return gridHandle(action);
    }
  }

  function gridHandle(action) {
    if (!state.shown.length) { if (["up", "back"].includes(action)) focusActiveChip(); return; }
    switch (action) {
      case "up": case "down": case "left": case "right": gridMove(action); break;
      case "ok": launch(currentGame()); break;
      case "back": focusActiveChip(); break;
      case "menu": openMenu(currentGame()); break;
      case "fav": toggleFavorite(currentGame()); break;
      case "search": openSearch(); break;
      case "prev": jumpLetter(-1); break;
      case "next": jumpLetter(1); break;
    }
  }

  function topHandle(action) {
    const key = state.topKeys[state.top];
    switch (action) {
      case "left": moveTop(-1); break;
      case "right": moveTop(1); break;
      case "down": clearTimeout(tabTimer); if (key !== "search" && key !== "settings") selectTab(key); if (state.shown.length) setZone("grid"); break;
      case "ok":
        clearTimeout(tabTimer);
        if (key === "search") openSearch();
        else if (key === "settings") openMenu(null);
        else { selectTab(key); if (state.shown.length) setZone("grid"); }
        break;
      case "back":
        if (state.query) { clearSearch(); }
        else if (state.tab !== TAB_ALL) { selectTab(TAB_ALL); state.top = 0; paintTop(); }
        break;
      case "menu": openMenu(null); break;
      case "search": openSearch(); break;
    }
  }

  function railHandle(action) {
    const cur = state.letterOf[state.sel] || 0;
    switch (action) {
      case "up": case "prev":
        if (cur > 0) { setSel(state.letterStart[cur - 1]); bubble(state.letters[cur - 1]); }
        break;
      case "down": case "next":
        if (cur < state.letters.length - 1) { setSel(state.letterStart[cur + 1]); bubble(state.letters[cur + 1]); }
        break;
      case "left": case "ok": case "back": setZone("grid"); break;
      case "menu": openMenu(null); break;
    }
  }

  // ------------------------------------------------------------ Suche
  function openSearch() {
    if (!document.body.classList.contains("pad") && MODE !== "stream") {
      el.search.focus();
      el.search.select();
      state.top = state.topKeys.indexOf("search");
      setZone("top");
      return;
    }
    state.kbBefore = state.zone;
    state.kb.index = 0;
    renderKeyboard();
    el.keyboard.hidden = false;
    setZone("kb");
  }

  function clearSearch() {
    state.query = "";
    el.search.value = "";
    applyFilter(null);
    paintTop();
  }

  function setQuery(q) {
    if (q === state.query) return;
    state.query = q;
    el.search.value = q;
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => { applyFilter(null); paintTop(); }, 120);
  }

  const key = (c) => ({ label: c, value: c, span: 1 });
  const KEYS = [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"].map(key)
    .concat([{ label: "Leerzeichen", value: " ", span: 4 }], [..."0123456789"].map(key),
      [{ label: "Löschen", value: "del", span: 5 }, { label: "Fertig", value: "done", span: 5 }]);

  function keyLayout() {
    // Zeile/Spalte jeder Taste (10 Spalten)
    let row = 0, col = 0;
    return KEYS.map((k) => {
      if (col + k.span > 10) { row++; col = 0; }
      const pos = { row, col, span: k.span };
      col += k.span;
      return pos;
    });
  }

  function renderKeyboard() {
    el.kbInput.textContent = state.query;
    el.kbKeys.innerHTML = KEYS.map((k, i) => `<span class="key${k.span > 1 ? " wide" : ""}${i === state.kb.index ? " focus" : ""}" style="grid-column: span ${k.span}">${esc(k.label)}</span>`).join("");
  }

  function kbHandle(action) {
    const layout = keyLayout();
    const cur = layout[state.kb.index];
    const centre = cur.col + cur.span / 2;
    const inRow = (r) => layout.map((p, i) => ({ ...p, i })).filter((p) => p.row === r);
    switch (action) {
      case "left": if (state.kb.index > 0 && layout[state.kb.index - 1].row === cur.row) state.kb.index--; break;
      case "right": if (state.kb.index < KEYS.length - 1 && layout[state.kb.index + 1].row === cur.row) state.kb.index++; break;
      case "up": case "down": {
        const target = inRow(cur.row + (action === "up" ? -1 : 1));
        if (target.length) {
          const hit = target.find((p) => centre >= p.col && centre <= p.col + p.span) || target[target.length - 1];
          state.kb.index = hit.i;
        }
        break;
      }
      case "ok": {
        const k = KEYS[state.kb.index];
        if (k.value === "done") { closeKeyboard(); return; }
        if (k.value === "del") setQuery(state.query.slice(0, -1));
        else if (state.query.length < 40) setQuery((state.query + k.value).replace(/^\s+/, ""));
        break;
      }
      case "fav": setQuery(state.query.slice(0, -1)); break;
      case "back": case "menu": case "search": closeKeyboard(); return;
    }
    renderKeyboard();
  }

  function closeKeyboard() {
    el.keyboard.hidden = true;
    if (state.shown.length) setZone("grid"); else focusActiveChip();
  }

  // ------------------------------------------------------------ Menü
  function openMenu(g) {
    const items = [];
    if (g) items.push([g.f ? "Aus Favoriten entfernen" : "Zu Favoriten hinzufügen", () => toggleFavorite(g)]);
    if (state.running) items.push(["Laufendes Spiel beenden", stopGame]);
    if (MODE === "stream") items.push(["Stream beenden", stopStream]);
    items.push(["Bibliothek neu laden", () => load(true)]);
    if (MODE === "player") {
      items.push(["Anderen RetroHub-Server wählen", () => { location.href = "/player/setup"; }]);
      items.push(["RetroHub beenden", () => api("/player/api/quit", { method: "POST" }).catch(() => {})]);
    }
    items.push(["Schließen", () => {}]);
    el.menuTitle.textContent = g ? g.t : "Einstellungen";
    const s = g && state.lib.sysById[g.s];
    el.menuSub.textContent = s ? s.name : "";
    state.menu = { items, index: 0, before: state.zone };
    paintMenu();
    el.menu.hidden = false;
    setZone("menu");
  }

  function paintMenu() {
    el.menuItems.innerHTML = state.menu.items.map(([label], i) =>
      `<button class="btn${i === state.menu.index ? " focus" : ""}" type="button" data-i="${i}">${esc(label)}</button>`).join("");
  }

  function closeMenu() {
    el.menu.hidden = true;
    const back = state.menu.before;
    setZone(back === "top" || !state.shown.length ? "top" : back === "rail" ? "rail" : "grid");
  }

  function menuHandle(action) {
    const n = state.menu.items.length;
    if (action === "up") state.menu.index = (state.menu.index - 1 + n) % n;
    else if (action === "down") state.menu.index = (state.menu.index + 1) % n;
    else if (action === "ok") { const f = state.menu.items[state.menu.index][1]; closeMenu(); f(); return; }
    else if (action === "back" || action === "menu") { closeMenu(); return; }
    paintMenu();
  }

  // ------------------------------------------------------------ Aktionen
  async function toggleFavorite(g) {
    if (!g) return;
    const fav = !g.f;
    const hadFav = state.lib.games.some((x) => x.f);
    g.f = fav ? 1 : 0;
    refreshTile(g.id);
    toast(fav ? `„${g.t}“ ist jetzt ein Favorit.` : `„${g.t}“ ist kein Favorit mehr.`);
    if (hadFav !== state.lib.games.some((x) => x.f)) renderTop();
    try {
      await api(`/api/games/${encodeURIComponent(g.id)}/favorite`, { method: "POST", body: { favorite: fav } });
    } catch (e) {
      g.f = fav ? 0 : 1;
      refreshTile(g.id);
      toast(e.message, true);
    }
  }

  async function stopGame() {
    try { await api("/api/session/stop-game", { method: "POST" }); toast("Spiel beendet."); } catch (e) { toast(e.message, true); }
  }

  async function stopStream() {
    try { await api("/api/stream/stop", { method: "POST" }); } catch (e) { toast(e.message, true); }
  }

  let launchTimer = null;
  async function launch(g) {
    if (!g || state.zone === "launch") return;
    const s = state.lib.sysById[g.s];
    el.launchTile.style.setProperty("--c1", s ? s.colors[0] : "#3a3d4a");
    el.launchTile.style.setProperty("--c2", s ? (s.colors[1] || s.colors[0]) : "#15161c");
    el.launchCover.src = g.c ? coverUrl(g) : "";
    el.launchCover.hidden = !g.c;
    el.launchSys.textContent = s ? s.name : "";
    el.launchTitle.textContent = g.t;
    el.launchStatus.textContent = g.id === state.running ? "Wird fortgesetzt …" : "Spiel wird gestartet …";
    state.launchBefore = state.zone;
    el.launch.hidden = false;
    setZone("launch");
    clearTimeout(launchTimer);
    launchTimer = setTimeout(hideLaunch, 15000);
    try {
      const res = await api("/api/launch", { method: "POST", body: { game_id: g.id, mode: "stream" } });
      if (MODE === "player" && res.player === "moonlight") {
        // Moonlight legt sich gleich im Vollbild darüber; danach ist die Übersicht wieder da
        el.launchStatus.textContent = "Stream wird gestartet …";
        clearTimeout(launchTimer);
        launchTimer = setTimeout(hideLaunch, 8000);
      } else if (MODE === "browser") {
        el.launchStatus.textContent = res.action === "started"
          ? "Läuft auf dem Server – zu sehen im Stream (Moonlight bzw. RetroHub-App)."
          : `Vorgemerkt – starte in Moonlight die App „${res.moonlight.app_name}“.`;
        clearTimeout(launchTimer);
        launchTimer = setTimeout(hideLaunch, 3500);
      }
    } catch (e) {
      hideLaunch();
      toast(e.message, true);
    }
  }

  function hideLaunch() {
    clearTimeout(launchTimer);
    if (el.launch.hidden) return;
    el.launch.hidden = true;
    setZone(state.shown.length ? "grid" : "top");
  }

  function updateSession(s, reloadOnEnd = true) {
    const running = s.state === "playing" && s.game ? s.game.id : null;
    if (running === state.running) return;
    const before = state.running;
    state.running = running;
    if (before) refreshTile(before);
    if (running) refreshTile(running);
    const g = currentGame();
    if (g && (g.id === before || g.id === running)) showGame(g);
    if (running && !el.launch.hidden && MODE !== "browser") {
      clearTimeout(launchTimer);
      launchTimer = setTimeout(hideLaunch, 1200);
    }
    if (before && !running && reloadOnEnd) load(false);
  }

  // ------------------------------------------------------------ Tastatur
  const KEYMAP = {
    ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
    Enter: "ok", " ": "ok", Escape: "back", Backspace: "back", m: "menu", M: "menu", ContextMenu: "menu",
    f: "fav", F: "fav", "/": "search", PageUp: "prev", PageDown: "next",
  };

  document.addEventListener("keydown", (ev) => {
    if (document.activeElement === el.search) {
      if (ev.key === "Enter" || ev.key === "ArrowDown") {
        ev.preventDefault();
        el.search.blur();
        if (state.shown.length) setZone("grid");
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        el.search.blur();
        clearSearch();
        setZone(state.shown.length ? "grid" : "top");
      }
      return;
    }
    const action = KEYMAP[ev.key];
    if (!action) return;
    ev.preventDefault();
    if (MODE !== "stream") document.body.classList.remove("pad");
    handle(action);
  });

  document.addEventListener("keydown", (ev) => {
    // Bildschirmtastatur: echte Tastatur tippt mit
    if (state.zone !== "kb" || ev.ctrlKey || ev.altKey) return;
    if (ev.key.length === 1 && /[a-z0-9 ]/i.test(ev.key)) {
      ev.preventDefault();
      ev.stopPropagation();
      setQuery((state.query + ev.key.toUpperCase()).replace(/^\s+/, ""));
      renderKeyboard();
    } else if (ev.key === "Backspace") {
      ev.preventDefault();
      ev.stopPropagation();
      setQuery(state.query.slice(0, -1));
      renderKeyboard();
    }
  }, true);

  el.search.addEventListener("input", () => {
    state.query = el.search.value.trim();
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => { applyFilter(null); paintTop(); }, 120);
  });
  el.search.addEventListener("focus", () => { state.top = state.topKeys ? state.topKeys.indexOf("search") : 0; setZone("top"); });

  // Maus / Touch zum Ausprobieren im Browser
  el.track.addEventListener("click", (ev) => {
    const t = ev.target.closest(".tile");
    if (!t) return;
    const i = Number(t.dataset.i);
    if (i === state.sel && state.zone === "grid") launch(currentGame());
    else { setSel(i); setZone("grid"); }
  });
  el.chips.addEventListener("click", (ev) => {
    const c = ev.target.closest(".chip");
    if (!c) return;
    selectTab(c.dataset.key);
    state.top = state.topKeys.indexOf(c.dataset.key);
    setZone(state.shown.length ? "grid" : "top");
  });
  el.settings.addEventListener("click", () => openMenu(null));
  el.menuItems.addEventListener("click", (ev) => {
    const b = ev.target.closest(".btn");
    if (!b) return;
    state.menu.index = Number(b.dataset.i);
    menuHandle("ok");
  });
  el.rail.addEventListener("click", (ev) => {
    const i = [...el.rail.children].indexOf(ev.target);
    if (i >= 0) { setSel(state.letterStart[i]); bubble(state.letters[i]); }
  });
  el.viewport.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    gridMove(ev.deltaY > 0 ? "down" : "up");
  }, { passive: false });

  // ------------------------------------------------------------ Gamepads
  const PAD = { 0: "ok", 1: "back", 2: "search", 3: "fav", 4: "prev", 5: "next", 8: "search", 9: "menu",
                12: "up", 13: "down", 14: "left", 15: "right", 16: "menu" };
  const REPEAT = new Set(["up", "down", "left", "right", "prev", "next"]);
  const padState = {};
  function pollPads(ts) {
    const pads = navigator.getGamepads ? navigator.getGamepads() : [];
    for (const p of pads) {
      if (!p) continue;
      const pressed = new Set();
      for (const [idx, action] of Object.entries(PAD)) {
        if (p.buttons[idx] && p.buttons[idx].pressed) pressed.add(action);
      }
      const [ax, ay] = p.axes;
      if (ax < -0.55) pressed.add("left");
      if (ax > 0.55) pressed.add("right");
      if (ay < -0.55) pressed.add("up");
      if (ay > 0.55) pressed.add("down");
      const st = padState[p.index] || (padState[p.index] = {});
      for (const action of pressed) {
        if (!st[action]) {
          st[action] = ts + 380;
          if (!document.body.classList.contains("pad")) { document.body.classList.add("pad"); renderHints(); }
          handle(action);
        } else if (REPEAT.has(action) && ts >= st[action]) {
          st[action] = ts + 110;
          handle(action);
        }
      }
      for (const action of Object.keys(st)) if (!pressed.has(action)) delete st[action];
    }
    requestAnimationFrame(pollPads);
  }
  requestAnimationFrame(pollPads);

  // ------------------------------------------------------------ Server-Ereignisse
  const NAV = { up: "up", down: "down", left: "left", right: "right", a: "ok", b: "back", x: "search",
                y: "fav", start: "menu", home: "menu", select: "search", l1: "prev", r1: "next" };
  let wsDelay = 1000;
  let reloadTimer = null;
  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => { wsDelay = 1000; };
    ws.onmessage = (msg) => {
      let ev;
      try { ev = JSON.parse(msg.data); } catch (_) { return; }
      if (ev.type === "session") updateSession(ev);
      // capture: RetroHub-Menü im Spiel ist offen – die Eingaben gehören der TV-App, nicht dieser Oberfläche
      else if (ev.type === "nav" && !ev.capture && WSNAV && NAV[ev.action] && document.visibilityState === "visible") handle(NAV[ev.action]);
      else if (ev.type === "library" || ev.type === "covers") { clearTimeout(reloadTimer); reloadTimer = setTimeout(() => load(false), 800); }
      else if (ev.type === "error") { hideLaunch(); toast(ev.message, true); }
      else if (ev.type === "launcher" && ev.system && MODE === "stream" && state.lib && state.lib.sysById[ev.system]) {
        selectTab(ev.system);
        setZone(state.shown.length ? "grid" : "top");
      }
    };
    ws.onclose = () => {
      setTimeout(connectWs, wsDelay);
      wsDelay = Math.min(wsDelay * 2, 15000);
    };
  }

  window.addEventListener("resize", () => {
    state.pitch = 0;
    computeLetters(state.letters.length > 0);
    if (state.shown.length) scrollToRow(Math.floor(state.sel / COLS));
    paintRail();
  });

  // Schnittstelle für Tests und ältere App-Versionen
  window.RetroHub = { press: handle, back: () => handle("back"), menu: () => handle("menu"), mode: MODE };

  setZone("grid");
  renderHints();
  load(true);
  connectWs();
})();
