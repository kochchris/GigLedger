const content = document.getElementById("content");

// Half a dial from $0 to the target, with a mark at what's expected by now.
function gauge(w) {
  const gross = Number(w.combined.gross), target = Number(w.target), expected = Number(w.pace.expected);
  const share = Math.min(gross / target, 1) * 100, R = 84, CX = 100, CY = 98;
  const arc = `M${CX - R} ${CY}A${R} ${R} 0 0 1 ${CX + R} ${CY}`;
  const node = svg("svg", { class: gross >= target ? "gauge met" : "gauge", viewBox: "0 0 200 122", role: "img",
    "aria-label": `${w.percent}% of the ${money(w.target)} target. ${money(w.pace.expected)} is expected by now.` },
    svg("path", { class: "rest", d: arc }));
  if (share > 0) node.append(svg("path", { class: "done", d: arc, pathLength: 100, "stroke-dasharray": `${share} 100` }));
  const angle = Math.PI * (1 - Math.min(expected / target, 1));
  const spot = (r) => [CX + r * Math.cos(angle), CY - r * Math.sin(angle)];
  const [[x1, y1], [x2, y2]] = [spot(R - 13), spot(R + 13)];
  node.append(svg("line", { class: "expected", x1, y1, x2, y2 }));
  for (const [x, anchor, text] of [[CX - R - 7.5, "start", "$0"], [CX + R + 7.5, "end", `$${target.toLocaleString("en-US")}`]]) {
    const label = svg("text", { x, y: CY + 18, "text-anchor": anchor });
    label.textContent = text;
    node.append(label);
  }
  return node;
}

function gaugeCard(w) {
  const left = Number(w.target_left);
  const card = el("section", { className: "card hero dial" },
    el("div", { className: "between top-line" }, el("h2", { textContent: "Pace" }),
      ...(w.push_week ? [el("span", { className: "tag", textContent: w.push_week_ends ? `Push week ends ${day(w.push_week_ends)}` : "Push week" })] : [])),
    el("div", { className: "dial-face" }, gauge(w), el("div", { className: "reading" },
      el("p", { className: "big figure" }, ...countUp(w.combined.gross, "gross")), el("p", { className: "muted small", textContent: `gross · ${w.percent}%` }))),
    el("p", { className: "small dial-key" }, left > 0 ? `${money(w.target_left)} to go of ${money(w.target)}` : `Target: ${money(w.target)}`,
      el("span", { className: "muted" }, el("i", {}), "expected by now")),
    paceLine(w.pace));
  return card;
}

function paceLine(p) {
  if (p.state === "hit") return el("p", { className: "pace good", textContent: "Target hit" });
  const by = money(String(Math.abs(p.difference))), due = `the ${money(p.expected)} expected by now`;
  const [label, color] = { behind: ["Behind pace", "ok"], open: ["Still time", ""], on: ["On pace", "good"], ahead: ["Ahead of pace", "good"] }[p.state];
  const standing = {
    behind: p.forecast_gap === null ? `${by} short of ${due}` : `at your 4-week average, the blocks left end the week about ${money(p.forecast_gap)} short`,
    open: `${by} under ${due}, with ${p.hours_left} h of blocks left`,
    on: Number(p.expected) ? `right at ${due}` : "nothing is expected yet",
    ahead: `${by} over ${due}` }[p.state];
  return el("div", { className: "pace" }, el("p", {}, el("strong", { className: color, textContent: label }), `: ${standing}.`),
    el("p", { className: "muted small", textContent: needLine(p) }),
    ...(p.scheduled ? [] : [el("p", { className: "muted small" }, "Going by days. ", el("a", { href: "/settings#blocks", textContent: "Set your weekly blocks" }), " to go by the hours you plan to work.")]));
}

// "Need $250 across Sat+Sun blocks": what's left to earn, and the days there are to earn it.
function needLine(p) {
  const amount = `$${Number(p.need).toLocaleString("en-US")}`;
  if (!p.days.length) return `${amount} to go, and no blocks left this week.`;
  const names = p.days.map((iso) => new Date(...iso.split("-").map((n, i) => n - (i === 1))).toLocaleDateString("en-US", { weekday: "short" }));
  const where = !p.scheduled ? (names.length > 1 ? `over ${names[0]}–${names.at(-1)}` : `on ${names[0]}`)
    : p.blocks_left === 1 ? `in the ${names[0]} block` : `across ${names.join("+")} blocks`;
  const hours = p.hours === null ? "" : `, about ${p.hours} h at your 4-week average of ${money(p.recent_per_hour)}/hour`;
  return `Need ${amount} ${where}${hours}.`;
}

function stat(name, label, value, band) {
  const shown = value.startsWith("$") ? countUp(value.replace(/[$,]/g, ""), label) : [value];
  const card = el("div", { className: "stat" }, el("p", { className: "label" }, icon(name), label), el("p", { className: `value ${band ?? ""}` }, ...shown));
  if (band) card.append(el("p", { className: `small ${band}`, textContent: BANDS[band] }));
  return card;
}

// Shifts keep the gas price they were logged with, so EIA's is named as the
// source only when it was used for the whole week.
function gasLabel(auto) {
  if (!auto) return "Gas (est.)";
  return `Gas (est.) · ${auto.whole_week ? "" : "New shifts: "}EIA avg ${money(auto.price)}`;
}

