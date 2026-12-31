// When it pays: average $/hour for each weekday and hour. The server does the math (heatmap.py).

const HEAT_STEPS = [15, 20, 25, 30];  // the first two are the app's own Low / OK / Good lines
const HEAT_LABELS = ["under $15", "$15–20", "$20–25", "$25–30", "$30+"];
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const hourName = (h) => `${h % 12 || 12}${h % 24 < 12 ? "am" : "pm"}`;

function heatCard(heat) {
  const title = el("div", { className: "between" }, el("h2", { textContent: "When it pays" }), el("a", { href: "/charts", textContent: "Charts" }));
  const card = el("section", { className: "card heat" }, title, el("p", { className: "chart-note", textContent: `Average gross per hour, last ${heat?.days ?? 60} days` }));
  if (!heat?.slots.length) {
    card.append(el("p", { className: "muted notes", textContent: heat ? "Log a few shifts to see your best days and hours." : "This chart didn't load." }));
    return card;
  }
  const { slots, best } = heat, cells = new Map(slots.map((c) => [`${c.day}-${c.hour}`, c]));
  const first = Math.min(...slots.map((c) => c.hour)), last = Math.max(...slots.map((c) => c.hour)), cols = last - first + 1;
  const level = (c) => HEAT_STEPS.filter((s) => Number(c.per_hour) >= s).length;
  const start = best ?? slots[0];  // where the arrow keys begin
  const describe = (c) => [el("strong", { textContent: `${WEEKDAYS[c.day]} ${hourName(c.hour)}–${hourName(c.hour + 1)}` }),
    ` ${money(c.per_hour)}/hour, from ${(c.minutes / 60).toFixed(1)} h worked`];
  const readout = el("p", { className: "readout small" });
  readout.setAttribute("aria-live", "polite");
  const rest = () => readout.replaceChildren(...(best ? [el("span", { className: "muted", textContent: "Best: " }), ...describe(best)]
    : [el("span", { className: "muted", textContent: `No best hour yet: that takes ${heat.best_hours}+ hours worked in one slot.` })]));
  const plot = el("div", { className: "heat-plot" });
  let drawn = 0;
  new ResizeObserver(() => { const width = Math.floor(plot.clientWidth); if (width && width !== drawn) { drawn = width; draw(width); } }).observe(plot);

  function draw(width) {
    const LEFT = 36, TOP = 18, slot = (width - LEFT) / cols, tall = plot.clientHeight, step = (tall - TOP) / 7;
    const root = svg("svg", { width, height: tall, tabindex: 0, role: "img", "aria-label": `Average gross per hour by weekday and hour. ${best ? `Best: ${WEEKDAYS[best.day]} ${hourName(best.hour)}, ${money(best.per_hour)} an hour. ` : ""}Use the arrow keys to read each hour, or show the table.` });
    const label = (text, attributes) => { const t = svg("text", attributes); t.textContent = text; root.append(t); };
    const every = Math.ceil(34 / slot);
    for (let c = 0; c < cols; c += every) if (c < cols - 1 || slot >= 34) label(hourName(first + c), { x: LEFT + slot * (c + .5), y: 11, "text-anchor": "middle" });
    const boxes = new Map();
    WEEKDAYS.forEach((name, r) => {
      label(name, { x: 0, y: TOP + step * (r + .5) + 4 });
      for (let c = 0; c < cols; c++) {
        const cell = cells.get(`${r}-${first + c}`);
        const box = svg("rect", { class: cell ? `cell heat-${level(cell)}` : "cell none", x: LEFT + slot * c + 1, y: TOP + step * r + 1, width: Math.max(2, slot - 2), height: step - 2, rx: 4 });
        boxes.set(`${r}-${c}`, box);
        root.append(box);
      }
    });
    let at = null;
    const show = (r, c) => {
      if (at) boxes.get(at.join("-")).classList.remove("on");
      at = r === null ? null : [r, c];
      if (!at) { rest(); return; }
      boxes.get(at.join("-")).classList.add("on");
      const cell = cells.get(`${r}-${first + c}`);
      readout.replaceChildren(...(cell ? describe(cell) : [el("strong", { textContent: `${WEEKDAYS[r]} ${hourName(first + c)}` }), " no shifts"]));
    };
    const clamp = (n, max) => Math.max(0, Math.min(max, n));
    const nearest = (e) => { const b = root.getBoundingClientRect(); show(clamp(Math.floor((e.clientY - b.top - TOP) / step), 6), clamp(Math.floor((e.clientX - b.left - LEFT) / slot), cols - 1)); };
    root.addEventListener("pointermove", nearest);
    root.addEventListener("pointerdown", nearest);
    root.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") show(null); });
    root.addEventListener("focus", () => { if (!at && root.matches(":focus-visible")) show(start.day, start.hour - first); });
    root.addEventListener("blur", () => show(null));
    root.addEventListener("keydown", (e) => {
      const move = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] }[e.key];
      if (move) { e.preventDefault(); const [r, c] = at ?? [start.day, start.hour - first]; show(clamp(r + move[0], 6), clamp(c + move[1], cols - 1)); }
      if (e.key === "Escape") show(null);
    });
    plot.replaceChildren(root);
  }
  rest();
  const cellsOf = (tag, values) => el("tr", {}, ...values.map((v) => el(tag, { textContent: v })));
  card.append(plot, readout, el("div", { className: "legend" }, ...HEAT_LABELS.map((text, i) => el("span", {}, el("i", { className: `heat-${i}` }), text))),
    el("p", { className: "muted small", textContent: "Each shift's pay is spread evenly over its hours." }),
    el("details", {}, el("summary", { textContent: "Show as a table" }), el("div", { className: "scroll" }, el("table", {},
      el("thead", {}, cellsOf("th", ["", "$/hour", "Hours worked"])),
      el("tbody", {}, ...slots.map((c) => cellsOf("td", [`${WEEKDAYS[c.day]} ${hourName(c.hour)}`, money(c.per_hour), (c.minutes / 60).toFixed(1)])))))));
  return card;
}
