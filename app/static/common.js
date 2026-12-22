/* Shared helpers for PhotoFrame pages */
const PF = (() => {
  const isKiosk = ["localhost", "127.0.0.1"].includes(location.hostname);

  function pin() { try { return localStorage.getItem("pf_pin") || ""; } catch (e) { return ""; } }
  function setPin(p) { try { localStorage.setItem("pf_pin", p); } catch (e) {} }

  async function api(path, opts = {}) {
    opts.headers = Object.assign({ "X-PIN": pin() }, opts.headers || {});
    if (opts.json !== undefined) {
      opts.method = opts.method || "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.json);
      delete opts.json;
    }
    const r = await fetch(path, opts);
    if (r.status === 401) {
      const p = prompt("Enter the PhotoFrame PIN");
      if (p !== null) { setPin(p); return api(path, opts); }
      throw new Error("PIN required");
    }
    return r.json();
  }

  /* Rotation is only applied on the Pi's own screen (the kiosk browser). The last
     rotation is remembered so a page comes up already turned, instead of drawing
     sideways first and flipping once the settings arrive. */
  function applyRotation(deg) {
    deg = +deg || 0;
    PF.rotation = isKiosk ? deg : 0;
    if (isKiosk) {
      const h = document.documentElement;
      h.classList.remove("rot90", "rot180", "rot270");
      if (deg) h.classList.add("rot" + deg);
      try { localStorage.setItem("pf_rot", deg); } catch (e) {}
    }
    updateNarrow();
  }

  /* "narrow" = the page is laid out on a narrow screen, counting rotation
     (a landscape screen turned 90 degrees is a tall, narrow page). */
  function updateNarrow() {
    const sideways = PF.rotation === 90 || PF.rotation === 270;
    const w = sideways ? window.innerHeight : window.innerWidth;
    const h = document.documentElement;
    h.classList.toggle("narrow", w <= 860);
    h.classList.toggle("portrait", sideways ? window.innerWidth > window.innerHeight : window.innerHeight > window.innerWidth);
  }
  window.addEventListener("resize", updateNarrow);

  /* Convert a screen-space swipe delta into page-space when rotated. */
  function rotateDelta(dx, dy) {
    switch (PF.rotation) {
      case 90: return [dy, -dx];
      case 180: return [-dx, -dy];
      case 270: return [-dy, dx];
      default: return [dx, dy];
    }
  }

  /* ---------- On-screen keyboard (only on the Pi's touchscreen) ---------- */
  let kb, kbTarget, kbShift = false, kbSym = false;
  const rowsAlpha = [
    ["1","2","3","4","5","6","7","8","9","0"],
    ["q","w","e","r","t","y","u","i","o","p"],
    ["a","s","d","f","g","h","j","k","l","'"],
    ["⇧","z","x","c","v","b","n","m","⌫"],
    ["?123","-","space",".","Done"]];
  const rowsSym = [
    ["1","2","3","4","5","6","7","8","9","0"],
    ["!","@","#","$","%","^","&","*","(",")"],
    ["_","=","+","[","]","{","}",";",":","\""],
    ["/","\\","|","<",">",",","~","`","⌫"],
    ["abc","-","space",".","Done"]];

  function buildKb() {
    kb = document.createElement("div");
    kb.className = "osk";
    document.body.appendChild(kb);
    kb.addEventListener("pointerdown", e => e.preventDefault());
    renderKb();
  }
  function renderKb() {
    const rows = kbSym ? rowsSym : rowsAlpha;
    kb.innerHTML = rows.map(r => `<div class="osk-row">${r.map(k => {
      let label = k;
      if (!kbSym && kbShift && k.length === 1) label = k.toUpperCase();
      const wide = ["space"].includes(k) ? " osk-space" : (["⇧","⌫","?123","abc","Done"].includes(k) ? " osk-wide" : "");
      const on = (k === "⇧" && kbShift) ? " on" : "";
      return `<button type="button" class="osk-key${wide}${on}" data-k="${k.replace(/"/g, "&quot;")}">${label === "space" ? "" : label}</button>`;
    }).join("")}</div>`).join("");
    kb.querySelectorAll(".osk-key").forEach(b => b.addEventListener("click", () => press(b.dataset.k)));
  }
  function press(k) {
    if (!kbTarget) return;
    const t = kbTarget;
    if (k === "Done") return hideKb();
    if (k === "⇧") { kbShift = !kbShift; return renderKb(); }
    if (k === "?123") { kbSym = true; return renderKb(); }
    if (k === "abc") { kbSym = false; return renderKb(); }
    const s = t.selectionStart ?? t.value.length, e = t.selectionEnd ?? t.value.length;
    let ins = k === "space" ? " " : k;
    if (k === "⌫") {
      if (s === e && s > 0) { t.value = t.value.slice(0, s - 1) + t.value.slice(e); t.setSelectionRange(s - 1, s - 1); }
      else { t.value = t.value.slice(0, s) + t.value.slice(e); t.setSelectionRange(s, s); }
    } else {
      if (!kbSym && kbShift) { ins = ins.toUpperCase(); kbShift = false; renderKb(); }
      t.value = t.value.slice(0, s) + ins + t.value.slice(e);
      t.setSelectionRange(s + ins.length, s + ins.length);
    }
    t.dispatchEvent(new Event("input", { bubbles: true }));
  }
  function showKb(input) {
    if (!kb) buildKb();
    kbTarget = input;
    kb.classList.add("show");
    document.body.classList.add("osk-open");
    setTimeout(() => input.scrollIntoView({ block: "center", behavior: "smooth" }), 50);
  }
  function hideKb() {
    if (kb) kb.classList.remove("show");
    document.body.classList.remove("osk-open");
    if (kbTarget) kbTarget.blur();
    kbTarget = null;
  }
  function enableKeyboard() {
    if (!isKiosk) return;
    document.addEventListener("focusin", e => {
      const t = e.target;
      if (t.matches && t.matches("input[type=text],input[type=password],input:not([type]),input[type=search]")) showKb(t);
    });
    /* Close the keyboard only after a tap has finished (on click, not on
       pointerdown). Closing it on pointerdown moved the page under the finger,
       so the button that was tapped never got the click. Taps on buttons in the
       same dialog as the text box keep the keyboard up; if the tap closed the
       dialog, the keyboard goes with it. */
    /* Opening the keyboard can move the text box out from under the finger, so the tap
       that opened it ends somewhere else. That tap mustn't close it again. */
    let onInput = false;
    document.addEventListener("pointerdown", e => { onInput = !!(e.target.closest && e.target.closest("input")); }, true);
    document.addEventListener("click", e => {
      if (!kb || !kb.classList.contains("show") || onInput) return;
      const t = e.target;
      if (kb.contains(t) || (t.closest && t.closest("input, label, select, textarea"))) return;
      setTimeout(() => {
        if (!kbTarget) return;
        const gone = !kbTarget.isConnected || !kbTarget.offsetParent;
        const box = t.closest && t.closest(".dialog");
        if (gone || !(box && box.contains(kbTarget))) hideKb();
      }, 0);
    });
  }

  function qr(data) { return "/api/qr?data=" + encodeURIComponent(data); }
  function wifiQr(ssid, pw) {
    const esc = s => s.replace(/([\\;,:"])/g, "\\$1");
    return qr(pw ? `WIFI:T:WPA;S:${esc(ssid)};P:${esc(pw)};;` : `WIFI:T:nopass;S:${esc(ssid)};;`);
  }

  /* Live updates: calls cb({photos, settings}, previous) whenever photos or settings
     change anywhere (the frame, a phone, another computer). Uses a long poll, so the
     server answers the moment something changes and otherwise stays quiet. */
  function watch(cb) {
    let v = null;
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    (async () => {
      for (;;) {
        try {
          const q = v ? `photos=${v.photos}&settings=${v.settings}&wait=25` : "wait=0";
          const r = await fetch("/api/changes?" + q, { cache: "no-store" });
          if (!r.ok) throw new Error(r.status);
          const j = await r.json();
          if (v && (j.photos !== v.photos || j.settings !== v.settings)) { try { cb(j, v); } catch (e) { console.error(e); } }
          v = j;
          await sleep(250);
        } catch (e) { await sleep(3000); }  // offline or restarting: try again soon
      }
    })();
  }

  return { isKiosk, api, watch, pin, setPin, applyRotation, rotateDelta, enableKeyboard, hideKb, qr, wifiQr, rotation: 0 };
})();

/* Turn the page right away with the last known rotation (kiosk only). */
(() => {
  let deg = 0;
  if (PF.isKiosk) { try { deg = +localStorage.getItem("pf_rot") || 0; } catch (e) {} }
  PF.applyRotation(deg);
})();
