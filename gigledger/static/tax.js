const content = document.getElementById("content");
const years = document.getElementById("years");
let year = "", latest = 0;

function periodCard(p) {
  const rates = p.rates.map((r) => `${r.miles} mi × ${r.cents}¢`).join(" + ");
  const card = el("section", { className: "card" }, el("h2", { textContent: p.label }),
    el("p", { className: "muted small", textContent: `${day(p.start)} – ${day(p.end)}` }),
    facts(["Miles", p.miles], ["Hours", p.hours]),
    el("dl", { className: "sum" },
      ...[["Gross", money(p.gross)], ["Mileage deduction (est.)", `−${money(p.deduction)}`], ["Tolls and parking", `−${money(p.tolls)}`],
        ["Taxable (est.)", money(p.taxable)]].map(([name, value]) => el("div", {}, el("dt", { textContent: name }), el("dd", { textContent: value })))));
  if (rates) card.append(el("p", { className: "muted small notes", textContent: `Deduction: ${rates}, the IRS standard rate. It covers gas, so gas isn't taken off again.` }));
  if (p.unrated_miles) card.append(el("p", { className: "nag", textContent: `${p.unrated_miles} miles from before 2026 aren't in the deduction.` }));
  if (p.provisional) card.append(el("p", { className: "nag" }, "The 2027 IRS rate isn't set, so the last known one is used. ", el("a", { href: "/settings", textContent: "Add it in Settings" })));
  card.append(facts(["Set-aside owed", money(p.owed)], ["Moved in this period", money(p.moved)]));
  return card;
}

function paymentRow(p) {
  const error = el("p", { className: "form-error" });
  error.setAttribute("role", "alert");
  const remove = el("button", { type: "button", className: "danger", textContent: "Delete" });
  remove.setAttribute("aria-label", `Delete the ${money(p.amount)} payment from ${day(p.date)}`);
  remove.onclick = async () => {
    if (!confirm(`Delete this payment?\n\n${day(p.date)}, ${money(p.amount)}\n\nIt will count as not moved again.`)) return;
    remove.disabled = true;
    try {
      await api(`/api/tax-payments/${p.id}`, { method: "DELETE" });
      await load();
    } catch (err) {
      error.textContent = err.message;
      remove.disabled = false;
    }
  };
  return el("div", { className: "payment-row" }, el("div", {}, el("strong", { textContent: money(p.amount) }),
    el("p", { className: "muted small", textContent: `${day(p.date)}${p.note ? ` · ${p.note}` : ""}` }), error), remove);
}

function render(t) {
  years.replaceChildren(...(t.years.length > 1 ? t.years : []).map((y) => {
    const b = el("button", { type: "button", textContent: y });
    b.setAttribute("aria-pressed", String(y === t.year));
    b.onclick = () => { year = y; load(); };
    return b;
  }));
  years.hidden = t.years.length < 2;
  const left = Number(t.left);
  const payments = el("section", { className: "card" }, el("h2", { textContent: "Money moved" }),
    el("p", { className: `notes ${left > 0 ? "ok" : "good"}`, textContent: left > 0 ? `${money(t.left)} still to move, all time` : left < 0 ? `All moved, plus ${money(String(-left))} extra` : "All moved" }),
    paymentForm(t.left, t.today, load), el("h3", { textContent: `Moved in ${t.year}` }),
    ...(t.payments.length ? t.payments.map(paymentRow) : [el("p", { className: "muted small", textContent: "Nothing yet." })]));
  content.className = "grid";
  content.replaceChildren(el("div", { className: "grid two" }, ...t.periods.map(periodCard), payments),
    el("p", { className: "muted small", textContent: "Estimates to help you plan, not tax advice. The set-aside is a rule of thumb: 20% of gross after estimated gas. It isn't worked out from the taxable figure. Quarters are calendar quarters, which differ from the IRS estimated-payment periods." }));
}

async function load() {
  const request = ++latest;
  try {
    const t = await api(`/api/tax${year ? `?year=${year}` : ""}`);
    if (request === latest) render(t);
  } catch (err) {
    if (request === latest) content.replaceChildren(el("p", { className: "form-error", textContent: err.message }));
  }
}
load();  // not on every return to the page: that would clear a half-typed payment
