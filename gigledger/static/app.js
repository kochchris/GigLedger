// Shared helpers. Build the page with text only: notes must never be read as HTML.

const APP_NAMES = { doordash: "DoorDash", grubhub: "Grubhub", uber: "Uber" };
const BANDS = { good: "Good", ok: "OK", low: "Low" };  // $/hour: above $20, $15 to $20, below $15

// 24x24 stroke paths
const ICONS = {
  week: "M4 11 12 4l8 7M6 10v10h12V10",
  shifts: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
  add: "M12 5v14M5 12h14",
  charts: "M4 20h16M7 16v-5M12 16V6M17 16v-8",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5",
  net: "M3 7h18v11H3ZM12 15a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
  hours: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 7v5l3 2",
  miles: "M6 20 9 4M18 20 15 4M12 5v2M12 11v2M12 17v2",
  rate: "M4 17l5-5 4 3 7-8M15 7h5v5",
  gas: "M5 20V5h8v15M4 20h10M5 11h8M13 9h3l2 2v6a1.5 1.5 0 0 0 3 0V9l-3-3",
  tax: "M4 10 12 4l8 6M6 10v8M10 10v8M14 10v8M18 10v8M4 20h16",
};
const NAV = [["/", "Week", "week"], ["/shifts", "Shifts", "shifts"], ["/add", "Add shift", "add"],
  ["/charts", "Charts", "charts"], ["/settings", "Settings", "settings"]];

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

