/* RetroHub Einstellungen (Admin-Oberfläche) */
(() => {
  "use strict";

  const main = document.getElementById("main");
  const live = document.getElementById("live");
  const S = { settings: null, systems: [], controllers: { online: false, esp32: [], pads: [] }, session: null, info: null };
  let token = localStorage.getItem("retrohub-token") || "";

  // ------------------------------------------------------------ Hilfen
  const isWin = () => S.info?.platform === "windows";
  const updateHint = () => isWin() ? "im Startmenü „RetroHub aktualisieren“ ausführen" : "im Container retrohub-update ausführen";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function api(path, opts = {}) {
    const headers = { ...(opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {}), ...(token ? { "X-RetroHub-Token": token } : {}) };
    const res = await fetch(path, { ...opts, headers });
    if (res.status === 401) {
      await ensureAuth(true);
      return api(path, opts);
    }
    if (!res.ok) {
      let msg = `Fehler ${res.status}`;
      try { msg = (await res.json()).detail || msg; } catch (_) { /* egal */ }
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return res.json();
  }
  const post = (p, body) => api(p, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

  // ------------------------------------------------------------ Anmeldung (Passwort)
  let authWaiting = null;
  async function ensureAuth(force = false) {
    if (authWaiting) return authWaiting;
    const st = await (await fetch("/api/auth")).json();
    document.getElementById("logout").hidden = !st.password_set;
    if (st.password_set && st.logged_in) return;
    if (!force && !st.password_set && !st.needs_token && !st.open) return;
    authWaiting = showAuth(st.password_set ? "login" : "setup", st).finally(() => { authWaiting = null; });
    return authWaiting;
  }

  function showAuth(mode, st) {
    return new Promise((resolve) => {
      const dlg = document.getElementById("authDialog");
      const form = document.getElementById("authForm");
      const pw = document.getElementById("authPw"), pw2 = document.getElementById("authPw2"), tok = document.getElementById("authToken");
      const err = document.getElementById("authError");
      const setup = mode === "setup";
      document.getElementById("authTitle").textContent = setup ? "Passwort festlegen" : "Anmelden";
      document.getElementById("authText").textContent = setup
        ? "Lege ein Passwort für die RetroHub-Einstellungen fest (mindestens 6 Zeichen). Es ersetzt das bisherige Token."
        : "Die Einstellungen sind mit einem Passwort geschützt.";
      document.getElementById("authPwLabel").textContent = setup ? "Neues Passwort" : "Passwort";
      document.getElementById("authSubmit").textContent = setup ? "Festlegen und anmelden" : "Anmelden";
      document.getElementById("authPw2Field").hidden = !setup;
      pw.autocomplete = setup ? "new-password" : "current-password";
      // Das alte Token kennt der Browser meist noch – dann muss es niemand abtippen
      const stored = localStorage.getItem("retrohub-token") || "";
      document.getElementById("authTokenField").hidden = !(setup && st.needs_token && !stored);
      tok.value = "";
      pw.value = pw2.value = "";
      err.hidden = true;
      dlg.oncancel = (e) => e.preventDefault();
      form.onsubmit = async (e) => {
        e.preventDefault();
        err.hidden = true;
        if (setup && pw.value !== pw2.value) { err.textContent = "Die beiden Passwörter stimmen nicht überein."; err.hidden = false; return; }
        const body = setup ? { password: pw.value, token: tok.value.trim() || stored } : { password: pw.value };
        const res = await fetch(setup ? "/api/auth/setup" : "/api/auth/login",
          { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        if (!res.ok) {
          let msg = `Fehler ${res.status}`;
          try { msg = (await res.json()).detail || msg; } catch (_) { /* egal */ }
          if (setup && res.status === 403) document.getElementById("authTokenField").hidden = false;
          err.textContent = msg;
          err.hidden = false;
          pw.focus();
          return;
        }
        localStorage.removeItem("retrohub-token");
        token = "";
        document.getElementById("logout").hidden = false;
        dlg.close();
        if (setup) toast("Passwort festgelegt.");
        resolve();
      };
      dlg.showModal();
      (document.getElementById("authTokenField").hidden ? pw : tok).focus();
    });
  }

  let toastTimer;
  function toast(text, error = false) {
    const t = document.getElementById("toast");
    t.textContent = text;
    t.classList.toggle("error", error);
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, error ? 7000 : 3500);
  }

  async function run(btn, fn, okText) {
    if (btn) btn.disabled = true;
    try {
      const r = await fn();
      if (okText) toast(typeof okText === "function" ? okText(r) : okText);
      return r;
    } catch (e) {
      toast(e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  const get = (obj, path) => path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
  function setPath(obj, path, val) {
    const ks = path.split(".");
    let o = obj;
    ks.slice(0, -1).forEach((k) => { o = o[k] = o[k] || {}; });
    o[ks[ks.length - 1]] = val;
  }

  // Formularfelder, die direkt an Einstellungs-Pfade gebunden sind
  const F = {
    text: (path, label, help = "", attrs = "") =>
      `<label class="field"><span>${label}</span><input data-path="${path}" value="${esc(get(S.settings, path))}" ${attrs}>${help ? `<small>${help}</small>` : ""}</label>`,
    number: (path, label, help = "", attrs = "") =>
      `<label class="field"><span>${label}</span><input type="number" data-path="${path}" data-type="number" value="${esc(get(S.settings, path))}" ${attrs}>${help ? `<small>${help}</small>` : ""}</label>`,
    select: (path, label, options, help = "") => {
      const cur = String(get(S.settings, path));
      const typ = options.every(([v]) => typeof v === "number") ? ' data-type="number"' : "";
      return `<label class="field"><span>${label}</span><select data-path="${path}"${typ}>${options.map(([v, l]) =>
        `<option value="${esc(v)}" ${String(v) === cur ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>${help ? `<small>${help}</small>` : ""}</label>`;
    },
    check: (path, label, help = "") =>
      `<label class="check"><input type="checkbox" data-path="${path}" data-type="bool" ${get(S.settings, path) ? "checked" : ""}><span><b>${label}</b>${help ? `<small>${help}</small>` : ""}</span></label>`,
  };

  function collect(root) {
    const patch = {};
    root.querySelectorAll("[data-path]").forEach((inp) => {
      let v = inp.value;
      if (inp.dataset.type === "bool") v = inp.checked;
      else if (inp.dataset.type === "number") v = Number(v);
      setPath(patch, inp.dataset.path, v);
    });
    return patch;
  }

  async function saveSettings(patch, btn) {
    const res = await run(btn, () => api("/api/settings", { method: "PUT", body: JSON.stringify(patch) }));
    if (res) {
      S.settings = res.settings;
      const sun = res.sunshine || {};
      toast(sun.restart_pending ? "Gespeichert. Sunshine übernimmt die Änderung nach dem laufenden Stream."
        : sun.changed ? "Gespeichert, Sunshine wird neu gestartet." : "Gespeichert.");
    }
    return res;
  }

  function formSection(title, lead, inner, onSave) {
    const id = "f" + Math.random().toString(36).slice(2, 8);
    setTimeout(() => {
      const form = document.getElementById(id);
      if (!form) return;
      form.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const patch = collect(form);
        (onSave || saveSettings)(patch, form.querySelector("button[type=submit]"));
      });
    });
    return `<section class="section"><h2>${title}</h2>${lead ? `<p class="lead">${lead}</p>` : ""}
      <form class="panel form" id="${id}">${inner}<div class="actions"><button class="btn primary" type="submit">Speichern</button></div></form></section>`;
  }

  function fmtUptime(s) {
    if (!s) return "–";
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    return d ? `${d} T ${h} Std` : h ? `${h} Std ${m} Min` : `${m} Min`;
  }

  // ------------------------------------------------------------ Kopfzeile
  function renderLive() {
    const s = S.session;
    if (!s) { live.textContent = ""; return; }
    if (s.state === "playing" && s.game) live.innerHTML = `Läuft: <strong>${esc(s.game.title)}</strong>`;
    else if (s.stream_active) live.innerHTML = `<strong>Stream aktiv</strong> – Launcher`;
    else live.textContent = "Kein Stream";
  }

  // ------------------------------------------------------------ Übersicht
  async function viewOverview() {
    main.innerHTML = `<div id="nowBox"></div>
      <section class="section"><h2>Zustand</h2><p class="lead">Alles grün? Dann kannst du in der RetroHub-App auf dem Fernseher loslegen.</p>
      <div class="panel" id="diag"><div class="empty-note">Prüfe …</div></div></section>
      <section class="section"><h2>Schnellzugriff</h2>
        <div class="actions">
          <button class="btn primary" id="qScan">Bibliothek scannen</button>
          <button class="btn" id="qCovers">Fehlende Cover laden</button>
          <a class="btn" href="#stream">Fernseher koppeln</a>
          <a class="btn" href="/couch/?mode=browser" target="_blank" rel="noopener">Couch-Ansicht öffnen</a>
        </div></section>`;
    renderNow();
    document.getElementById("qScan").onclick = (e) => run(e.target, () => post("/api/library/scan"),
      (r) => `Scan fertig: ${r.total} Spiele (${r.added} neu, ${r.removed} entfernt).`);
    document.getElementById("qCovers").onclick = (e) => run(e.target, () => post("/api/library/covers"), "Cover werden im Hintergrund geladen.");
    const diag = await run(null, () => api("/api/diagnostics"));
    const box = document.getElementById("diag");
    if (diag && box) {
      box.innerHTML = diag.map((c) => `<div class="row"><span class="dot ${c.ok ? "ok" : "bad"}"></span>
        <div class="grow"><div class="title">${esc(c.name)}</div><div class="sub">${esc(c.detail)}</div></div></div>`).join("");
    }
  }

  function renderNow() {
    const box = document.getElementById("nowBox");
    if (!box) return;
    const s = S.session;
    if (!s || (!s.stream_active && s.state !== "playing")) { box.innerHTML = ""; return; }
    if (s.state === "playing" && s.game) {
      box.innerHTML = `<div class="now"><img src="/api/games/${s.game.id}/cover" alt="" onerror="this.style.visibility='hidden'">
        <div class="grow"><div class="sub">Läuft gerade</div><div class="title">${esc(s.game.title)}</div></div>
        <button class="btn danger" id="stopGame">Spiel beenden</button></div>`;
      document.getElementById("stopGame").onclick = (e) => run(e.target, () => post("/api/session/stop-game"), "Spiel wird beendet.");
    } else {
      box.innerHTML = `<div class="now"><div class="grow"><div class="sub">Stream aktiv</div><div class="title">Launcher wird angezeigt</div></div>
        <button class="btn danger" id="stopStream">Stream beenden</button></div>`;
      document.getElementById("stopStream").onclick = (e) => run(e.target, () => post("/api/stream/stop"), "Stream wird beendet.");
    }
  }

  // ------------------------------------------------------------ Bibliothek
  async function viewLibrary() {
    const [systems, status, bios, share] = await Promise.all([api("/api/systems?all=true"), api("/api/library/status"),
      api("/api/bios"), api("/api/share").catch(() => ({ enabled: false }))]);
    S.systems = systems;
    main.innerHTML = `
      <section class="section"><h2>Bibliothek</h2>
        <p class="lead">${status.games} Spiele in <code>${esc(status.roms_path)}</code>. Ordnernamen wie bei ES-DE/EmuDeck (n64, snes, psx, genesis …).</p>
        <div class="actions">
          <button class="btn primary" id="scan">Jetzt scannen</button>
          <button class="btn" id="covers">Fehlende Cover laden</button>
        </div>
        <div id="coverProgress"></div>
      </section>
      <section class="section"><h2>Spiele kopieren</h2>
        ${share.platform === "windows" ? `<p class="lead">Die Spiele liegen auf diesem PC in <code>${esc(share.local)}</code>: <code>roms\&lt;konsole&gt;</code> für Spiele, <code>bios</code> für BIOS-Dateien, <code>media</code> und <code>gamelists</code> für vorhandene ES-DE-Cover und Beschreibungen. Danach oben „Jetzt scannen“.</p>
        ${share.enabled ? `<p class="lead">Von anderen Rechnern im Heimnetz geht es über die Freigabe (Anmeldung mit deinem Windows-Benutzerkonto):</p>
        <div class="panel">
          <div class="row"><div class="grow"><div class="title">Windows</div><div class="sub"><code>${esc(share.windows)}</code></div></div></div>
          <div class="row"><div class="grow"><div class="title">Mac / Linux</div><div class="sub"><code>${esc(share.smb)}</code></div></div></div>
        </div>` : ""}`
        : share.enabled ? `<p class="lead">Am einfachsten über den Netzwerkordner. Windows: Explorer öffnen und oben in die Adresszeile eingeben, Mac: Finder → Gehe zu → Mit Server verbinden.</p>
        <div class="panel">
          <div class="row"><div class="grow"><div class="title">Windows</div><div class="sub"><code>${esc(share.windows)}</code></div></div></div>
          <div class="row"><div class="grow"><div class="title">Mac / Linux</div><div class="sub"><code>${esc(share.smb)}</code></div></div></div>
          <div class="row"><div class="grow"><div class="title">Anmeldung</div><div class="sub">Benutzer <code>retrohub</code>, Passwort <code>${esc(share.password)}</code></div></div></div>
        </div>
        <p class="lead" style="margin-top:.8rem">Darin: <code>roms\&lt;konsole&gt;</code> für Spiele, <code>bios</code> für BIOS-Dateien, <code>media</code> und <code>gamelists</code> für vorhandene ES-DE-Cover und Beschreibungen. Aus EmuDeck kannst du die Ordner unter <code>Emulation\roms</code> 1:1 nach <code>roms</code> kopieren. Danach unten „Jetzt scannen“.</p>`
        : `<p class="lead">Netzwerkordner noch nicht eingerichtet – ${updateHint()}. Bis dahin: einzelne Spiele weiter unten hochladen.</p>`}
      </section>
      <section class="section"><h2>Konsolen</h2>
        <p class="lead">Konsolen ohne Spiele werden auf dem Fernseher ausgeblendet. Der Core ist der Emulator, den RetroArch verwendet.</p>
        <div class="panel">${systems.map((s) => `
          <div class="row wrap">
            <span class="swatch" style="background:linear-gradient(${s.colors[0]},${s.colors[1]})"></span>
            <div class="grow"><div class="title">${esc(s.name)}</div>
              <div class="sub">${s.games} Spiele${s.folder.length ? `, ${esc(s.folder.join(", "))}` : ""}</div></div>
            <div class="row-actions"><select data-core="${s.id}" aria-label="Core für ${esc(s.name)}" style="width:auto;max-width:14rem">
              ${s.cores.map((c) => `<option value="${c.id}" ${c.id === s.core ? "selected" : ""}>${esc(c.name)}${c.note ? ` – ${esc(c.note)}` : ""}</option>`).join("")}
            </select>
            <select data-runahead="${s.id}" aria-label="Run-Ahead für ${esc(s.name)}" title="Run-Ahead: gleicht Eingabeverzögerung aus" style="width:auto">
              <option value="auto" ${s.runahead === "auto" ? "selected" : ""}>Run-Ahead: Vorgabe (${s.runahead_auto ? `${s.runahead_auto} Bild` : "aus"})</option>
              ${[[0, "Run-Ahead aus"], [1, "Run-Ahead 1 Bild"], [2, "Run-Ahead 2 Bilder"], [3, "Run-Ahead 3 Bilder"]].map(([v, l]) =>
                `<option value="${v}" ${String(s.runahead) === String(v) ? "selected" : ""}>${l}</option>`).join("")}
            </select>
            <label class="check" style="margin:0"><input type="checkbox" data-enabled="${s.id}" ${s.enabled ? "checked" : ""}><span>an</span></label></div>
          </div>`).join("")}</div>
      </section>
      <section class="section"><h2>ROMs hochladen</h2>
        <p class="lead">Für einzelne Spiele. Große Sammlungen kopierst du besser direkt in den ROM-Ordner (z. B. per SMB vom NAS).</p>
        <div class="panel form">
          <label class="field"><span>Konsole</span><select id="upSystem">${systems.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select></label>
          <label class="field"><span>Datei</span><input type="file" id="upFile"></label>
          <div class="progress" hidden id="upProg"><i></i></div>
          <div class="actions"><button class="btn primary" id="upBtn">Hochladen</button></div>
        </div>
      </section>
      <section class="section"><h2>Cover ersetzen</h2>
        <p class="lead">Für jedes Spiel kannst du aus den passenden Bildern von libretro-thumbnails wählen oder ein eigenes hochladen.</p>
        <div class="panel form">
          <label class="field"><span>Spiel suchen</span><input id="gq" placeholder="z. B. Zelda"></label>
          <div id="gres"></div>
        </div>
        <div class="actions" style="margin-top:.8rem"><button class="btn" id="missingBtn">Spiele ohne Cover anzeigen</button></div>
        <div id="missingList"></div>
      </section>
      <section class="section"><h2>BIOS-Dateien</h2>
        <p class="lead">Gehören in <code>${esc(S.settings.paths.bios)}</code>. Du musst sie selbst von deiner eigenen Konsole sichern.</p>
        <div class="panel">${bios.map((b) => `<div class="row"><span class="dot ${b.present ? "ok" : b.required ? "bad" : "warn"}"></span>
          <div class="grow"><div class="title">${esc(b.file)}</div><div class="sub">${esc(b.system_name)} – ${esc(b.note)}${b.present ? "" : " (fehlt)"}</div></div></div>`).join("")}</div>
      </section>`;

    document.getElementById("scan").onclick = (e) => run(e.target, () => post("/api/library/scan"),
      (r) => { viewLibrary(); return `Scan fertig: ${r.total} Spiele (${r.added} neu, ${r.removed} entfernt).`; });
    document.getElementById("covers").onclick = (e) => run(e.target, async () => { await post("/api/library/covers"); pollCovers(); }, "Cover werden geladen …");
    main.querySelectorAll("[data-core]").forEach((sel) => sel.onchange = () =>
      saveSettings({ systems: { [sel.dataset.core]: { core: sel.value } } }));
    main.querySelectorAll("[data-enabled]").forEach((cb) => cb.onchange = () =>
      saveSettings({ systems: { [cb.dataset.enabled]: { enabled: cb.checked } } }));
    main.querySelectorAll("[data-runahead]").forEach((sel) => sel.onchange = () =>
      saveSettings({ systems: { [sel.dataset.runahead]: { runahead: sel.value === "auto" ? "auto" : Number(sel.value) } } }));
    document.getElementById("upBtn").onclick = uploadRom;
    let t;
    document.getElementById("gq").oninput = (e) => { clearTimeout(t); t = setTimeout(() => searchGames(e.target.value), 300); };
    document.getElementById("missingBtn").onclick = (e) => run(e.target, showMissing);
    if (status.covers.running) pollCovers();
  }

  async function pollCovers() {
    const box = document.getElementById("coverProgress");
    if (!box) return;
    const st = await api("/api/library/status").catch(() => null);
    if (!st) return;
    const c = st.covers;
    const pct = c.total ? Math.round((c.done / c.total) * 100) : 100;
    box.innerHTML = `<p class="lead" style="margin-top:.8rem">Cover: ${c.done}/${c.total} geprüft, ${c.found} gefunden</p><div class="progress"><i style="width:${pct}%"></i></div>`;
    if (c.running) setTimeout(pollCovers, 1200);
  }

  function uploadRom() {
    const file = document.getElementById("upFile").files[0];
    const system = document.getElementById("upSystem").value;
    if (!file) { toast("Bitte eine Datei auswählen.", true); return; }
    const prog = document.getElementById("upProg");
    const bar = prog.querySelector("i");
    prog.hidden = false;
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/library/upload?system=${encodeURIComponent(system)}`);
    if (token) xhr.setRequestHeader("X-RetroHub-Token", token);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) bar.style.width = `${(e.loaded / e.total) * 100}%`; };
    xhr.onload = () => {
      prog.hidden = true;
      if (xhr.status === 200) { toast(`„${file.name}“ hochgeladen.`); viewLibrary(); }
      else { try { toast(JSON.parse(xhr.responseText).detail, true); } catch (_) { toast(`Fehler ${xhr.status}`, true); } }
    };
    xhr.onerror = () => { prog.hidden = true; toast("Upload abgebrochen.", true); };
    const fd = new FormData();
    fd.append("file", file);
    xhr.send(fd);
  }

  function coverRow(g, rel) {
    return `<div class="cover-row" data-gid="${esc(g.id)}"><div class="row">
        <img src="/api/games/${g.id}/cover?w=96&t=${Date.now()}" alt="" class="cover-thumb" onerror="this.style.visibility='hidden'">
        <div class="grow"><div class="title">${esc(g.title)}</div><div class="sub">${esc(g.system)}, ${esc(rel || g.rel || "")}</div></div>
        <button class="btn small" data-act="suggest">Vorschläge</button>
        <label class="btn small">Eigenes Bild<input type="file" accept="image/*" data-act="upload" hidden></label></div>
        <div class="picker" hidden></div></div>`;
  }

  function wireCoverRows(box, onDone) {
    box.querySelectorAll(".cover-row").forEach((row) => {
      const gid = row.dataset.gid;
      row.querySelector('[data-act="suggest"]').onclick = () => openPicker(row, gid, null, onDone);
      row.querySelector('[data-act="upload"]').onchange = async (e) => {
        const fd = new FormData();
        fd.append("file", e.target.files[0]);
        await run(null, () => api(`/api/games/${gid}/cover`, { method: "POST", body: fd }), "Cover gespeichert.");
        onDone(row);
      };
    });
  }

  // Bilder von libretro-thumbnails zur Auswahl; Klick übernimmt das Bild als Cover
  async function openPicker(row, gid, query, onDone) {
    const box = row.querySelector(".picker");
    box.hidden = false;
    box.innerHTML = `<div class="empty-note">Suche passende Bilder …</div>`;
    let res;
    try {
      res = await api(`/api/games/${gid}/cover/suggest${query ? `?q=${encodeURIComponent(query)}` : ""}`);
    } catch (e) { box.innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
    const tok = token ? `&token=${encodeURIComponent(token)}` : "";
    const items = res.items || [];
    box.innerHTML = `<label class="field"><span>Anders suchen</span><input value="${esc(query || res.query || "")}" data-act="q"></label>
      ${items.length ? `<div class="pick-grid">${items.map((it, i) => `<button class="pick" data-i="${i}" title="${esc(it.name)}">
          <img loading="lazy" alt="" src="/api/covers/preview?system=${encodeURIComponent(res.system || "")}&kind=${it.kind}&name=${encodeURIComponent(it.name)}${tok}" onerror="this.closest('.pick').hidden=true">
          <span>${esc(it.name)}${it.kind === "Named_Titles" ? " (Titelbild)" : ""}</span></button>`).join("")}</div>`
        : `<div class="empty-note">Nichts Passendes gefunden – anderen Suchbegriff probieren oder ein eigenes Bild hochladen.</div>`}`;
    const q = box.querySelector('[data-act="q"]');
    q.onkeydown = (e) => { if (e.key === "Enter") openPicker(row, gid, q.value.trim(), onDone); };
    box.querySelectorAll(".pick").forEach((b) => b.onclick = async () => {
      const it = items[Number(b.dataset.i)];
      await run(b, () => post(`/api/games/${gid}/cover/pick`, { kind: it.kind, name: it.name }), "Cover übernommen.");
      onDone(row);
    });
  }

  async function showMissing() {
    const box = document.getElementById("missingList");
    const list = await api("/api/covers/missing");
    if (!list.length) { box.innerHTML = `<div class="empty-note">Alle Spiele haben ein Cover.</div>`; return; }
    const shown = list.slice(0, 150);
    box.innerHTML = `<p class="lead" style="margin-top:.8rem">${list.length} Spiele ohne Cover${list.length > shown.length ? ` (die ersten ${shown.length})` : ""}.</p>
      <div class="panel">${shown.map((g) => coverRow(g, g.rel)).join("")}</div>`;
    wireCoverRows(box, (row) => row.remove());
  }

  async function searchGames(q) {
    const box = document.getElementById("gres");
    if (!q || q.length < 2) { box.innerHTML = ""; return; }
    const games = await api(`/api/games?q=${encodeURIComponent(q)}`);
    box.innerHTML = games.slice(0, 20).map((g) => coverRow(g, g.rel)).join("") || `<div class="empty-note">Nichts gefunden.</div>`;
    wireCoverRows(box, () => searchGames(q));
  }

  // ------------------------------------------------------------ Controller
  // Funk-Laufzeit Server -> ESP32 -> Server; die Hälfte davon kommt bei jedem Tastendruck dazu
  function rttText(e) {
    if (!e.online) return "";
    if (e.rtt_ms === null || e.rtt_ms === undefined) {
      return "Laufzeitmessung: Firmware 1.2 oder neuer nötig (Flash-Seite).";
    }
    const verdict = e.rtt_median <= 6 && e.rtt_max <= 20 ? "sehr gut"
      : e.rtt_median <= 15 && e.rtt_max <= 60 ? "in Ordnung" : "spürbar – siehe Hinweis unten";
    const label = e.link === "ethernet" || e.link === "Ethernet" ? "Laufzeit zum Server (Kabel)" : "Funk-Laufzeit";
    return `${label} hin und zurück: Mittel ${e.rtt_median} ms, Spitze ${e.rtt_max} ms`
      + `${e.rtt_loss ? `, ${e.rtt_loss} % verloren` : ""} – ${verdict}`;
  }

  // Firmware-Update übers Netzwerk (ab Firmware 1.3)
  function verNum(v) {
    const m = String(v || "").match(/^(\d+)\.(\d+)(?:\.(\d+))?/);
    return m ? Number(m[1]) * 1e6 + Number(m[2]) * 1e3 + Number(m[3] || 0) : 0;
  }

  function otaHtml(e, latest) {
    const o = e.ota;
    if (o && o.state === "requested") return `<div class="sub">Firmware-Update angefordert …</div>`;
    if (o && o.state === "running") return `<div class="sub">Firmware wird geladen: ${o.percent} %</div>
      <div class="progress"><i style="width:${o.percent}%"></i></div>`;
    if (o && o.state === "done") return `<div class="sub">Firmware geladen, Empfänger startet neu …</div>`;
    if (!e.online) return "";
    const busy = o && o.state === "failed" ? `<div class="sub warn">Update fehlgeschlagen: ${esc(o.error || "unbekannt")}. Die bisherige Firmware läuft weiter.</div>` : "";
    const done = o && o.state === "updated" && o.to === e.fw ? `<div class="sub">Firmware aktualisiert auf ${esc(o.to || e.fw)}.</div>` : "";
    if (!latest) return busy + done;
    if (verNum(e.fw) < verNum("1.3.0")) {
      return busy + done + `<div class="sub">Firmware ${esc(latest)} verfügbar. Updates übers Netz gehen ab Firmware 1.3 – dafür einmal per USB über die Flash-Seite flashen und „Löschen?“ mit <b>Nein</b> beantworten, dann bleiben WLAN und Kopplungen erhalten.</div>`;
    }
    if (verNum(e.fw) >= verNum(latest)) return busy + done;
    return busy + done + `<div class="ota-offer"><span class="sub">Firmware ${esc(latest)} verfügbar.</span>
      <button class="btn small primary" data-esp="${esc(e.id)}" data-act="ota">Firmware aktualisieren</button></div>`;
  }

  // ------------------------------------------------------------ Controller
  const BUTTONS = ["a", "b", "x", "y", "l1", "r1", "l2", "r2", "l3", "r3", "select", "start"];
  const SLIDERS = [
    ["deadzone", "Stick-Totzone", 0, 50, 1, "Höher bei driftenden Sticks."],
    ["sensitivity", "Stick-Empfindlichkeit", 50, 200, 5, "Über 100 % erreicht der Stick früher den Vollausschlag."],
    ["trigger", "Trigger-Schwelle", 0, 80, 5, "So weit müssen L2/R2 gedrückt sein, bevor sie zählen."],
    ["rumble", "Vibration", 0, 100, 10, "0 % schaltet die Vibration aus."],
  ];
  const isPs = (m) => /dualsense|dualshock|ps[345]|playstation/i.test(m || "");
  const isNin = (m) => /switch|joy-con|nintendo|wii/i.test(m || "");
  function btnLabel(model, k) {
    const ps = isPs(model), nin = isNin(model);
    const L = {
      a: ps ? "✕ Kreuz" : nin ? "B (unten)" : "A (unten)", b: ps ? "○ Kreis" : nin ? "A (rechts)" : "B (rechts)",
      x: ps ? "□ Quadrat" : nin ? "Y (links)" : "X (links)", y: ps ? "△ Dreieck" : nin ? "X (oben)" : "Y (oben)",
      l1: ps ? "L1" : nin ? "L" : "LB", r1: ps ? "R1" : nin ? "R" : "RB", l2: ps ? "L2" : nin ? "ZL" : "LT",
      r2: ps ? "R2" : nin ? "ZR" : "RT", l3: ps ? "L3" : "Stick links drücken", r3: ps ? "R3" : "Stick rechts drücken",
      select: ps ? "Create / Share" : nin ? "−" : "View / Back", start: ps ? "Options" : nin ? "+" : "Menu / Start",
    };
    return L[k] || k;
  }
  function batteryHtml(pct, charge) {
    if (pct == null) return `<span class="sub">Akku unbekannt</span>`;
    const cable = charge === "charging" || charge === "full";
    const note = charge === "charging" ? "lädt" : charge === "full" ? "voll geladen" : "";
    return `${note ? `<span class="bat-note">${note}</span>` : ""}<span class="bat${pct < 20 && !cable ? " low" : ""}${cable ? " cable" : ""}" role="img" aria-label="Akku ${pct} Prozent${note ? ", " + note : ""}"><i style="width:${Math.max(6, pct)}%"></i>${cable ? '<b aria-hidden="true">⚡</b>' : ""}</span><span class="bat-pct">${pct} %</span>`;
  }
  function ago(ts) {
    if (!ts) return "";
    const s = Date.now() / 1000 - ts;
    if (s < 120) return "gerade eben";
    if (s < 7200) return `vor ${Math.round(s / 60)} Minuten`;
    if (s < 172800) return `vor ${Math.round(s / 3600)} Stunden`;
    return `vor ${Math.round(s / 86400)} Tagen`;
  }
  /** Kurze Adresse für die Downloader-App am Fire TV */
  const appAddress = () => `${location.hostname}${S.info?.short_port ? "" : `:${location.port || "80"}`}/app.apk`;
  const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

  // Kopplungsfenster: Restzeit lokal herunterzählen
  let pairTimer = null;
  let pairUntil = 0;
  function setPairing(p) {
    S.controllers.pairing = p || { open: false, left: 0 };
    pairUntil = Date.now() + (S.controllers.pairing.left || 0) * 1000;
    clearInterval(pairTimer);
    if (S.controllers.pairing.open) pairTimer = setInterval(tickPairing, 1000);
  }
  function tickPairing() {
    const left = Math.max(0, Math.round((pairUntil - Date.now()) / 1000));
    const el = document.getElementById("pairLeft");
    if (el) el.textContent = mmss(left);
    if (!left) clearInterval(pairTimer);
  }

  function pairingHtml() {
    const c = S.controllers;
    const p = c.pairing || {};
    const receivers = (c.esp32 || []).filter((e) => e.online).length;
    if (!c.online) return `<div class="row"><span class="dot bad"></span><div class="grow"><div class="title">Input-Dienst läuft nicht</div><div class="sub">Ohne ihn kommen keine Controller an. Unter „System“ steht, warum.</div></div></div>`;
    if (p.open) {
      return `<div class="row wrap pairing open"><span class="dot ok pulse"></span>
        <div class="grow"><div class="title">Koppeln läuft – noch <span id="pairLeft">${mmss(p.left || 0)}</span></div>
        <div class="sub">Controller jetzt in den Kopplungsmodus bringen. DualSense/DS4: Create bzw. Share halten, dann PS. Xbox: Koppelknopf oben halten. Switch Pro: Sync-Knopf neben USB-C.</div></div>
        <div class="row-actions"><button class="btn small" data-pair="close">Beenden</button></div></div>`;
    }
    return `<div class="row wrap pairing"><span class="dot"></span>
      <div class="grow"><div class="title">Neuen Controller koppeln</div>
      <div class="sub">${receivers ? "Öffnet das Kopplungsfenster für 2 Minuten – wie bei Zigbee2MQTT. Bereits gekoppelte Controller verbinden sich immer." : "Kein ESP32-Empfänger online."}</div></div>
      <div class="row-actions"><button class="btn small primary" data-pair="open" ${receivers ? "" : "disabled"}>Koppeln starten</button></div></div>`;
  }

  function ctrlEditor(ct) {
    const e = S.ctrlEdit;
    const pct = (k) => k === "rumble" ? e.profile[k] : Math.round(e.profile[k] * 100);
    const remap = e.profile.remap || {};
    return `<div class="ctrl-editor" data-editor="${esc(ct.bt_addr)}">
      <div class="ctrl-grid">
        <label class="field"><span>Name</span><input data-ed="name" value="${esc(e.name)}" placeholder="${esc(ct.model)}" maxlength="40"></label>
        <label class="field"><span>Spieler</span><select data-ed="slot">
          <option value="0">Automatisch</option>${[1, 2, 3, 4].map((n) => `<option value="${n}" ${e.slot === n ? "selected" : ""}>Immer Spieler ${n}</option>`).join("")}
        </select><small>Gilt ab dem nächsten Verbinden.</small></label>
        ${SLIDERS.map(([k, label, min, max, step, help]) => `<label class="field"><span>${label} <output data-out="${k}">${pct(k)} %</output></span>
          <input type="range" data-ed="${k}" min="${min}" max="${max}" step="${step}" value="${pct(k)}"><small>${help}</small></label>`).join("")}
      </div>
      <h3 class="ctrl-sub">Tastenbelegung</h3>
      <p class="sub">Links die Taste am Controller, rechts die Taste, die das Spiel sieht. Die PS- bzw. Home-Taste bleibt fest – sie öffnet im Spiel das RetroHub-Menü.</p>
      <div class="remap-grid">${BUTTONS.map((k) => `<label class="remap"><span>${esc(btnLabel(ct.model, k))}</span>
        <select data-map="${k}" aria-label="${esc(btnLabel(ct.model, k))} wirkt wie">${BUTTONS.map((t) =>
          `<option value="${t}" ${(remap[k] || k) === t ? "selected" : ""}>${esc(btnLabel(ct.model, t))}</option>`).join("")}</select></label>`).join("")}</div>
      <div class="row-actions editor-actions">
        <button class="btn small" data-ed-act="reset">Auf Standard zurücksetzen</button>
        <button class="btn small" data-ed-act="cancel">Abbrechen</button>
        <button class="btn small primary" data-ed-act="save">Speichern</button>
      </div></div>`;
  }

  function ctrlRow(ct) {
    const sub = ct.connected
      ? [ct.custom_name ? ct.model : "", ct.pad ? `Spieler ${ct.pad}` : "kein Spieler frei", ct.receiver].filter(Boolean).join(" · ")
      : [ct.custom_name ? ct.model : "", "nicht verbunden", ct.last_seen ? `zuletzt ${ago(ct.last_seen)}` : ""].filter(Boolean).join(" · ");
    const open = S.ctrlOpen === ct.bt_addr;
    return `<div class="row wrap ctrl${ct.connected ? "" : " off"}" data-addr="${esc(ct.bt_addr)}">
        <span class="dot ${ct.connected ? "ok" : ""}"></span>
        <div class="grow"><div class="title">${esc(ct.name)}${ct.custom_profile ? ` <span class="tag">eigenes Profil</span>` : ""}</div>
          <div class="sub">${esc(sub)}</div></div>
        <div class="battery">${ct.connected ? batteryHtml(ct.battery, ct.charge) : ""}</div>
        <div class="row-actions">
          <button class="btn small" data-ct="edit" aria-expanded="${open}">${open ? "Schließen" : "Einstellungen"}</button>
          ${ct.connected ? `<button class="btn small" data-ct="rumble">Vibrieren</button>` : ""}
          <button class="btn small danger" data-ct="remove">Entfernen</button>
        </div></div>
      ${open ? ctrlEditor(ct) : ""}`;
  }

  function viewControllers() {
    const c = S.controllers;
    const list = c.list || [];
    const pads = c.pads || [];
    if (S.ctrlOpen && !list.some((x) => x.bt_addr === S.ctrlOpen)) S.ctrlOpen = null;
    const espHtml = (c.esp32 || []).map((e) => {
      const n = (e.controllers || []).length;
      return `
      <div class="panel">
        <div class="row"><span class="dot ${e.online ? "ok" : "bad"}"></span>
          <div class="grow"><div class="title">${esc(e.name)}</div>
          <div class="sub">${esc(e.ip)}, ${esc(e.link)}${e.link === "WLAN" ? ` (${e.rssi} dBm)` : ""}, Firmware ${esc(e.fw)}, läuft seit ${fmtUptime(e.uptime)}, ${n === 1 ? "1 Controller" : `${n} Controller`} verbunden</div>
          <div class="sub">${rttText(e)}</div>
          ${e.online && e.known == null ? `<div class="sub warn">Diese Firmware kennt noch kein Kopplungsfenster und kann einzelne Controller nur trennen, nicht entfernen – bitte aktualisieren.</div>` : ""}
          ${otaHtml(e, c.firmware_latest)}</div></div>
        <div class="row wrap">
          <button class="btn small" data-esp="${esc(e.id)}" data-act="reboot">Neu starten</button>
          <button class="btn small danger" data-esp="${esc(e.id)}" data-act="forget">Alle Kopplungen löschen</button>
        </div>
      </div>`;
    }).join("");

    main.innerHTML = `
      <section class="section"><h2>Controller</h2>
        <p class="lead">Alle gekoppelten Controller mit Akku und eigenen Einstellungen. Dieselben Einstellungen gibt es in der Fire-TV-App unter <b>Menü → Controller</b>. Im Spiel öffnet ein kurzer Druck auf die PS- bzw. Home-Taste das RetroHub-Menü.</p>
        <div class="panel" id="ctrlPanel">${pairingHtml()}${list.map(ctrlRow).join("")
          || `<div class="row"><div class="grow sub">Noch kein Controller gekoppelt.</div></div>`}</div>
      </section>
      <section class="section"><h2>Bluetooth-Empfänger</h2>
        <p class="lead">Die ESP32-Empfänger melden sich automatisch im Netz. Firmware-Updates laufen übers Netz.</p>
        ${espHtml || `<div class="panel"><div class="empty-note">Noch kein ESP32 gefunden. Firmware flashen, per LAN oder WLAN verbinden – er taucht dann hier auf.</div></div>`}
      </section>
      <section class="section"><h2>Verzögerung</h2>
        <p class="lead">Die Funk-Laufzeit oben misst nur den Weg ESP32 ↔ Server. Am schnellsten ist ein ESP32 mit LAN-Kabel (Olimex ESP32-POE, WT32-ETH01): Bei der WLAN-Variante teilen sich WLAN und Bluetooth eine Antenne, das kostet je nach Umgebung 5 bis 50 ms. Für den Rest der Kette in der App unter <b>Menü → Leistungsanzeige</b> die Stream-Werte einblenden und am Fernseher den Spielmodus einschalten.</p>
      </section>
      <section class="section"><h2>Spieler</h2>
        <p class="lead">Virtuelle Gamepads, die RetroArch sieht. Die Lichtleiste bzw. Spieler-LEDs am Controller zeigen die Nummer.</p>
        <div class="panel"><div class="slots">${pads.map((p) => `
          <div class="slot ${p.owner ? "used" : ""}"><div class="n">P${p.pad}</div><div class="who">${esc((list.find((x) => x.connected && x.pad === p.pad) || {}).name || p.owner || "frei")}</div>
          ${p.owner ? `<button class="btn small" data-rumble="${p.pad}" style="margin-top:.4rem">Vibrieren</button>` : ""}</div>`).join("")}</div></div>
      </section>
      ${formSection("Verhalten", "",
        F.check("input.nav_from_controllers", "Menü mit Controller bedienen", "Steuert die Spieleauswahl in der Fire-TV-App mit dem Controller.") +
        F.number("input.deadzone", "Standard-Totzone der Analogsticks", "0 bis 0,4 – gilt für Controller ohne eigenes Profil.", 'step="0.01" min="0" max="0.4"'))}`;

    setPairing(c.pairing);
    wireControllers();
  }

  function wireControllers() {
    main.querySelectorAll("[data-pair]").forEach((b) => b.onclick = async () => {
      const res = await run(b, () => post("/api/controllers/pairing", b.dataset.pair === "open" ? { open: true, seconds: 120 } : { open: false }));
      if (res) { setPairing(res); viewControllers(); }
    });
    main.querySelectorAll("[data-ct]").forEach((b) => b.onclick = async () => {
      const addr = b.closest("[data-addr]").dataset.addr;
      const ct = (S.controllers.list || []).find((x) => x.bt_addr === addr);
      if (!ct) return;
      const act = b.dataset.ct;
      if (act === "edit") {
        S.ctrlOpen = S.ctrlOpen === addr ? null : addr;
        S.ctrlEdit = { name: ct.custom_name ? ct.name : "", slot: Number(ct.slot || 0), profile: JSON.parse(JSON.stringify(ct.profile)) };
        viewControllers();
        main.querySelector(`[data-editor="${CSS.escape(addr)}"] input`)?.focus();
      } else if (act === "rumble") {
        run(b, () => post(`/api/controllers/${encodeURIComponent(addr)}/rumble`, {}));
      } else if (act === "remove") {
        if (!confirm(`„${ct.name}“ entfernen? Zum erneuten Verbinden muss er neu gekoppelt werden.`)) return;
        const r = await run(b, () => api(`/api/controllers/${encodeURIComponent(addr)}`, { method: "DELETE" }), `„${ct.name}“ entfernt.`);
        if (r) { if (S.ctrlOpen === addr) S.ctrlOpen = null; await reloadControllers(); }
      }
    });
    const ed = main.querySelector("[data-editor]");
    if (ed) {
      const addr = ed.dataset.editor;
      ed.querySelectorAll("input[type=range]").forEach((r) => r.oninput = () => {
        const k = r.dataset.ed;
        S.ctrlEdit.profile[k] = k === "rumble" ? Number(r.value) : Number(r.value) / 100;
        ed.querySelector(`[data-out="${k}"]`).textContent = `${r.value} %`;
      });
      ed.querySelector('[data-ed="name"]').oninput = (ev) => { S.ctrlEdit.name = ev.target.value; };
      ed.querySelector('[data-ed="slot"]').onchange = (ev) => { S.ctrlEdit.slot = Number(ev.target.value); };
      ed.querySelectorAll("[data-map]").forEach((sel) => sel.onchange = () => {
        const remap = S.ctrlEdit.profile.remap || (S.ctrlEdit.profile.remap = {});
        if (sel.value === sel.dataset.map) delete remap[sel.dataset.map]; else remap[sel.dataset.map] = sel.value;
      });
      ed.querySelectorAll("[data-ed-act]").forEach((b) => b.onclick = async () => {
        const act = b.dataset.edAct;
        if (act === "cancel") { S.ctrlOpen = null; viewControllers(); return; }
        const body = act === "reset" ? { reset_profile: true, set_slot: true, slot: 0 }
          : { name: S.ctrlEdit.name, profile: S.ctrlEdit.profile, set_slot: true, slot: S.ctrlEdit.slot };
        const r = await run(b, () => api(`/api/controllers/${encodeURIComponent(addr)}`, { method: "PUT", body: JSON.stringify(body) }),
          act === "reset" ? "Auf Standard zurückgesetzt." : "Gespeichert.");
        if (r) { S.ctrlOpen = act === "reset" ? addr : null; await reloadControllers(); if (act === "reset") { const ct = (S.controllers.list || []).find((x) => x.bt_addr === addr); if (ct) { S.ctrlEdit = { name: ct.custom_name ? ct.name : "", slot: 0, profile: JSON.parse(JSON.stringify(ct.profile)) }; viewControllers(); } } }
      });
    }
    main.querySelectorAll("[data-esp]").forEach((b) => b.onclick = () => {
      if (b.dataset.act === "forget" && !confirm("Alle gespeicherten Kopplungen dieses Empfängers löschen? Alle Controller müssen danach neu gekoppelt werden.")) return;
      if (b.dataset.act === "ota" && !confirm("Firmware jetzt aktualisieren? Die Controller sind dabei rund eine Minute getrennt.")) return;
      run(b, () => post(`/api/esp32/${encodeURIComponent(b.dataset.esp)}/cmd`, { action: b.dataset.act }),
        b.dataset.act === "ota" ? "Update gestartet." : "Befehl gesendet.");
    });
    main.querySelectorAll("[data-rumble]").forEach((b) => b.onclick = () =>
      run(b, () => post("/api/controllers/rumble", { pad: Number(b.dataset.rumble) })));
  }

  async function reloadControllers() {
    const r = await run(null, () => api("/api/controllers"));
    if (r) { S.controllers = r; if (current() === "controllers") viewControllers(); }
  }

  /** Live-Status ohne den offenen Editor zu stören: nur Akku und Status-Zeilen auffrischen. */
  function onControllersEvent(ev) {
    S.controllers = { firmware_latest: S.controllers?.firmware_latest, ...ev };
    if (current() !== "controllers") return;
    if (S.ctrlOpen || document.activeElement?.matches("select,input")) {
      (ev.list || []).forEach((ct) => {
        const row = main.querySelector(`[data-addr="${CSS.escape(ct.bt_addr)}"] .battery`);
        if (row) row.innerHTML = ct.connected ? batteryHtml(ct.battery, ct.charge) : "";
      });
      return;
    }
    viewControllers();
  }

  // ------------------------------------------------------------ Stream & Moonlight
  async function viewStream() {
    const win = isWin();
    main.innerHTML = `<section class="section"><h2>Fernseher koppeln</h2>
        <p class="lead">Die RetroHub-App für Fire TV (Moonlight ist eingebaut) koppelt sich im Heimnetz von selbst – du bekommst sie über die Downloader-App mit der Adresse <code>${esc(appAddress())}</code>. Für andere Geräte mit Moonlight: dort den Server „${esc(S.settings.general.moonlight_pc_name)}“ wählen und die angezeigte PIN hier eingeben.</p>
        <form class="panel form" id="pairForm">
          <div class="grid2">
            <label class="field"><span>PIN</span><input class="pin" id="pin" inputmode="numeric" maxlength="4" pattern="[0-9]{4}" required></label>
            <label class="field"><span>Name des Geräts</span><input id="pairName" value="Fernseher Wohnzimmer"></label>
          </div>
          <div class="actions"><button class="btn primary" type="submit">Koppeln</button></div>
        </form></section>
      <section class="section"><h2>Gekoppelte Geräte</h2><div class="panel" id="clients"><div class="empty-note">Lade …</div></div></section>
      ${win ? formSection("Stream", "Sunshine streamt den Bildschirm dieses PCs in seiner Auflösung und wählt den Encoder der Grafikkarte (NVIDIA, AMD, Intel) selbst.",
        `<div class="grid2">${F.select("stream.encoder", "Video-Encoder", [["auto", "Grafikkarte (automatisch)"], ["software", "Prozessor (Software)"]])}
         ${F.number("stream.max_bitrate_mbps", "Maximale Bitrate (Mbit/s)", "0 = Moonlight entscheidet. Im WLAN sind 15–25 Mbit/s ein guter Wert.", 'min="0" max="150"')}</div>
         ${F.check("stream.hevc", "HEVC (H.265) anbieten", "Bessere Bildqualität bei gleicher Bitrate – Fire TV 4K kann das.")}
         ${F.check("stream.auto_pair", "RetroHub-App automatisch koppeln", "Die Fire-TV-App koppelt sich im Heimnetz ohne PIN. Aus: Die App zeigt eine PIN, die du oben einträgst.")}`)
      : formSection("Stream", "Die Auflösung der virtuellen Anzeige. 1080p mit 60 Bildern ist für Retro-Spiele und die Vega-8-Grafik der beste Kompromiss.",
        `<div class="grid2">${F.select("stream.width", "Auflösung", [[1280, "1280 × 720"], [1920, "1920 × 1080"], [2560, "2560 × 1440"], [3840, "3840 × 2160"]])}
         ${F.select("stream.fps", "Bilder pro Sekunde", [[30, "30"], [50, "50 (PAL-Spiele)"], [60, "60"]])}</div>
         <div class="grid2">${F.select("stream.encoder", "Video-Encoder", [["vaapi", "Grafikkarte (VA-API)"], ["software", "Prozessor (Software)"]])}
         ${F.number("stream.max_bitrate_mbps", "Maximale Bitrate (Mbit/s)", "0 = Moonlight entscheidet. Im WLAN sind 15–25 Mbit/s ein guter Wert.", 'min="0" max="150"')}</div>
         ${F.check("stream.hevc", "HEVC (H.265) anbieten", "Bessere Bildqualität bei gleicher Bitrate – Fire TV 4K kann das.")}
         ${F.check("stream.auto_pair", "RetroHub-App automatisch koppeln", "Die Fire-TV-App koppelt sich im Heimnetz ohne PIN. Aus: Die App zeigt eine PIN, die du oben einträgst.")}`,
        (patch, btn) => {
          const h = { 1280: 720, 1920: 1080, 2560: 1440, 3840: 2160 }[patch.stream.width];
          patch.stream.height = h;
          return saveSettings(patch, btn);
        })}
      ${formSection("Moonlight", "",
        `<div class="grid2">${F.text("general.moonlight_pc_name", "Server-Name in Moonlight")}
          ${F.text("general.moonlight_app_name", "App-Name in Moonlight")}</div>
         ${F.check("general.per_system_apps", "Jede Konsole als eigene App in Moonlight", "Praktisch für Geräte ohne RetroHub-App: Moonlight zeigt dann N64, SNES … als Kacheln.")}
         ${F.check("general.return_to_launcher", "Nach Spielende zurück zur Spieleauswahl im Stream", "Aus: Spielende beendet den Stream und du landest wieder in der Fire-TV-App.")}`)}
      ${formSection("Sunshine-Zugang", win ? "RetroHub steuert Sunshine über dessen Web-API. Hat der Installer Sunshine neu eingerichtet, steht hier schon alles. War Sunshine vorher da, trag hier dessen Benutzer und Passwort ein." : "RetroHub steuert Sunshine über dessen Web-API. Der Installer hat das eingerichtet.",
        `<div class="grid2">${F.text("sunshine.user", "Benutzer")}${F.text("sunshine.password", "Passwort", "", 'type="password" autocomplete="new-password"')}</div>`)}`;

    document.getElementById("pairForm").onsubmit = (ev) => {
      ev.preventDefault();
      run(ev.submitter, () => post("/api/sunshine/pair", { pin: document.getElementById("pin").value, name: document.getElementById("pairName").value }),
        "Gekoppelt! Moonlight zeigt jetzt die Apps.").then(loadClients);
    };
    loadClients();
  }

  async function loadClients() {
    const box = document.getElementById("clients");
    if (!box) return;
    const st = await api("/api/sunshine/status").catch((e) => ({ online: false, error: e.message }));
    if (!st.online) { box.innerHTML = `<div class="row"><span class="dot bad"></span><div class="grow"><div class="title">Sunshine nicht erreichbar</div><div class="sub">${esc(st.error || "")}</div></div></div>`; return; }
    const clients = st.clients || [];
    box.innerHTML = `<div class="row"><span class="dot ok"></span><div class="grow"><div class="title">Sunshine ${esc(st.version || "")}</div>
      <div class="sub">${st.restart_pending ? "Neustart nach dem laufenden Stream geplant" : "läuft"}</div></div></div>` +
      (clients.length ? clients.map((c) => `<div class="row"><div class="grow"><div class="title">${esc(c.name || "Unbenannt")}</div><div class="sub">${esc(c.uuid || "")}</div></div>
        <button class="btn small danger" data-unpair="${esc(c.uuid)}">Entkoppeln</button></div>`).join("")
        : `<div class="row"><div class="grow sub">Noch kein Gerät gekoppelt.</div></div>`);
    box.querySelectorAll("[data-unpair]").forEach((b) => b.onclick = () => {
      if (!confirm("Dieses Gerät entkoppeln?")) return;
      run(b, () => post("/api/sunshine/unpair", { uuid: b.dataset.unpair }), "Entkoppelt.").then(loadClients);
    });
  }

  // ------------------------------------------------------------ Emulation
  function viewEmulation() {
    const hk = S.settings.retroarch.hotkey_enable === "guide" ? "Home/PS" : "Select";
    main.innerHTML = `
      ${formSection("Bild", "",
        `${F.select("retroarch.shader", "Bildfilter", [["none", "Keiner (scharfe Pixel)"], ["auto", "Automatisch: Röhren-TV für Konsolen, LCD für Handhelds"], ["crt", "Röhren-TV"], ["lcd", "LCD-Raster"], ["sharp", "Scharf, gleichmäßig skaliert"]])}
         ${F.select("retroarch.video_driver", "Grafik-Schnittstelle", [["vulkan", "Vulkan (empfohlen, nötig für N64-ParaLLEl)"], ["glcore", "OpenGL"]].concat(isWin() ? [["d3d11", "Direct3D 11"]] : []), "Bei schwarzem Bild oder Abstürzen auf OpenGL umstellen.")}
         <div class="grid2">${F.select("retroarch.aspect", "Seitenverhältnis", [["core", "Original"], ["4:3", "4:3"], ["16:9", "16:9 (gestreckt)"], ["full", "Ganzer Bildschirm"]])}
         <div>${F.check("retroarch.integer_scale", "Nur ganzzahlig skalieren", "Gleich große Pixel, dafür schmaler Rand.")}
         ${F.check("retroarch.smooth", "Weichzeichnen")}${F.check("retroarch.show_fps", "Bildrate anzeigen")}</div></div>`)}
      ${formSection("Reaktionszeit", "Run-Ahead rechnet Bilder voraus und gleicht so Eingabeverzögerung aus – ein Bild spart etwa 16 ms. Die Vorgabe gilt für leichte Systeme (8/16 Bit, Handhelds); unter <b>Spiele → Konsolen</b> lässt es sich pro Konsole ändern.",
        `${F.check("retroarch.runahead", "Run-Ahead")}
         <div class="grid2">${F.select("retroarch.runahead_frames", "Bilder voraus", [[1, "1 (empfohlen)"], [2, "2"], [3, "3"]])}
         ${F.number("retroarch.audio_latency", "Audio-Puffer (ms)", "Kleiner = weniger Verzögerung, zu klein knackt.", 'min="16" max="256" step="8"')}</div>`)}
      ${formSection("Spielstände und Tasten", `Tastenkombinationen mit <b>${hk}</b> gedrückt halten: + Start beendet das Spiel, + X öffnet das RetroArch-Menü, + R1 speichert, + L1 lädt, + R2 spult vor.`,
        `${F.select("retroarch.hotkey_enable", "Taste für Kombinationen", [["select", "Select / Share / −"], ["guide", "Home / PS / Xbox"]])}
         ${F.check("retroarch.autosave_state", "Beim Beenden automatisch speichern und beim Start fortsetzen")}
         ${F.check("retroarch.rewind", "Zurückspulen (L2) erlauben", "Kostet etwas Leistung.")}`)}`;
  }

  // ------------------------------------------------------------ Smart Home
  function integrationStatus(st) {
    const h = st.homeassistant, w = st.wake;
    const haLine = !h.enabled ? `<span class="dot"></span><div class="grow"><div class="title">Home Assistant</div><div class="sub">Aus</div></div>`
      : h.connected ? `<span class="dot ok"></span><div class="grow"><div class="title">Home Assistant</div><div class="sub">Mit dem MQTT-Broker ${esc(h.host)} verbunden – RetroHub erscheint dort unter Geräte als „${esc(S.settings.general.server_name)}“.</div></div>`
      : `<span class="dot bad"></span><div class="grow"><div class="title">Home Assistant</div><div class="sub">${esc(h.error || "Verbinde …")}</div></div>`;
    const wLine = !w.enabled ? `<span class="dot"></span><div class="grow"><div class="title">Fire TV wecken</div><div class="sub">Aus</div></div>`
      : `<span class="dot ${w.ok === false ? "bad" : w.ok ? "ok" : ""}"></span><div class="grow"><div class="title">Fire TV wecken</div>
         <div class="sub">${w.time ? `${esc(w.message)} (${new Date(w.time * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" })})` : "Noch nicht ausgelöst."}${w.adb ? "" : ` ADB fehlt – ${updateHint()}.`}</div></div>`;
    return `<div class="row">${haLine}</div><div class="row">${wLine}</div>`;
  }

  async function viewSmartHome() {
    const st = await api("/api/integrations");
    main.innerHTML = `
      <section class="section"><h2>Smart Home</h2>
        <p class="lead">RetroHub meldet sich bei Home Assistant und kann den Fernseher einschalten, sobald jemand einen Controller anmacht.</p>
        <div class="panel" id="intStatus">${integrationStatus(st)}</div>
      </section>
      ${formSection("Home Assistant (MQTT)", `Über MQTT-Discovery erscheint RetroHub in Home Assistant als Gerät mit <b>Status</b>, <b>Spiel</b>, <b>Spielt</b> und den Tasten <b>Spiel beenden</b>, <b>Controller koppeln</b> und <b>Fernseher einschalten</b>. Dazu kommen für jeden Controller <b>Akku</b>, <b>verbunden</b>, <b>Spieler</b> und – bei PlayStation- und Switch-Controllern – <b>lädt</b>, außerdem das Ereignis <b>Akku-Warnung</b>. Alles gesammelt am Gerät RetroHub. Den Broker hast du schon, wenn du Zigbee2MQTT nutzt.`,
        `${F.check("homeassistant.enabled", "Mit Home Assistant verbinden")}
         <div class="grid2">${F.text("homeassistant.host", "MQTT-Broker", "IP oder Name, z. B. die von Home Assistant.")}
         ${F.number("homeassistant.port", "Port", "", 'min="1" max="65535"')}</div>
         <div class="grid2">${F.text("homeassistant.user", "Benutzer", "Leer lassen, wenn der Broker keinen braucht.", 'autocomplete="off"')}
         ${F.text("homeassistant.password", "Passwort", "", 'type="password" autocomplete="new-password"')}</div>
         ${F.number("homeassistant.battery_alert", "Akku-Warnung ab (%)", "Löst das Ereignis „Akku-Warnung“ aus – sobald ein Controller beim Spielen so weit leer ist oder schon so leer eingeschaltet wird. Nicht, solange er am Kabel hängt. 0 = aus.", 'min="0" max="100"')}
         <details><summary>Erweitert</summary><div class="grid2">${F.text("homeassistant.base_topic", "Basis-Thema")}${F.text("homeassistant.discovery_prefix", "Discovery-Präfix")}</div></details>`,
        async (patch, btn) => { const r = await saveSettings(patch, btn); if (r) setTimeout(refreshIntegrations, 1500); })}
      <section class="section"><h2>Beispiele für Automationen</h2>
        <p class="lead">Die Namen der Entitäten können bei dir abweichen – in Home Assistant unter Einstellungen → Geräte → ${esc(S.settings.general.server_name)} nachsehen.</p>
        <div class="panel"><pre class="code">alias: Licht dimmen beim Spielen
triggers:
  - trigger: state
    entity_id: binary_sensor.retrohub_spielt
    to: "on"
actions:
  - action: light.turn_on
    target: { area_id: wohnzimmer }
    data: { brightness_pct: 20 }

alias: Controller-Akku fast leer
triggers:
  - trigger: event.received
    target: { entity_id: event.retrohub_akku_warnung }
    options: { event_type: [akku_niedrig] }
actions:
  - action: notify.notify
    data:
      message: >-
        {{ trigger.to_state.attributes.controller }}:
        nur noch {{ trigger.to_state.attributes.akku }} %</pre></div>
      </section>
      ${formSection("Fernseher einschalten", `Schaltest du einen Controller ein, während die RetroHub-App nicht offen ist, weckt RetroHub den Fire TV über ADB und öffnet die App. Über HDMI-CEC geht der Fernseher mit an. Einmalig am Fire TV: Einstellungen → Mein Fire TV → Info → sieben Mal auf den Namen tippen, dann unter Entwickleroptionen <b>ADB-Debugging</b> einschalten. Beim ersten Test fragt der Fernseher, ob er RetroHub vertraut – <b>Immer erlauben</b> wählen.`,
        `${F.check("wake.enabled", "Fire TV wecken, wenn ein Controller eingeschaltet wird")}
         ${F.text("wake.firetv_host", "Adresse des Fire TV", "Am Fire TV unter Einstellungen → Mein Fire TV → Info → Netzwerk. Am besten in der Fritzbox fest vergeben.")}
         ${F.check("wake.open_app", "RetroHub-App öffnen")}
         <div class="row-actions"><button class="btn small" type="button" id="wakeTest">Jetzt testen</button></div>`,
        async (patch, btn) => { const r = await saveSettings(patch, btn); if (r) refreshIntegrations(); })}`;
    document.getElementById("wakeTest").onclick = async (e) => {
      const r = await run(e.target, () => post("/api/wake/test", {}));
      if (r) { toast(r.message || "Test gesendet."); refreshIntegrations(); }
    };
  }

  async function refreshIntegrations() {
    if (current() !== "smarthome") return;
    const box = document.getElementById("intStatus");
    if (!box) return;
    try { box.innerHTML = integrationStatus(await api("/api/integrations")); } catch (_) { /* nächster Versuch beim nächsten Speichern */ }
  }

  // ------------------------------------------------------------ System
  async function viewSystem() {
    main.innerHTML = `
      ${formSection("Ordner", isWin() ? "Ordner auf diesem PC. Die Vorgabe ist der Spieleordner aus dem Installer." : "Pfade im Container. Die ROMs liegen typischerweise auf dem NAS und werden per Bind-Mount eingebunden.",
        F.text("paths.roms", "ROMs") + F.text("paths.bios", "BIOS") + F.text("paths.saves", "Spielstände") +
        F.text("paths.cores", "RetroArch-Cores") +
        F.text("paths.esde_media", "ES-DE-Medien (optional)", "z. B. der Ordner downloaded_media aus EmuDeck – vorhandene Cover und Screenshots werden übernommen.") +
        F.text("paths.esde_gamelists", "ES-DE-Gamelists (optional)", "Ordner mit &lt;konsole&gt;/gamelist.xml – liefert Namen, Beschreibungen, Genres."))}
      <section class="section"><h2>Protokolle</h2>
        <div class="actions" style="margin-top:0">
          <select id="logSrc" style="width:auto">${["retrohub", "sunshine", "inputd", "sway", "retroarch", "launcher"].filter((s) => s !== "sway" || !isWin()).map((s) => `<option>${s}</option>`).join("")}</select>
          <button class="btn" id="logBtn">Anzeigen</button>
        </div>
        <div class="panel" style="margin-top:.8rem"><pre class="logs" id="logs">–</pre></div>
      </section>
      <section class="section"><h2>Downloads</h2>
        <p class="lead">Fire-TV-App: in der Downloader-App auf dem Fire TV <code>${esc(appAddress())}</code> eingeben.</p>
        <div class="panel" id="dl"><div class="empty-note">Lade …</div></div>
      </section>
      <section class="section"><h2>Passwort</h2>
        <p class="lead">Schützt diese Einstellungen. Vergessen? ${isWin() ? "Im Startmenü „RetroHub-Passwort zurücksetzen“ ausführen." : "Im Container <code>retrohub-passwd</code> ausführen (auf dem Proxmox-Host: <code>pct exec &lt;ID&gt; -- retrohub-passwd</code>)."}</p>
        <form class="panel form" id="pwForm" novalidate>
          <div class="grid2"><label class="field"><span>Bisheriges Passwort</span><input type="password" id="pwOld" autocomplete="current-password"></label><div></div></div>
          <div class="grid2"><label class="field"><span>Neues Passwort</span><input type="password" id="pwNew" autocomplete="new-password" minlength="6"></label>
          <label class="field"><span>Neues Passwort wiederholen</span><input type="password" id="pwNew2" autocomplete="new-password"></label></div>
          <div class="actions"><button class="btn primary" type="submit">Passwort ändern</button></div>
        </form></section>
      <section class="section"><h2>Aktualisieren</h2>
        <p class="lead">${isWin() ? "Im Startmenü „RetroHub aktualisieren“ ausführen. Das lädt den neuesten Installer von GitHub und installiert ihn; deine Spiele und Einstellungen bleiben." : "Im Container <code>retrohub-update</code> ausführen, oder auf dem Proxmox-Host <code>pct exec &lt;ID&gt; -- retrohub-update</code>. Das holt den neuesten Stand von GitHub und lädt App und Firmware neu."}</p></section>
      <section class="section"><h2>Über</h2><p class="lead">RetroHub ${esc(S.info?.version || "")} auf ${esc(S.info?.hostname || "")}.</p></section>`;
    document.getElementById("pwForm").onsubmit = async (e) => {
      e.preventDefault();
      const nw = document.getElementById("pwNew").value;
      if (nw !== document.getElementById("pwNew2").value) { toast("Die neuen Passwörter stimmen nicht überein.", true); return; }
      const r = await run(e.submitter, () => post("/api/auth/password", { current: document.getElementById("pwOld").value, new: nw }), "Passwort geändert. Andere Browser sind abgemeldet.");
      if (r) e.target.reset();
    };
    api("/api/downloads").then((d) => {
      const box = document.getElementById("dl");
      if (!box) return;
      box.innerHTML = d.files.map((f) => `<div class="row"><span class="dot ${f.available ? "ok" : "warn"}"></span>
          <div class="grow"><div class="title">${esc(f.label)}</div><div class="sub">${esc(f.name)}${f.available ? `, ${(f.size / 1048576).toFixed(1)} MB` : ", noch nicht geladen"}</div></div>
          ${f.available ? `<a class="btn small" href="${f.url}">Laden</a>` : ""}</div>`).join("") +
        `<div class="row wrap"><div class="grow"><div class="title">ESP32 im Browser flashen</div><div class="sub">Chrome oder Edge am PC, ESP32 per USB</div></div>
          <a class="btn small" href="${esc(d.flasher)}" target="_blank" rel="noopener">Flash-Seite öffnen</a>
          <a class="btn small" href="${esc(d.releases)}" target="_blank" rel="noopener">GitHub-Release</a></div>`;
    }).catch(() => {});
    const load = async () => {
      const r = await run(null, () => api(`/api/logs?source=${document.getElementById("logSrc").value}&lines=300`));
      if (r) { const pre = document.getElementById("logs"); pre.textContent = r.text || "(leer)"; pre.scrollTop = pre.scrollHeight; }
    };
    document.getElementById("logBtn").onclick = load;
  }

  // ------------------------------------------------------------ Routing
  const VIEWS = { overview: viewOverview, library: viewLibrary, controllers: viewControllers, stream: viewStream, emulation: viewEmulation, smarthome: viewSmartHome, system: viewSystem };
  function current() { return (location.hash || "#overview").slice(1); }
  async function route() {
    const name = VIEWS[current()] ? current() : "overview";
    document.querySelectorAll("#tabs a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === `#${name}`));
    try { await VIEWS[name](); } catch (e) { main.innerHTML = `<div class="panel"><div class="empty-note">${esc(e.message)}</div></div>`; }
  }
  window.addEventListener("hashchange", route);

  function connectWs() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    ws.onmessage = (m) => {
      let ev;
      try { ev = JSON.parse(m.data); } catch (_) { return; }
      if (ev.type === "session") { S.session = ev; renderLive(); renderNow(); }
      else if (ev.type === "controllers") onControllersEvent(ev);
      else if (ev.type === "pairing") { setPairing(ev); if (current() === "controllers" && !S.ctrlOpen) viewControllers(); }
      else if (ev.type === "controller_new") toast(`Neuer Controller gekoppelt: ${ev.name}`);
      else if (ev.type === "error") toast(ev.message, true);
      else if (ev.type === "covers" && current() === "library") pollCovers();
    };
    ws.onclose = () => setTimeout(connectWs, 3000);
  }

  document.getElementById("logout").onclick = async () => {
    await fetch("/api/auth/logout", { method: "POST" });
    location.reload();
  };

  (async () => {
    try {
      await ensureAuth();
      [S.info, S.settings] = await Promise.all([api("/api/info"), api("/api/settings")]);
      S.session = S.info.session;
      renderLive();
      S.controllers = await api("/api/controllers");
    } catch (e) {
      main.innerHTML = `<div class="panel"><div class="empty-note">RetroHub nicht erreichbar: ${esc(e.message)}</div></div>`;
      return;
    }
    connectWs();
    route();
  })();
})();
