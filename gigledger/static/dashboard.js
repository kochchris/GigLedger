const content = document.getElementById("content");

function ring(percent) {
  const share = Math.min(percent, 100);
  const node = svg("svg", { class: percent >= 100 ? "ring met" : "ring", viewBox: "0 0 120 120", role: "img", "aria-label": `${percent}% of the weekly target` },
    svg("circle", { class: "rest", cx: 60, cy: 60, r: 52 }));
  if (share > 0) node.append(svg("circle", { class: "done", cx: 60, cy: 60, r: 52, pathLength: 100, "stroke-dasharray": `${share} 100`, transform: "rotate(-90 60 60)" }));
  const label = svg("text", { x: 60, y: 69 });
  label.textContent = `${percent}%`;
  node.append(label);
  return node;
}

// "Behind pace: need $215/day Sat–Sun."
function paceLine(p) {
  if (p.state === "hit") return el("p", { className: "pace good", textContent: "Target hit" });
  const name = (iso) => new Date(...iso.split("-").map((n, i) => n - (i === 1))).toLocaleDateString("en-US", { weekday: "short" });
  const [first, last] = [p.days[0], p.days.at(-1)];
  const amount = Number(p.per_day).toLocaleString("en-US");
  const need = p.days.length > 1 ? `$${amount}/day ${name(first)}–${name(last)}` : `$${amount} ${name(first)}`;
  const [label, color] = { behind: ["Behind pace", "ok"], on: ["On pace", "good"], ahead: ["Ahead of pace", "good"] }[p.state];
  return el("p", { className: "pace" }, el("strong", { className: color, textContent: label }), ` — need ${need}.`);
}

function heroCard(w) {
  const left = Number(w.target_left);
  const card = el("section", { className: "card hero" }, ring(Number(w.percent)),
    el("div", { className: "figure" }, el("p", { className: "muted", textContent: "Gross" }),
      el("p", { className: "big", textContent: money(w.combined.gross) }),
      left > 0 ? el("p", { textContent: `${money(w.target_left)} to go of ${money(w.target)}` })
        : el("p", { textContent: `Target: ${money(w.target)}` })), paceLine(w.pace));
  if (w.push_week) card.querySelector(".figure").append(el("p", { className: "tags" }, el("span", { className: "tag", textContent: "Push week" })));
  return card;
}

function stat(name, label, value, band) {
  const card = el("div", { className: "card stat" }, el("p", { className: "label" }, icon(name), label), el("p", { className: `value ${band ?? ""}`, textContent: value }));
  if (band) card.append(el("p", { className: `small ${band}`, textContent: BANDS[band] }));
  return card;
}

// Shifts keep the gas price they were logged with, so EIA's is named as the
// source only when it was used for the whole week.
function gasLabel(auto) {
  if (!auto) return "Gas (est.)";
  return `Gas (est.) · ${auto.whole_week ? "" : "New shifts: "}EIA avg ${money(auto.price)}`;
}

function taxCard(w) {
  const owed = Number(w.combined.tax);
  const moved = w.tax_moved === null ? null : Number(w.tax_moved);
  const diff = Math.round((owed - (moved ?? 0)) * 100) / 100;
  const error = el("p", { className: "form-error" });
  error.setAttribute("role", "alert");
  const actions = el("div", { className: "actions" });
  const button = (text, className, isMoved) => {
    const b = el("button", { type: "button", textContent: text, className });
    b.onclick = async () => {
      b.disabled = true;
      try {
        render(await api("/api/tax-moved", { method: "PUT", body: { week_start: w.start, moved: isMoved, owed: w.combined.tax } }));
      } catch (err) {
        await load();
        content.querySelector(".form-error")?.replaceChildren(err.message);
      }
    };
    actions.append(b);
  };
  if (diff > 0) button(`Mark ${money(diff)} moved`, "primary", true);
  if (moved !== null) button("Undo", "", false);
  const allTime = Number(w.tax_left_all_time) > 0
    ? [el("p", { className: "nag", textContent: `Tax still to move (all time): ${money(w.tax_left_all_time)}` })] : [];
  return el("section", { className: "card" },
    el("div", { className: "between" }, el("h2", { textContent: "Tax set-aside" }), icon("tax")),
    facts(["Owed", money(w.combined.tax)], ["Moved", moved === null ? "Not yet" : money(w.tax_moved)],
      diff < 0 ? ["Extra moved", money(-diff)] : ["Still to move", money(diff)]),
    ...allTime, actions, error, el("p", { className: "muted small notes", textContent: "20% of gross after estimated gas" }));
}

function shiftLine(title, s) {
  return el("section", { className: "card" }, el("div", { className: "between" }, el("h2", { textContent: title }), hourlyTag(s)),
    el("p", { className: "muted notes", textContent: `${when(s)} · ${money(s.gross)}` }));
}

function recentCard(shifts) {
  return el("section", { className: "card wide-only" },
    el("div", { className: "between" }, el("h2", { textContent: "Recent shifts" }), el("a", { href: "/shifts?week=all", textContent: "See all" })),
    el("div", { className: "recent" }, ...shifts.map((s) => el("a", { href: `/edit?id=${s.id}` },
      el("span", { textContent: when(s) }), el("span", { className: "muted", textContent: `${s.hours} h · ${s.miles} mi` }),
      el("strong", { textContent: money(s.gross) }), hourlyTag(s)))));
}

function render(w) {
  const c = w.combined;
  document.getElementById("range").textContent = `${day(w.start)} – ${day(w.end)}`;
  const rows = [el("div", { className: "grid top" }, heroCard(w), taxCard(w))];
  if (c.count) {
    rows.push(el("div", { className: "stat-row" },
      stat("rate", "$/hour", money(c.per_hour), c.band), stat("net", "Net after gas", money(c.net)), stat("hours", "Hours", c.hours),
      stat("miles", "Miles", c.miles), stat("rate", "$/mile", money(c.per_mile)), stat("gas", gasLabel(w.gas_auto), money(c.gas))));
  } else {
    rows.push(emptyState("No shifts yet this week", "Add your first to see your $/hour, gas and tax."));
  }
  if (w.best_and_worst) {
    rows.push(el("div", { className: "grid two" }, shiftLine("Best shift", w.best_and_worst[0]), shiftLine("Worst shift", w.best_and_worst[1])));
  }
  if (w.recent.length) rows.push(recentCard(w.recent));
  content.className = "grid";
  content.replaceChildren(...rows);
}

async function load() {
  try {
    render(await api("/api/week"));
  } catch (err) {
    content.replaceChildren(el("p", { className: "form-error", textContent: err.message }));
  }
}
keepFresh(load);
