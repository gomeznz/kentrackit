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
      b.append(el("b", null, c.name), el("small", null, has ? `has ${has.short}` : "no radio"));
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
    $("sheet-title").textContent = c.name;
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

  // ---- people ---------------------------------------------------------------------------------------
  function renderPeople() {
    const ul = $("people"); ul.replaceChildren();
    for (const c of B.crew) {
      const li = el("li");
      li.appendChild(el("span", null, c.name));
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
