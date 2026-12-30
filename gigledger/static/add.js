// Add a shift, or edit one at /edit?id=3.
const form = document.getElementById("form");
const saved = document.getElementById("saved");
const editing = location.pathname === "/edit" ? new URLSearchParams(location.search).get("id") : null;
const path = editing === null ? "/api/shifts" : `/api/shifts/${encodeURIComponent(editing)}`;
let defaultDate = "";

const help = () => el("section", { className: "card wide-only" }, el("h2", { textContent: "Worked out for you" }),
  el("p", { className: "muted notes", textContent: "Gas is estimated: miles × (gas price ÷ MPG), from Settings. Tax set-aside is 20% of what's left after gas." }),
  el("p", { className: "muted notes", textContent: "Worked past midnight? Enter the times as they were. The shift counts toward the day and week it started." }));

// Offer "Ends next day" when the end is before the start. Ticked by default;
// unticking it means the times are a mistake, and the server says so.
const nextDay = document.getElementById("ends_next_day");
const nextDayRow = document.getElementById("next-day");
function checkOvernight() {
  const start = form.start_time.value, end = form.end_time.value;
  const overnight = Boolean(start && end && end < start);
  if (overnight && nextDayRow.hidden) nextDay.checked = true;
  nextDayRow.hidden = !overnight;
  if (!overnight) return;
  const [a, b] = [start, end].map((t) => Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5)));
  const minutes = b - a + 1440;
  document.getElementById("next-day-note").textContent = nextDay.checked ? `(${Math.floor(minutes / 60)}h ${minutes % 60}m)` : "(off: check the times)";
}
for (const input of [form.start_time, form.end_time, nextDay]) input.addEventListener("input", checkOvernight);

// With both odometer readings, offer the miles between them. Filled in for you if
// Miles is empty, but never over something you typed.
const odometer = document.getElementById("odometer");
const useMiles = document.getElementById("use-miles");
let suggested = "";
function suggestMiles() {
  const [a, b] = [form.odometer_start.value, form.odometer_end.value].map((t) => (t.trim() ? Number(t.replaceAll(",", "")) : NaN));
  const miles = b >= a ? String(Math.round((b - a) * 100) / 100) : "";
  if (miles && (!form.miles.value.trim() || form.miles.value === suggested)) form.miles.value = miles;
  suggested = miles;
  showSuggestion();
}
function showSuggestion() {
  useMiles.hidden = !suggested || form.miles.value === suggested;
  useMiles.textContent = `Use ${suggested} miles`;
}
useMiles.onclick = () => { form.miles.value = suggested; showSuggestion(); updatePreview(); };
for (const input of [form.odometer_start, form.odometer_end]) input.addEventListener("input", suggestMiles);
form.miles.addEventListener("input", showSuggestion);

const warningList = (warnings) => (warnings.length ? [el("div", { className: "nag" }, ...warnings.map((text) => el("p", { textContent: text })))] : []);

async function setDefaults() {
  try {
    const { today, apps } = await api("/api/form");
    const chips = document.getElementById("apps");
    if (!chips.children.length) {
      chips.append(...apps.map((a) => el("label", {}, el("input", { type: "checkbox", name: "apps_used", value: a }), el("span", { textContent: APP_NAMES[a] }))));
      if (editing !== null) await fill();
    }
    form.date.max = today;
    // Move the default to the new day, but leave a date you picked alone.
    if (editing === null && form.date.value === defaultDate) form.date.value = today;
    defaultDate = today;
  } catch (err) {
    form.querySelector(".form-error").textContent = err.message;
  }
}

// A live preview, worked out by the server with the same code that saves, so
// the two can't disagree. Hidden until the times, miles and gross are all valid.
const preview = document.getElementById("preview");
let previewTimer, previewRequest = 0;
function formBody() {
  const data = new FormData(form);
  return { ...Object.fromEntries(data), apps_used: data.getAll("apps_used"),
    ends_next_day: nextDayRow.hidden ? null : nextDay.checked };
}
function updatePreview() {
  clearTimeout(previewTimer);
  const request = ++previewRequest;  // a slow answer must not replace a newer one
  if (!["start_time", "end_time", "miles", "gross"].every((name) => form.elements[name].value.trim())) { preview.hidden = true; return; }
  previewTimer = setTimeout(async () => {
    try {
      const { shift: s, warnings } = await api(`/api/preview${editing === null ? "" : `?shift_id=${encodeURIComponent(editing)}`}`, { method: "POST", body: formBody() });
      if (request !== previewRequest) return;
      preview.replaceChildren(el("div", { className: "between" }, el("h2", { textContent: "Preview" }), hourlyTag(s)),
        facts(["$/mile", money(s.per_mile)], ["Gas (est.)", money(s.gas)], ["Tax set-aside", money(s.tax)]), trueFacts(s), ...warningList(warnings));
      preview.hidden = false;
    } catch {
      if (request === previewRequest) preview.hidden = true;  // not valid yet; saving says why
    }
  }, 250);
}
form.addEventListener("input", updatePreview);

async function fill() {
  form.querySelector("button.primary").disabled = true;  // stays so if the shift can't be loaded
  const { shift, odometer: readings } = await api(path);
  for (const name of ["date", "start_time", "end_time", "miles", "gross", "notes"]) form.elements[name].value = shift[name];
  form.tolls.value = Number(shift.tolls) ? shift.tolls : "";
  for (const box of form.querySelectorAll("[name=apps_used]")) box.checked = shift.apps_used.includes(box.value);
  [form.odometer_start.value, form.odometer_end.value] = readings.map((r) => r ?? "");
  odometer.open = readings.some(Boolean);
  checkOvernight();
  updatePreview();
  form.querySelector("button.primary").disabled = false;
}

function result(s, warnings) {
  return el("section", { className: "card" },
    el("div", { className: "between" }, el("h2", { className: "good", textContent: "Saved" }), hourlyTag(s)),
    el("p", { className: "muted small", textContent: when(s) }),
    facts(["Gross", money(s.gross)], ["$/mile", money(s.per_mile)], ["Tax set-aside", money(s.tax)],
      ["Gas (est.)", money(s.gas)], ["Net after gas", money(s.net)], ["Hours", s.hours], ...(Number(s.tolls) ? [["Tolls, parking", money(s.tolls)]] : [])), trueFacts(s),
    ...warningList(warnings),
    el("p", { className: "muted small notes", textContent: `Gas: ${s.miles} mi × ($${s.gas_price} ÷ ${s.mpg} mpg)` }));
}

onSubmit(form, async () => {
  const { shift, warnings } = await api(path, { method: editing === null ? "POST" : "PUT", body: formBody() }).catch((err) => {
    if (err.field?.startsWith("odometer")) odometer.open = true;  // or the message would be hidden
    throw err;
  });
  if (editing !== null) { location.href = "/shifts?week=all"; return; }
  saved.replaceChildren(result(shift, warnings));
  form.reset();
  suggestMiles();
  checkOvernight();
  updatePreview();
  form.date.value = defaultDate;
  document.activeElement?.blur();
  scrollTo(0, 0);
});

if (editing !== null) {
  document.title = "GigLedger: Edit shift";
  document.getElementById("title").textContent = "Edit shift";
  form.querySelector("button.primary").textContent = "Save changes";
}
if (editing === null) saved.append(help());
keepFresh(setDefaults);
