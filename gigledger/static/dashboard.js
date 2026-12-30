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

function paceLine(p) {
  if (p.state === "hit") return el("p", { className: "pace good", textContent: "Target hit" });
  const by = money(String(Math.abs(p.difference)));
  const name = (iso) => new Date(...iso.split("-").map((n, i) => n - (i === 1))).toLocaleDateString("en-US", { weekday: "short" });
  const [first, last] = [p.days[0], p.days.at(-1)];
  const amount = Number(p.per_day).toLocaleString("en-US");
  const need = p.days.length > 1 ? `$${amount}/day ${name(first)}–${name(last)}` : `$${amount} ${name(first)}`;
  const [label, color] = { behind: ["Behind pace", "ok"], on: ["On pace", "good"], ahead: ["Ahead of pace", "good"] }[p.state];
  const standing = { behind: `${by} short of the ${money(p.expected)} expected by tonight`, on: Number(p.difference) ? `${by} more today keeps you there` : "right on today's share",
    ahead: `${by} over the ${money(p.expected)} expected by tonight` }[p.state];
  const hours = p.hours === null ? "" : `, about ${p.hours} h at your 4-week average of ${money(p.recent_per_hour)}/hour`;
  return el("div", { className: "pace" }, el("p", {}, el("strong", { className: color, textContent: label }), `: ${standing}.`),
    el("p", { className: "muted small", textContent: `Need ${need}${hours}.` }));
}

function heroCard(w) {
  const left = Number(w.target_left);
  const card = el("section", { className: "card hero" }, ring(Number(w.percent)),
    el("div", { className: "figure" }, el("p", { className: "muted", textContent: "Gross" }),
      el("p", { className: "big", textContent: money(w.combined.gross) }),
      left > 0 ? el("p", { textContent: `${money(w.target_left)} to go of ${money(w.target)}` })
        : el("p", { textContent: `Target: ${money(w.target)}` })), paceLine(w.pace));
  if (w.push_week) card.querySelector(".figure").append(el("p", { className: "tags" }, el("span", { className: "tag", textContent: w.push_week_ends ? `Push week ends ${day(w.push_week_ends)}` : "Push week" })));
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

// Two numbers: this week's share, and everything not moved yet. The second is
// red once some of it is from an earlier week, amber until it's 0.
function taxCard(w) {
  const left = Number(w.tax_left);
  const figure = (name, value, color) => el("div", {}, el("p", { className: "muted small", textContent: name }), el("p", { className: `amount ${color}`, textContent: value }));
  const parts = [el("div", { className: "between" }, el("h2", { textContent: "Tax set-aside" }), icon("tax")),
    el("div", { className: "pair" }, figure("This week", money(w.combined.tax), ""),
      figure("Still to move, all time", money(String(Math.max(left, 0))), left <= 0 ? "good" : w.tax_overdue ? "low" : "ok"))];
  if (left > 0) parts.push(el("p", { className: "small notes muted", textContent: w.tax_overdue ? "Some of this is from earlier weeks." : "All of this is from this week." }), paymentForm(w.tax_left, w.today, load));
  else parts.push(el("p", { className: "small notes good", textContent: left < 0 ? `All moved, plus ${money(String(-left))} extra` : "All moved" }));
  parts.push(el("p", { className: "muted small notes" }, "20% of gross after estimated gas: a rule of thumb, not tax advice. ", el("a", { href: "/tax", textContent: "Quarter, year and payments" })));
  return el("section", { className: "card" }, ...parts);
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
      stat("rate", "$/hour", money(c.per_hour), c.band), stat("rate", "True $/hour", money(c.true_per_hour), c.true_band),
      stat("net", "Net after gas (cash)", money(c.net)), stat("net", "Net after vehicle cost (true)", money(c.true_net)), stat("hours", "Hours", c.hours),
      stat("miles", "Miles", c.miles), stat("rate", "$/mile", money(c.per_mile)), stat("gas", gasLabel(w.gas_auto), money(c.gas))),
      el("p", { className: "muted small", textContent: `Cash takes off estimated gas only. True takes off the whole cost of the car, gas included: ${w.vehicle_rate}¢ a mile${w.vehicle_rate_is_irs ? ", the IRS rate" : ""}. The tax set-aside uses cash.` }));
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
// Coming back from your bank app mustn't clear a half-typed payment.
keepFresh(() => { if (!content.querySelector("[data-typing]")) load(); });
