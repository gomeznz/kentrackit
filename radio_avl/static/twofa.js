"use strict";
/* Two-factor sign-in setup, shared by My account and the hub's admin page.
   KT2FA.mount(element, "/api/2fa") draws the card's contents and keeps them up to date. */
window.KT2FA = {
  mount(box, base, onChange) {
    const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
    const call = async (path, body) => {
      const r = await fetch(base + path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || `Error ${r.status}`);
      return j;
    };
    const msg = el("p", "err"); msg.hidden = true;
    const fail = (e) => { msg.textContent = e.message; msg.hidden = false; };
    const button = (text, cls, fn) => { const b = el("button", cls, text); b.type = "button"; b.onclick = async () => { msg.hidden = true; b.disabled = true; try { await fn(); } catch (e) { fail(e); } b.disabled = false; }; return b; };
    const password = () => { const i = el("input"); i.type = "password"; i.autocomplete = "current-password"; i.placeholder = "Your password"; return i; };

    function codes(list, title) {
      box.replaceChildren(el("h3", null, title),
        el("p", "help", "Each code works once, in place of the code from your app, if you lose your phone. Keep them somewhere safe: they're only shown now."));
      const pre = el("pre", "backup-codes", list.join("\n"));
      const acts = el("div", "actions");
      acts.append(button("Copy", null, async () => { await navigator.clipboard.writeText(list.join("\n")); }),
                  button("I've saved them", "primary-btn", async () => { await draw(); if (onChange) onChange(); }));
      box.append(pre, acts);
    }

    async function draw() {
      const st = await call("");
      box.replaceChildren();
      if (st.on) {
        box.append(el("p", "help", `Two-factor sign-in is on. Signing in asks for a code from your authenticator app. ` +
                                   `${st.backup_left} backup code${st.backup_left === 1 ? "" : "s"} left.`));
        const pw = password();
        const acts = el("div", "actions");
        acts.append(button("New backup codes", null, async () => { const r = await call("/backup-codes", { password: pw.value }); codes(r.backup_codes, "Your new backup codes"); }));
        const required = st.policy === "all" || st.must;
        if (!required) acts.append(button("Turn off", "danger", async () => {
          if (!confirm("Turn off two-factor sign-in? Your password alone will then sign you in.")) return;
          await call("/off", { password: pw.value }); await draw(); if (onChange) onChange();
        }));
        const lab = el("label", null, "To change it, enter your password "); lab.appendChild(pw);
        box.append(lab, acts, msg);
        return;
      }
      box.append(el("p", "help", st.must
        ? "Your administrator requires two-factor sign-in. Set it up now to carry on."
        : "Add a second step to signing in: a 6-digit code from an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, 1Password and others)."));
      const pw = password();
      const lab = el("label", null, "Your password "); lab.appendChild(pw);
      const acts = el("div", "actions");
      acts.append(button("Set up two-factor sign-in", "primary-btn", async () => { const r = await call("/start", { password: pw.value }); setup(r); }));
      box.append(lab, acts, msg);
    }

    function setup(r) {
      box.replaceChildren(el("h3", null, "1. Scan this with your authenticator app"));
      const qr = qrcode(0, "M"); qr.addData(r.uri); qr.make();
      const img = el("div", "qr"); img.innerHTML = qr.createSvgTag({ cellSize: 5, margin: 3, scalable: false });
      const manual = el("p", "help", "Can't scan? Enter this key in the app by hand: ");
      manual.appendChild(el("code", null, r.secret.replace(/(.{4})/g, "$1 ").trim()));
      const code = el("input"); code.inputMode = "numeric"; code.autocomplete = "one-time-code"; code.maxLength = 7; code.placeholder = "123456"; code.className = "code-input";
      const lab = el("label", null, "2. Enter the 6-digit code it shows "); lab.appendChild(code);
      const acts = el("div", "actions");
      acts.append(button("Cancel", null, draw),
                  button("Turn on", "primary-btn", async () => { const c = await call("/confirm", { code: code.value }); codes(c.backup_codes, "3. Save your backup codes"); }));
      box.append(img, manual, lab, acts, msg);
      code.focus();
    }

    draw().catch(fail);
  },
};