function icon(name) {
  return svg("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: ICONS[name] }));
}

async function api(path, { method = "GET", body } = {}) {
  const opts = { method, signal: AbortSignal.timeout(20000) };  // a sleeping Mac never answers
  if (body !== undefined) {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts).catch(() => {
    throw new Error("Can't reach GigLedger. Is your Mac awake, and GigLedger running?"
      + (method === "GET" ? "" : " Check whether this went through before trying again."));
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || `Something went wrong (HTTP ${res.status}).`), { field: data.field });
  return data;
}

// The server sends exact amounts as text, like "1234.50".
function money(text) {
  if (text === null) return "n/a";
  return Number(text).toLocaleString("en-US", { style: "currency", currency: "USD" });
}

// A dollar figure with quiet cents that counts up the first time it's shown.
const counted = new Set();
const calm = matchMedia("(prefers-reduced-motion: reduce)");

function countUp(text, key) {
  const digits = el("span", { ariaHidden: "true" });
  const draw = (t) => digits.replaceChildren(t.slice(0, -3), el("small", { textContent: t.slice(-3) }));
  const final = money(text);
  draw(final);  // the real number is there from the start, so nothing depends on the animation
  if (!calm.matches && !counted.has(key)) {
    const start = performance.now(), length = 750, value = Number(text);
    const step = (now) => {
      const t = Math.min(1, Math.max(0, now - start) / length);
      draw(t < 1 ? money(value * (1 - (1 - t) ** 3)) : final);
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  counted.add(key);
  // Screen readers get the final number once, never the counting.
  return [el("span", { className: "sr-only", textContent: final }), digits];
}

function day(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

function time(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")}${h < 12 ? "am" : "pm"}`;
}

const span = (s) => `${time(s.start_time)}–${time(s.end_time)}${s.ends_next_day ? " (+1)" : ""}`;
const when = (s) => `${day(s.date)} ${span(s)}`;

function facts(...pairs) {
  return el("dl", { className: "facts" }, ...pairs.map(([name, value]) =>
    el("div", {}, el("dt", { textContent: name }), el("dd", { textContent: value }))));
}

// "$25.80/hour · Good", in the band's color. The word means color is never the only cue.
function hourlyTag(s) {
  return el("span", { className: `tag ${s.band ?? ""}`, textContent: s.band ? `${money(s.per_hour)}/hour · ${BANDS[s.band]}` : "n/a" });
}

// "True $18.20/hour": after the whole cost of the car, in the same bands.
function trueFacts(s) {
  const rate = el("dd", { className: s.true_band ?? "", textContent: s.true_band ? `${money(s.true_per_hour)} · ${BANDS[s.true_band]}` : "n/a" });
  return el("dl", { className: "facts true" }, el("div", {}, el("dt", { textContent: "True net" }), el("dd", { textContent: money(s.true_net) })),
    el("div", {}, el("dt", { textContent: "True $/hour" }), rate), el("div", {}, el("dt", { textContent: "Vehicle cost" }), el("dd", { textContent: money(s.vehicle_cost) })));
}

function emptyState(title, text, name = "shifts") {
  return el("section", { className: "card empty" }, icon(name), el("h2", { textContent: title }), el("p", { className: "muted", textContent: text }),
    el("a", { className: "button primary", href: "/add" }, icon("add"), "Add shift"));
}

// Submit a form as JSON, showing any error beside its field.
function onSubmit(form, send) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button.primary");
    if (button.disabled) return;
    form.querySelectorAll(".field-error, .form-error").forEach((p) => { p.textContent = ""; });
    form.querySelectorAll("[aria-invalid]").forEach((i) => i.removeAttribute("aria-invalid"));
    button.disabled = true;
    try {
      await send(new FormData(form));
    } catch (err) {
      const input = err.field && form.elements[err.field];
      if (input) {
        document.getElementById(`${err.field}-error`).textContent = err.message;
        if (input instanceof HTMLElement) {  // not a group of checkboxes
          input.setAttribute("aria-invalid", "true");
          input.focus();
        }
      } else {
        form.querySelector(".form-error").textContent = err.message;
      }
    } finally {
      button.disabled = false;
    }
  });
}

// For forms with a switch: nothing is saved until the button is pressed, and the line
// beside it says whether what you see is saved. now() describes the form as it stands.
function trackSaved(form, now) {
  const button = form.querySelector("button.primary"), state = form.querySelector(".save-state");
  let saved = now();
  const say = (text, kind = "") => { state.textContent = text; state.className = `save-state small ${kind}`; };
  const check = () => {
    const dirty = now() !== saved;
    button.disabled = !dirty;
    say(dirty ? "Not saved yet" : "", dirty ? "ok" : "");
  };
  form.addEventListener("input", check);
  form.addEventListener("change", check);
  // onSubmit turns the button back on when it's done, so settle after that.
  return { check, done(text) { saved = now(); setTimeout(() => { check(); if (now() === saved) say(`✓ ${text}`, "good"); }); }, reset() { saved = now(); check(); } };
}

// Record money moved for tax. Starts at what's still to move; any part of it is fine.
function paymentForm(left, today, done) {
  const field = (name, label, props) => el("div", { className: "field" }, el("label", { htmlFor: name, textContent: label }),
    el("input", { id: name, name, autocomplete: "off", ...props }), el("p", { className: "field-error", id: `${name}-error` }));
  const button = el("button", { className: "primary wide", textContent: "Mark moved" });
  const error = el("p", { className: "form-error wide" });
  error.setAttribute("role", "alert");
  const note = field("note", "Note (optional)", {});
  note.classList.add("wide");
  const form = el("form", { className: "fields payment", noValidate: true }, field("amount", "Moved $", { inputMode: "decimal", value: Number(left) > 0 ? left : "" }),
    field("date", "Date", { type: "date", value: today, max: today }), note, error, button);
  form.addEventListener("input", () => { form.dataset.typing = "true"; });
  onSubmit(form, async (data) => {
    await api("/api/tax-payments", { method: "POST", body: Object.fromEntries(data) });
    await done();
  });
  return form;
}

// Load now, and again whenever the page comes back into view: phones keep tabs open for days.
function keepFresh(load) {
  load();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
}

document.addEventListener("DOMContentLoaded", () => {
  const nav = el("nav", {}, el("span", { className: "brand", textContent: "GigLedger" }), ...NAV.map(([href, label, name]) => {
    const link = el("a", { href, className: name === "add" ? "add" : "" }, icon(name), label);
    if (location.pathname === href) link.setAttribute("aria-current", "page");
    return link;
  }));
  document.body.prepend(nav);
});
