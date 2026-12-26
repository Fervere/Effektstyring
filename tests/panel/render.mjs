// Tegner hver side og fane i panelet med data fra integrasjonen (laget av
// tests/test_panel_render.py). Skriver feilene og avslutter med kode 1 hvis noen.
// Bruk: node tests/panel/render.mjs <panel.js> <data.json>
import fs from "node:fs";
import { JSDOM } from "jsdom";

const [, , jsPath, dataPath] = process.argv;
const data = JSON.parse(fs.readFileSync(dataPath, "utf8"));
const dom = new JSDOM("<!DOCTYPE html><body></body>", {
  url: "http://localhost/effektstyring",
  pretendToBeVisual: true,
  runScripts: "outside-only",
});
const w = dom.window;
w.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
w.scrollTo = () => {};
const errors = [];
w.addEventListener("error", (ev) => errors.push(String(ev.error?.stack || ev.message)));
w.eval(`${fs.readFileSync(jsPath, "utf8")}\n;window.__S = SUBTABS; window.__V = VIEWS; window.__T = TAB_TOPICS;`);

const hass = {
  states: data.states,
  language: "nb",
  locale: { language: "nb" },
  user: { is_admin: true },
  config: { time_zone: "Europe/Oslo" },
  themes: {},
  callWS: async (m) =>
    m.type === "effektstyring/info" ? data.info : m.type === "frontend/get_translations" ? { resources: {} } : {},
  callService: async () => {},
  connection: { subscribeEvents: async () => () => {}, subscribeMessage: async () => () => {} },
  formatEntityState: (s) => s?.state,
};
const el = w.document.createElement("effektstyring-panel");
w.document.body.appendChild(el);
el.panel = { url_path: "effektstyring" };
el.hass = hass;
await new Promise((r) => setTimeout(r, 300));

const paths = ["", "/oppsett"];
for (const [p, view] of Object.entries(w.__V)) {
  paths.push(p);
  for (const [sub] of w.__S[view] || []) if (sub) paths.push(`${p}/${sub}`);
}
for (const narrow of [false, true]) {
  el.narrow = narrow;
  for (const p of paths) {
    el.route = { path: p };
    try {
      el._render();
      if (!el.shadowRoot?.innerHTML && !el.innerHTML) errors.push(`${p || "/"}: tom side`);
    } catch (err) {
      errors.push(`${p || "/"} (smal: ${narrow}): ${String(err.stack).split("\n").slice(0, 3).join(" | ")}`);
    }
    await new Promise((r) => setTimeout(r, 20));
  }
}
// Endringer i oppsettet samles til de lagres, og forsvinner når de angres
el.route = { path: "/innstillinger/grenser" };
const field = (key) => el.entry.settings.setup.fields.find((f) => f.key === key);
if (field("fuse_amps")) {
  const bar = () => el.shadowRoot.querySelector(".setup-bar")?.textContent || "";
  const was = field("fuse_amps").value;
  el._setupSet("fuse_amps", was + 1);
  el._render();
  if (!bar().includes("1 endring er ikke lagret")) errors.push(`utkast: «${bar()}»`);
  el._setupSet("fuse_amps", was);
  el._render();
  if (bar()) errors.push("utkastet ble ikke borte");
}
if (el.entry.vacation) {
  // Ferie-fanen bruker det samme utkastet: ingenting sendes før det lagres
  el.route = { path: "/ferie/oppsett" };
  const page = () => el.shadowRoot.textContent;
  el._setupSet("vacation_proximity", ["sensor.telefon_distance"]);
  el._setupSet("vacation_keyword", "hytta");
  el._render();
  if (!page().includes("2 endringer er ikke lagret")) errors.push("ferie: mangler lagreknapp");
  if (!page().includes("sensor.telefon_distance")) errors.push("ferie: utkastet vises ikke");
  el._setupSet("vacation_proximity", []);
  el._setupSet("vacation_keyword", "ferie");
  el._render();
  if (page().includes("ikke lagret")) errors.push("ferie: utkastet ble ikke borte");
  if (el.entry.vacation.devices.some((d) => d.type === "pump")) {
    // Rommene varmepumpen når, og forspranget
    const box = el.shadowRoot.querySelector('[data-field="pumped"][data-entity="climate.gang"]');
    if (!box?.checked) errors.push("ferie: «Får varme fra pumpen» er ikke krysset av");
    if (!el.shadowRoot.querySelector('[data-key="vacation_pump_lead_h"]')) errors.push("ferie: mangler forsprang");
  }
}
// «Styrer seg selv»: på ferie vises det termostaten står på, ellers den vanlige temperaturen
const floorRow = (vacation) => {
  const box = w.document.createElement("div");
  const f = { entity_id: "climate.testgulv", name: "Gulv", temperature: 21.5, setpoint: 20, normal: 24, vacation };
  box.innerHTML = el._floorRows({ floors: [f] });
  return ["h-temp", "h-dev"].map((c) => box.querySelector(`.${c}`).textContent.replace(/\s/g, "")).join(" ");
};
if (floorRow(true) !== "21,5°→20,0° +1,5°") errors.push(`gulv på ferie: ${floorRow(true)}`);
if (floorRow(false) !== "21,5°→24,0° −2,5°") errors.push(`gulv til vanlig: ${floorRow(false)}`);
// Oppsett på fanene: de samme kortene som bak tannhjulet, og riktig tema
const cards = () => [...el.shadowRoot.querySelectorAll(".settings-page .set-card")].map((c) => c.textContent).join("|");
for (const [view, topics] of Object.entries(w.__T)) {
  const base = Object.keys(w.__V).find((p) => w.__V[p] === view) || "";
  for (const topic of topics) {
    el.route = { path: topic ? `/innstillinger/${topic}` : "/innstillinger" };
    el._render();
    const want = cards();
    el.route = { path: `${base}/oppsett` };
    el._render();
    if (topics.length > 1) {
      const button = el.shadowRoot.querySelector(`[data-action="set-topic"][data-value="${topic}"]`);
      if (!button) errors.push(`${base}/oppsett: mangler valget «${topic}»`);
      button?.click();
      el._render();
    }
    if (!want || cards() !== want) errors.push(`${base}/oppsett: feil kort for «${topic}»`);
  }
  if (el.shadowRoot.querySelector(".subtabs .on")?.dataset.sub !== "oppsett") errors.push(`${base}: Oppsett er ikke valgt`);
}
// Fra Oppsett på Oversikt til en annen fane og tilbake: forsiden, ikke Oppsett
el.route = { path: "/oppsett" };
el._showView("power");
el._showView("");
await new Promise((r) => setTimeout(r, 50));
if (w.location.pathname !== "/effektstyring" || el._sub) errors.push(`tilbake til Oversikt: ${w.location.pathname}`);
if (errors.length) {
  console.log(errors.join("\n"));
  process.exit(1);
}
console.log(`ok: ${paths.length} sider`);
process.exit(0);
