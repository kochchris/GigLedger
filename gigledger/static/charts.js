const content = document.getElementById("content");

function short(iso, options = { month: "numeric", day: "numeric" }) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", options);
}

function daily(c) {
  // On a day when gas cost more than you made there's nothing kept, so the bar is all gas.
  const points = c.daily.map((d) => ({ label: short(d.date, { weekday: "short" }), title: day(d.date), total: { name: "gross", value: Number(d.gross) }, values: [
    { name: "net, what you keep", column: "net", value: Math.max(0, Number(d.net)), color: "blue" },
    { name: "gas (est.)", value: Math.min(Number(d.gas), Number(d.gross)), color: "orange" }] }));
  const gross = points.map((p) => p.total.value);
  return chartCard({ title: "What you keep vs gas, this week", note: "Each bar is the day's gross: net plus estimated gas", stacked: true,
    legend: [["blue", "Net (keep)"], ["orange", "Gas (est.)"]], points, mark: gross.indexOf(Math.max(...gross)),
    empty: gross.some(Boolean) ? "" : "No shifts yet this week. Add your first to see each day." });
}

function hourly(c) {
  const points = c.hourly.map((s) => ({ label: short(s.date), title: when(s), values: [
    { name: `per hour · ${BANDS[s.band]}`, column: "$/hour", value: Number(s.per_hour), color: s.band }] }));
  return chartCard({ title: "$/hour by shift", note: "Last 30 days, oldest first", tight: true,
    legend: [["good", "Good: above $20"], ["ok", "OK: $15 to $20"], ["low", "Low: below $15"]],
    points, references: [{ value: 20, label: "$20", outside: true }, { value: 15, label: "$15", outside: true }], mark: points.length - 1,
    empty: points.length ? "" : "No shifts in the last 30 days." });
}

function weekly(c) {
  const points = c.weekly.map((w, i) => ({ label: short(w.start), title: `Week of ${short(w.start, { month: "short", day: "numeric" })}${i === 7 ? ", so far" : ""}`,
    values: [{ name: "gross", value: Number(w.gross), color: "blue" }] }));
  const target = Number(c.target);
  return chartCard({ title: "Weekly gross", note: "Last 8 weeks, against your current target", points,
    references: [{ value: target, label: `Target $${target.toLocaleString("en-US")}` }], mark: 7,
    empty: points.some((p) => p.values[0].value) ? "" : "No shifts in the last 8 weeks." });
}

function tax(c) {
  const points = c.tax.map((t) => ({ label: short(t.start), title: `Through week of ${short(t.start, { month: "short", day: "numeric" })}`, values: [
    { name: "owed", value: Number(t.owed), color: "blue" }, { name: "moved", value: Number(t.moved), color: "aqua" }] }));
  const [owed, moved] = points.length ? points.at(-1).values.map((v) => v.value) : [0, 0];
  const diff = Math.round((owed - moved) * 100) / 100;
  return chartCard({ title: "Tax set-aside, running total", line: true, legend: [["blue", "Owed"], ["aqua", "Moved"]], points,
    note: points.length ? `Owed ${money(owed)}, moved ${money(moved)}: ` + (diff > 0 ? `${money(diff)} still to move` : diff < 0 ? `${money(-diff)} extra moved` : "all moved")
      : "Owed vs moved", empty: points.length ? "" : "Your first shift starts this chart." });
}

async function load() {
  try {
    const c = await api("/api/charts");
    content.className = "grid two";
    content.replaceChildren(daily(c), hourly(c), weekly(c), tax(c));
  } catch (err) {
    content.className = "";
    content.replaceChildren(el("p", { className: "form-error", textContent: err.message }));
  }
}
keepFresh(load);
