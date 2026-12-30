// Stations near home. OpenStreetMap has no prices: the links go to pages that do,
// and you can log what you paid.
const content = document.getElementById("content");

function lastSeen(s) {
  return s.last_seen ? `You logged $${s.last_seen.price} on ${day(s.last_seen.date)}` : "";
}

function priceForm(s, seen, toggle) {
  const id = `price-${s.id.replace("/", "-")}`;
  const label = el("label", { textContent: "Price you paid, per gallon $" });
  label.htmlFor = id;
  const input = el("input", { id, name: "price", inputMode: "decimal", autocomplete: "off", placeholder: "3.199" });
  const error = el("p", { className: "form-error" });
  error.setAttribute("role", "alert");
  const form = el("form", { className: "notes", noValidate: true, hidden: true }, label, input, error,
    el("div", { className: "actions" }, el("button", { className: "primary", textContent: "Save price" })));
  onSubmit(form, async () => {
    try {
      s.last_seen = (await api("/api/station-prices", { method: "POST", body: { station: s.id, price: input.value } })).last_seen;
    } catch (err) {
      throw new Error(err.message);  // every station has a price field, so show it in this form
    }
    seen.textContent = lastSeen(s);
    form.reset();
    form.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
  });
  toggle.onclick = () => {
    form.hidden = !form.hidden;
    toggle.setAttribute("aria-expanded", String(!form.hidden));
    if (!form.hidden) input.focus();
  };
  return form;
}

function stationCard(s) {
  const seen = el("p", { className: "muted small", textContent: lastSeen(s) });
  const toggle = el("button", { type: "button", textContent: "Log what you paid (optional)", className: "quiet" });
  toggle.setAttribute("aria-expanded", "false");
  const about = [s.brand !== s.name && s.brand, s.address].filter(Boolean).join(" · ");
  const link = (text, href) => el("a", { className: "button", href, target: "_blank", rel: "noopener", textContent: text });
  return el("section", { className: "card station" },
    el("div", { className: "between" }, el("h2", { textContent: s.name }), el("span", { className: "tag", textContent: `${s.miles} mi` })),
    ...(about ? [el("p", { className: "muted small", textContent: about })] : []), seen,
    el("div", { className: "actions" }, link("Price on Google Maps", s.links.google), link("Price on GasBuddy", s.links.gasbuddy)), toggle,
    priceForm(s, seen, toggle));
}

function render(data) {
  const parts = [];
  const at = data.fetched_at && new Date(data.fetched_at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  document.getElementById("updated").textContent = data.stations ? `${data.stations.length} within ${data.within} miles` : "";
  if (data.average) {
    parts.push(el("section", { className: "card" }, el("p", {}, "Area average: ", el("strong", { textContent: money(data.average.price) }),
      ` (EIA, week of ${day(data.average.week)})`),
      el("p", { className: "muted small", textContent: "New shifts use this automatically. For one station's price today, tap a link on its card." })));
  }
  if (!data.home_set) {
    parts.push(el("section", { className: "card" }, el("h2", { textContent: "Set your home location" }),
      el("p", { className: "muted notes", textContent: "Stations are listed around a point you choose. It's saved on your Mac, and sent to OpenStreetMap to find stations." }),
      el("div", { className: "actions" }, el("a", { className: "button", href: "/settings", textContent: "Open Settings" }))));
  } else if (data.error) {
    parts.push(el("p", { className: "nag", textContent: data.stations ? `${data.error} Showing the list saved ${at}.`
      : `${data.error} Try again in a few minutes.` }));
  } else if (!data.stations.length) {
    parts.push(el("p", { className: "muted", textContent: "OpenStreetMap has no stations here. Check your home location in Settings." }));
  }
  if (data.stations) parts.push(el("div", { className: "grid shifts" }, ...data.stations.map(stationCard)));
  content.className = "grid";
  content.replaceChildren(...parts);
}

async function load() {
  if (content.querySelector("form:not([hidden])")) return;  // back from Maps, halfway through logging a price
  try {
    const data = await api("/api/stations");
    if (!content.querySelector("form:not([hidden])")) render(data);
  } catch (err) {
    content.replaceChildren(el("p", { className: "form-error", textContent: err.message }));
  }
}
keepFresh(load);