// --- tax: one line until you need the form ---

let taxOpen = false;
function taxStrip(w) {
  const left = Number(w.tax_left);
  const pair = (name, value, color = "") => el("span", { className: "bit" }, el("span", { className: "muted small", textContent: name }), " ", el("strong", { className: color, textContent: value }));
  const strip = el("details", { className: "card strip", open: taxOpen },
    el("summary", {}, icon("tax"), el("span", { className: "name", textContent: "Tax set-aside" }), pair("This week", money(w.combined.tax)),
      pair("Still to move", money(String(Math.max(left, 0))), left <= 0 ? "good" : w.tax_overdue ? "low" : "ok"),
      el("span", { className: "open-hint", textContent: left > 0 ? "Record a move" : "Details" })),
    el("div", { className: "strip-body" },
      el("p", { className: `small ${left > 0 ? "muted" : "good"}`, textContent: left > 0 ? (w.tax_overdue ? "Some of this is from earlier weeks." : "All of this is from this week.") : left < 0 ? `All moved, plus ${money(String(-left))} extra` : "All moved" }),
      ...(left > 0 ? [paymentForm(w.tax_left, w.today, load)] : []),
      el("p", { className: "muted small notes" }, "20% of gross after estimated gas: a rule of thumb, not tax advice. ", el("a", { href: "/tax", textContent: "Quarter, year and payments" }))));
  strip.addEventListener("toggle", () => { taxOpen = strip.open; });
  return strip;
}

function shiftLine(title, s) {
  return el("section", { className: "card" }, el("div", { className: "between" }, el("h2", { textContent: title }), hourlyTag(s)),
    el("p", { className: "muted notes", textContent: `${when(s)} · ${money(s.gross)}` }));
}

// Monday to Sunday at a glance: each day's gross, and what's left after gas.
function daysCard(days, today) {
  return el("section", { className: "card wide-only" }, el("div", { className: "between" }, el("h2", { textContent: "Day by day" }), el("a", { href: "/charts", textContent: "Charts" })),
    el("dl", { className: "days" }, ...days.map((d) => {
      const worked = Number(d.gross) > 0;
      return el("div", { className: d.date === today ? "today" : "" }, el("dt", { textContent: day(d.date) }),
        el("dd", { className: worked ? "gross" : "gross none", textContent: worked ? money(d.gross) : "–" }),
        el("dd", { className: "muted small", textContent: worked ? `${money(d.net)} after gas` : d.date > today ? "Ahead" : "No shift" }));
    })));
}

function recentCard(shifts) {
  return el("section", { className: "card wide-only" },
    el("div", { className: "between" }, el("h2", { textContent: "Recent shifts" }), el("a", { href: "/shifts?week=all", textContent: "See all" })),
    el("div", { className: "recent" }, ...shifts.map((s) => el("a", { href: `/edit?id=${s.id}` },
      el("span", { textContent: when(s) }), el("span", { className: "muted", textContent: `${s.hours} h · ${s.miles} mi` }),
      el("strong", { textContent: money(s.gross) }), hourlyTag(s)))));
}

function render(w, days, heat) {
  const c = w.combined;
  document.getElementById("range").textContent = `${day(w.start)} – ${day(w.end)}`;
  const rows = [el("div", { className: "grid top" }, gaugeCard(w), heatCard(heat)), taxStrip(w)];
  if (c.count) {
    rows.push(el("section", { className: "card sheet" },
      stat("rate", "$/hour", money(c.per_hour), c.band), stat("rate", "True $/hour", money(c.true_per_hour), c.true_band),
      stat("net", "Net after gas (cash)", money(c.net)), stat("net", "Net after vehicle cost (true)", money(c.true_net)), stat("hours", "Hours", c.hours),
      stat("miles", "Miles", c.miles), stat("rate", "$/mile", money(c.per_mile)), stat("gas", gasLabel(w.gas_auto), money(c.gas))),
      el("p", { className: "muted small", textContent: `Cash takes off estimated gas only. True takes off the whole cost of the car, gas included: ${w.vehicle_rate}¢ a mile${w.vehicle_rate_is_irs ? ", the IRS rate" : ""}. The tax set-aside uses cash.` }));
  } else {
    rows.push(emptyState("No shifts yet this week", "Add your first to see your $/hour, gas and tax."));
  }
  if (w.best_and_worst) {
    rows.push(el("div", { className: "grid two extremes" }, shiftLine("Best shift", w.best_and_worst[0]), shiftLine("Worst shift", w.best_and_worst[1])));
  }
  if (c.count && days.length) rows.push(daysCard(days, w.today));
  if (w.recent.length) rows.push(recentCard(w.recent));
  content.className = "grid";
  content.replaceChildren(...rows);
}

async function load() {
  try {
    // The day strip is an extra: without it, the rest of the page still shows.
    const [week, charts] = await Promise.all([api("/api/week"), api("/api/charts").catch(() => ({ daily: [], heat: null }))]);
    render(week, charts.daily, charts.heat);
  } catch (err) {
    content.replaceChildren(el("p", { className: "form-error", textContent: err.message }));
  }
}
// Coming back from your bank app mustn't clear a half-typed payment.
keepFresh(() => { if (!content.querySelector("[data-typing]")) load(); });
