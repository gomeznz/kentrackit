"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const key = new URLSearchParams(location.search).get("key") || "";
  const q = key ? "?key=" + encodeURIComponent(key) : "";
  if (key) document.body.classList.add("board");

  const api = async (path, opts = {}) => {
    const r = await fetch(path + (path.includes("?") ? "" : q), opts);
    const j = await r.json().catch(() => ({}));
    if (r.status === 401 && !key) { location.href = "/login?next=" + encodeURIComponent(location.pathname); throw new Error("Sign in"); }
    if (!r.ok) throw new Error(j.error || `Error ${r.status}`);
    return j;
  };
  const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  let toastTimer;
  const toast = (msg, err) => { const t = $("toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), err ? 6000 : 3000); };
  const hhmm = (t) => new Date(t * 1000).toLocaleTimeString("en-NZ", { hour: "2-digit", minute: "2-digit", hour12: false });
  const when = (t) => {
    if (!t) return "";
    const d = new Date(t * 1000), today = new Date();
    return d.toDateString() === today.toDateString() ? hhmm(t) : d.toLocaleDateString("en-NZ", { weekday: "short", day: "numeric", month: "short" }) + " " + hhmm(t);
  };
  const ago = (t, now) => {
    if (!t) return "not heard yet";
    const s = Math.max(0, now - t);
    return s < 120 ? "heard just now" : s < 3600 ? `heard ${Math.round(s / 60)} min ago` : s < 86400 ? `heard ${Math.round(s / 3600)} h ago` : `heard ${Math.round(s / 86400)} d ago`;
  };

  // ---- faces: the person's photo, or a badge with their initials ----------------------------------
  // "Corey D" -> CD, "Aroha" -> A, "Mary-Anne Te Whiti" -> MW
  const initials = (name) => {
    const w = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!w.length) return "?";
    const first = Array.from(w[0])[0], last = w.length > 1 ? Array.from(w[w.length - 1])[0] : "";
    return (first + last).toUpperCase();
  };
  const BADGES = ["#1f6feb", "#0f766e", "#b45309", "#7c3aed", "#be185d", "#15803d", "#b91c1c", "#0369a1"];
  const badgeColour = (name) => { let h = 0; for (const ch of String(name)) h = (h * 31 + ch.codePointAt(0)) >>> 0; return BADGES[h % BADGES.length]; };
  const photoUrl = (c) => `/api/radios/crew/${c.id}/photo?v=${encodeURIComponent(c.photo)}` + (key ? "&key=" + encodeURIComponent(key) : "");
  function face(c, cls) {
    if (c.photo) {
      const i = el("img", "face " + (cls || ""));
      i.src = photoUrl(c); i.alt = ""; i.loading = "lazy"; i.decoding = "async";
      // a picture that won't load falls back to the initials
      i.onerror = () => i.replaceWith(badge(c, cls));
      return i;
    }
    return badge(c, cls);
  }
  function badge(c, cls) {
    const b = el("span", "face badge " + (cls || ""), initials(c.name));
    b.style.background = badgeColour(c.name);
    b.setAttribute("aria-hidden", "true");
    return b;
  }

  setInterval(() => { $("clock").textContent = new Date().toLocaleTimeString("en-NZ", { hour: "2-digit", minute: "2-digit", hour12: false }); }, 1000);

  let B = null, picking = null, busy = false, editing = false;

  async function load() {
    try { B = await api("/api/radios"); } catch (e) { if (key) { $("names").replaceChildren(el("p", "empty", e.message)); } return; }
    $("site").textContent = B.title || "";
    $("back").hidden = B.board;
    render();
    if (picking) renderSheet();
  }

  function holderOf(crewId) { return B.radios.find((r) => r.holder && r.holder.crew_id === crewId); }

  function render() {
    // names
    const names = $("names"); names.replaceChildren();
    $("no-crew").hidden = B.crew.length > 0;
    for (const c of B.crew) {
      const has = holderOf(c.id);
      const b = el("button", "name" + (has ? " has" : ""));
      b.type = "button";
      const txt = el("span", "who");
      txt.append(el("b", null, c.name), el("small", null, has ? `has ${has.short}` : "no radio"));
      b.append(face(c), txt);
      b.onclick = () => openSheet(c);
      names.appendChild(b);
    }
    // radios
    const box = $("radios"); box.replaceChildren();
    $("no-radios").hidden = B.radios.length > 0;
    const out = B.radios.filter((r) => r.holder).length;
    const off = B.radios.filter((r) => r.status).length;
    $("out-count").textContent = B.radios.length ? `${out} of ${B.radios.length} out` + (off ? `, ${off} unavailable` : "") : "";
    for (const r of B.radios) box.appendChild(radioTile(r, false));
    // people
    $("manage").hidden = !B.can_manage;
    if (B.can_manage) renderPeople();
    $("history").hidden = !B.can_history;
    if (B.can_history) loadHistory();
  }

  function radioTile(r, pick) {
    const t = el(pick ? "button" : "div", "radio" + (r.status ? " oos" : r.holder ? " held" : ""));
    if (pick) t.type = "button";
    t.append(el("span", "num", r.short), el("span", "uid", r.unit + (r.name ? " · " + r.name : "")));
    if (r.status) {
      t.append(el("span", "state", r.status.tag), el("span", "sub", r.status.note || `since ${when(r.status.since)}`));
      if (pick) t.disabled = true;
    } else if (r.holder) {
      t.append(el("span", "state", r.holder.name), el("span", "sub", `${B.labels.assigned} · since ${when(r.holder.since)}`));
      if (!pick) {
        const ret = el("button", "ret", "Return");
        ret.type = "button";
        ret.onclick = () => signIn(r);
        t.appendChild(ret);
      }
    } else {
      t.append(el("span", "state", B.labels.free),
               el("span", "sub", r.power === "off" ? "switched off" : r.power === "on" ? "switched on" : ago(r.last_seen, B.now)));
    }
    if (!pick && B.can_manage) t.appendChild(statusPicker(r));
    return t;
  }

  // administrators and dispatchers: take a radio off the board (out of service...) or put it back
  function statusPicker(r) {
    const sel = el("select", "status");
    sel.title = "Set this radio's status";
    const cur = r.status ? r.status.tag : "";
    const opts = ["", ...B.tags];
    if (cur && !opts.includes(cur)) opts.push(cur);
    for (const o of opts) { const op = el("option", null, o || "Available"); op.value = o; sel.appendChild(op); }
    sel.value = cur;
    sel.onfocus = () => (editing = true);
    sel.onblur = () => (editing = false);
    sel.onchange = async () => {
      const tag = sel.value;
      let note = "";
      if (tag) {
        if (r.holder && !confirm(`${r.short} is signed out to ${r.holder.name}. Mark it ${tag} and return it?`)) { sel.value = cur; return; }
        note = prompt(`Note for ${r.short} (optional), e.g. "battery fault"`, r.status ? r.status.note : "");
        if (note === null) { sel.value = cur; return; }
      }
      try { await post("/api/radios/status", { unit: r.unit, tag, note }); }
      catch (e) { toast(e.message, true); }
      editing = false;
      load();
    };
    return sel;
  }

  // ---- picking a radio ---------------------------------------------------------------------------
  function openSheet(c) {
    picking = c;
    renderSheet();
    $("sheet").hidden = false;
  }
  function closeSheet() { picking = null; $("sheet").hidden = true; }
  $("sheet-x").onclick = closeSheet;
  $("sheet").onclick = (e) => { if (e.target === $("sheet")) closeSheet(); };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });

  function renderSheet() {
    const c = B.crew.find((x) => x.id === picking.id);
    if (!c) return closeSheet();
    $("sheet-title").replaceChildren(face(c, "sm"), document.createTextNode(c.name));
    const mine = holderOf(c.id);
    $("mine").hidden = !mine;
    if (mine) {
      $("mine-text").textContent = `You have ${mine.short} (${mine.unit}) since ${when(mine.holder.since)}.`;
      $("mine-ret").onclick = () => signIn(mine);
    }
    $("sheet-hint").textContent = mine ? "Taking a different radio returns this one." : "Tap the radio you're taking.";
    const pick = $("pick"); pick.replaceChildren();
    for (const r of B.radios) {
      const t = radioTile(r, true);
      if (mine && r.unit === mine.unit) t.classList.add("mine");
      t.onclick = () => signOut(c, r);
      pick.appendChild(t);
    }
  }

  async function signOut(c, r) {
    if (busy) return;
    if (r.status || (r.holder && r.holder.crew_id === c.id)) return;
    if (r.holder && !confirm(`${r.short} is signed out to ${r.holder.name}. Take it over?`)) return;
    busy = true;
    try {
      const res = await post("/api/radios/out", { unit: r.unit, crew_id: c.id });
      closeSheet();
      done(`${c.name} has ${r.short}`, [r.unit, ...(res.notes || [])].join(" · "), false);
      await load();
    } catch (e) { toast(e.message, true); }
    busy = false;
  }

  async function signIn(r) {
    if (busy) return;
    busy = true;
    try {
      await post("/api/radios/in", { unit: r.unit });
      closeSheet();
      done(`${r.short} returned`, `Thanks, ${r.holder.name}`, true);
      await load();
    } catch (e) { toast(e.message, true); }
    busy = false;
  }

  let doneTimer;
  function done(big, small, back) {
    $("done-big").textContent = big; $("done-small").textContent = small;
    $("done").className = "done" + (back ? " back" : "");
    $("done").hidden = false;
    clearTimeout(doneTimer); doneTimer = setTimeout(() => ($("done").hidden = true), 2500);
  }
  $("done").onclick = () => ($("done").hidden = true);

  // ---- photos ---------------------------------------------------------------------------------------
  const CAMERA = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 8h3l1.6-2.4h6.8L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.6"/></svg>';
  const PHOTO_PX = 240;             // shown at 48 px, so sharp on any tablet
  // One file picker for the whole page: the People list is redrawn every few seconds, and a picker
  // that belonged to a redrawn row would lose its answer.
  const picker = el("input"); picker.type = "file"; picker.accept = "image/*"; picker.hidden = true;
  document.body.appendChild(picker);
  let photoFor = null;
  function choosePhoto(c) { photoFor = c; picker.value = ""; editing = true; picker.click(); setTimeout(() => (editing = false), 1500); }
  picker.onchange = async () => {
    const f = picker.files && picker.files[0], c = photoFor;
    if (!f || !c) return;
    try {
      const b64 = await squarePhoto(f);
      await post(`/api/radios/crew/${c.id}/photo`, { image: b64 });
      toast(`Photo saved for ${c.name}`);
      load();
    } catch (e) { toast(e.message || "That picture couldn't be used", true); }
  };
  // Crop the middle square, scale it down, and hand back a small JPEG as base64.
  async function squarePhoto(file) {
    let src;
    try { src = await createImageBitmap(file, { imageOrientation: "from-image" }); }
    catch (e) {
      src = await new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => bad(new Error("That file isn't a picture this browser can open")); i.src = URL.createObjectURL(file); });
    }
    const w = src.width || src.naturalWidth, h = src.height || src.naturalHeight;
    if (!w || !h) throw new Error("That file isn't a picture this browser can open");
    const side = Math.min(w, h), sx = (w - side) / 2, sy = Math.max(0, (h - side) * 0.35);   // faces sit above the middle
    const cv = document.createElement("canvas"); cv.width = cv.height = PHOTO_PX;
    const g = cv.getContext("2d");
    g.fillStyle = "#fff"; g.fillRect(0, 0, PHOTO_PX, PHOTO_PX);
    g.imageSmoothingQuality = "high";
    g.drawImage(src, sx, sy, side, side, 0, 0, PHOTO_PX, PHOTO_PX);
    for (const quality of [0.85, 0.7, 0.5]) {
      const url = cv.toDataURL("image/jpeg", quality);
      const b64 = url.slice(url.indexOf(",") + 1);
      if (b64.length * 0.75 <= 48 * 1024) return b64;
    }
    throw new Error("That picture couldn't be made small enough");
  }

  // ---- people ---------------------------------------------------------------------------------------
  function renderPeople() {
    const ul = $("people"); ul.replaceChildren();
    for (const c of B.crew) {
      const li = el("li");
      li.append(face(c, "sm"), el("span", null, c.name));
      const cam = el("button", "cam"); cam.type = "button";
      cam.innerHTML = CAMERA;
      cam.title = cam.ariaLabel = c.photo ? `Change ${c.name}'s photo` : `Add a photo of ${c.name}`;
      cam.onclick = () => choosePhoto(c);
      li.appendChild(cam);
      if (c.photo) {
        const np = el("button", null, "No photo"); np.type = "button"; np.title = `Remove ${c.name}'s photo`;
        np.onclick = async () => {
          if (!confirm(`Remove ${c.name}'s photo?`)) return;
          try { await api(`/api/radios/crew/${c.id}/photo`, { method: "DELETE" }); load(); } catch (e) { toast(e.message, true); }
        };
        li.appendChild(np);
      }
      const ren = el("button", null, "Rename"); ren.type = "button";
      ren.onclick = async () => {
        const n = prompt("New name", c.name);
        if (!n || n.trim() === c.name) return;
        try { await post(`/api/radios/crew/${c.id}`, { name: n.trim() }); load(); } catch (e) { toast(e.message, true); }
      };
      const rm = el("button", "rm", "Remove"); rm.type = "button";
      rm.onclick = async () => {
        if (!confirm(`Take ${c.name} off the list?` + (holderOf(c.id) ? " Their radio is returned." : ""))) return;
        try { await api(`/api/radios/crew/${c.id}`, { method: "DELETE" }); load(); } catch (e) { toast(e.message, true); }
      };
      li.append(ren, rm);
      ul.appendChild(li);
    }
  }
  $("add").onsubmit = async (e) => {
    e.preventDefault();
    try { await post("/api/radios/crew", { name: $("add-name").value.trim() }); $("add-name").value = ""; load(); }
    catch (err) { toast(err.message, true); }
  };

  // ---- history ---------------------------------------------------------------------------------------
  let lastHistory = 0;
  async function loadHistory() {
    if (Date.now() - lastHistory < 15000) return;
    lastHistory = Date.now();
    const now = Date.now() / 1000;
    const rows = await api(`/api/radios/history?from=${now - 7 * 86400}&to=${now + 60}`).catch(() => []);
    $("csv").href = `/api/radios/history.csv?from=${now - 7 * 86400}&to=${now + 60}`;
    const tb = $("log"); tb.replaceChildren();
    for (const r of rows.slice(0, 200)) {
      const tr = el("tr", r.in_t ? "" : "open");
      const n = el("td", "n", r.short); n.title = r.unit_id;
      tr.append(n, el("td", null, r.name), el("td", null, when(r.out_t)), el("td", null, r.in_t ? when(r.in_t) : "still out"));
      tb.appendChild(tr);
    }
    if (!rows.length) { const tr = el("tr"); const td = el("td", "empty", "Nothing signed out in the last 7 days."); td.colSpan = 4; tr.appendChild(td); tb.appendChild(tr); }
  }

  load();
  setInterval(() => { if (!busy && !editing && !document.hidden) load(); }, 5000);
})();
