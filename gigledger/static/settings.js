const form = document.getElementById("form");
const save = form.querySelector("button.primary");
const push = document.getElementById("push");
const gasForm = document.getElementById("gas-auto");
const auto = document.getElementById("auto");
const home = document.getElementById("home");
const irs = document.getElementById("irs");
const pushEnds = document.getElementById("push_week_ends");
const backup = document.getElementById("backup");
const pushError = document.getElementById("push-error");

function showPush(s) {
  push.disabled = false;
  push.setAttribute("aria-checked", String(s.push_week));
  pushEnds.value = s.push_week_ends;
  pushEnds.min = s.today;
  document.getElementById("push-note").textContent = `${s.push_week ? "On" : "Off"}: target is ${money(s.push_week ? s.push_target : s.weekly_target)}`;
}

function show(s) {
  for (const name of ["weekly_target", "push_target", "mpg", "gas_price"]) form.elements[name].value = s[name];
  form.vehicle_cost.value = s.vehicle_cost;
  form.vehicle_cost.placeholder = `IRS rate, now ${s.irs_rate}¢`;
  showGas(s);
  showHome(s);
  irs.irs_rate_2027.value = s.irs_rate_2027;
  backup.backup_folder.value = s.backup.folder;
  showBackup(s);
  showPush(s);
}

function showBackup(s) {
  const b = s.backup;
  document.getElementById("backup-last").textContent = b.last
    ? `Last backup: ${new Date(b.last).toLocaleString("en-US", { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`
    : "No backup made here yet.";
  const error = document.getElementById("backup-error");
  error.hidden = !b.error;
  error.textContent = b.error ? `The last nightly copy didn't work. ${b.error}` : "";
}

function showHome(s) {
  for (const name of ["home_lat", "home_lng"]) home.elements[name].value = s[name];
}

function showGas(s) {
  document.getElementById("per-mile").textContent = `Gas works out to $${(s.new_shift_price / s.mpg).toFixed(3)} a mile at $${s.new_shift_price}`
    + `${s.gas_auto && s.eia.price ? " (EIA). The manual price is used if you turn auto off" : ""}. `
    + "New shifts use these gas numbers; shifts you've already logged keep theirs.";
  auto.disabled = false;
  auto.setAttribute("aria-checked", String(s.gas_auto));
  document.getElementById("auto-note").textContent = !s.gas_auto ? "Off: using your manual price"
    : s.eia.price ? "On: EIA weekly average" : "On, but no price yet: using your manual price";
  const region = gasForm.gas_region;
  region.replaceChildren(region.options[0], ...Object.entries(s.regions).map(([value, textContent]) => el("option", { value, textContent })));
  region.value = s.gas_region;
  gasForm.eia_key.value = "";
  gasForm.eia_key.placeholder = s.has_eia_key ? "Saved. Paste a new one to replace it" : "Paste your key";
  gasForm.querySelector("button.primary").textContent = s.gas_auto ? "Save" : "Save and turn on";
  const parts = [];
  if (s.eia.price) {
    const fetched = new Date(s.eia.fetched_at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    parts.push(facts(["Regular, per gallon", `$${s.eia.price}`], ["Region", s.eia.region ?? "Not chosen"], ["Week of", day(s.eia.week)], ["Last fetched", fetched]));
  }
  if (s.gas_auto && (s.eia.stale || s.eia.error)) {
    parts.push(el("p", { className: "nag", textContent: `${s.eia.price ? "Stale: still using the last price. " : ""}${s.eia.error ?? "It hasn't been refreshed for over a day."}` }));
  }
  document.getElementById("eia").replaceChildren(...parts);
}

async function setPush(on) {
  push.disabled = true;
  pushError.textContent = "";
  try {
    showPush(await api("/api/push-week", { method: "PUT", body: { on, push_week_ends: pushEnds.value } }));
  } catch (err) {
    pushError.textContent = err.message;
    push.disabled = false;
  }
}
push.onclick = () => setPush(push.getAttribute("aria-checked") !== "true");
pushEnds.onchange = () => { if (push.getAttribute("aria-checked") === "true") setPush(true); };  // otherwise it's saved when you turn it on

async function setAuto(on) {
  showGas(await api("/api/gas-auto", { method: "PUT", body: { on, eia_key: gasForm.eia_key.value, gas_region: gasForm.gas_region.value } }));
}
// The switch goes through the form too, so errors land beside the key.
let turnTo = null;
auto.onclick = () => {
  if (gasForm.querySelector("button.primary").disabled) return;  // still saving
  turnTo = auto.getAttribute("aria-checked") !== "true";
  gasForm.requestSubmit();
};
onSubmit(gasForm, async () => {
  const on = turnTo ?? true;
  turnTo = null;
  await setAuto(on);
});

onSubmit(home, async (data) => {
  showHome(await api("/api/home", { method: "PUT", body: Object.fromEntries(data) }));
  const button = home.querySelector("button.primary");
  button.textContent = "Saved";
  setTimeout(() => { button.textContent = "Save home"; }, 2000);
});

onSubmit(form, async (data) => {
  show(await api("/api/settings", { method: "PUT", body: Object.fromEntries(data) }));
  save.textContent = "Saved";
  setTimeout(() => { save.textContent = "Save settings"; }, 2000);
});

onSubmit(irs, async (data) => {
  irs.irs_rate_2027.value = (await api("/api/irs-rate", { method: "PUT", body: Object.fromEntries(data) })).irs_rate_2027;
  const button = irs.querySelector("button.primary");
  button.textContent = "Saved";
  setTimeout(() => { button.textContent = "Save rate"; }, 2000);
});

const exportYear = document.getElementById("export-year");
exportYear.onchange = () => { document.getElementById("export").href = `/api/export.csv${exportYear.value ? `?year=${exportYear.value}` : ""}`; };
api("/api/tax").then((t) => exportYear.append(...t.years.map((y) => el("option", { value: y, textContent: y })))).catch(() => {});
onSubmit(backup, async (data) => {
  const s = await api("/api/backup-folder", { method: "PUT", body: Object.fromEntries(data) });
  backup.backup_folder.value = s.backup.folder;
  showBackup(s);
  const button = backup.querySelector("button.primary");
  button.textContent = s.backup.folder ? "Saved, and backed up" : "Nightly copies off";
  setTimeout(() => { button.textContent = "Save folder"; }, 2500);
});
// The download goes straight to a file, so ask again for the new time.
document.getElementById("backup-now").onclick = () => setTimeout(() => api("/api/settings").then(showBackup).catch(() => {}), 1500);

api("/api/settings").then(show).catch((err) => { form.querySelector(".form-error").textContent = err.message; });
