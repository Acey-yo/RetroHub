/* RetroHub Couch-Oberfläche
 *
 * Modi (?mode=…):
 *   app     – in der Fire-TV-App (WebView). Controller-Eingaben kommen vom ESP32 über den
 *             Server-WebSocket, die Fernbedienung als Pfeiltasten. Start übergibt an Moonlight.
 *   stream  – im Stream (Chromium-Kiosk auf dem Server). Gamepads direkt über die Gamepad-API.
 *   browser – zum Ausprobieren am PC/Handy.
 */
(() => {
  "use strict";

  const params = new URLSearchParams(location.search);
  const MODE = ["app", "stream"].includes(params.get("mode")) ? params.get("mode") : "browser";
  const bridge = window.RetroHubApp || null;

  const $ = (id) => document.getElementById(id);
  const el = {
    room: $("room"), rail: $("rail"), name: $("consoleName"), facts: $("consoleFacts"),
    title: $("gameTitle"), gfacts: $("gameFacts"), desc: $("gameDesc"), shelf: $("shelf"),
    backdrop: $("backdrop"), hints: $("hints"), menu: $("menu"), menuList: $("menuList"),
    launching: $("launching"), launchingText: $("launchingText"), toast: $("toast"),
  };

  const SPECIAL = {
    recent: { id: "recent", name: "Zuletzt gespielt", short: "Zuletzt", colors: ["#ff5a36", "#2a0e4a"] },
    favorites: { id: "favorites", name: "Favoriten", short: "Favoriten", colors: ["#e0b400", "#3d2f00"] },
  };

  const state = {
    rail: [],            // [{id, name, short, colors, games, maker, year}]
    railIndex: 0,
    zone: "shelf",       // rail | shelf
    games: {},           // key -> [game]
    pos: {},             // key -> fokussierter Index
    session: null,
    menuIndex: 0,
    menuItems: [],
    launchTimer: null,
    loaded: false,
  };

  // ------------------------------------------------------------ Farben
  function hexToHsl(hex) {
    const n = parseInt(hex.slice(1), 16);
    const r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    let h = 0, s = 0;
    const l = (max + min) / 2;
    if (max !== min) {
      const d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      h *= 60;
    }
    return [h, s, l];
  }
  const hsl = (h, s, l) => `hsl(${Math.round(h)} ${Math.round(s * 100)}% ${Math.round(l * 100)}%)`;

  function paletteFor(colors) {
    const a = hexToHsl(colors[0]), b = hexToHsl(colors[1]);
    const [h, s] = a[1] >= b[1] ? a : b;
    return {
      h, s,
      bg: hsl(h, s * 0.55, 0.13),
      bg2: hsl(h, s * 0.5, 0.075),
      board: hsl(h, s * 0.35, 0.21),
      accent: hsl(h, Math.max(s, 0.55), 0.6),
    };
  }

  function applyPalette(p) {
    const root = document.documentElement.style;
    root.setProperty("--bg", p.bg);
    root.setProperty("--bg-2", p.bg2);
    root.setProperty("--board", p.board);
    root.setProperty("--accent", p.accent);
  }

  function hash(str) {
    let x = 2166136261;
    for (let i = 0; i < str.length; i++) x = Math.imul(x ^ str.charCodeAt(i), 16777619);
    return x >>> 0;
  }

  function spineTone(pal, id) {
    const k = hash(id);
    const light = [0.19, 0.25, 0.3, 0.36, 0.43, 0.5][k % 6];
    const hue = pal.h + ((k >> 3) % 41) - 20;
    const sat = Math.min(1, pal.s * (0.35 + ((k >> 9) % 60) / 100));
    return hsl(hue, sat, light);
  }

  // ------------------------------------------------------------ Daten
  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    if (!res.ok) {
      let msg = `Fehler ${res.status}`;
      try { msg = (await res.json()).detail || msg; } catch (_) { /* egal */ }
      throw new Error(msg);
    }
    return res.json();
  }

  async function loadHome(keepPosition = true) {
    const prevKey = currentKey();
    const home = await api("/api/home");
    state.session = home.session;
    const rail = [];
    if (home.recent.length) rail.push({ ...SPECIAL.recent, games: home.recent.length });
    if (home.favorites.length) rail.push({ ...SPECIAL.favorites, games: home.favorites.length });
    home.systems.forEach((s) => rail.push(s));
    state.rail = rail;
    state.games.recent = home.recent;
    state.games.favorites = home.favorites;
    // Systemlisten neu laden lassen
    home.systems.forEach((s) => { if (state.games[s.id] && state.games[s.id].length !== s.games) delete state.games[s.id]; });

    let idx = 0;
    const wanted = (!state.loaded && params.get("system")) || (keepPosition ? prevKey : null);
    if (wanted) idx = Math.max(0, rail.findIndex((r) => r.id === wanted));
    state.loaded = true;
    renderRail();
    await selectRail(idx, { force: true });
  }

  async function gamesFor(key) {
    if (!state.games[key]) state.games[key] = await api(`/api/games?system=${encodeURIComponent(key)}`);
    return state.games[key];
  }

  const currentKey = () => (state.rail[state.railIndex] || {}).id;
  const currentGames = () => state.games[currentKey()] || [];
  const currentGame = () => currentGames()[state.pos[currentKey()] || 0];

  // ------------------------------------------------------------ Darstellung
  function renderRail() {
    el.rail.innerHTML = "";
    state.rail.forEach((item, i) => {
      const b = document.createElement("button");
      b.className = "rail-item";
      b.dataset.i = i;
      b.tabIndex = -1;
      b.textContent = item.short;
      b.addEventListener("click", () => { setZone("rail"); selectRail(i); });
      el.rail.appendChild(b);
    });
    if (!state.rail.length) {
      el.name.textContent = "RetroHub";
      el.facts.innerHTML = "";
      el.shelf.innerHTML = "";
      showEmpty("Noch keine Spiele gefunden. Lege deine ROMs in die Konsolen-Ordner (z. B. n64, snes, psx) und starte den Scan in der RetroHub-Weboberfläche.");
    }
  }

  function showEmpty(text) {
    let e = document.querySelector(".empty");
    if (!e) {
      e = document.createElement("p");
      e.className = "empty";
      document.querySelector(".shelf").appendChild(e);
    }
    e.textContent = text;
  }

  function clearEmpty() {
    const e = document.querySelector(".empty");
    if (e) e.remove();
  }

  function fitMasthead() {
    const name = el.name;
    const max = el.room.clientWidth - name.getBoundingClientRect().left * 2;
    let size = 7.2;
    name.style.fontSize = size + "rem";
    while (name.scrollWidth > max && size > 3.6) {
      size -= 0.25;
      name.style.fontSize = size + "rem";
    }
  }

  async function selectRail(i, { force = false } = {}) {
    if (!state.rail.length) return;
    i = (i + state.rail.length) % state.rail.length;
    if (i === state.railIndex && !force) return;
    state.railIndex = i;
    const item = state.rail[i];
    [...el.rail.children].forEach((c, k) => c.classList.toggle("selected", k === i));
    const sel = el.rail.children[i];
    if (sel) sel.scrollIntoView({ block: "nearest", inline: "nearest" });

    const pal = paletteFor(item.colors);
    applyPalette(pal);
    el.name.textContent = item.name;
    el.name.classList.remove("swap");
    void el.name.offsetWidth; // Animation neu starten
    el.name.classList.add("swap");
    fitMasthead();

    const facts = [];
    if (item.maker) facts.push(item.maker);
    if (item.year) facts.push(String(item.year));
    facts.push(item.games === 1 ? "1 Spiel" : `${item.games} Spiele`);
    el.facts.innerHTML = facts.map((f) => `<span>${escapeHtml(f)}</span>`).join("");

    const key = item.id;
    let games = [];
    try {
      games = await gamesFor(key);
    } catch (e) {
      toast(`Spiele konnten nicht geladen werden: ${e.message}`, true);
    }
    if (currentKey() !== key) return; // inzwischen weitergeblättert
    renderShelf(games, pal);
  }

  function renderShelf(games, pal) {
    el.shelf.innerHTML = "";
    clearEmpty();
    const frag = document.createDocumentFragment();
    const sysShort = {};
    state.rail.forEach((r) => { sysShort[r.id] = r.short; });
    games.forEach((g, i) => {
      const s = document.createElement("button");
      s.className = "spine";
      s.tabIndex = -1;
      s.dataset.i = i;
      s.style.setProperty("--tone", spineTone(pal, g.id));
      s.innerHTML =
        `<img class="spine-cover" alt="">` +
        (g.favorite ? `<span class="spine-fav" title="Favorit"></span>` : "") +
        `<span class="spine-title">${escapeHtml(g.title)}</span>` +
        `<span class="spine-sys">${escapeHtml(sysShort[g.system] || g.system.toUpperCase())}</span>`;
      s.addEventListener("click", () => {
        if (state.pos[currentKey()] === i && state.zone === "shelf") launch();
        else { setZone("shelf"); focusGame(i); }
      });
      frag.appendChild(s);
    });
    el.shelf.appendChild(frag);
    if (!games.length) {
      showEmpty("In dieser Kategorie ist noch nichts.");
      showGame(null);
      return;
    }
    const key = currentKey();
    focusGame(Math.min(state.pos[key] || 0, games.length - 1), true);
  }

  function remPx() {
    return parseFloat(getComputedStyle(document.documentElement).fontSize);
  }

  function focusGame(i, instant = false) {
    const games = currentGames();
    if (!games.length) return;
    i = Math.max(0, Math.min(games.length - 1, i));
    const key = currentKey();
    const prev = el.shelf.querySelector(".spine.out");
    if (prev) prev.classList.remove("out");
    state.pos[key] = i;
    const spine = el.shelf.children[i];
    if (!spine) return;
    spine.classList.add("out");
    const img = spine.querySelector(".spine-cover");
    const game = games[i];
    if (!img.dataset.src) {
      img.dataset.src = "1";
      img.onload = () => {
        const ratio = Math.min(1.45, Math.max(0.62, img.naturalWidth / img.naturalHeight));
        spine.style.setProperty("--out-w", `${(19.5 * ratio).toFixed(2)}rem`);
        img.classList.add("loaded");
      };
      img.onerror = () => { img.remove(); };
      img.src = `/api/games/${game.id}/cover`;
    }
    // Regal so verschieben, dass die gewählte Hülle im linken Drittel steht
    const rem = remPx();
    const step = (3.1 + 0.32) * rem;
    const target = Math.max(0, i * step - el.room.clientWidth * 0.22);
    el.shelf.style.transition = instant ? "none" : "";
    el.shelf.style.transform = `translateX(${-target}px)`;
    showGame(game);
  }

  let backdropTimer = null;
  function showGame(g) {
    clearTimeout(backdropTimer);
    el.backdrop.classList.remove("show");
    if (!g) {
      el.title.textContent = "";
      el.gfacts.innerHTML = "";
      el.desc.textContent = "";
      renderHints();
      return;
    }
    el.title.textContent = g.title;
    const facts = [];
    if (g.year) facts.push(["Jahr", g.year]);
    if (g.genre) facts.push(["Genre", g.genre]);
    if (g.players) facts.push(["Spieler", g.players]);
    if (g.region) facts.push(["Region", g.region]);
    if (g.playtime > 60) facts.push(["Gespielt", formatDuration(g.playtime)]);
    let html = facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${escapeHtml(String(v))}</dd></div>`).join("");
    if (g.favorite) html += `<div><dd class="fav-mark">Favorit</dd></div>`;
    el.gfacts.innerHTML = html;
    el.desc.textContent = g.description || "";
    renderHints();
    // Screenshot erst nach kurzer Ruhe laden (schnelles Durchblättern bleibt flüssig)
    backdropTimer = setTimeout(() => {
      const url = `/api/games/${g.id}/snap`;
      const im = new Image();
      im.onload = () => {
        if (currentGame() !== g) return;
        el.backdrop.style.backgroundImage = `url("${url}")`;
        el.backdrop.classList.add("show");
      };
      im.src = url;
    }, 280);
  }

  function formatDuration(sec) {
    const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    return h ? `${h} Std. ${m} Min.` : `${m} Min.`;
  }

  function face(pos) {
    return `<span class="face" data-b="${pos}"><i></i><i></i><i></i><i></i></span>`;
  }

  function renderHints() {
    const h = [];
    if (state.zone === "shelf" && currentGame()) {
      h.push([face("bottom"), "Spielen"]);
      h.push([face("top"), currentGame().favorite ? "Favorit entfernen" : "Favorit"]);
      h.push([face("right"), "Konsolen"]);
    } else {
      h.push([face("bottom"), "Spiele zeigen"]);
    }
    h.push([`<span class="keycap">L1</span><span class="keycap">R1</span>`, "Konsole wechseln"]);
    h.push([`<span class="keycap">Start</span>`, "Menü"]);
    el.hints.innerHTML = h.map(([g, t]) => `<span class="hint">${g}<span>${t}</span></span>`).join("");
  }

  function setZone(z) {
    state.zone = z;
    el.room.classList.toggle("zone-rail", z === "rail");
    el.room.classList.toggle("zone-shelf", z === "shelf");
    renderHints();
  }

  // ------------------------------------------------------------ Aktionen
  async function launch() {
    const g = currentGame();
    if (!g) return;
    if (MODE === "stream") {
      showLaunching(`${escapeHtml(g.title)}<small>wird gestartet</small>`, 8000);
      try {
        await api("/api/launch", { method: "POST", body: JSON.stringify({ game_id: g.id, mode: "stream" }) });
      } catch (e) {
        hideLaunching();
        toast(e.message, true);
      }
      return;
    }
    try {
      const res = await api("/api/launch", { method: "POST", body: JSON.stringify({ game_id: g.id, mode: "app" }) });
      if (bridge && bridge.startStream) {
        showLaunching(`${escapeHtml(g.title)}<small>Moonlight verbindet …</small>`, 9000);
        const ok = bridge.startStream(res.moonlight.pc_name, res.moonlight.app_name);
        if (ok === false) {
          hideLaunching();
          toast("Moonlight ist nicht installiert. Bitte zuerst Moonlight aus dem Appstore installieren und mit dem Server koppeln.", true);
        }
      } else {
        toast(`„${g.title}“ ist vorgemerkt. Starte jetzt in Moonlight die App „${res.moonlight.app_name}“ auf „${res.moonlight.pc_name}“.`);
      }
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function toggleFavorite() {
    const g = currentGame();
    if (!g) return;
    const fav = !g.favorite;
    try {
      await api(`/api/games/${g.id}/favorite`, { method: "POST", body: JSON.stringify({ favorite: fav }) });
    } catch (e) {
      toast(e.message, true);
      return;
    }
    Object.values(state.games).forEach((list) => list.forEach((x) => { if (x.id === g.id) x.favorite = fav ? 1 : 0; }));
    const spine = el.shelf.children[state.pos[currentKey()]];
    if (spine) {
      const dot = spine.querySelector(".spine-fav");
      if (fav && !dot) spine.insertAdjacentHTML("afterbegin", `<span class="spine-fav" title="Favorit"></span>`);
      if (!fav && dot) dot.remove();
    }
    showGame(g);
    toast(fav ? `„${g.title}“ ist jetzt Favorit.` : `„${g.title}“ ist kein Favorit mehr.`);
    // Favoriten-Reiter aktualisieren, ohne die Position zu verlieren
    loadHome(true).catch(() => {});
  }

  function randomGame() {
    const games = currentGames();
    if (!games.length) return;
    setZone("shelf");
    focusGame(Math.floor(Math.random() * games.length));
  }

  // ------------------------------------------------------------ Menü
  function openMenu() {
    const items = [["Weiter stöbern", closeMenu], ["Zufälliges Spiel", () => { closeMenu(); randomGame(); }],
                   ["Bibliothek neu laden", () => { closeMenu(); state.games = {}; loadHome(true); }]];
    if (MODE === "stream") items.push(["Stream beenden", () => { closeMenu(); api("/api/stream/stop", { method: "POST" }).catch(() => {}); }]);
    if (MODE === "app" && bridge) {
      if (bridge.openSettings) items.push(["Server-Adresse ändern", () => { closeMenu(); bridge.openSettings(); }]);
      if (bridge.exit) items.push(["App beenden", () => bridge.exit()]);
    }
    state.menuItems = items;
    state.menuIndex = 0;
    el.menuList.innerHTML = items.map(([t], i) => `<li data-i="${i}">${t}</li>`).join("");
    [...el.menuList.children].forEach((li) => li.addEventListener("click", () => items[+li.dataset.i][1]()));
    el.menu.hidden = false;
    paintMenu();
  }
  const closeMenu = () => { el.menu.hidden = true; };
  function paintMenu() {
    [...el.menuList.children].forEach((li, i) => li.classList.toggle("focus", i === state.menuIndex));
  }

  // ------------------------------------------------------------ Overlays
  function showLaunching(html, ms) {
    el.launchingText.innerHTML = html;
    el.launching.hidden = false;
    clearTimeout(state.launchTimer);
    state.launchTimer = setTimeout(hideLaunching, ms);
  }
  function hideLaunching() {
    clearTimeout(state.launchTimer);
    el.launching.hidden = true;
  }

  let toastTimer = null;
  function toast(text, error = false) {
    el.toast.textContent = text;
    el.toast.classList.toggle("error", error);
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.toast.hidden = true; }, error ? 7000 : 3800);
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ------------------------------------------------------------ Eingabe
  function inputBlocked() {
    return MODE === "stream" && state.session && state.session.state === "playing";
  }

  /** Zentrale Eingabe. Rückgabe true = verarbeitet. */
  function handle(action) {
    if (inputBlocked()) return true;
    if (!el.launching.hidden) {
      if (action === "back") { hideLaunching(); return true; }
      return true;
    }
    if (!el.menu.hidden) {
      if (action === "up") state.menuIndex = (state.menuIndex - 1 + state.menuItems.length) % state.menuItems.length;
      else if (action === "down") state.menuIndex = (state.menuIndex + 1) % state.menuItems.length;
      else if (action === "ok") { state.menuItems[state.menuIndex][1](); return true; }
      else if (action === "back" || action === "menu") { closeMenu(); return true; }
      paintMenu();
      return true;
    }
    switch (action) {
      case "left":
        if (state.zone === "rail") selectRail(state.railIndex - 1);
        else focusGame((state.pos[currentKey()] || 0) - 1);
        return true;
      case "right":
        if (state.zone === "rail") selectRail(state.railIndex + 1);
        else focusGame((state.pos[currentKey()] || 0) + 1);
        return true;
      case "up":
        if (state.zone === "shelf") setZone("rail");
        return true;
      case "down":
        if (state.zone === "rail") setZone("shelf");
        return true;
      case "ok":
        if (state.zone === "rail") setZone("shelf");
        else launch();
        return true;
      case "back":
        if (state.zone === "shelf") { setZone("rail"); return true; }
        if (MODE === "stream") { openMenu(); return true; }
        return false; // App-Modus: Zurück verlässt die App
      case "fav": toggleFavorite(); return true;
      case "prev": selectRail(state.railIndex - 1); return true;
      case "next": selectRail(state.railIndex + 1); return true;
      case "menu": openMenu(); return true;
      case "jumpStart": focusGame(0); return true;
      case "jumpEnd": focusGame(currentGames().length - 1); return true;
      default: return false;
    }
  }

  const KEYMAP = {
    ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
    Enter: "ok", " ": "ok", NumpadEnter: "ok", Escape: "back", Backspace: "back", BrowserBack: "back",
    f: "fav", F: "fav", m: "menu", ContextMenu: "menu", PageUp: "prev", PageDown: "next", q: "prev", e: "next",
    Home: "jumpStart", End: "jumpEnd", MediaRewind: "prev", MediaFastForward: "next",
  };
  document.addEventListener("keydown", (ev) => {
    const action = KEYMAP[ev.key];
    if (!action) return;
    ev.preventDefault();
    handle(action);
  });
  document.addEventListener("mousemove", () => document.body.classList.add("pointer"), { once: true });

  // Gamepad-API (im Stream und im Browser)
  const PAD_BUTTONS = { 0: "ok", 1: "back", 3: "fav", 4: "prev", 5: "next", 9: "menu", 16: "menu", 12: "up", 13: "down", 14: "left", 15: "right" };
  const REPEATABLE = new Set(["up", "down", "left", "right"]);
  const padState = {};
  function pollPads(ts) {
    const pads = navigator.getGamepads ? navigator.getGamepads() : [];
    for (const p of pads) {
      if (!p) continue;
      const pressed = new Set();
      for (const [idx, action] of Object.entries(PAD_BUTTONS)) {
        if (p.buttons[idx] && p.buttons[idx].pressed) pressed.add(action);
      }
      const [ax, ay] = p.axes;
      if (ax < -0.55) pressed.add("left");
      if (ax > 0.55) pressed.add("right");
      if (ay < -0.55) pressed.add("up");
      if (ay > 0.55) pressed.add("down");
      const st = padState[p.index] || (padState[p.index] = {});
      for (const action of pressed) {
        if (!st[action]) { st[action] = ts + 380; handle(action); }
        else if (REPEATABLE.has(action) && ts >= st[action]) { st[action] = ts + 110; handle(action); }
      }
      for (const action of Object.keys(st)) if (!pressed.has(action)) delete st[action];
    }
    requestAnimationFrame(pollPads);
  }
  if (MODE !== "app") requestAnimationFrame(pollPads);

  // Navigation vom ESP32 über den Server (TV-App)
  const NAV = { up: "up", down: "down", left: "left", right: "right", a: "ok", b: "back", y: "fav",
                start: "menu", home: "menu", l1: "prev", r1: "next" };
  const useWsNav = MODE === "app" || params.get("wsnav") === "1";

  // Schnittstelle für die Android-App
  window.RetroHub = {
    back: () => handle("back"),
    press: (action) => handle(action),
    menu: () => handle("menu"),
    resume: () => { hideLaunching(); loadHome(true).catch(() => {}); },
    mode: MODE,
  };

  // ------------------------------------------------------------ WebSocket
  let wsDelay = 1000;
  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => { wsDelay = 1000; };
    ws.onmessage = (msg) => {
      let ev;
      try { ev = JSON.parse(msg.data); } catch (_) { return; }
      if (ev.type === "session") {
        const before = state.session && state.session.state;
        state.session = ev;
        if (ev.state === "playing") hideLaunching();
        if (before === "playing" && ev.state !== "playing") loadHome(true).catch(() => {});
      } else if (ev.type === "nav" && useWsNav) {
        if (document.visibilityState === "visible" && NAV[ev.action]) handle(NAV[ev.action]);
      } else if (ev.type === "error") {
        hideLaunching();
        toast(ev.message, true);
      } else if (ev.type === "library") {
        state.games = {};
        loadHome(true).catch(() => {});
      } else if (ev.type === "launcher" && ev.system && MODE === "stream") {
        const i = state.rail.findIndex((r) => r.id === ev.system);
        if (i >= 0) selectRail(i);
      }
    };
    ws.onclose = () => {
      setTimeout(connectWs, wsDelay);
      wsDelay = Math.min(wsDelay * 2, 15000);
    };
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") { hideLaunching(); loadHome(true).catch(() => {}); }
  });
  window.addEventListener("resize", fitMasthead);

  // ------------------------------------------------------------ Start
  setZone("shelf");
  renderHints();
  loadHome(false).catch((e) => {
    toast(`Server nicht erreichbar: ${e.message}`, true);
    showEmpty("RetroHub-Server nicht erreichbar. Prüfe die Server-Adresse und ob der Dienst läuft.");
  });
  connectWs();
})();
