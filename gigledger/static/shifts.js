const content = document.getElementById("content");
const filters = [...document.querySelectorAll("[data-week]")];
const asked = new URLSearchParams(location.search).get("week");
let week = filters.some((b) => b.dataset.week === asked) ? asked : "this";
let latest = 0;

function card(s) {
  const error = el("p", { className: "form-error" });
  error.setAttribute("role", "alert");
  const remove = el("button", { type: "button", className: "danger", textContent: "Delete" });
  remove.setAttribute("aria-label", `Delete shift ${s.id}`);
  remove.onclick = async () => {
    if (!confirm(`Delete this shift?\n\n${when(s)}, ${money(s.gross)}\n\nThis can't be undone.`)) return;
    remove.disabled = true;
    try {
      await api(`/api/shifts/${s.id}`, { method: "DELETE" });
      await load();
    } catch (err) {
      error.textContent = err.message;
      remove.disabled = false;
    }
  };
  const edit = el("a", { className: "button", href: `/edit?id=${s.id}`, textContent: "Edit" });
  edit.setAttribute("aria-label", `Edit shift ${s.id}`);
  const node = el("section", { className: "card shift" },
    el("div", { className: "between" }, el("h2", { textContent: day(s.date) }), hourlyTag(s)),
    el("p", { className: "muted small", textContent: `${span(s)} · #${s.id}` }),
    el("p", { className: "gross", textContent: money(s.gross) }),
    facts(["Net after gas", money(s.net)], ["Gas (est.)", money(s.gas)], ["Tax", money(s.tax)],
      ["Hours", s.hours], ["Miles", s.miles], ["$/mile", money(s.per_mile)], ...(Number(s.tolls) ? [["Tolls, parking", money(s.tolls)]] : [])), trueFacts(s));
  if (s.apps_used.length) node.append(el("p", { className: "tags" }, ...s.apps_used.map((a) => el("span", { className: "tag", textContent: APP_NAMES[a] }))));
  if (s.notes) node.append(el("p", { className: "notes", textContent: s.notes }));
  node.append(el("div", { className: "actions" }, edit, remove), error);
  return node;
}

const EMPTY = { this: ["No shifts yet this week", "Add your first."], last: ["No shifts last week", "Nothing was logged."],
  all: ["No shifts yet", "Add your first to get started."] };

async function load() {
  const request = ++latest;  // a slow answer must not replace a newer one
  filters.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.week === week)));
  try {
    const { shifts } = await api(`/api/shifts?week=${week}`);
    if (request !== latest) return;
    content.className = shifts.length ? "grid shifts" : "";
    content.replaceChildren(...(shifts.length ? shifts.map(card) : [emptyState(...EMPTY[week])]));
  } catch (err) {
    if (request === latest) content.replaceChildren(el("p", { className: "form-error", textContent: err.message }));
  }
}

for (const b of filters) b.onclick = () => { week = b.dataset.week; load(); };
keepFresh(load);
