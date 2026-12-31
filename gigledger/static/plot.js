// A small SVG chart: bars or lines over evenly spaced points, with a tooltip
// for touch, mouse and arrow keys, and a table of the same numbers.

function niceStep(max, count = 4) {
  const rough = max / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  return [1, 2, 2.5, 5, 10].find((m) => m * power >= rough) * power;
}

const axisMoney = (v, step) => `$${v.toLocaleString("en-US", { minimumFractionDigits: step % 1 ? 2 : 0 })}`;

/* title, note, legend: [[color, label]], line: true for lines
   stacked: true stacks each point's values into one bar instead of side by side
   tight: true ends the y-axis just above the tallest value, not at the next round number
   points: [{ label, title, total, values: [{ name, value, color }] }], total: { name, value } of a stack
   references: [{ value, label, outside }], outside puts the label right of the plot; mark: index of the point whose first value is printed */
function chartCard({ title, note, legend = [], line = false, stacked = false, tight = false, points, references = [], mark = null, empty }) {
  const card = el("section", { className: "card" }, el("h2", { textContent: title }), el("p", { className: "chart-note", textContent: note }));
  if (empty) {
    card.append(el("div", { className: "empty" }, icon("charts"), el("p", { className: "muted notes", textContent: empty })));
    return card;
  }
  if (legend.length > 1) {
    card.append(el("div", { className: "legend" }, ...legend.map(([color, label]) =>
      el("span", {}, el("i", { className: `f-${color}${line ? " line" : ""}` }), label))));
  }
  const tip = el("div", { className: "tip", hidden: true });
  const plot = el("div", { className: "plot" }, tip);
  card.append(plot, table(points));
  let drawn = 0;
  new ResizeObserver(() => {
    const width = Math.floor(plot.clientWidth);
    if (width && width !== drawn) { drawn = width; draw(width); }
  }).observe(plot);

  function draw(width) {
    const height = plot.clientHeight, m = { top: 22, right: references.some((r) => r.outside) ? 38 : 14, bottom: 26, left: 52 };
    const innerWidth = width - m.left - m.right, base = height - m.bottom;
    const max = Math.max(...points.flatMap((p) => p.total ? [p.total.value] : p.values.map((v) => v.value)), ...references.map((r) => r.value)) || 1;
    const step = niceStep(max), top = tight ? max * 1.05 : Math.ceil(max / step - 1e-9) * step;
    const y = (v) => base - (v / top) * (base - m.top);
    const slot = innerWidth / points.length;
    const x = (i) => m.left + slot * (i + 0.5);
    const root = svg("svg", { width, height, tabindex: 0, role: "img", "aria-label": `${title}. ${note}. Use the arrow keys to read each value.` });
    const text = (content, attributes) => { const t = svg("text", attributes); t.textContent = content; root.append(t); };

    for (let v = 0; v <= top + step * 1e-6; v += step) {
      root.append(svg("line", { class: v ? "gridline" : "baseline", x1: m.left, x2: width - m.right, y1: y(v), y2: y(v) }));
      text(axisMoney(v, step), { x: m.left - 8, y: y(v) + 4, "text-anchor": "end" });
    }
    const bands = points.map((_, i) => svg("rect", { class: "band", x: m.left + slot * i, y: m.top - 6, width: slot, height: base - m.top + 6 }));
    root.append(...bands);

    const every = Math.ceil((slot < 40 ? 58 : 46) / slot);  // the last label shifts left when bars are thin
    points.forEach((p, i) => {
      if ((points.length - 1 - i) % every) return;
      const last = i === points.length - 1 && slot < 40;
      text(p.label, { x: last ? width - m.right : x(i), y: height - 7, "text-anchor": last ? "end" : "middle" });
    });
    const drawReferences = () => {
      for (const r of references) root.append(svg("line", { class: "reference", x1: m.left, x2: width - m.right, y1: y(r.value), y2: y(r.value) }));
    };
    if (line) {
      drawReferences();
      points[0].values.forEach((series, s) => {
        const at = points.map((p, i) => [x(i), y(p.values[s].value)]);
        root.append(svg("path", { class: `series l-${series.color}`, d: `M${at.map((p) => p.join(" ")).join("L")}` }));
        at.forEach(([cx, cy], i) => {
          if (points.length <= 12 || i === points.length - 1) root.append(svg("circle", { class: `dot f-${series.color}`, cx, cy, r: 5 }));
        });
      });
    } else {
      const count = stacked ? 1 : points[0].values.length;
      const thick = Math.max(2, Math.min(24, (slot * 0.76 - 2 * (count - 1)) / count));
      const bar = (left, bottom, tall, color, rounded) => {
        const r = rounded ? Math.min(4, thick / 2, tall) : 0;
        root.append(svg("path", { class: `f-${color}`, d: `M${left} ${bottom}v${r - tall}q0 ${-r} ${r} ${-r}h${thick - 2 * r}q${r} 0 ${r} ${r}V${bottom}Z` }));
      };
      points.forEach((p, i) => {
        if (stacked) {
          const parts = p.values.filter((v) => v.value > 0);
          let sum = 0;
          parts.forEach((v, n) => {
            const bottom = y(sum), last = n === parts.length - 1;
            sum += v.value;
            // The 2px gap comes off the lower, bigger part, so a thin slice of gas keeps its full height.
            bar(x(i) - thick / 2, bottom, Math.max(1, bottom - y(sum) - (last ? 0 : 2)), v.color, last);
          });
          return;
        }
        p.values.forEach((v, n) => {
          if (v.value > 0) bar(x(i) - (count * thick + 2 * (count - 1)) / 2 + n * (thick + 2), base, base - y(v.value), v.color, true);
        });
      });
      drawReferences();
    }
    for (const r of references) {
      text(r.label, r.outside ? { x: width - m.right + 6, y: y(r.value) + 4 } : { class: "halo", x: m.left + 4, y: y(r.value) - 6 });
    }
    // One printed value, if there's room for it; the tooltip and table have them all.
    const printed = mark === null ? 0 : (points[mark].total ?? points[mark].values[0]).value;
    if (printed > 0 && slot >= 28) {
      const v = printed;
      text(slot < 60 ? axisMoney(Math.round(v), 1) : money(v), { class: "value halo", x: x(mark), y: y(v) - 7, "text-anchor": "middle" });
    }

    let active = -1;
    function show(i) {
      bands[active]?.classList.remove("active");
      active = i;
      tip.hidden = i < 0;
      if (i < 0) return;
      bands[i].classList.add("active");
      tip.replaceChildren(el("div", { className: "muted", textContent: points[i].title }), ...rowsOf(points[i]).map((v) =>
        el("div", {}, el("i", { className: v.color ? `f-${v.color}` : "" }), el("strong", { textContent: money(v.value) }), el("span", { className: "muted", textContent: v.name }))));
      const left = x(i) > width / 2 ? x(i) - slot / 2 - tip.offsetWidth - 6 : x(i) + slot / 2 + 6;
      tip.style.left = `${Math.max(0, Math.min(left, width - tip.offsetWidth))}px`;
    }
    const nearest = (event) => {
      const at = Math.floor((event.clientX - root.getBoundingClientRect().left - m.left) / slot);
      show(Math.max(0, Math.min(points.length - 1, at)));
    };
    root.addEventListener("pointermove", nearest);
    root.addEventListener("pointerdown", nearest);
    root.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") show(-1); });  // a tap's tooltip stays
    root.addEventListener("focus", () => { if (active < 0 && root.matches(":focus-visible")) show(points.length - 1); });
    root.addEventListener("blur", () => show(-1));
    root.addEventListener("keydown", (e) => {
      const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (move) { e.preventDefault(); show(Math.max(0, Math.min(points.length - 1, active + move))); }
      if (e.key === "Escape") show(-1);
    });
    show(-1);
    plot.replaceChildren(root, tip);
  }
  return card;
}

// The total first, then its parts.
const rowsOf = (p) => (p.total ? [p.total, ...p.values] : p.values);

function table(points) {
  const cells = (tag, values) => el("tr", {}, ...values.map((v) => el(tag, { textContent: v })));
  return el("details", {}, el("summary", { textContent: "Show as a table" }), el("div", { className: "scroll" }, el("table", {},
    el("thead", {}, cells("th", ["", ...rowsOf(points[0]).map((v) => v.column ?? v.name)])),
    el("tbody", {}, ...points.map((p) => cells("td", [p.title, ...rowsOf(p).map((v) => money(v.value))]))))));
}
