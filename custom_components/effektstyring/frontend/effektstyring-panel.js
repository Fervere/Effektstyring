/*
 * Effektstyring – egen side i Home Assistant.
 * Ingen eksterne avhengigheter. Henter levende verdier fra hass.states,
 * oppsett fra websocket «effektstyring/info» og grafer fra historikken.
 */

const INFO_EVERY = 20000;
const HISTORY_EVERY = 300000;
const RENDER_MIN_GAP = 1000;
// Faner etter tema, med underfaner: /strom/kostnad, /varme/laert osv.
const VIEWS = { "/innstillinger": "settings", "/varme": "heat", "/bil": "car", "/strom": "power", "/ferie": "vacation", "/ventilasjon": "vent" };
const PATHS = { settings: "/innstillinger", heat: "/varme", car: "/bil", power: "/strom", vacation: "/ferie", vent: "/ventilasjon", "": "" };
// Gamle lenker (fra før temafanene) går til underfanen de hører til
const ALIASES = { "/trinn": ["power", "kapasitet"], "/kostnad": ["power", "kostnad"], "/grafer": ["power", "grafer"], "/laering": ["heat", "laert"], "/lading": ["car", ""] };
// Underfaner per tema: [nøkkel i adressen, navn, ikon]. Første er standard.
const SUBTABS = {
  "": [
    ["", "Nå", "mdi:view-dashboard-outline"],
    ["oppsett", "Oppsett", "mdi:cog-outline"],
  ],
  power: [
    ["", "Nå", "mdi:flash"],
    ["kapasitet", "Kapasitetsledd", "mdi:stairs"],
    ["kostnad", "Kostnad", "mdi:cash-multiple"],
    ["grafer", "Grafer", "mdi:chart-line"],
    ["laert", "Lært", "mdi:school-outline"],
    ["oppsett", "Oppsett", "mdi:cog-outline"],
  ],
  heat: [
    ["", "Rom", "mdi:radiator"],
    ["bereder", "Bereder", "mdi:water-boiler"],
    ["grafer", "Grafer", "mdi:chart-line"],
    ["laert", "Lært", "mdi:school-outline"],
    ["oppsett", "Oppsett", "mdi:cog-outline"],
  ],
  car: [
    ["", "Lading", "mdi:ev-station"],
    ["statistikk", "Statistikk", "mdi:chart-timeline-variant"],
    ["laert", "Lært", "mdi:school-outline"],
    ["oppsett", "Oppsett", "mdi:cog-outline"],
  ],
  vacation: [
    ["", "Nå", "mdi:island"],
    ["sparing", "Sparing", "mdi:piggy-bank-outline"],
    ["grafer", "Grafer", "mdi:chart-line"],
    ["laert", "Lært", "mdi:school-outline"],
    ["oppsett", "Oppsett", "mdi:cog-outline"],
  ],
  vent: [
    ["", "Nå", "mdi:fan"],
    ["oppsett", "Oppsett", "mdi:cog-outline"],
  ],
  // Hvert tema har utstyret (sensorer og enheter) og hvordan det styres
  settings: [
    ["", "Strøm og priser", "mdi:flash"],
    ["grenser", "Sikring og grenser", "mdi:tune-vertical"],
    ["ovner", "Ovner", "mdi:radiator"],
    ["varmepumpe", "Varmepumpe", "mdi:heat-pump-outline"],
    ["bereder", "Bereder", "mdi:water-boiler"],
    ["bil", "Billader", "mdi:ev-station"],
    ["ventilasjon", "Ventilasjon", "mdi:fan"],
    ["ferie", "Ferie", "mdi:island"],
    ["varsler", "Varsler og brann", "mdi:bell-outline"],
  ],
};
// Seksjonene med innstillinger under hvert tema
const SET_TOPICS = {
  "": ["tariff", "price", "supplier", "new_rates"],
  grenser: ["limits"],
  ovner: ["rotation"],
  varmepumpe: ["comfort"],
  bereder: ["water"],
  bil: ["car"],
  ventilasjon: [],
  ferie: ["vacation"],
  varsler: ["notify"],
};

// Temaene under Oppsett på hver fane (Ferie har sin egen side). Det samme står samlet
// under tannhjulet. Varsler og brann hører ikke til en egen fane, så de står på Oversikt.
const TAB_TOPICS = {
  "": ["varsler"],
  power: ["", "grenser"],
  heat: ["ovner", "varmepumpe", "bereder"],
  car: ["bil"],
  vent: ["ventilasjon"],
};

// Adressen etter /effektstyring → [fane, underfane]
// Feil fra callWS kan være et objekt uten message: { code, message } eller
// { type: "result", success: false, error: { code, message } } når forbindelsen
// brytes (for eksempel når fanen har ligget i bakgrunnen). Kode 3 = forbindelsen er borte.
const ERR_CONNECTION_LOST = 3;

function errorText(err) {
  if (!err) return "";
  if (typeof err === "string") return err;
  const message = err.message || err.error?.message;
  if (message) return String(message);
  const code = err.code ?? err.error?.code;
  if (code === ERR_CONNECTION_LOST) return "Mistet forbindelsen til Home Assistant";
  if (code !== undefined) return `feilkode ${code}`;
  try {
    return JSON.stringify(err);
  } catch (_e) {
    return String(err);
  }
}

function connectionLost(err) {
  return (err?.code ?? err?.error?.code ?? err) === ERR_CONNECTION_LOST;
}

function parsePath(path) {
  const p = String(path || "").replace(/\/$/, "");
  if (ALIASES[p]) return ALIASES[p];
  const [, first = "", second = ""] = p.split("/");
  const view = VIEWS[`/${first}`] || "";
  // Oversikt har ikke noe eget ledd i adressen: /oppsett er underfanen der
  const wanted = view ? second : first;
  const sub = (SUBTABS[view] || []).some(([k]) => k && k === wanted) ? wanted : "";
  return [view, sub];
}
const GRAPH_COLORS = ["#2196f3", "#ff9800", "#4caf50", "#e91e63", "#9c27b0", "#00bcd4", "#795548", "#607d8b", "#cddc39", "#ff5722"];
const CAUSES = {
  hour: "timesgrensen",
  max_current: "maks strøm",
  fuse: "over sikringen",
  emergency: "nødstopp",
  room: "plass igjen",
  plan: "planen",
  disconnected: "bilen frakoblet",
  off: "lading av",
  waiting: "venter på billig strøm",
  full: "fulladet",
  sensor_fault: "målefeil",
};
const HOLDS = {
  band: "innenfor bufferen",
  settle: "venter på målingene",
  raise_hold: "60 s mellom økninger",
  lower_hold: "15 s mellom små senkinger",
  soft_limit: "sparer kall",
  pause: "pause fra Easee",
  step: "mindre enn minste steg",
};

const REASONS = {
  no_charger: "Ingen lader",
  off: "Av",
  disconnected: "Ikke tilkoblet",
  waiting: "Venter på billige timer",
  cap_missing: "Ladetak mangler",
  no_capacity: "Ikke plass nå",
  limited: "Begrenset av effekt",
  charging: "Lader",
  planned: "Lader etter plan",
  full: "Ferdig ladet",
  sensor_fault: "Målefeil – stoppet",
  emergency: "Nødstopp",
  fire: "Brannalarm – stoppet",
  cooking: "Gir plass til komfyren",
  manual: "Styres ikke",
};
const WATER = {
  off: "Av",
  needed: "Må varme",
  opportunity: "Varmer i billig time",
  no_room: "Venter på plass",
  shed: "Koblet ut",
  satisfied: "Varm nok",
  waiting: "Venter",
  scheduled_on: "På etter plan",
  scheduled_off: "Av etter plan",
  finishing: "Varmer ferdig før av",
  yield_car: "Pause for billading",
  staggered: "Venter på myk innkobling",
  planned: "Varmer etter plan",
  full: "Full",
  extending: "Varmer ferdig etter blokken",
  checking: "Sjekker om den trenger varme",
  cooking: "Gir plass til komfyren",
  vacation: "Ferie (av)",
  vacation_boost: "Fyller før hjemkomst",
  vacation_cheap: "Ferie (billig time)",
  vacation_wait: "Ferie (venter på billig time)",
  manual: "Styres ikke (termostaten)",
};
const ORDER_NAMES = { low: "lav", medium: "medium", water: "bereder" };
const MODES = [
  ["off", "Av"],
  ["smart", "Smart"],
  ["plan", "Klar til avreise"],
  ["on", "Lad nå"],
];
const STATUS = {
  running: "Går",
  switching: "Bytter",
  blocked: "Sperret",
  disabled: "Avslått",
  partial: "Delvis på",
};

const COLORS = {
  house: "var(--es-house)",
  allowed: "var(--es-limit)",
  car: "var(--es-car)",
  a: "var(--es-a)",
  b: "var(--es-b)",
  water: "var(--es-water)",
};

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const num = (v) => {
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : null;
};

const fmt = (v, digits = 0, unit = "") => {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  const s = v.toLocaleString("nb-NO", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return unit ? `${s} ${unit}` : s;
};

const kw = (w) => (w === null || w === undefined ? "–" : Math.abs(w) >= 1000 ? fmt(w / 1000, 2, "kW") : fmt(w, 0, "W"));

const clock = (d) => d.toLocaleTimeString("nb-NO", { hour: "2-digit", minute: "2-digit" });

const HEATER_MODE = {
  auto: { label: "Auto", icon: "mdi:thermostat-auto", title: "Styres av listen" },
  on: { label: "Alltid på", icon: "mdi:radiator", title: "Alltid på" },
  off: { label: "Alltid av", icon: "mdi:radiator-off", title: "Alltid av" },
};

class EffektstyringPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._info = null;
    this._entryId = null;
    this._history = {};
    this._range = 6;
    this._charts = {};
    this._lastRender = 0;
    this._pending = null;
    this._error = null;
    this._bound = false;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._loadInfo();
      this._timers = [
        // Ikke spør mens fanen ligger i bakgrunnen: vi henter når den vises igjen
        setInterval(() => !document.hidden && this._loadInfo(), INFO_EVERY),
        setInterval(() => !document.hidden && this._loadHistory(), HISTORY_EVERY),
      ];
    }
    // Nytt varsel: hent loggen med en gang
    const id = this.entry?.entities?.last_notification;
    const stamp = id && hass.states[id]?.last_updated;
    if (stamp && this._notifStamp && stamp !== this._notifStamp) this._loadInfo();
    if (stamp) this._notifStamp = stamp;
    this._schedule();
  }

  get hass() {
    return this._hass;
  }

  set narrow(value) {
    this._narrow = value;
    this._schedule();
  }

  set panel(value) {
    this._panel = value;
  }

  // HA gir siden ruten: /effektstyring, /effektstyring/innstillinger eller /effektstyring/lading
  set route(value) {
    this._route = value;
    const [view, sub] = parsePath(value?.path);
    if (view !== (this._view || "") || sub !== (this._sub || "")) {
      this._view = view;
      this._sub = sub;
      this._viewChanged = true;
      this._schedule(true);
    }
  }

  get _settingsOpen() {
    return this._view === "settings";
  }

  _navigate(path) {
    const base = `/${this._panel?.url_path || "effektstyring"}`;
    history.pushState(null, "", `${base}${path}`);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  _showSettings(open) {
    this._showView(open ? "settings" : "");
  }

  _showView(view, sub = "") {
    if (view === (this._view || "") && sub === (this._sub || "")) return;
    const from = this._view || "";
    const fromSub = this._sub || "";
    this._view = view;
    this._sub = sub;
    this._viewChanged = true;
    const path = `${PATHS[view] || ""}${sub ? `/${sub}` : ""}`;
    // Tilbake skal gå til forsiden av Oversikt, så Oppsett der legges ikke i historikken
    if (!from) this._pushed = false;
    if (view && !from && !fromSub) {
      this._pushed = true;
      this._navigate(path);
    } else if (!view && this._pushed) {
      this._pushed = false;
      history.back();
    } else {
      history.replaceState(null, "", `/${this._panel?.url_path || "effektstyring"}${path}`);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: true } }));
    }
    this._schedule(true);
  }

  connectedCallback() {
    if (!this._bound) this._bind();
    if (!this._resize) {
      this._resize = new ResizeObserver(() => {
        const width = this.clientWidth;
        if (Math.abs(width - (this._width || 0)) > 16) {
          this._width = width;
          this._schedule(true);
        }
      });
    }
    this._resize.observe(this);
    if (!this._onVisible) {
      this._onVisible = () => {
        if (!document.hidden) this._loadInfo();
      };
    }
    document.addEventListener("visibilitychange", this._onVisible);
    this._schedule(true);
  }

  disconnectedCallback() {
    this._resize?.disconnect();
    if (this._onVisible) document.removeEventListener("visibilitychange", this._onVisible);
    this._stopWaiting();
    (this._timers || []).forEach(clearInterval);
    this._timers = null;
    // Kobles til igjen ved neste besøk
    this._hass = this._hass && null;
  }

  // ------------------------------------------------------------------ data

  get entry() {
    const entries = this._info?.entries || [];
    return entries.find((e) => e.entry_id === this._entryId) || entries[0] || null;
  }

  async _loadInfo() {
    if (!this._hass) return;
    try {
      const result = await this._hass.callWS({ type: "effektstyring/info" });
      if (!result.entries.length && this._info?.entries.length && Date.now() < (this._reloadUntil || 0)) {
        // Starter på nytt etter en endring i oppsettet: behold siden til den er klar
        setTimeout(() => this._loadInfo(), 1000);
        return;
      }
      const changed = !this._info || this._info.entries.map((e) => e.entry_id).join() !== result.entries.map((e) => e.entry_id).join();
      this._info = result;
      this._error = null;
      if (changed || !Object.keys(this._history).length) this._loadHistory();
    } catch (err) {
      if (connectionLost(err)) {
        // Forbindelsen kommer tilbake av seg selv: behold det vi har og hent da
        this._waitForConnection();
      } else {
        this._error = errorText(err) || "ukjent feil";
      }
    }
    this._schedule(true);
  }

  _waitForConnection() {
    const conn = this._hass?.connection;
    if (!conn || this._waitingConn) return;
    this._waitingConn = conn;
    this._onReady = () => {
      this._stopWaiting();
      this._loadInfo();
      this._loadHistory();
    };
    conn.addEventListener("ready", this._onReady);
  }

  _stopWaiting() {
    if (this._waitingConn && this._onReady) {
      this._waitingConn.removeEventListener("ready", this._onReady);
    }
    this._waitingConn = null;
    this._onReady = null;
  }

  _historyEntities() {
    const e = this.entry;
    if (!e) return [];
    const ids = [
      e.sources.house,
      e.entities.allowed_power,
      e.sources.charger_power,
      e.entities.power_a,
      e.entities.power_b,
      e.sources.water_power,
      e.sources.current,
      e.entities.hour_projected,
    ];
    return [...new Set(ids.filter(Boolean))];
  }

  async _loadHistory() {
    const ids = this._historyEntities();
    if (!this._hass || !ids.length) return;
    const end = new Date();
    const start = new Date(end.getTime() - 24 * 3600 * 1000);
    try {
      const result = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        entity_ids: ids,
        minimal_response: true,
        no_attributes: true,
        significant_changes_only: false,
      });
      const history = {};
      for (const id of ids) {
        const rows = result[id] || [];
        history[id] = rows
          .map((r) => [Math.round((r.lu ?? r.lc ?? 0) * 1000) || Date.parse(r.last_updated || r.last_changed), num(r.s ?? r.state)])
          .filter((p) => Number.isFinite(p[0]));
      }
      this._history = history;
    } catch (err) {
      // Historikk er ikke tilgjengelig (recorder av): grafene viser bare levende verdier
      this._history = this._history || {};
    }
    this._schedule(true);
  }

  _state(id) {
    return id ? this._hass?.states?.[id] : undefined;
  }

  _val(id) {
    const s = this._state(id);
    return s ? num(s.state) : null;
  }

  _str(id) {
    const s = this._state(id);
    return s ? s.state : null;
  }

  _ent(key) {
    return this.entry?.entities?.[key];
  }

  _series(id, hours, history = this._history) {
    if (!id) return [];
    const since = Date.now() - hours * 3600 * 1000;
    const rows = ((history || {})[id] || []).slice();
    const live = this._val(id);
    if (live !== null) rows.push([Date.now(), live]);
    // Siste verdi før vinduet starter, så linjen begynner i kanten
    let startValue = null;
    const out = [];
    for (const [t, v] of rows) {
      if (t < since) {
        startValue = v;
        continue;
      }
      out.push([t, v]);
    }
    if (startValue !== null) out.unshift([since, startValue]);
    return bucket(out, since, Date.now(), 360);
  }

  // ------------------------------------------------------------------ handlinger

  _bind() {
    this._bound = true;
    const root = this.shadowRoot;
    root.addEventListener("click", (ev) => {
      const el = ev.target.closest("[data-action]");
      if (!el) return;
      // Felt inni et klikkbart kort (avreise, «Lad til») skal ikke åpne fanen
      const ctl = ev.target.closest("input, select, textarea, label");
      if (ctl && ctl !== el && el.contains(ctl)) return;
      this._action(el.dataset.action, el.dataset, el);
    });
    root.addEventListener("change", (ev) => {
      const el = ev.target.closest("[data-change]");
      if (!el) return;
      this._change(el.dataset.change, el);
    });
    // Temperatur i tabellen: lagres et halvt sekund etter siste tastetrykk
    root.addEventListener("input", (ev) => {
      const el = ev.target;
      // Valgt fra forslagslisten: legg til med en gang
      if (el.matches?.('input[data-change$="-add"]') && this._hass?.states?.[el.value]) {
        this._change(el.dataset.change, el);
        return;
      }
      if (!el.matches?.('input[data-change="hctl"][data-field="normal"], input[data-change="hctl"][data-field="day"]')) return;
      this._inputTimers = this._inputTimers || {};
      clearTimeout(this._inputTimers[el.dataset.entity]);
      this._inputTimers[el.dataset.entity] = setTimeout(() => this._change("hctl", el), 500);
    });
    root.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && ev.target.matches("input[data-change]")) ev.target.blur();
      if (ev.key === "Escape" && this._notifOpen) {
        this._notifOpen = false;
        this._markRead();
      } else if (ev.key === "Escape" && this._problemsOpen) {
        this._problemsOpen = false;
        this._schedule(true);
      } else if (ev.key === "Escape" && this._view && !ev.target.matches("input, select")) {
        this._showView("");
      }
    });
    // Hold inne på et element med data-hold: åpne entiteten i stedet for å klikke
    root.addEventListener("pointerdown", (ev) => {
      const el = ev.target.closest("[data-hold]");
      if (!el) return;
      clearTimeout(this._holdTimer);
      this._holdTimer = setTimeout(() => {
        this._held = true;
        this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: el.dataset.hold }, bubbles: true, composed: true }));
      }, 500);
    });
    for (const type of ["pointerup", "pointerleave", "pointercancel"]) root.addEventListener(type, () => clearTimeout(this._holdTimer));
    root.addEventListener("contextmenu", (ev) => {
      if (ev.target.closest("[data-hold]")) ev.preventDefault();
    });
    root.addEventListener(
      "click",
      (ev) => {
        if (this._held) {
          this._held = false;
          ev.stopPropagation();
          ev.preventDefault();
        }
      },
      true
    );
    // Verdier i grafene: mus over, eller trykk og dra på mobil
    root.addEventListener("pointermove", (ev) => this._hover(ev));
    root.addEventListener("pointerdown", (ev) => this._hover(ev));
    // Forklaringene (ⓘ) åpnes mot venstre når de ellers ville gått utenfor skjermen
    const placeTip = (ev) => {
      const tip = ev.target?.closest?.(".info");
      if (!tip) return;
      const r = tip.getBoundingClientRect();
      tip.classList.toggle("flip", r.left + 340 > document.documentElement.clientWidth);
    };
    root.addEventListener("pointerover", placeTip);
    root.addEventListener("focusin", placeTip);
    this.addEventListener("mouseleave", () => this._hideTip());
  }

  _call(domain, service, data) {
    return this._hass.callService(domain, service, data).catch((err) => {
      this._toast(errorText(err) || "Handlingen feilet");
    });
  }

  _action(action, data) {
    switch (action) {
      case "press":
        this._call("button", "press", { entity_id: data.entity });
        break;
      case "toggle":
        this._call("homeassistant", "toggle", { entity_id: data.entity });
        break;
      case "mode":
        this._call("select", "select_option", { entity_id: data.entity, option: data.value });
        break;
      case "tl-filter":
        this._tlFilter = data.value;
        this._tlMore = false;
        this._schedule(true);
        break;
      case "learn-filter":
        this._learnFilter = data.value;
        this._learnMore = false;
        this._schedule(true);
        break;
      case "learn-more":
        this._learnMore = true;
        this._schedule(true);
        break;
      case "tl-more":
        this._tlMore = true;
        this._schedule(true);
        break;
      case "opt-toggle":
        this._setOption(data.key, !!data.value);
        break;
      case "hctl-sleep-remove": {
        const h = (this.entry?.heaters || []).find((x) => x.entity_id === data.entity);
        this._setSleep(data.entity, (h?.sleep || []).filter((id) => id !== data.value));
        break;
      }
      case "setup-remove":
        this._setupChoose(data, (list) => {
          const field = this.entry?.settings?.setup?.fields.find((f) => f.key === data.key);
          const many = data.key === "openings" || field?.many;
          return many ? list.filter((id) => id !== data.value) : null;
        });
        break;
      case "set-topic":
        this._setTopic = { ...(this._setTopic || {}), [this._view || ""]: data.value };
        this._schedule(true);
        break;
      case "setup-discard":
        this._setupDraft = null;
        this._schedule(true);
        break;
      case "setup-save":
        this._setupSave();
        break;
      case "vac-ent-remove":
        this._setupSet(data.field, (this._setupValue(data.field) || []).filter((id) => id !== data.value));
        break;
      case "opt-ent-remove": {
        const current = this.entry?.settings?.values?.[data.key] || [];
        this._setOption(data.key, current.filter((id) => id !== data.value));
        break;
      }
      case "open-settings":
        this._showSettings(true);
        break;
      case "close-settings":
        this._showView("");
        break;
      case "open-charge-stats":
        this._showView("car", "statistikk");
        break;
      case "open-graphs":
        this._showView("power", "grafer");
        break;
      case "open-cost":
        this._showView("power", "kostnad");
        break;
      case "open-tiers":
        this._showView("power", "kapasitet");
        break;
      case "vac-now":
        this._vacation({ action: "now" });
        break;
      case "vac-stop":
        this._vacation({ action: "stop" });
        break;
      case "vac-del":
        this._vacation({ action: "delete", trip_id: data.id });
        break;
      case "vac-add": {
        const d = this._vacDraftValues();
        if (!d.from || !d.to) {
          this._toast("Velg dato for avreise og hjemkomst");
          break;
        }
        this._vacation({ action: "add", name: d.name || "Ferie", start: `${d.from}T${d.fromTime}:00`, end: `${d.to}T${d.toTime}:00` }).then((ok) => {
          if (ok) {
            this._vacDraft = {};
            this._schedule(true);
          }
        });
        break;
      }
      case "hour-forecast": {
        let cur = "on";
        try {
          cur = localStorage.getItem("es-hour-forecast") === "off" ? "off" : "on";
          localStorage.setItem("es-hour-forecast", cur === "off" ? "on" : "off");
        } catch (err) {
          this._fcOff = !this._fcOff;
        }
        this._schedule(true);
        break;
      }
      case "hour-day":
        this._hourDay = data.value;
        this._schedule(true);
        break;
      case "use-period":
        this._usePeriod = data.value;
        this._schedule(true);
        break;
      case "use-sort":
        this._useSort = data.value;
        this._schedule(true);
        break;
      case "forget":
        if (this._forgetArmed === data.area) {
          this._forgetArmed = null;
          this._hass
            .callWS({ type: "effektstyring/forget", entry_id: this.entry.entry_id, area: data.area })
            .then(() => this._loadInfo())
            .catch((err) => console.error("Effektstyring: glem", err));
        } else {
          this._forgetArmed = data.area;
          clearTimeout(this._forgetTimer);
          this._forgetTimer = setTimeout(() => {
            this._forgetArmed = null;
            this._schedule(true);
          }, 5000);
        }
        this._schedule(true);
        break;
      case "tab":
        this._showView(data.view || "", data.sub || "");
        break;
      case "subtab":
        this._showView(this._view || "", data.sub || "");
        break;
      case "graph-range":
        this._gRange = Number(data.value);
        this._gLoaded = null;
        this._schedule(true);
        break;
      case "cs-filter":
        this._csFilter = data.value;
        this._schedule(true);
        break;
      case "open-notifications":
        this._notifOpen = true;
        this._schedule(true);
        break;
      case "close-notifications":
        this._notifOpen = false;
        this._markRead();
        break;
      case "mark-read":
        this._markRead();
        break;
      case "range":
        this._range = Number(data.value);
        this._schedule(true);
        break;
      case "saved-mode":
        this._savedMode = data.value;
        this._schedule(true);
        break;
      case "cost-month":
        this._costMonth = data.value;
        this._schedule(true);
        break;
      case "temp-edit":
        this._tempEdit = !this._tempEdit;
        this._tempOrder = null;
        if (!this._tempEdit) this._tempPending = {};
        this._schedule(true);
        break;
      case "tstep": {
        const h = (this.entry?.heaters || []).find((x) => x.entity_id === data.entity) || (this.entry?.floors || []).find((x) => x.entity_id === data.entity);
        if (!h) break;
        this._tempPending = this._tempPending || {};
        const live = num(this._state(h.entity_id)?.attributes?.temperature);
        const base = this._tempPending[h.entity_id] ?? h.normal ?? live ?? h.setpoint ?? 21;
        const value = Math.min(35, Math.max(5, Math.round((base + parseFloat(data.delta)) * 2) / 2));
        this._tempPending[h.entity_id] = value;
        this._schedule(true);
        clearTimeout(this._tempTimers?.[h.entity_id]);
        this._tempTimers = this._tempTimers || {};
        this._tempTimers[h.entity_id] = setTimeout(() => {
          this._hass
            .callWS({ type: "effektstyring/heater_control", entry_id: this.entry.entry_id, entity_id: h.entity_id, normal: value })
            .then(() => {
              this._toast(`${h.name || h.entity_id}: ${fmt(value, 1, "°C")} lagret`);
              setTimeout(() => this._loadInfo(), 800);
            })
            .catch((err) => this._toast(`${h.name || h.entity_id}: ${errorText(err) || "kunne ikke lagre"}`));
        }, 700);
        break;
      }
      case "set-toggle": {
        this._setOpen = this._setOpen || this._loadSetOpen();
        const name = data.sec;
        if (this._setOpen.has(name)) this._setOpen.delete(name);
        else this._setOpen.add(name);
        try {
          localStorage.setItem("es-set-open", JSON.stringify([...this._setOpen]));
        } catch (err) {
          /* ingen lagring */
        }
        this._schedule(true);
        break;
      }
      case "noop":
        break;
      case "problems":
        this._problemsOpen = !this._problemsOpen;
        this._schedule(true);
        break;
      case "more":
        this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: data.entity }, bubbles: true, composed: true }));
        break;
      default:
        break;
    }
  }

  _change(kind, el) {
    if (kind === "select") {
      this._call("select", "select_option", { entity_id: el.dataset.entity, option: el.value });
    } else if (kind === "entry") {
      this._entryId = el.value;
      this._history = {};
      this._loadHistory();
      this._schedule(true);
    } else if (kind === "number") {
      const value = parseFloat(String(el.value).replace(",", "."));
      if (Number.isFinite(value)) this._call("number", "set_value", { entity_id: el.dataset.entity, value });
    } else if (kind === "opt") {
      let value = el.value;
      if (el.dataset.type === "number" && value !== "") {
        const n = parseFloat(String(value).replace(",", "."));
        if (Number.isFinite(n)) value = n;
      }
      this._setOption(el.dataset.key, value);
    } else if (kind === "hctl-sleep-add") {
      const id = this._entityFrom(el.value);
      if (!id) return;
      const h = (this.entry?.heaters || []).find((x) => x.entity_id === el.dataset.entity);
      const current = h?.sleep || [];
      el.value = "";
      el.blur(); // så brikken tegnes med en gang
      if (!current.includes(id)) this._setSleep(el.dataset.entity, [...current, id]);
    } else if (kind === "setup") {
      const n = el.dataset.type === "number" ? parseFloat(String(el.value).replace(",", ".")) : null;
      if (el.dataset.type === "number" && !Number.isFinite(n)) return;
      this._setupSet(el.dataset.key, n ?? (el.value || null));
    } else if (kind === "setup-check") {
      this._setupChoose(el.dataset, (list) => (el.checked ? [...list, el.value] : list.filter((v) => v !== el.value)));
    } else if (kind === "setup-pick") {
      const v = el.value;
      if (!v) return;
      el.value = "";
      el.blur();
      this._setupChoose(el.dataset, (list) => [...list, v]);
    } else if (kind === "setup-add") {
      const id = this._entityFrom(el.value);
      if (!id) return;
      const many = !!el.dataset.many;
      el.value = "";
      el.blur(); // så brikken tegnes med en gang
      this._setupChoose(el.dataset, (list) => (many ? [...list.filter((x) => x !== id), id] : id));
    } else if (kind === "vac-setup") {
      this._setupSet(el.dataset.field, el.value.trim() || null);
    } else if (kind === "vac-ent-add") {
      const id = this._entityFrom(el.value);
      if (!id) return;
      const current = this._setupValue(el.dataset.field) || [];
      el.value = "";
      el.blur(); // så brikken tegnes med en gang
      if (!current.includes(id)) this._setupSet(el.dataset.field, [...current, id]);
    } else if (kind === "opt-ent-add") {
      // Godta både entitets-id og navnet slik det vises
      const id = this._entityFrom(el.value);
      if (!id) return;
      const current = this.entry?.settings?.values?.[el.dataset.key] || [];
      if (!current.includes(id)) this._setOption(el.dataset.key, [...current, id]);
      el.value = "";
      el.blur();
    } else if (kind === "opt-list") {
      const boxes = this.shadowRoot.querySelectorAll(`input[data-change="opt-list"][data-key="${el.dataset.key}"]`);
      this._setOption(el.dataset.key, Array.from(boxes).filter((b) => b.checked).map((b) => b.value));
    } else if (kind === "hctl") {
      const msg = { type: "effektstyring/heater_control", entry_id: this.entry.entry_id, entity_id: el.dataset.entity };
      const field = el.dataset.field;
      if (field === "night") {
        const raw = String(el.value).trim();
        const n = parseFloat(raw.replace(",", "."));
        if (raw && !Number.isFinite(n)) return;
        msg.night = raw ? n : null;
      } else if (field === "lower" || field === "boost" || field === "normal" || field === "day") {
        const n = parseFloat(String(el.value).replace(",", "."));
        if (!Number.isFinite(n)) return;
        msg[field] = n;
      } else msg[field] = el.value || null;
      if (field === "normal" || field === "day") {
        // Samme verdi to ganger (tastetrykk og så forlatt feltet): send én gang
        clearTimeout(this._inputTimers?.[el.dataset.entity]);
        this._sentNormal = this._sentNormal || {};
        const key = `${el.dataset.entity}:${field}`;
        const last = this._sentNormal[key];
        if (last && last.v === msg[field] && Date.now() - last.t < 5000) return;
        this._sentNormal[key] = { v: msg[field], t: Date.now() };
      }
      const h = (this.entry?.heaters || []).find((x) => x.entity_id === el.dataset.entity);
      const name = h?.name || el.dataset.entity;
      this._hass
        .callWS(msg)
        .then(() => {
          if (field === "normal" || field === "day") this._toast(`${name}: ${fmt(msg[field], 1, "°C")} lagret`);
          setTimeout(() => this._loadInfo(), 600);
        })
        .catch((err) => {
          if (field === "normal" || field === "day") delete this._sentNormal[`${el.dataset.entity}:${field}`];
          this._toast(`${name}: ${errorText(err) || "kunne ikke lagre"}`);
        });
    } else if (kind === "vac-draft") {
      this._vacDraft = { ...(this._vacDraft || {}), [el.dataset.field]: el.value };
    } else if (kind === "vac-dev") {
      const msg = { action: "device", entity_id: el.dataset.entity };
      if (el.dataset.field === "temp") {
        const n = parseFloat(String(el.value).replace(",", "."));
        if (!Number.isFinite(n)) return;
        msg.temp = n;
      } else if (el.type === "checkbox") msg[el.dataset.field] = el.checked;
      else msg[el.dataset.field] = el.value;
      this._vacation(msg);
    } else if (kind === "time") {
      if (el.value) this._call("time", "set_value", { entity_id: el.dataset.entity, time: `${el.value}:00` });
    }
  }

  async _vacation(msg) {
    const e = this.entry;
    if (!e) return false;
    this._reloadUntil = Date.now() + 30000;
    try {
      await this._hass.callWS({ type: "effektstyring/vacation", entry_id: e.entry_id, ...msg });
      setTimeout(() => this._loadInfo(), 400);
      return true;
    } catch (err) {
      this._toast(errorText(err) || "Kunne ikke lagre");
      return false;
    }
  }

  // Valgene på Ferie-fanen, med det som ikke er lagret ennå
  _vacConfigured() {
    const get = (key) => this._setupValue(key);
    return { extra: get("vacation_extra") || [], persons: get("vacation_persons") || [], proximity: get("vacation_proximity") || [], calendar: get("vacation_calendar"), keyword: get("vacation_keyword") };
  }

  _vacDraftValues() {
    const v = this.entry?.settings?.values || {};
    const d = this._vacDraft || {};
    return {
      name: d.name || "",
      from: d.from || "",
      fromTime: d.fromTime || String(v.vacation_depart || "10:00").slice(0, 5),
      to: d.to || "",
      toTime: d.toTime || String(v.vacation_return || "12:00").slice(0, 5),
    };
  }

  _infoTip(text) {
    if (!text) return "";
    return `<span class="info" tabindex="0" role="button" data-action="noop" aria-label="Slik virker det" data-tip="${esc(text)}"><ha-icon icon="mdi:information-outline"></ha-icon></span>`;
  }

  async _setOption(key, value) {
    const e = this.entry;
    if (!e) return;
    try {
      const result = await this._hass.callWS({ type: "effektstyring/set_option", entry_id: e.entry_id, key, value });
      if (e.settings) e.settings.values[key] = result?.value ?? value;
      if (key in (e.options || {})) e.options[key] = result?.value ?? value;
      this._loadInfo();
    } catch (err) {
      this._toast(errorText(err) || "Kunne ikke lagre");
      this._schedule(true);
    }
  }

  async _markRead() {
    const e = this.entry;
    if (!e) return;
    const list = e.notifications;
    if (list?.unread) {
      list.items.forEach((n) => (n.read = true));
      list.unread = 0;
      try {
        await this._hass.callWS({ type: "effektstyring/mark_read", entry_id: e.entry_id });
      } catch (err) {
        this._toast(errorText(err) || "Kunne ikke merke som lest");
      }
    }
    this._schedule(true);
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  // ------------------------------------------------------------------ hover i grafer

  _hover(ev) {
    const box = ev.target.closest?.("[data-chart]");
    if (!box) return this._hideTip();
    const chart = this._charts[box.dataset.chart];
    if (!chart) return;
    const rect = box.querySelector("svg").getBoundingClientRect();
    const x = ((ev.clientX - rect.left) / rect.width) * chart.w;
    if (x < chart.left || x > chart.w - chart.right) return this._hideTip();
    const tip = box.querySelector(".tip");
    const line = box.querySelector(".cursor");
    if (chart.kind === "bar") {
      const index = Math.floor((x - chart.left) / chart.step);
      const bar = chart.bars[index];
      if (!bar) return this._hideTip();
      tip.innerHTML = bar.html
        ? `<b>${esc(bar.label)}</b>${bar.html}`
        : `<b>${esc(bar.label)}</b><div>${bar.value === null || bar.value === undefined ? "ingen data" : fmt(bar.value, bar.unit === "kr" ? 0 : 2, bar.unit || "kWh")}${bar.top ? " · topp 3" : ""}${bar.note ? ` · ${esc(bar.note)}` : ""}</div>`;
      this._placeTip(box, tip, ((chart.left + (index + 0.5) * chart.step) / chart.w) * rect.width);
      return;
    }
    const t = chart.t0 + ((x - chart.left) / (chart.w - chart.left - chart.right)) * (chart.t1 - chart.t0);
    const vals = chart.series.map((s) => valueAt(s.points, t));
    const rows = chart.series
      .map((s, i) => (vals[i] === null ? "" : `<div><i style="background:${s.color}"></i>${esc(s.name)} <b>${chart.format(vals[i])}</b></div>`))
      .join("");
    const sum = chart.stack ? vals.reduce((a, v) => a + (v || 0), 0) : null;
    const when = chart.days ? `${new Date(t).toLocaleDateString("nb-NO", { weekday: "short", day: "numeric" })} ${clock(new Date(t))}` : clock(new Date(t));
    tip.innerHTML = `<b>${when}</b>${rows}${sum !== null ? `<div class="tip-sum">Sum <b>${chart.format(sum)}</b></div>` : ""}`;
    line.setAttribute("x1", x);
    line.setAttribute("x2", x);
    line.style.opacity = 1;
    this._placeTip(box, tip, (x / chart.w) * rect.width);
  }

  _placeTip(box, tip, px) {
    tip.style.opacity = 1;
    const width = tip.offsetWidth;
    const max = box.clientWidth - width - 4;
    // Til høyre for markøren, eller til venstre når det ikke er plass
    const left = px + 14 + width > box.clientWidth ? px - 14 - width : px + 14;
    tip.style.left = `${Math.max(4, Math.min(max, left))}px`;
  }

  // Grafene tegnes i bredden de faktisk får, så tekst og tall ikke krympes
  _chartW(key) {
    const known = this._cw?.[key];
    if (known) return known;
    const page = Math.min(this.clientWidth || 1000, 1400);
    return Math.max(280, Math.round(page - (page <= 600 ? 24 + 28 : 32 + 34)));
  }

  _measureCharts() {
    this._cw = this._cw || {};
    let changed = false;
    for (const el of this.shadowRoot.querySelectorAll(".chart[data-cw]")) {
      const w = Math.floor(el.clientWidth);
      if (w < 120) continue;
      if (Number(el.dataset.w) !== w) {
        this._cw[el.dataset.cw] = w;
        changed = true;
      }
    }
    return changed;
  }

  _hideTip() {
    this.shadowRoot.querySelectorAll(".tip").forEach((t) => (t.style.opacity = 0));
    this.shadowRoot.querySelectorAll(".cursor").forEach((l) => (l.style.opacity = 0));
  }

  // ------------------------------------------------------------------ tegning

  _schedule(force = false) {
    if (this._pending && !force) return;
    if (this._pending) clearTimeout(this._pending);
    const wait = force ? 0 : Math.max(0, RENDER_MIN_GAP - (Date.now() - this._lastRender));
    this._pending = setTimeout(() => {
      this._pending = null;
      // Ikke tegn på nytt mens noen skriver i et felt
      const active = this.shadowRoot.activeElement;
      if (active && active.matches("input, select")) {
        this._schedule();
        return;
      }
      this._render();
    }, wait);
  }

  _render() {
    this._lastRender = Date.now();
    if (!this._hass) return;
    const e = this.entry;
    this._charts = {};
    let body;
    if (this._error && !this._info) {
      body = `<div class="empty"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><p>Kunne ikke hente data: ${esc(this._error)}</p></div>`;
    } else if (!this._info) {
      body = `<div class="empty"><p>Laster …</p></div>`;
    } else if (!e) {
      body = `<div class="empty"><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon><p>Effektstyring er ikke satt opp ennå.</p><p class="muted">Innstillinger → Enheter og tjenester → Legg til integrasjon → Effektstyring</p></div>`;
    } else if (this._settingsOpen) {
      body = this._settingsPage(e);
    } else if (this._sub === "oppsett" && this._view !== "vacation") {
      body = this._tabSetup(e, this._view || "");
    } else if (this._view === "car") {
      body = this._carPage(e, this._sub || "");
    } else if (this._view === "power") {
      body = this._powerPage(e, this._sub || "");
    } else if (this._view === "heat") {
      body = this._heatPage(e, this._sub || "");
    } else if (this._view === "vacation") {
      body = this._vacationPage(e, this._sub || "");
    } else if (this._view === "vent") {
      body = this._ventPage(e);
    } else {
      body = this._overviewPage(e);
    }
    const entries = this._info?.entries || [];
    const picker =
      entries.length > 1
        ? `<select class="picker" data-change="entry">${entries
            .map((x) => `<option value="${esc(x.entry_id)}" ${x.entry_id === e?.entry_id ? "selected" : ""}>${esc(x.title)}</option>`)
            .join("")}</select>`
        : "";
    const status = e ? this._str(e.entities.status) : null;
    const issues = e ? this._issues(e) : { count: 0 };
    const chips = e
      ? `<span class="chip ${status === "running" ? "ok quiet" : status === "blocked" || status === "partial" ? "warn" : ""}">${esc(STATUS[status] || status || "–")}</span>${
          issues.count
            ? `<button class="chip bad chip-btn2" data-action="problems" data-hold="${esc(issues.hold)}" aria-expanded="${!!this._problemsOpen}" title="Trykk: hva er galt. Hold inne: sensoren">${issues.label}${issues.count > 1 ? ` · ${issues.count}` : ""}</button>`
            : ""
        }`
      : "";
    const settings = !!(e && this._view === "settings");
    const viewTitle = "Innstillinger";
    const problemBox = e && issues.count && this._problemsOpen ? this._problemBox(e, issues) : "";
    const tabs = e && !settings ? this._tabs(e) : "";
    const subtabs = e ? this._subtabs(e) : "";
    const html = `
      <div class="toolbar">
        ${settings ? `<button class="icon-btn" data-action="close-settings" aria-label="Tilbake" title="Tilbake"><ha-icon icon="mdi:arrow-left"></ha-icon></button>` : `<ha-menu-button></ha-menu-button>`}
        <div class="title">${settings ? viewTitle : `Effektstyring${e && entries.length === 1 && e.title !== "Effektstyring" ? `<span class="muted"> · ${esc(e.title)}</span>` : ""}`}</div>
        ${picker}
        <div class="chips">${settings ? "" : chips}</div>
        ${e ? this._bell(e) : ""}
        ${e && !settings ? `<button class="icon-btn" data-action="open-settings" aria-label="Innstillinger" title="Innstillinger"><ha-icon icon="mdi:cog"></ha-icon></button>` : ""}
      </div>
      ${tabs}
      <div class="content">${subtabs}${body}</div>
      ${problemBox}
      ${e && this._notifOpen ? this._notifications(e) : ""}`;
    // Oppdater det som er endret i stedet for å bytte ut alt: skroll, fokus og åpne lister beholdes
    let root = this.shadowRoot.getElementById("root");
    if (!root) {
      this.shadowRoot.innerHTML = `<style>${CSS}</style><div id="root"></div>`;
      root = this.shadowRoot.getElementById("root");
    }
    const next = document.createElement("template");
    next.innerHTML = html;
    morph(root, next.content);
    // Grafer som fikk en annen bredde enn de ble tegnet for: tegn på nytt med en gang
    if (this._measureCharts() && !this._remeasure) {
      this._remeasure = true;
      try {
        this._render();
      } finally {
        this._remeasure = false;
      }
      return;
    }
    if (this._viewChanged) {
      this._viewChanged = false;
      window.scrollTo(0, 0);
      this.scrollTop = 0;
    }
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    if (menu) {
      menu.hass = this._hass;
      menu.narrow = this._narrow;
    }
  }

  // ------------------------------------------------------------------ kort: alarmer

  // Alt som er galt: sensorer som er borte, måleren, laderen og ovnene. Vises bak merket øverst.
  _issues(e) {
    const sensors = (e.health || []).map((m) => {
      const since = m.since ? ` · borte siden ${this._sinceWhen(m.since)}` : "";
      return `<li data-action="more" data-entity="${esc(m.entity_id)}"><b>${esc(m.role)}</b> <span class="muted small">${esc(m.entity_id)}${since}</span><div class="muted small">${esc(m.consequence)}</div></li>`;
    });
    if (e.measured.fault) sensors.unshift(`<li><b>Strømmåleren</b><div class="muted small">Ingen måling: billadingen er stoppet til målingen er tilbake.</div></li>`);
    if (e.charger_failed) sensors.push(`<li><b>Laderen</b><div class="muted small">Easee svarer ikke. Prøver igjen.</div></li>`);
    const p = e.problems || {};
    const heaters = [];
    for (const d of p.deviations || []) {
      const since = d.since ? ` siden ${this._sinceWhen(d.since)}` : "";
      const dev = d.deviation !== null && d.deviation !== undefined ? `${d.deviation > 0 ? "+" : ""}${fmt(d.deviation, 1, "°")}` : "";
      heaters.push(`<li data-action="more" data-entity="${esc(d.entity_id)}"><b>${esc(d.name)}</b> ${d.kind === "warm" ? "for varm" : "for kald"} ${dev}${since}<div class="muted small">${d.kind === "warm" ? "Ovnen står på selv om rommet er varmt. Sjekk termostaten eller releet." : "Avviket har vart lenger enn «Forsinkelse før varsel». Sjekk vindu eller dør, settpunktet, eller om ovnen er for liten eller ikke slår seg på."}</div></li>`);
    }
    for (const x of p.hot || []) heaters.push(`<li><b>${esc(x.name)}</b>: brannfare, ${fmt(x.temp, 0, "°C")}<div class="muted small">Ovnen der er slått av til temperaturen er 5 grader under grensen i 10 minutter.</div></li>`);
    for (const name of p.unavailable || []) heaters.push(`<li><b>${esc(name)}</b> har ingen kontakt<div class="muted small">Termostaten svarer ikke (unavailable). Sjekk batteri eller Zigbee/wifi.</div></li>`);
    for (const name of p.failed || []) heaters.push(`<li><b>${esc(name)}</b>: siste kommando feilet<div class="muted small">Av eller på gikk ikke gjennom. Prøver igjen ved neste vurdering.</div></li>`);
    const problem = this._str(e.entities.problem) === "on";
    // Problem-sensoren kan være på før listen er hentet: tell den som én
    const count = sensors.length + heaters.length || (problem ? 1 : 0);
    return {
      sensors,
      heaters,
      count,
      label: e.measured.fault ? "Målefeil" : sensors.length && !heaters.length && !problem ? "Sensoralarm" : "Problem",
      hold: problem || !e.entities.sensor_alarm ? e.entities.problem : e.entities.sensor_alarm,
    };
  }

  _problemBox(e, issues = this._issues(e)) {
    const part = (title, icon, rows) => (rows.length ? `<div class="pb-part"><div class="pb-head"><ha-icon icon="${icon}"></ha-icon>${title}</div><ul class="alarms">${rows.join("")}</ul></div>` : "");
    const body = part("Sensorer og måling", "mdi:access-point-network-off", issues.sensors) + part("Ovner", "mdi:radiator", issues.heaters) || `<ul class="alarms"><li>Ingen problemer nå.</li></ul>`;
    const links = [
      issues.heaters.length || this._str(e.entities.problem) === "on" ? `<button class="text-btn" data-action="more" data-entity="${esc(e.entities.problem)}">Problem-sensoren</button>` : "",
      issues.sensors.length && e.entities.sensor_alarm ? `<button class="text-btn" data-action="more" data-entity="${esc(e.entities.sensor_alarm)}">Sensoralarm</button>` : "",
    ].join("");
    // Som et vindu over siden, så det synes uansett hvor langt ned du har rullet
    return `<div class="dialog-backdrop" data-action="problems"></div>
    <div class="dialog problem-dialog" role="dialog" aria-modal="true" aria-label="Hva er galt">
      <div class="dialog-head"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><h2>Hva er galt</h2><span class="spacer"></span><button class="icon-btn" data-action="problems" aria-label="Lukk"><ha-icon icon="mdi:close"></ha-icon></button></div>
      <div class="dialog-body">${body}${links ? `<div class="pb-links">${links}</div>` : ""}</div>
    </div>`;
  }

  _cardFire(e) {
    const f = e.fire;
    if (!f || !f.active) return "";
    const since = f.since ? this._sinceWhen(f.since) : "";
    const still = f.sensors.length ? `Utløst nå: ${esc(f.sensors.join(", "))}.` : "Røykvarslerne er stille.";
    const btn = e.entities.fire_reset ? this._button(e.entities.fire_reset, "Gjenopprett etter brannalarm", "mdi:fire-off") : "";
    return `<section class="card wide alarm fire">
      <header><ha-icon icon="mdi:fire-alert"></ha-icon><h2>Brannalarm</h2><span class="chip bad">siden ${since}</span></header>
      <p>Lader, ovner og bereder er slått av, og alle trinn er koblet ut. ${still}</p>
      ${f.sensors.length ? `<p class="muted small">Gjenoppretting går først når røykvarslerne er stille.</p>` : ""}
      <div class="controls">${btn}</div>
    </section>`;
  }

  // ------------------------------------------------------------------ kort: nå

  // Høyeste verdi siste 15 min: fra historikken, så fra hver oppdatering
  _cardNow(e) {
    const house = this._val(e.sources.house) ?? e.measured.house_w;
    const allowed = this._val(e.entities.allowed_power) ?? e.measured.allowed_w;
    const free = allowed !== null && house !== null ? allowed - house : null;
    const amps = e.measured.amps;
    const level = this._val(e.entities.load_level) ?? e.level;
    const share = allowed ? Math.min(house / allowed, 1.2) : 0;
    const ampShare = amps !== null ? Math.min(amps / e.fuse, 1.2) : 0;
    const limitBy = this._limitBy(e, allowed);
    const hourUsed = this._val(e.entities.hour_energy);
    const hourEst = this._val(e.entities.hour_projected);
    const t = e.tariff;
    const hourRate = e.measured.hour_rate_w ?? null;
    const hourBar = t && hourEst !== null ? Math.min(hourEst / Math.max(t.hour_allows, 0.01), 1.2) : null;
    // Høyeste i dag (fra midnatt), husket av integrasjonen
    const dm = e.measured.day_max || {};
    const top = (stored, live) => {
      const vals = [stored, live].filter((v) => v !== null && v !== undefined && Number.isFinite(v));
      return vals.length ? Math.max(...vals) : null;
    };
    const houseMax = top(dm.house, house);
    const ampsMax = top(dm.amps, amps);
    const todayKey = new Date().toLocaleDateString("sv-SE");
    const estMax = (e.daily_peaks || {})[todayKey] ?? null;
    const at = (iso) => (iso ? ` kl. ${clock(new Date(iso))}` : "");
    const peakText = (v, f, iso) => (v === null ? "" : `Høyeste i dag: ${f(v)}${at(iso)}`);
    const out = e.shed_out || (e.order || ["low", "medium"]).slice(0, level).map((x) => ORDER_NAMES[x] || x);
    const next = (e.shed_queue || []).slice(0, 4);
    // Over sikringen: nå, og perioder denne uka (fra integrasjonen)
    const fo = e.fuse_over || {};
    const overNow = fo.now || null;
    const overSecs = overNow ? Math.max(0, Math.round((Date.now() - Date.parse(overNow.start)) / 1000)) : 0;
    const dur = (s) => (s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min${Math.round(s % 60) ? ` ${Math.round(s % 60)} s` : ""}`);
    const fw = fo.week || {};
    const overList = (fo.log || []).slice(0, 5)
      .map((p) => `<li>${new Date(p.start).toLocaleDateString("nb-NO", { weekday: "short", day: "numeric" })} ${clock(new Date(p.start))} · ${dur(p.seconds)} · høyeste ${fmt(p.peak_a, 1, "A")}${p.emergency ? ` · <b class="neg">nødstopp</b>` : ""}</li>`)
      .join("");
    const overRow = overNow
      ? `<div class="fuse-over now"><ha-icon icon="mdi:alert"></ha-icon><span>Over sikringen i ${dur(overSecs)} · høyeste ${fmt(overNow.peak_a, 1, "A")}. Laster kobles ut etter prioritet. Nødstopp over ${fmt(fo.emergency_a, 0, "A")} eller etter ${dur(fo.emergency_after_s || 300)}.</span></div>`
      : fw.fuse_over
        ? `<details class="fuse-over"><summary>Over sikringen denne uka: <b>${fw.fuse_over} ${fw.fuse_over === 1 ? "gang" : "ganger"}</b> · høyeste ${fmt(fw.fuse_over_max_a, 1, "A")} · lengste ${dur(fw.fuse_over_longest_s || 0)}</summary>${overList ? `<ul>${overList}</ul>` : ""}</details>`
        : `<div class="row-split inline"><span>Over sikringen denne uka</span><b>aldri</b></div>`;
    const levelText =
      (out.length ? `Ute: ${out.join(", ")}` : "Ingen laster ute") +
      (next.length ? ` · Neste ut: ${next.map((n, i) => `${i + 1}. ${n}`).join(", ")}` : "");
        const fc = e.forecast || {};
    const ft = fc.tier;
    const ftShare = ft ? (ft.probabilities.find((p) => p.tier === ft.tier) || {}).share : null;
    const tierNow = !t
      ? ""
      : ft && ft.tier !== t.tier
        ? `${esc(t.label)} nå · ved månedsslutt ${esc(ft.label)}${ftShare ? ` (${fmt(ftShare * 100, 0)} %)` : ""}`
        : t.likely_tier > t.tier
          ? `ligger an til ${esc(t.likely_label)}`
          : `${esc(t.label)} · ${fmt(t.cost, 0, "kr")}`;
    const tm = fc.tomorrow;
    const tomorrow = tm && tm.cheap_start !== null && tm.cheap_start !== undefined
      ? `<div class="row-split inline"><span>I morgen</span><b>billigst kl. ${String(tm.cheap_start).padStart(2, "0")}–${String(tm.cheap_start + 3).padStart(2, "0")} · dyrest kl. ${String(tm.dear_hour).padStart(2, "0")}</b></div>`
      : "";
    return `<section class="card wide now">
      <header><ha-icon icon="mdi:flash"></ha-icon><h2>Nå</h2>${overNow ? `<span class="chip bad">Over sikringen</span>` : ""}${level ? `<span class="chip warn">Trinn ${level}</span>` : `<span class="chip ok">Normal last</span>`}</header>
      <div class="now-grid">
        <div class="big">
          ${this._label("Forbruk", e.sources.house)}
          <div class="value">${kw(house)}</div>
          <div class="muted">av ${kw(allowed)} tillatt · ${limitBy}</div>
          ${meter(share, share > 1 ? "bad" : share > 0.85 ? "warn" : "ok", allowed && houseMax !== null ? houseMax / allowed : null, peakText(houseMax, kw, houseMax === dm.house ? dm.house_t : null))}
          <div class="row-split inline"><span>Ledig</span><b class="${free !== null && free < 0 ? "neg" : ""}">${kw(free)}</b></div>
        </div>
        <div class="big${overNow ? " over" : ""}">
          ${this._label("Strøm mot sikring", e.sources.current || e.entities.amps)}
          <div class="value${overNow ? " neg" : ""}">${fmt(amps, 1, "A")}</div>
          <div class="muted">sikring ${fmt(e.fuse, 0, "A")} · ${levelText}</div>
          ${meter(ampShare, ampShare > 1 ? "bad" : ampShare > 0.9 ? "warn" : "ok", ampsMax !== null ? ampsMax / e.fuse : null, peakText(ampsMax, (v) => fmt(v, 1, "A"), ampsMax === dm.amps ? dm.amps_t : null))}
          <div class="row-split inline"><span>Spenning</span><b>${fmt(e.measured.voltage, 0, "V")}</b></div>
          ${overRow}
        </div>
        <div class="big">
          ${this._label("Denne timen", e.entities.hour_projected || e.entities.hour_energy)}
          <div class="value">${fmt(hourUsed, 2, "kWh")}</div>
          <div class="muted">estimat ${fmt(hourEst, 2, "kWh")}${t ? ` · tåler ${fmt(t.hour_allows, 2, "kWh")}` : ""}${hourRate !== null ? ` · ${fmt(hourRate / 1000, 1, "kW")} resten av timen` : ""}</div>
          ${hourBar !== null ? meter(hourBar, hourBar > 1 ? "bad" : hourBar > 0.85 ? "warn" : "ok", estMax !== null ? estMax / Math.max(t.hour_allows, 0.01) : null, peakText(estMax, (v) => `hele time ${fmt(v, 2, "kWh")}`)) : ""}
          ${tomorrow}
          <div class="row-split inline"><span>Kapasitetstrinn</span><b>${t ? tierNow : "–"}</b>${t ? `<button class="link-btn" data-action="open-tiers" title="${esc(t.reason)}">Strøm<ha-icon icon="mdi:chevron-right"></ha-icon></button>` : ""}</div>
        </div>
      </div>
      ${level ? `<div class="controls">${this._button(e.entities.restore_loads, "Gjenopprett laster", "mdi:restore")}</div>` : ""}
    </section>`;
  }

  _label(text, entity) {
    if (!entity) return `<div class="label">${esc(text)}</div>`;
    return `<button class="label label-link" data-action="more" data-entity="${esc(entity)}" title="Vis ${esc(entity)}">${esc(text)}<ha-icon icon="mdi:chevron-right"></ha-icon></button>`;
  }

  _limitBy(e, allowed) {
    if (allowed === null) return "";
    const o = e.options;
    const v = e.measured.voltage || 230;
    const byCurrent = o.max_current * v;
    if (Math.abs(allowed - byCurrent) < 2) return `begrenset av maks strøm ${fmt(o.max_current, 0, "A")}`;
    if (o.max_power > 0 && Math.abs(allowed - o.max_power) < 2) return `begrenset av effektgrensen`;
    const t = e.tariff;
    if (t?.hour_source === "tier") return `begrenset av kapasitetstrinn ${t.target_label}`;
    return "begrenset av timesgrensen";
  }

  // ------------------------------------------------------------------ kort: billading

  _cardCharging(e) {
    const c = e.charging;
    if (!c) return "";
    const modeEntity = e.entities.charge_mode;
    const mode = this._str(modeEntity) || e.options.charge_mode;
    const reason = this._str(e.entities.charge_status) || c.reason;
    const amps = this._val(e.entities.charger_current) ?? c.amps;
    const finishState = this._str(e.entities.charge_finish);
    const finish = finishState && !["unknown", "unavailable"].includes(finishState) ? new Date(finishState) : null;
    const soc = this._val(e.sources.soc) ?? c.soc;
    const target = this._val(e.entities.target_soc) ?? e.options.target_soc;
    const kwhLeft = this._val(e.entities.charge_kwh_left) ?? c.kwh_left;
    const cost = this._val(e.entities.charge_cost) ?? c.cost;
    const carW = this._val(e.sources.charger_power);
    const departure = this._str(e.entities.departure);
    const plan = c.plan || {};
    const charging = ["charging", "limited", "planned"].includes(reason);
    const ready = c.ready_by_departure;
    // Venter planen på billig tid: vis når den blir ferdig etter planen
    const planFinish =
      !finish && mode === "plan" && reason !== "full" && plan.need_kwh > 0 && plan.amps
        ? this._planFinish(plan)
        : null;
    const shown = finish || planFinish;
    const finishText = shown
      ? `${shown.toDateString() === new Date().toDateString() ? "" : "i morgen "}${clock(shown)}`
      : reason === "full"
        ? "Ferdig"
        : "–";
    return `<section class="card charging">
      <header><ha-icon icon="mdi:ev-station"></ha-icon><h2>Billading</h2><span class="chip ${charging ? "ok" : ["emergency", "sensor_fault", "fire"].includes(reason) ? "bad" : ""}">${esc(REASONS[reason] || reason)}</span><span class="spacer"></span>${
        e.charge_stats ? `<button class="text-btn" data-action="open-charge-stats" title="Ladestatistikk"><ha-icon icon="mdi:chart-timeline-variant"></ha-icon> ${e.charge_stats.per_hour}/t</button>` : ""
      }</header>
      <div class="segmented">${MODES.map(
        ([value, label]) => `<button class="${mode === value ? "on" : ""}" data-action="mode" data-entity="${esc(modeEntity)}" data-value="${value}">${label}</button>`
      ).join("")}</div>
      <div class="soc">
        <div class="soc-bar"><div class="soc-fill" style="width:${Math.max(0, Math.min(soc ?? 0, 100))}%"></div><div class="soc-target" style="left:${Math.min(target ?? 100, 100)}%" title="Lad til ${fmt(target, 0, "%")}"></div></div>
        <div class="row-split"><span>Batteri ${fmt(soc, 0, "%")}</span><span>mål ${fmt(target, 0, "%")}</span></div>
      </div>
      <div class="stats">
        <div><span>Ferdig ca.</span><b class="hero">${finishText}</b>${planFinish ? "<small>etter planen</small>" : ""}</div>
        <div><span>Igjen</span><b>${fmt(kwhLeft, 1, "kWh")}</b></div>
        <div><span>Kostnad</span><b>${fmt(cost, 0, "kr")}</b><small>${c.price !== null && c.price !== undefined ? `${fmt(c.price, 2)} kr/kWh` : "ingen pris"}</small></div>
        <div><span>Ladestrøm</span><b>${fmt(amps, 0, "A")}</b><small>${carW !== null ? kw(carW) : ""}${c.wanted ? ` · ønsket ${c.wanted} A` : ""}</small></div>
        <div title="Hvor mye huset gir plass til akkurat nå (sikring og timegrense), uansett hva planen vil ha"><span>Mulig nå</span><b>${c.possible !== null && c.possible !== undefined ? fmt(c.possible, 0, "A") : "–"}</b><small>${c.possible ? kw(c.possible * 230) : ""}</small></div>
        <div><span>Denne økten</span><b>${fmt(c.session_kwh, 1, "kWh")}</b></div>
        <div><span>Billig nå</span><b>${c.cheap_now ? "Ja" : "Nei"}</b></div>
        <div><span>Timen ender</span><b>${c.hour_estimate !== null && c.hour_estimate !== undefined ? fmt(c.hour_estimate, 2, "kWh") : "–"}</b><small>${c.adjust_cause ? `styres av ${esc(CAUSES[c.adjust_cause] || c.adjust_cause)}` : ""}${c.settling ? " · venter på målingene" : ""}</small></div>
        <div><span>Kall til Easee</span><b>${fmt(c.commands_last_hour, 0)}</b><small>${
          c.paused_until && Date.parse(c.paused_until) > Date.now()
            ? `pause til ${clock(new Date(c.paused_until))}`
            : c.raises_held
              ? "siste time · økning holdt igjen"
              : "siste time"
        }</small></div>
      </div>
      ${mode === "plan" ? this._planBox(e, plan, reason, ready, soc) : ""}
      <div class="controls">
        ${e.entities.departure ? `<label>Avreise<input type="time" data-change="time" data-entity="${esc(e.entities.departure)}" value="${esc((departure || "").slice(0, 5))}"></label>` : ""}
        ${this._numberInput(e.entities.target_soc, "Lad til", "%")}
      </div>
    </section>`;
  }

  // Når planen er ferdig: periodene fylles i rekkefølge med planens strøm
  _planFinish(plan) {
    const kw = (plan.amps * 230) / 1000;
    let left = plan.need_kwh;
    const periods = plan.periods?.length ? plan.periods : [[plan.start || new Date().toISOString(), null]];
    for (const [a, b] of periods) {
      const start = Math.max(Date.parse(a), Date.now());
      const hours = b ? Math.max(Date.parse(b) - start, 0) / 3600000 : Infinity;
      if (left <= kw * hours) return new Date(start + (left / kw) * 3600000);
      left -= kw * hours;
    }
    const last = periods[periods.length - 1][1];
    return last ? new Date(Date.parse(last)) : null;
  }

  _planBox(e, plan, reason, ready, soc) {
    let cls = "";
    let icon = "mdi:calendar-check";
    let text;
    if (plan.need_kwh === undefined) {
      icon = "mdi:battery-unknown";
      text = !e.sources.soc
        ? "Velg en sensor for batterinivå i oppsettet for å kunne planlegge. Lader som Smart til da."
        : soc === null || soc === undefined
          ? "Batterinivået er ikke tilgjengelig akkurat nå. Lader som Smart til det er tilbake."
          : "Regner ut planen …";
    } else if (plan.need_kwh <= 0 || reason === "full") {
      cls = "ok";
      icon = "mdi:battery-check";
      text = "Batteriet er på målet. Klar til avreise.";
    } else {
      const start = plan.start ? new Date(plan.start) : null;
      const later = start && start.getTime() > Date.now();
      const amps = plan.amps ? `${plan.amps} A` : "–";
      const periods = (plan.periods || [])
        .slice(0, 3)
        .map(([a, b]) => `${clock(new Date(a))}–${clock(new Date(b))}`)
        .join(", ");
      const price = plan.price !== null && plan.price !== undefined ? `, snitt ${fmt(plan.price, 2)} kr/kWh` : "";
      const hours = `${fmt(plan.need_kwh, 1, "kWh")} på ${fmt(plan.hours, 1, "t")}${periods ? ` (${periods}${price})` : ""}.`;
      const when = reason === "disconnected"
        ? "Koble til bilen."
        : later
          ? `Starter ${clock(start)} med ${amps}.`
          : `Lader med ${amps}.`;
      const off = reason === "disconnected";
      const verdict = off ? "" : ready === false ? "Rekker ikke avreise med denne grensen." : ready ? "Rekker avreise." : "";
      cls = off ? "" : ready === false ? "bad" : ready ? "ok" : "";
      icon = off ? "mdi:power-plug-off" : ready === false ? "mdi:alert" : "mdi:calendar-check";
      text = `${hours} ${when} ${verdict}`;
    }
    return `<div class="plan ${cls}"><ha-icon icon="${icon}"></ha-icon><div>${esc(text)}${this._planStrip(plan)}</div></div>`;
  }

  // Stripe fra nå til avreise: periodene planen lader i
  _planStrip(plan) {
    const end = plan.departure ? Date.parse(plan.departure) : NaN;
    const now = Date.now();
    if (!plan.periods?.length || !(end > now)) return "";
    const span = end - now;
    const pct = (t) => Math.max(0, Math.min(100, ((t - now) / span) * 100));
    const bars = plan.periods
      .map(([a, b]) => {
        const left = pct(Date.parse(a));
        const width = pct(Date.parse(b)) - left;
        return width > 0 ? `<i style="left:${left.toFixed(2)}%;width:${Math.max(width, 0.8).toFixed(2)}%" title="${clock(new Date(a))}–${clock(new Date(b))}"></i>` : "";
      })
      .join("");
    // Merker for hver tredje hele time
    const ticks = [];
    const first = new Date(now);
    first.setMinutes(0, 0, 0);
    for (let t = first.getTime() + 3600000; t < end; t += 3600000) {
      const h = new Date(t).getHours();
      if (h % 3 === 0 && pct(t) < 90) ticks.push(`<small style="left:${pct(t).toFixed(2)}%">${String(h).padStart(2, "0")}</small>`);
    }
    return `<div class="plan-strip" aria-label="Ladeplan til avreise"><div class="ps-bar">${bars}</div><div class="ps-ticks">${ticks.join("")}<small class="end" style="left:100%">${clock(new Date(end))}</small></div></div>`;
  }

  _numberInput(entity, label, unit) {
    if (!entity) return "";
    const s = this._state(entity);
    if (!s) return "";
    const a = s.attributes || {};
    return `<label>${esc(label)}<span class="input"><input type="number" inputmode="decimal" data-change="number" data-entity="${esc(entity)}" value="${esc(num(s.state) ?? "")}" min="${esc(a.min)}" max="${esc(a.max)}" step="${esc(a.step)}"><em>${esc(unit)}</em></span></label>`;
  }

  _toggle(entity, label) {
    if (!entity) return "";
    const on = this._str(entity) === "on";
    return `<button class="toggle ${on ? "on" : ""}" data-action="toggle" data-entity="${esc(entity)}" role="switch" aria-checked="${on}"><span class="knob"></span>${esc(label)}</button>`;
  }

  // Automatikk per gruppe: av = enhetene styrer seg selv
  _autoGroups(e) {
    const groups = [
      ["auto_heaters", "Ovner", "Listen og settpunktene. Av: termostatene får vanlige settpunkter og styrer selv."],
      ["auto_floors", "Gulvvarme", "Bytter på og venter ved effekttopp. Av: gulvene varmer når de vil."],
      ["auto_water", "Bereder", "Plan og billige timer. Av: står på, og termostaten i berederen styrer."],
      ["auto_charger", "Billader", "Ladestrøm og ladeplan. Av: laderen får full strøm og lader som den vil."],
      ["auto_shed", "Laststyring", "Kobler ut trinn når timen eller sikringen blir for høy. Av: ingenting kobles ut."],
    ].filter(([key]) => e.entities[key]);
    if (!groups.length) return this._toggle(e.entities.enabled, "Automatisk styring");
    return `<div class="set-sub"><b>Automatikk</b><small class="muted">Slå av alt og slå på bare de gruppene du vil at integrasjonen skal styre. Brannalarm og nødstopp over sikringen virker alltid.</small></div>
      <div class="auto-groups">
        <div class="auto-row">${this._toggle(e.entities.enabled, "Alle")}<small class="muted">På når minst én gruppe står på. Slår alle av eller på.</small></div>
        ${groups.map(([key, name, text]) => `<div class="auto-row">${this._toggle(e.entities[key], name)}<small class="muted">${esc(text)}</small></div>`).join("")}
      </div>`;
  }

  _button(entity, label, icon) {
    if (!entity) return "";
    return `<button class="btn" data-action="press" data-entity="${esc(entity)}"><ha-icon icon="${icon}"></ha-icon>${esc(label)}</button>`;
  }

  // ------------------------------------------------------------------ kort: ovner

  // Samme merke overalt der ferien har endret noe, med den vanlige temperaturen
  _vacTag(v, normal = v?.normal) {
    if (!v) return "";
    const back = v.up ? ` Varmes opp igjen fra ${this._vacWhen(v.up)}.` : " Vanlig temperatur kommer tilbake til hjemkomst.";
    const usual = normal !== null && normal !== undefined ? ` · vanlig ${fmt(normal, 1, "°")}` : "";
    return `<span class="tag vac" title="${esc(`${v.action === "off" ? "Ferien holder den av." : "Ferien styrer temperaturen."}${back}`)}"><ha-icon icon="mdi:island"></ha-icon>${v.action === "off" ? "ferie: av" : "ferie"}${usual}</span>`;
  }

  // Øverst på Ovner: hvor mange ferien holder nede, og til når
  _vacNote(e) {
    const held = [...(e.heaters || []), ...(e.floors || [])].map((x) => x.vacation).filter(Boolean);
    if (!held.length) return "";
    const off = held.filter((v) => v.action === "off").length;
    const parts = [held.length - off ? `${held.length - off} på bortetemperatur` : "", off ? `${off} holdes av` : ""].filter(Boolean).join(", ");
    const end = e.vacation?.active?.end;
    return `<div class="vac-note"><ha-icon icon="mdi:island"></ha-icon><span><b>Ferie${end ? ` til ${this._vacWhen(end)}` : ""}</b> · ${parts}. Vanlig temperatur kommer tilbake til hjemkomst.</span></div>`;
  }

  _cardHeaters(e) {
    const list = e.list || { used: 0, budget: 0 };
    const order = (h) => {
      if (h.vacation?.action === "off") return 98; // holdes av: ikke for kald
      const dev = this._val(e.entities[`${h.entity_id}_deviation`]) ?? h.deviation;
      return dev === null || dev === undefined ? 99 : dev;
    };
    let sorted = e.heaters.slice().sort((x, y) => order(x) - order(y));
    if (this._tempEdit) {
      // Mens du stiller temperaturen: radene blir stående der de var
      if (!this._tempOrder) this._tempOrder = sorted.map((h) => h.entity_id);
      const at = (h) => {
        const i = this._tempOrder.indexOf(h.entity_id);
        return i < 0 ? 999 : i;
      };
      sorted = e.heaters.slice().sort((x, y) => at(x) - at(y));
    }
    const rows = sorted
      .map((h) => {
        // Holdt av på ferie: det vanlige settpunktet gjelder ikke, og rommet har ikke noe avvik
        const vacOff = h.vacation?.action === "off";
        const dev = vacOff ? null : this._val(e.entities[`${h.entity_id}_deviation`]) ?? h.deviation ?? null;
        const temp = this._val(e.entities[`${h.entity_id}_temperature`]) ?? h.temperature;
        const set = this._val(e.entities[`${h.entity_id}_setpoint`]) ?? h.setpoint;
        const power = h.power_source ? this._val(h.power_source) : h.power;
        const on = !["off", "unavailable", "unknown", null].includes(this._str(h.entity_id));
        const share = h.max_power && power !== null ? Math.min(power / h.max_power, 1) : on ? 0.15 : 0;
        const modeEntity = e.entities[`${h.entity_id}_mode`];
        const mode = (modeEntity && this._str(modeEntity)) || h.mode || "auto";
        const next = { auto: "on", on: "off", off: "auto" }[mode] || "auto";
        const modeBtn = modeEntity
          ? `<button class="mode-btn ${mode}" data-action="mode" data-entity="${esc(modeEntity)}" data-value="${next}" title="${esc(HEATER_MODE[mode].title)} – trykk for ${esc(HEATER_MODE[next].label.toLowerCase())}" aria-label="Styring: ${esc(HEATER_MODE[mode].label)}"><ha-icon icon="${HEATER_MODE[mode].icon}"></ha-icon></button>`
          : "";
        const tags = [
          this._vacTag(h.vacation, h.normal ?? h.vacation?.normal),
          mode !== "auto" ? `<span class="tag ${mode === "on" ? "warn" : ""}">${HEATER_MODE[mode].label.toLowerCase()}</span>` : "",
          h.blocked ? `<span class="tag bad">utkoblet</span>` : "",
          h.alarm ? `<span class="tag warn">avvik</span>` : h.warm_off ? `<span class="tag" title="Varmere enn settpunktet, men ovnen er av: varmen kommer fra noe annet (peis, sol, rommet ved siden av). Ingen alarm.">varmt, ovn av</span>` : "",
          h.hot ? `<span class="tag bad" title="Over brannfare-grensen: ovnen er slått av">brannfare</span>` : "",
          h.door ? `<span class="tag warn" title="Står av til døren eller vinduet har vært lukket i 1 minutt">dør åpen</span>` : h.door_open ? `<span class="tag" title="${h.door_mode && h.door_mode !== "off" ? "Registreres, ovnen styres som vanlig" : "Slås av etter 2 minutter"}">dør åpen</span>` : "",
          h.power_source ? "" : `<span class="tag" title="Mangler effektsensor">uten W</span>`,
          this._str(h.entity_id) === "unavailable" ? `<span class="tag bad">borte</span>` : "",
          h.on_today ? `<span class="tag ${h.on_today - (h.door_on_today || 0) > 12 ? "warn" : ""}" title="Slått på ${h.on_today} ganger i dag, ${h.controlled_today || 0} av styringen${h.has_openings ? `. ${h.door_on_today || 0} med døren åpen eller under en halvtime etter. Døren åpnet ${h.opened_today || 0} ganger, ${this._dur(h.open_minutes || 0)} til sammen` : ""}">↻ ${h.on_today}${h.door_on_today ? ` · 🚪 ${h.door_on_today}` : ""}</span>` : "",
          h.cool_rate ? `<span class="tag" title="Når ovnen er av, faller rommet ${fmt(h.cool_rate, 1)}° i timen (snitt av ${h.cool_n} målinger). Se rangeringen på Læring-fanen.">−${fmt(h.cool_rate, 1)}°/t</span>` : "",
        ].join("");
        const devClass = dev === null ? "" : dev <= -1 ? "cold" : dev >= 1.5 ? "warm" : "fine";
        return `<div class="heater ${on ? "is-on" : ""} ${h.vacation ? "on-vac" : ""}" data-action="more" data-entity="${esc(h.entity_id)}">
          <div class="h-name">${modeBtn}<span class="dot ${on ? "on" : ""}"></span><span class="h-label">${esc(h.name)}</span></div>
          <div class="h-tags">${tags}</div>
          ${
            this._tempEdit
              ? (() => {
                  const normal = this._tempPending?.[h.entity_id] ?? h.normal ?? set;
                  return `<div class="h-temp h-edit"><span class="muted">${fmt(temp, 1, "°")}</span><button class="tstep" data-action="tstep" data-entity="${esc(h.entity_id)}" data-delta="-0.5" aria-label="Ned">−</button><b>${fmt(normal, 1, "°")}</b><button class="tstep" data-action="tstep" data-entity="${esc(h.entity_id)}" data-delta="0.5" aria-label="Opp">+</button></div>`;
                })()
              : `<div class="h-temp"><b>${fmt(temp, 1, "°")}</b><span class="muted">→ ${vacOff ? "av" : fmt(set, 1, "°")}</span></div>`
          }
          <div class="h-dev ${devClass}">${dev === null ? "–" : `${dev > 0 ? "+" : ""}${fmt(dev, 1, "°")}`}</div>
          <div class="h-pow"><div class="pbar"><div style="width:${Math.round(share * 100)}%"></div></div><span>${power !== null && power !== undefined ? kw(power) : on ? "på" : "av"}</span></div>
        </div>`;
      })
      .join("");
    const floors = this._floorRows(e);
    const noPower = e.heaters.filter((h) => !h.power_source);
    const hint = noPower.length
      ? `<a class="hint" href="/config/repairs" target="_top"><ha-icon icon="mdi:flash-alert-outline"></ha-icon><span>${esc(noPower.map((h) => h.name).join(", "))} mangler effektsensor. Uten den brukes merkeeffekt, og listen blir mindre nøyaktig. <b>Legg til</b></span></a>`
      : "";
    return `<section class="card heaters ${this._tempEdit ? "editing" : ""}">
      <header><ha-icon icon="mdi:radiator"></ha-icon><h2>Ovner</h2><span class="muted">de kaldeste slås på først</span></header>
      ${this._heatGauge(e)}
      ${this._vacNote(e)}
      <div class="groups"><div class="group active list">
        <div class="g-head"><b>Etter avvik</b><span class="muted">størst avvik først</span><span class="spacer"></span><span class="muted">${list.mode === "count" ? `${list.count} av ${list.max_count} ovner` : list.mode === "both" ? `${list.count} av ${list.max_count} ovner · ${kw(list.used)} av ${kw(list.budget)}` : `${kw(list.used)} av ${kw(list.budget)}`}${list.boost > 0 && list.mode !== "count" ? ` · økt med ${kw(list.boost)}${list.warming ? " (etter ferie)" : ""}` : ""}</span></div>
        ${rows}
      </div>${floors}</div>
      ${hint}
      <div class="controls">
        ${this._toggle(e.entities.auto_heaters || e.entities.enabled, "Automatikk")}
        <button class="btn ${this._tempEdit ? "active" : ""}" data-action="temp-edit" title="Still temperaturen på ovnene"><ha-icon icon="mdi:thermometer"></ha-icon>Temp</button>
        <span class="spacer"></span>
        ${this._str(e.entities.auto_heaters || e.entities.enabled) === "off" ? this._button(e.entities.all_on, "Alle på", "mdi:radiator") : ""}
      </div>
    </section>`;
  }

  // Varme nå mot mest mulig: ovner, gulvvarme og bereder i én stolpe, med snittet.
  // Kompakt: én linje over, stolpen, og én linje med fargene og snittene under.
  _heatGauge(e, opts = {}) {
    const g = e.heat;
    if (!g) return "";
    const parts = [
      ["heaters", "Ovner", COLORS.house],
      ["floors", "Gulvvarme", COLORS.b],
      ["water", "Bereder", COLORS.water],
    ].filter(([k]) => (g.max[k] || 0) > 0 || (g.now[k] || 0) > 0);
    const max = parts.reduce((s, [k]) => s + Math.max(g.max[k] || 0, g.now[k] || 0), 0);
    if (max <= 0) return "";
    const total = parts.reduce((s, [k]) => s + (g.now[k] || 0), 0);
    const pct = (v) => `${Math.min(100, (v / max) * 100).toFixed(1)}%`;
    const has = (v) => v !== null && v !== undefined;
    const segs = parts
      .map(([k, name, color]) => ((g.now[k] || 0) > 0 ? `<div class="hg-seg" style="width:${pct(g.now[k])};background:${color}" title="${name} ${kw(g.now[k])} av ${kw(g.max[k] || 0)}"></div>` : ""))
      .join("");
    const marks = [
      has(g.avg_today) ? `<div class="hg-mark" style="left:${pct(g.avg_today)}" title="Snitt i dag ${kw(g.avg_today)}"></div>` : "",
      has(g.avg_7d) ? `<div class="hg-mark week" style="left:${pct(g.avg_7d)}" title="Snitt siste ${g.days} døgn ${kw(g.avg_7d)}"></div>` : "",
    ].join("");
    const legend = [
      ...parts.map(([k, name, color]) => `<span class="${(g.now[k] || 0) > 0 ? "" : "off"}"><i style="background:${color}"></i>${name} <b>${kw(g.now[k] || 0)}</b></span>`),
      has(g.avg_today) ? `<span><i class="hg-sw"></i>snitt i dag ${kw(g.avg_today)}</span>` : "",
      has(g.avg_7d) ? `<span><i class="hg-sw week"></i>${g.days || 7} døgn ${kw(g.avg_7d)}</span>` : "",
    ].join("");
    const top =
      opts.top === false
        ? ""
        : `<div class="hg-top"><b>Varme nå ${kw(total)}</b><span class="muted">av ${kw(max)} mulig · ${Math.round((total / max) * 100)} %</span>${opts.tip === false ? "" : `<span class="spacer"></span>${this._infoTip("Stolpen går fra 0 til alt som kan varme samtidig: ovnenes merkeeffekt, den høyeste effekten målt på gulvvarmen og berederen. Fargene viser hva som varmer nå. Den hele streken er snittet i dag, den stiplede snittet for de siste døgnene (opptil 7). Ovner uten effektsensor regnes med merkeeffekten når de står på.")}`}</div>`;
    return `<div class="heat-gauge">${top}<div class="hg-bar">${segs}${marks}</div><div class="hg-legend">${legend}</div></div>`;
  }

  _floorAltStats(e) {
    const a = e.floor_alt;
    if (!a?.possible && !a?.peak_enabled) return "";
    const days = Object.entries(a.days || {}).slice(-6);
    const spark = days.map(([d, v]) => `${Number(d.slice(8, 10))}.: ${v.overlap} min`).join(" · ");
    const parts = [];
    if (a.possible) parts.push(`samtidig i dag ${this._dur(a.overlap_today || 0)}`, `ventet ${this._dur(a.waited_today || 0)}`);
    if (a.peak_enabled && a.peak_today) parts.push(`effekttopp ${this._dur(a.peak_today)}`);
    return `<span class="spacer"></span><span class="muted small" title="${esc(spark ? `Samtidig per døgn: ${spark}` : "Statistikken kommer etter første døgn")}">${parts.join(" · ")}</span>`;
  }

  _floorMode(a) {
    const turns = a?.possible && a.enabled;
    const peak = a?.peak_enabled;
    if (turns && peak) return "gulvvarme, tar hver sin tur og venter ved effekttopp";
    if (turns) return "gulvvarme, tar hver sin tur";
    if (peak) return "gulvvarme, venter ved effekttopp";
    return "gulvvarme, bare ferien rører dem";
  }

  _dur(minutes) {
    return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} t ${minutes % 60} min`;
  }

  // Gulvvarme som styrer seg selv: bare visning (ferien styrer dem)
  _floorRows(e) {
    const list = e.floors || [];
    if (!list.length) return "";
    const rows = list
      .map((f) => {
        const s = this._state(f.entity_id);
        const a = s?.attributes || {};
        const temp = num(a.current_temperature) ?? f.temperature;
        const now = num(a.temperature) ?? f.setpoint;
        // Den faste temperaturen i Effektstyring: den stilles, og vises til vanlig.
        // På ferie vises det termostaten står på, og avviket regnes mot det
        const normal = f.normal ?? now;
        const vacOff = f.vacation?.action === "off";
        const set = vacOff ? null : f.vacation ? now ?? normal : normal;
        const state = s?.state;
        const off = !state || ["off", "unavailable", "unknown"].includes(state);
        const power = f.power_source ? this._val(f.power_source) : null;
        const action = a.hvac_action ?? f.action;
        const heating = off ? false : power !== null ? power >= 100 : action ? action === "heating" : true;
        const dev = temp !== null && temp !== undefined && set !== null && set !== undefined ? temp - set : null;
        const alt = e.floor_alt?.floors?.[f.entity_id];
        const tags = [
          this._vacTag(f.vacation, normal),
          f.waiting || alt?.waiting
            ? `<span class="tag warn" title="${alt?.reason === "peak" ? "Venter til det er plass i timen (timesgrensen)" : "Venter på tur til den andre gulvvarmen er ferdig"}${alt?.waiting_since ? ` (siden ${clock(new Date(alt.waiting_since))})` : ""}, høyst ${alt?.max_wait ?? 30} min. Termostaten står på ${fmt(now, 1, "°")} så lenge, og settes tilbake til ${fmt(normal, 1, "°")}.">${alt?.reason === "peak" ? "venter: effekttopp" : "venter på tur"}</span>`
            : "",
          state === "off" ? `<span class="tag">av</span>` : "",
          state === "unavailable" ? `<span class="tag bad">borte</span>` : "",
          f.power_source ? "" : `<span class="tag" title="Uten effektsensor vises «varmer» fra termostatens egen melding">uten W</span>`,
        ].join("");
        const max = Math.max(power || 0, 1500);
        const share = power !== null ? Math.min(power / max, 1) : heating ? 0.15 : 0;
        const devClass = dev === null ? "" : dev <= -1 ? "cold" : dev >= 1.5 ? "warm" : "fine";
        return `<div class="heater ${heating ? "is-on" : ""} ${f.vacation ? "on-vac" : ""}" data-action="more" data-entity="${esc(f.entity_id)}">
          <div class="h-name"><span class="dot ${heating ? "on" : ""}" title="${heating ? "Varmer" : "Varmer ikke"}"></span><span class="h-label">${esc(f.name)}</span></div>
          <div class="h-tags">${tags}</div>
          ${
            this._tempEdit
              ? `<div class="h-temp h-edit"><span class="muted">${fmt(temp, 1, "°")}</span><button class="tstep" data-action="tstep" data-entity="${esc(f.entity_id)}" data-delta="-0.5" aria-label="Ned">−</button><b>${fmt(this._tempPending?.[f.entity_id] ?? normal, 1, "°")}</b><button class="tstep" data-action="tstep" data-entity="${esc(f.entity_id)}" data-delta="0.5" aria-label="Opp">+</button></div>`
              : `<div class="h-temp"><b>${fmt(temp, 1, "°")}</b><span class="muted">→ ${vacOff ? "av" : fmt(set, 1, "°")}</span></div>`
          }
          <div class="h-dev ${devClass}">${dev === null ? "–" : `${dev > 0 ? "+" : ""}${fmt(dev, 1, "°")}`}</div>
          <div class="h-pow"><div class="pbar"><div style="width:${Math.round(share * 100)}%"></div></div><span>${power !== null ? kw(power) : heating ? "varmer" : off ? "av" : "hviler"}</span></div>
        </div>`;
      })
      .join("");
    return `<div class="group list self">
        <div class="g-head"><b>Styrer seg selv</b><span class="muted">${this._floorMode(e.floor_alt)}</span>${this._floorAltStats(e)}${this._infoTip("Termostatene regulerer selv og telles ikke i listen. Prikken lyser når de varmer (fra effektsensoren, eller termostatens egen melding uten sensor). Effektstyring senker dem 2 grader en stund når to vil varme samtidig, eller når timen går over timesgrensen. Ferien senker dem før avreise og varmer opp før hjemkomst. Legges til under Ferie → Oppsett.")}</div>
        ${rows}
      </div>`;
  }

  // ------------------------------------------------------------------ kort: grenser

  _onOff(entity, label) {
    const on = this._str(entity) === "on";
    return `${esc(label)} ${on ? "på" : "av"}`;
  }

  _select(entity, label, names = {}) {
    const s = this._state(entity);
    if (!s) return "";
    const options = s.attributes.options || [];
    return `<label>${esc(label)}<select data-change="select" data-entity="${esc(entity)}">${options
      .map((o) => `<option value="${esc(o)}" ${o === s.state ? "selected" : ""}>${esc(names[o] || o)}</option>`)
      .join("")}</select></label>`;
  }

  // ------------------------------------------------------------------ innstillinger

  _t(path, fallback = "") {
    return this._tr?.[`component.effektstyring.${path}`] || fallback;
  }

  async _loadTranslations() {
    if (this._tr || this._trLoading || !this._hass) return;
    this._trLoading = true;
    try {
      // Siden er på norsk, så innstillingene hentes alltid på norsk
      const language = "nb";
      const results = await Promise.all(
        ["options", "selector", "config"].map((category) =>
          this._hass.callWS({ type: "frontend/get_translations", language, category, integration: ["effektstyring"] })
        )
      );
      this._tr = Object.assign({}, ...results.map((r) => r?.resources || {}));
    } catch (err) {
      this._tr = {};
    }
    this._trLoading = false;
    this._schedule(true);
  }

  /** Valgte entiteter som brikker, og et søkefelt med forslag (navn eller id). */
  _entPicker(chosen, domains, attrs, kind, listId) {
    const states = this._hass?.states || {};
    const name = (id) => states[id]?.attributes?.friendly_name || id;
    const options = Object.keys(states)
      .filter((id) => !chosen.includes(id) && (!domains.length || domains.includes(id.split(".")[0])))
      .sort((a, b) => name(a).localeCompare(name(b), "nb"));
    const chips = chosen
      .map((id) => `<span class="chip" title="${esc(id)}">${esc(name(id))}<button class="chip-x" data-action="${kind}-remove" ${attrs} data-value="${esc(id)}" aria-label="Fjern">×</button></span>`)
      .join("");
    return `<div class="ent-pick">${chips ? `<div class="chips">${chips}</div>` : ""}<input type="search" class="wide" list="${esc(listId)}" data-change="${kind}-add" ${attrs} placeholder="Søk etter navn eller entitet …" spellcheck="false" autocomplete="off"><datalist id="${esc(listId)}">${options
      .map((id) => `<option value="${esc(id)}">${esc(name(id))}</option>`)
      .join("")}</datalist></div>`;
  }

  _entityFrom(typed) {
    const states = this._hass?.states || {};
    const text = String(typed || "").trim();
    if (states[text]) return text;
    return Object.keys(states).find((k) => (states[k].attributes?.friendly_name || "").toLowerCase() === text.toLowerCase());
  }

  _setSleep(entityId, list) {
    const h = (this.entry?.heaters || []).find((x) => x.entity_id === entityId);
    if (h) h.sleep = list;
    this._hass
      .callWS({ type: "effektstyring/heater_control", entry_id: this.entry.entry_id, entity_id: entityId, sleep: list })
      .then(() => setTimeout(() => this._loadInfo(), 600))
      .catch((err) => this._toast(`${h?.name || entityId}: ${errorText(err) || "kunne ikke lagre"}`));
    this._schedule(true);
  }

  _optField(section, f, value, settings) {
    const base = `options.step.init.sections.${section}`;
    const label = this._t(`${base}.data.${f.key}`, f.key);
    const desc = this._t(`${base}.data_description.${f.key}`);
    const key = esc(f.key);
    let control = "";
    let stack = false;
    switch (f.type) {
      case "number":
        control = `<span class="input"><input type="number" inputmode="decimal" data-change="opt" data-type="number" data-key="${key}" value="${esc(value ?? "")}" min="${esc(f.min)}" max="${esc(f.max)}" step="${esc(f.step)}"><em>${esc(f.unit)}</em></span>`;
        break;
      case "select":
        control = `<select data-change="opt" data-key="${key}">${f.options
          .map((o) => `<option value="${esc(o)}" ${String(o) === String(value) ? "selected" : ""}>${esc(this._t(`selector.${f.translation_key}.options.${o}`, f.labels?.[o] ?? o))}</option>`)
          .join("")}</select>`;
        break;
      case "boolean": {
        const on = !!value;
        control = `<button class="toggle ${on ? "on" : ""}" data-action="opt-toggle" data-key="${key}" data-value="${on ? "" : "1"}" role="switch" aria-checked="${on}" aria-label="${esc(label)}"><span class="knob"></span></button>`;
        break;
      }
      case "time":
        control = `<input type="time" data-change="opt" data-key="${key}" value="${esc(String(value || "").slice(0, 5))}">`;
        break;
      case "date":
        control = `<input type="date" data-change="opt" data-key="${key}" value="${esc(value || "")}">`;
        break;
      case "multi": {
        stack = true;
        const chosen = new Set(value || []);
        control = `<div class="checks">${f.options
          .map((o) => `<label class="check"><input type="checkbox" data-change="opt-list" data-key="${key}" value="${esc(o)}" ${chosen.has(o) ? "checked" : ""}><span>${esc(f.labels?.[o] ?? this._t(`selector.${f.translation_key}.options.${o}`, o))}</span></label>`)
          .join("")}</div>`;
        break;
      }
      case "entities": {
        // Valgte entiteter som brikker, og et søkefelt med forslag (navn eller id)
        stack = true;
        control = this._entPicker(Array.isArray(value) ? value : [], f.domain || [], `data-key="${key}"`, "opt-ent", `dl-${key}`);
        break;
      }
      case "receivers": {
        stack = true;
        const chosen = new Set(value || []);
        const list = settings.receivers || [];
        control = list.length
          ? `<div class="checks">${list
              .map((r) => `<label class="check" title="${esc(r.id)}"><input type="checkbox" data-change="opt-list" data-key="${key}" value="${esc(r.id)}" ${chosen.has(r.id) ? "checked" : ""}><span>${esc(r.name)}</span></label>`)
              .join("")}</div>`
          : `<span class="muted small">Fant ingen push-mottakere i TTS-soner. Velg dem under Varsling → Innstillinger.</span>`;
        break;
      }
      default:
        stack = true;
        control = `<input type="text" class="wide" data-change="opt" data-key="${key}" value="${esc(value ?? "")}" spellcheck="false">`;
    }
    return `<div class="opt ${stack ? "stack" : ""}"><div class="opt-text"><span>${esc(label)}</span>${desc ? `<small>${esc(desc)}</small>` : ""}</div><div class="opt-ctl">${control}</div></div>`;
  }

  // Innstillingssiden bak tannhjulet: ett tema om gangen, valgt med underfanene
  _settingsPage(e) {
    return `<div class="settings-page">${this._settingsTopic(e, this._sub || "")}${this._setupBar()}</div>`;
  }

  // Oppsett på en fane: temaene som hører til den, med de samme kortene som bak tannhjulet
  _tabSetup(e, view) {
    const topics = TAB_TOPICS[view] || [];
    const picked = this._setTopic?.[view];
    const topic = topics.includes(picked) ? picked : topics[0];
    const names = Object.fromEntries(SUBTABS.settings.map(([k, label]) => [k, label]));
    const picker =
      topics.length > 1
        ? `<div class="page-bar"><div class="segmented" role="group" aria-label="Velg tema">${topics
            .map((k) => `<button class="${k === topic ? "on" : ""}" aria-pressed="${k === topic}" data-action="set-topic" data-value="${k}">${esc(names[k])}</button>`)
            .join("")}</div></div>`
        : "";
    return `<div class="settings-page">${picker}${this._settingsTopic(e, topic)}${this._setupBar()}</div>`;
  }

  // Utstyret og valgene for ett tema
  _settingsTopic(e, sub) {
    this._loadTranslations();
    const settings = e.settings || { sections: [], values: {}, receivers: [], tts_soner: true };
    const icons = {
      rotation: "mdi:radiator",
      vacation: "mdi:island",
      limits: "mdi:tune-vertical",
      tariff: "mdi:stairs-up",
      price: "mdi:bank-outline",
      supplier: "mdi:lightning-bolt-outline",
      car: "mdi:ev-station",
      water: "mdi:water-boiler",
      comfort: "mdi:home-thermometer",
      notify: "mdi:bell-outline",
    };
    const tariffNote = e.tariff
      ? `<p class="muted small set-note">Med «Timesgrense: Etter kapasitetstrinn» (under Grenser) får timen bruke opptil trinngrensen minus bufferen, aldri mer. Nå: trinn ${esc(e.tariff.label)}, snitt ${fmt(e.tariff.average, 2, "kWh")} av ${e.tariff.days} døgn${e.tariff.hour_source === "tier" ? `, timen tåler ${fmt(e.tariff.hour_allows, 2, "kWh")}` : ""}.</p>`
      : "";
    // Brytere og valg som er egne entiteter, i seksjonen de hører til
    const extras = {
      rotation: [
        this._autoGroups(e),
        `<div class="set-sub"><b>Merkeeffekt per ovn</b><small class="muted">0 = lær fra effektsensoren. Brukes av listen og laststyringen.</small></div>`,
        ...e.heaters.map((h) =>
          this._numberInput(e.entities[`${h.entity_id}_rated`], `${h.name}${h.learned_power ? ` (lært ${Math.round(h.learned_power)} W)` : ""}`, "W")
        ),
      ],
      tariff: [tariffNote],
      limits: [
        e.tuning && settings.values.hour_mode !== "off"
          ? `<p class="muted small set-note">Nå: buffer ${fmt(e.tuning.buffer_now, 2, "kWh")}${settings.values.hour_buffer_auto ? " (automatisk)" : ""} · stabilisering ${fmt(e.tuning.stable_now, 2, "kWh")}${settings.values.charge_stable_auto ? " (automatisk)" : ""}. Automatisk lærer av hver time med lading, se Ladestatistikk.</p>`
          : "",
      ],
      car: [
        this._numberInput(e.entities.min_soc, "Lad uansett under (smart)", "%"),
        e.tuning && settings.values.car_step_auto ? `<p class="muted small set-note">Minste endring nå: ${fmt(e.tuning.step_now, 0, "A")} (automatisk)</p>` : "",
      ],
      comfort: [this._toggle(e.entities.comfort, "Komfortplan for varmepumpen"), this._toggle(e.entities.setback, "Nattsenk under lading")],
      notify: [
        settings.tts_soner
          ? ""
          : `<p class="set-note small warn-t">TTS-soner er ikke satt opp. Varslene vises bare på denne siden til TTS-soner er installert og lastet.</p>`,
        e.entities.summary ? `<div class="set-row"><span>Ukesoppsummering</span>${this._button(e.entities.summary, "Send nå", "mdi:send")}</div>` : "",
      ],
    };
    const cards = settings.sections.filter((sec) => (SET_TOPICS[sub] || []).includes(sec.name)).map((sec) => {
      const title = this._t(`options.step.init.sections.${sec.name}.name`, sec.name);
      const top = (extras[sec.name] || []).filter(Boolean).join("");
      const hourMode = settings.values.hour_mode;
      const hidden = (key) =>
        (key === "list_swap_diff" && settings.values.list_swap !== "deviation") ||
        (key === "hour_limit" && hourMode !== "fixed") ||
        (key === "max_tier" && hourMode !== "tier") ||
        (key === "auto_max_tier" && (hourMode !== "tier" || (settings.values.max_tier || "auto") !== "auto")) ||
        (key === "auto_try_lower" && (hourMode !== "tier" || (settings.values.max_tier || "auto") !== "auto")) ||
        (key === "hour_buffer" && (hourMode === "off" || settings.values.hour_buffer_auto)) ||
        (key === "hour_buffer_auto" && hourMode === "off") ||
        (["charge_stable_auto", "charge_adjust_target"].includes(key) && hourMode === "off") ||
        (key === "charge_stable_kwh" && (hourMode === "off" || settings.values.charge_stable_auto)) ||
        (key === "car_step" && settings.values.car_step_auto) ||
        (key === "fixed_price" && settings.values.price_agreement !== "fixed") ||
        (key === "list_count" && (settings.values.list_limit || "power") === "power") ||
        (["list_budget_w", "list_budget_car_w"].includes(key) && settings.values.list_limit === "count") ||
        (["list_budget_w", "list_budget_car_w"].includes(key) && (settings.values.list_budget_mode || "fixed") !== "fixed") ||
        (["sleep_start", "sleep_end"].includes(key) && !settings.values.sleep_night) ||
        (key === "list_budget_pct" && !["percent", "learned"].includes(settings.values.list_budget_mode || "fixed")) ||
        (key === "list_budget_car_pct" && (settings.values.list_budget_mode || "fixed") === "fixed") ||
        (["list_budget_min_pct", "list_budget_max_pct"].includes(key) && !["auto", "learned"].includes(settings.values.list_budget_mode)) ||
        (key === "norgespris_cap" && settings.values.price_agreement !== "norgespris") ||
        (key.startsWith("notify_") && key !== "notify_enabled" && settings.values.notify_enabled === false) ||
        (["notify_auto_ack", "notify_repeat", "notify_max_duration"].includes(key) && !(settings.values.notify_ack || []).length);
      const fields = sec.fields
        .filter((f) => !hidden(f.key))
        .map((f) => this._optField(sec.name, f, settings.values[f.key], settings))
        .join("");
      const about = this._t(`options.step.init.sections.${sec.name}.description`);
      return this._setSection(sec.name, icons[sec.name] || "mdi:cog", title, about, `${top ? `<div class="controls column">${top}</div>` : ""}<div class="opts">${fields}</div>`);
    });
    return `${this._equipmentCard(e, sub)}
      ${sub === "ovner" ? this._controlCard(e) : ""}
      ${cards.length ? `<div class="set-grid set-list">${cards.join("")}</div>` : ""}
      ${sub === "ferie" && e.vacation ? this._row([this._vacDevices(e), this._vacSetup()]) : ""}`;
  }


  // Utstyret for temaet: det som før bare lå under «Konfigurer på nytt»
  _equipmentCard(e, sub) {
    const setup = e.settings?.setup;
    if (!setup) return "";
    const topic = sub || "strom";
    const fields = setup.fields.filter((f) => f.topic === topic);
    if (!fields.length) return "";
    const draft = this._setupDraft || {};
    const lists = {};
    const rows = fields.map((f) => this._setupField(f, f.key in draft ? draft[f.key] : f.value, lists)).join("");
    const heaters = topic === "ovner" ? this._setupHeaters(e, setup, lists) : "";
    const data = Object.entries(lists)
      .map(([id, options]) => `<datalist id="${esc(id)}">${options.map(([v, name]) => `<option value="${esc(v)}">${esc(name)}</option>`).join("")}</datalist>`)
      .join("");
    return `<section class="card set-card equip"><header><ha-icon icon="mdi:connection"></ha-icon><h2>Utstyr og sensorer</h2>${this._infoTip("Enhetene Effektstyring bruker. Endringene samles, og lagres når du trykker «Lagre og start på nytt» nederst. Omstarten tar noen sekunder. Tomt felt betyr at det ikke brukes.")}</header><div class="opts">${rows}</div>${heaters}${data}</section>`;
  }

  // Søkefelt for entiteter. Forslagene deles av felt med samme domene og type
  _setupPick(chosen, many, domains, classes, attrs, lists) {
    const states = this._hass?.states || {};
    const name = (id) => states[id]?.attributes?.friendly_name || id;
    const id = `dl-set-${[...domains, ...classes].join("-")}`;
    if (!lists[id])
      lists[id] = Object.keys(states)
        .filter((x) => domains.includes(x.split(".")[0]) && (!classes.length || classes.includes(states[x].attributes?.device_class)))
        .map((x) => [x, name(x)])
        .sort((a, b) => a[1].localeCompare(b[1], "nb"));
    const chips = chosen
      .map((x) => `<span class="chip${states[x] ? "" : " warn"}" title="${esc(x)}">${esc(name(x))}${states[x] ? "" : " (finnes ikke)"}<button class="chip-x" data-action="setup-remove" ${attrs} data-value="${esc(x)}" aria-label="Fjern ${esc(name(x))}">×</button></span>`)
      .join("");
    const search = many || !chosen.length ? `<input type="search" class="wide" list="${esc(id)}" data-change="setup-add" ${attrs} data-many="${many ? 1 : ""}" placeholder="Søk etter navn eller entitet …" spellcheck="false" autocomplete="off">` : "";
    return `<div class="ent-pick">${chips ? `<div class="chips">${chips}</div>` : ""}${search}</div>`;
  }

  _setupField(f, value, lists) {
    const base = `config.step.${f.step}`;
    const label = this._t(`${base}.data.${f.key}`, f.key);
    const desc = this._t(`${base}.data_description.${f.key}`);
    const key = `data-key="${esc(f.key)}"`;
    const list = Array.isArray(value) ? value : value ? [value] : [];
    let control;
    let stack = false;
    if (f.type === "entity") {
      stack = true;
      control = this._setupPick(list, f.many, f.domain, f.device_class, key, lists);
    } else if (f.type === "number") {
      control = `<span class="input"><input type="number" inputmode="decimal" data-change="setup" data-type="number" ${key} value="${esc(value ?? "")}" min="${esc(f.min)}" max="${esc(f.max)}" step="${esc(f.increment ?? 1)}"><em>${esc(f.unit)}</em></span>`;
    } else {
      const text = ([v, name]) => (f.translation_key ? this._t(`selector.${f.translation_key}.options.${v}`, name) : name);
      if (f.many) {
        stack = true;
        const free = f.options.filter((o) => !list.includes(o[0]));
        // Lange lister: valgte som brikker, resten i en nedtrekksliste
        control = f.options.length > 10
          ? `<div class="ent-pick">${list.length ? `<div class="chips">${list.map((v) => { const o = f.options.find((x) => x[0] === v); return `<span class="chip${o ? "" : " warn"}">${esc(o ? text(o) : `${v} (finnes ikke)`)}<button class="chip-x" data-action="setup-remove" ${key} data-value="${esc(v)}" aria-label="Fjern">×</button></span>`; }).join("")}</div>` : ""}<select data-change="setup-pick" ${key}><option value="">Legg til …</option>${free.map((o) => `<option value="${esc(o[0])}">${esc(text(o))}</option>`).join("")}</select></div>`
          : f.options.length
          ? `<div class="checks">${f.options.map((o) => `<label class="check"><input type="checkbox" data-change="setup-check" ${key} value="${esc(o[0])}" ${list.includes(o[0]) ? "checked" : ""}><span>${esc(text(o))}</span></label>`).join("")}</div>`
          : `<span class="muted small">Fant ingen å velge.</span>`;
      } else {
        const known = f.options.some(([v]) => v === value);
        control = `<select data-change="setup" ${key}>${f.key === "meter_mode" ? "" : `<option value="">Ingen</option>`}${value && !known ? `<option value="${esc(value)}" selected>${esc(value)} (finnes ikke)</option>` : ""}${f.options.map((o) => `<option value="${esc(o[0])}" ${o[0] === value ? "selected" : ""}>${esc(text(o))}</option>`).join("")}</select>`;
      }
    }
    return `<div class="opt ${stack ? "stack" : ""}"><div class="opt-text"><span>${esc(label)}</span>${desc ? `<small>${esc(desc)}</small>` : ""}</div><div class="opt-ctl">${control}</div></div>`;
  }

  // Effektsensor og dører for hver ovn, og effektsensor for gulvvarmen
  _setupHeaters(e, setup, lists) {
    const draft = this._setupDraft || {};
    const heaters = draft.heaters || setup.fields.find((f) => f.key === "heaters")?.value || [];
    const extra = (this._setupValue("vacation_extra") || []).filter((id) => !heaters.includes(id));
    const power = draft.heater_power || setup.heater_power;
    const doors = draft.openings || setup.openings;
    const name = (id) => this._hass?.states?.[id]?.attributes?.friendly_name || id;
    const rows = [...heaters, ...extra]
      .map((id) => {
        const attrs = (map) => `data-key="${map}" data-heater="${esc(id)}"`;
        const found = e.heaters.find((h) => h.entity_id === id)?.power_source;
        const auto = !power[id] && found ? `<span class="muted small">Funnet av seg selv: ${esc(name(found))}</span>` : "";
        return `<div class="eq-heater"><b>${esc(name(id))}</b>
          <div><span class="muted small">Effektsensor</span>${auto}${this._setupPick(power[id] ? [power[id]] : [], false, ["sensor"], ["power"], attrs("heater_power"), lists)}</div>
          ${extra.includes(id) ? "<div></div>" : `<div><span class="muted small">Dør og vindu</span>${this._setupPick(doors[id] || [], true, ["binary_sensor"], setup.opening_classes, attrs("openings"), lists)}</div>`}
        </div>`;
      })
      .join("");
    return `<h3 class="cs-sub">Per ovn</h3><p class="muted small">Uten effektsensor brukes merkeeffekten. Står døren eller vinduet åpent i over 2 minutter, slås ovnen av til det har vært lukket i 1 minutt.</p>${rows}`;
  }

  _setupBar() {
    const n = Object.keys(this._setupDraft || {}).length;
    if (!n) return "";
    return `<div class="setup-bar" role="status"><span>${n === 1 ? "1 endring er" : `${n} endringer er`} ikke lagret</span><span class="spacer"></span><button class="btn" data-action="setup-discard" ${this._setupSaving ? "disabled" : ""}>Forkast</button><button class="btn active" data-action="setup-save" ${this._setupSaving ? "disabled" : ""}>${this._setupSaving ? "Lagrer …" : "Lagre og start på nytt"}</button></div>`;
  }

  _setupValue(key) {
    const setup = this.entry?.settings?.setup;
    if (this._setupDraft && key in this._setupDraft) return this._setupDraft[key];
    if (key === "heater_power" || key === "openings") return setup?.[key] || {};
    if (key.startsWith("vacation_")) return this.entry?.vacation?.configured?.[key.slice(9)] ?? null;
    return setup?.fields.find((f) => f.key === key)?.value ?? null;
  }

  // Legg endringen i utkastet, og ta den ut igjen når den er lik det lagrede
  _setupSet(key, value) {
    const draft = { ...(this._setupDraft || {}) };
    delete draft[key];
    this._setupDraft = draft;
    const norm = (v) => JSON.stringify(v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length) ? null : v);
    if (norm(value) !== norm(this._setupValue(key))) draft[key] = value;
    this._schedule(true);
  }

  _setupChoose(data, change) {
    const { key, heater } = data;
    const current = heater ? this._setupValue(key)[heater] : this._setupValue(key);
    const next = change(Array.isArray(current) ? current : current ? [current] : []);
    if (!heater) return this._setupSet(key, next);
    const map = { ...this._setupValue(key) };
    if (next === null || (Array.isArray(next) && !next.length)) delete map[heater];
    else map[heater] = next;
    this._setupSet(key, map);
  }

  async _setupSave() {
    const e = this.entry;
    if (!e || this._setupSaving) return;
    this._setupSaving = true;
    this._schedule(true);
    try {
      this._reloadUntil = Date.now() + 30000;
      await this._hass.callWS({ type: "effektstyring/setup", entry_id: e.entry_id, changes: this._setupDraft });
      this._setupDraft = null;
      this._toast("Lagret. Effektstyring starter på nytt.");
      setTimeout(() => this._loadInfo(), 1500);
      setTimeout(() => this._loadInfo(), 6000);
    } catch (err) {
      this._toast(errorText(err) || "Kunne ikke lagre");
    }
    this._setupSaving = false;
    this._schedule(true);
  }

  _loadSetOpen() {
    try {
      return new Set(JSON.parse(localStorage.getItem("es-set-open") || "[]"));
    } catch (err) {
      return new Set();
    }
  }

  _setSection(name, icon, title, about, body, wide = false) {
    this._setOpen = this._setOpen || this._loadSetOpen();
    const open = this._setOpen.has(name);
    return `<section class="card set-card fold ${open ? "open" : ""} ${wide ? "wide" : ""}"><header data-action="set-toggle" data-sec="${esc(name)}" role="button" aria-expanded="${open}"><ha-icon icon="${icon}"></ha-icon><h2>${esc(title)}</h2>${this._infoTip(about)}<span class="spacer"></span><ha-icon class="chev" icon="mdi:chevron-down"></ha-icon></header>${open ? `<div class="fold-body">${body}</div>` : ""}</section>`;
  }

  _controlCard(e) {
    const states = this._hass?.states || {};
    const sensors = Object.values(states)
      .filter((s) => s.entity_id.startsWith("sensor.") && (s.attributes.device_class === "temperature" || /°C|°F/.test(s.attributes.unit_of_measurement || "")))
      .map((s) => [s.entity_id, s.attributes.friendly_name || s.entity_id])
      .sort((a, b) => a[1].localeCompare(b[1], "nb"));
    const rows = e.heaters
      .map((h) => {
        const id = esc(h.entity_id);
        const mode = `<select data-change="hctl" data-entity="${id}" data-field="mode"><option value="switch" ${h.control !== "setpoint" ? "selected" : ""}>Av og på</option><option value="setpoint" ${h.control === "setpoint" ? "selected" : ""}>Senk settpunkt</option></select>`;
        const na = (label) => `<td data-label="${label}" class="na"><span class="muted small">–</span></td>`;
        // Senk gjelder bare «Senk settpunkt», Løft bare med egen temperatursensor
        const lower = h.control === "setpoint"
          ? `<td data-label="Senk"><input class="vac-temp" type="number" step="0.5" min="0.5" max="10" data-change="hctl" data-entity="${id}" data-field="lower" value="${h.lower}"> °</td>`
          : na("Senk");
        const sensorSel = `<select data-change="hctl" data-entity="${id}" data-field="sensor"><option value="">Termostaten</option>${sensors.map(([sid, name]) => `<option value="${esc(sid)}" ${sid === h.temp_sensor ? "selected" : ""}>${esc(name)}</option>`).join("")}</select>`;
        const boost = h.temp_sensor
          ? `<td data-label="Løft"><input class="vac-temp" type="number" step="0.5" min="0.5" max="10" data-change="hctl" data-entity="${id}" data-field="boost" value="${h.boost}"> °</td>`
          : na("Løft");
        const now = h.lowered ? `<span class="muted small">senket nå</span>` : "";
        const dm = h.door_mode || "off";
        const door = h.has_openings
          ? `<select data-change="hctl" data-entity="${id}" data-field="door">${[["off", "Slå av"], ["log", "Bare registrer"], ["warn", "Registrer og varsle"]].map(([v, l]) => `<option value="${v}" ${v === dm ? "selected" : ""}>${l}</option>`).join("")}</select>`
          : `<span class="muted small">ingen dør</span>`;
        const sleep = this._entPicker(h.sleep || [], ["binary_sensor", "input_boolean", "switch"], `data-entity="${id}"`, "hctl-sleep", `dl-sleep-${id}`);
        const sleeping = h.sleep_priority ? ` <span class="muted small">prioritert nå</span>` : "";
        return `<tr><td>${esc(h.name)}${now ? ` ${now}` : ""}${sleeping}</td><td data-label="Styring">${mode}</td>${lower}<td data-label="Temperatursensor">${sensorSel}</td>${boost}<td data-label="Ved åpen dør">${door}</td><td data-label="Søvnsensor" class="sleep-cell">${sleep}</td></tr>`;
      })
      .join("");
    // Temperatur: dag og natt side om side, og hva som gjelder nå
    const tempRows = e.heaters
      .map((h) => {
        const id = esc(h.entity_id);
        const hasNight = h.night != null && h.night_from && h.night_to;
        const nightNow = hasNight && h.night_now;
        const day = h.day ?? h.normal ?? h.setpoint;
        const current = h.normal ?? h.setpoint;
        const dayIn = `<input class="vac-temp" type="number" step="0.5" min="5" max="35" data-change="hctl" data-entity="${id}" data-field="day" value="${day ?? ""}"> °`;
        const nightIn = `<input class="vac-temp" type="number" step="0.5" min="5" max="35" placeholder="–" data-change="hctl" data-entity="${id}" data-field="night" value="${h.night ?? ""}"> °`;
        const times = `<input type="time" data-change="hctl" data-entity="${id}" data-field="night_from" value="${esc((h.night_from || "").slice(0, 5))}" aria-label="Natt fra">–<input type="time" data-change="hctl" data-entity="${id}" data-field="night_to" value="${esc((h.night_to || "").slice(0, 5))}" aria-label="Natt til">`;
        const phase = !hasNight ? "" : nightNow ? "natt" : "dag";
        const nowText = current == null ? "–" : `<b>${fmt(current, 1, "°")}</b>${phase ? ` <span class="chip ${nightNow ? "night" : "ok"}">${phase}</span>` : ""}`;
        return `<tr class="${nightNow ? "is-night" : "is-day"}"><td>${esc(h.name)}</td><td data-label="Gjelder nå">${nowText}</td><td data-label="Dag" class="${hasNight && !nightNow ? "active" : ""}">${dayIn}</td><td data-label="Natt" class="${nightNow ? "active" : ""}">${nightIn}</td><td data-label="Natt fra–til" class="night-cell">${times}</td></tr>`;
      })
      .join("");
    return this._setSection("control", "mdi:tune-vertical", "Styring per ovn", "Temperatur: «Gjelder nå» er det vanlige settpunktet akkurat nå. «Dag» er temperaturen ovnen har utenfor natten; den kan endres når som helst, også om natten (da gjelder den fra morgenen). Er ovnen senket eller løftet nå, flyttes det like mye.\n\nAv og på: Effektstyring slår termostaten av og på (som før).\n\nSenk settpunkt: termostaten står alltid på varme. Når listen vil ha ovnen av, senkes settpunktet med «Senk», og når den skal på, settes det vanlige settpunktet tilbake. Termostaten melder da temperatur hele tiden og regulerer releet selv. Brannfare, brannalarm, åpen dør, «alltid av» og ferie med «Av» slår den likevel helt av.\n\nTemperatursensor: listen, avviket, ferien og brannfaren bruker sensoren i stedet for termostatens egen føler. Når listen vil ha varme, løftes settpunktet med «Løft», så termostaten varmer selv om dens egen føler synes det er varmt nok. Det løftede settpunktet er en øvre sperre.\n\nVed åpen dør (for ovner med dør eller vindu under «Per ovn» øverst): «Slå av» slår ovnen av etter 2 minutter og varsler etter en halvtime. «Bare registrer» styrer ovnen som vanlig, men teller oppstarter med døren åpen, viser døren i «Av og på» og holder åpen dør utenfor læringen av nedkjøling. «Registrer og varsle» varsler også etter en halvtime.\n\nSøvnsensor: en sensor eller bryter som er «på» når noen sover i akkurat dette rommet, f.eks. «Baby sover» fra TTS-soner, «Sover på gjesterommet», leggetidsmodus på klokka eller en input_boolean du slår på selv. Mens den er på, får ovnen i rommet varme først, beholder plassen sin og kobles ut sist ved effekttopper. Du kan velge flere; det holder at én er på. Har ovnen egen søvnsensor, gjelder ikke de felles «Noen sover»-signalene (Innstillinger → Ovner) for den, bare nattvinduet. Tomt: rommet følger de felles signalene hvis det er valgt som soverom.\n\nNatt: egen temperatur og egne tider for ovnen (f.eks. 18° fra 22:00 til 06:00). Når natten starter, får ovnen natt-temperaturen, og om morgenen settes dagtemperaturen tilbake. Endrer du temperaturen på termostaten om natten, gjelder det til morgenen. Endrer du natt-temperaturen om natten, gjelder den med en gang. Tomt felt: ingen natt-temperatur.\n\nEndrer du settpunktet på termostaten, blir det det nye vanlige settpunktet. Tilbake til «Av og på» og «Termostaten» setter det vanlige settpunktet tilbake.\n\nMange termostater tar ikke imot ny temperatur mens de står av. Da holder Effektstyring på det du valgte og sender det når ovnen slås på. Står den lavere enn det nye settpunktet, kan listen slå den på med en gang det er plass.", `<h3 class="cs-sub">Temperatur</h3><div class="cs-table-wrap"><table class="cs-table vac-dev cs-stack temp-table"><thead><tr><th>Ovn</th><th>Gjelder nå</th><th>Dag</th><th>Natt</th><th>Natt fra–til</th></tr></thead><tbody>${tempRows}</tbody></table></div><h3 class="cs-sub">Styring</h3><div class="cs-table-wrap"><table class="cs-table vac-dev cs-stack"><thead><tr><th>Ovn</th><th>Styring</th><th>Senk</th><th>Temperatursensor</th><th>Løft</th><th>Ved åpen dør</th><th>Søvnsensor</th></tr></thead><tbody>${rows}</tbody></table></div>`, true);
  }

  // ------------------------------------------------------------------ ferie

  _vacationPage(e, sub = "") {
    const v = e.vacation;
    if (!v) return `<div class="empty"><p>Ingen data ennå.</p></div>`;
    if (sub === "oppsett") return this._page([this._row([this._vacDevices(e), this._vacSetup(true)]), this._setupBar()]);
    if (sub === "sparing") return this._page([this._vacSaving(e), this._row([this._vacSources(e), this._vacTotals(e)]), this._vacHistory(e)]);
    if (sub === "grafer") return this._graphsView(e, "vacation");
    if (sub === "laert" && e.learning) return this._page([this._learnOverview(e, ["vacation"], "Lært om ferien"), this._learnLog(e, 30, "vacation")]);
    return this._page([this._vacStatus(e), this._vacKpis(e), this._vacPlan(e), this._vacTrips(e)]);
  }

  // Turen som vises under Sparing: den som pågår, ellers den siste med tall per døgn
  _vacShown(e) {
    const v = e.vacation;
    if (v.saving) return { live: true, name: v.active?.name || "Ferien nå", ...v.saving };
    const h = (v.history || []).find((x) => Object.keys(x.by_day || {}).length);
    if (!h) return null;
    const days = Object.values(h.by_day);
    const sum = (k) => days.reduce((n, d) => n + d[k], 0);
    return { live: false, counting: h.counting, name: h.name, kwh: h.saved_kwh, kr: h.saved_kr, normal: sum("normal"), used: sum("used"), by: h.by || {}, days: h.by_day };
  }

  _vacKpis(e) {
    const v = e.vacation;
    const tile = (label, value, note, cls = "") => `<div class="kpi"><span>${label}</span><b class="${cls}">${value}</b><small>${note}</small></div>`;
    const tiles = [];
    const s = v.saving;
    if (v.away) {
      if (s) {
        const share = s.normal > 0 ? (s.kwh / s.normal) * 100 : 0;
        tiles.push(tile("Spart så langt", fmt(s.kwh, 1, "kWh"), `${fmt(share, 0, "%")} under vanlig forbruk`, "pos"));
        if (s.kr !== null && s.kr !== undefined) {
          const start = Date.parse(v.active.start);
          const gone = Date.now() - start;
          const whole = v.active.end ? Date.parse(v.active.end) - start : 0;
          // Anslag først etter et døgn: huset bruker tid på å kjøle seg ned
          const guess = gone >= 86400000 && whole > gone ? `trolig ca. ${fmt((s.kr * whole) / gone, 0, "kr")} for hele turen` : "med prisen du har";
          tiles.push(tile("I kroner", fmt(s.kr, 0, "kr"), guess, "pos"));
        }
      } else tiles.push(tile("Spart så langt", "–", "kommer etter den første hele timen borte"));
      const ups = (v.plan || []).filter((r) => r.up && (r.state === "lower" || r.state === "off")).sort((a, b) => Date.parse(a.up) - Date.parse(b.up));
      if (ups.length) tiles.push(tile("Varmer opp fra", this._vacWhen(ups[0].up), `${esc(ups[0].name)} er først`));
      const rows = (v.plan || []).filter((r) => r.action !== "keep");
      tiles.push(tile("Senket nå", `${rows.filter((r) => r.state === "lower" || r.state === "off").length} av ${rows.length}`, "termostater"));
    } else {
      const year = String(new Date().getFullYear());
      const list = (v.history || []).filter((h) => String(h.end).startsWith(year));
      if (!list.length) return "";
      const sum = (k) => list.reduce((n, h) => n + (h[k] || 0), 0);
      tiles.push(tile(`Spart i ${year}`, fmt(sum("saved_kwh"), 0, "kWh"), list.some((h) => h.counting) ? "teller til huset er varmt igjen" : `${list.length} ${list.length === 1 ? "tur" : "turer"}`, "pos"));
      if (sum("saved_kr")) tiles.push(tile("I kroner", fmt(sum("saved_kr"), 0, "kr"), `${fmt(sum("days"), 0)} døgn borte`, "pos"));
    }
    return `<section class="card wide kpis">${tiles.join("")}</section>`;
  }

  _vacSaving(e) {
    const s = this._vacShown(e);
    const head = `<header><ha-icon icon="mdi:chart-bar"></ha-icon><h2>Forbruk mot vanlig</h2>${s ? `<span class="muted">${esc(s.name)} · per døgn</span>` : ""}${this._infoTip("Blå søyle: det huset brukte det døgnet. Stiplet omriss: det huset vanligvis bruker de samme timene, fra døgnene før dere dro (arbeidsdag og fridag hver for seg). Bare timer dere var borte telles, så første og siste døgn er kortere. Etter hjemkomst telles oppvarmingen med til rommene er omtrent som før (høyst ett døgn), men ikke billading og annet med egen måler. Det er ikke justert for vær: er det mye kaldere enn før turen, blir sparingen vist for lav.")}</header>`;
    if (!s) return `<section class="card">${head}<div class="nodata">Søylene kommer etter den første hele timen borte.</div></section>`;
    const days = Object.keys(s.days).sort();
    const f = this._barFrame("vac_saving", days.length, Math.max(1, ...days.map((d) => Math.max(s.days[d].normal, s.days[d].used))), { unit: "kWh", height: 230 });
    const every = f.every(46);
    const bars = [];
    let svg = f.grid;
    days.forEach((d, i) => {
      const { normal, used, kr } = s.days[d];
      const bw = Math.min(64, Math.max(3, f.step * 0.62));
      const x = f.left + i * f.step + (f.step - bw) / 2;
      const rect = (val, cls) => `<rect x="${x.toFixed(1)}" y="${f.y(val).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, f.y(0) - f.y(val)).toFixed(1)}" rx="2" class="${cls}"/>`;
      svg += rect(used, "dc-paid") + rect(normal, "dc-ref");
      const date = new Date(`${d}T12:00:00`);
      if (i % every === 0) svg += `<text x="${(f.left + (i + 0.5) * f.step).toFixed(1)}" y="${f.height - 7}" class="axis" text-anchor="middle">${date.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })}</text>`;
      const diff = normal - used;
      const row = (l, val, cls = "") => `<div class="dc-tip"><span>${l}</span><b class="${cls}">${val}</b></div>`;
      bars.push({
        label: date.toLocaleDateString("nb-NO", { weekday: "long", day: "numeric", month: "long" }),
        html: row("Brukt", fmt(used, 1, "kWh")) + row("Vanlig", fmt(normal, 1, "kWh")) + row(diff >= 0 ? "Spart" : "Mer enn vanlig", fmt(Math.abs(diff), 1, "kWh"), diff >= 0 ? "pos" : "neg") + (kr ? row("Kroner", fmt(kr, 0, "kr")) : ""),
      });
    });
    this._charts.vac_saving = { kind: "bar", bars, step: f.step, left: f.left, right: f.right, w: f.w };
    return `<section class="card">${head}
      <div class="stats">
        <div><span>Vanlig</span><b>${fmt(s.normal, 0, "kWh")}</b></div>
        <div><span>Brukt</span><b>${fmt(s.used, 0, "kWh")}</b></div>
        <div><span>Spart${s.live || s.counting ? " så langt" : ""}</span><b class="pos">${fmt(s.kwh, 0, "kWh")}</b>${s.kr !== null && s.kr !== undefined ? `<small>${fmt(s.kr, 0, "kr")}</small>` : ""}</div>
      </div>
      <div class="chart" data-chart="vac_saving" data-cw="vac_saving" data-w="${f.w}"><svg viewBox="0 0 ${f.w} ${f.height}" width="${f.w}" height="${f.height}" role="img" aria-label="Forbruk mot vanlig per døgn">${svg}<line class="cursor" x1="0" x2="0" y1="0" y2="0"/></svg><div class="tip"></div>
      <div class="legend"><span><i class="dc-sw-paid"></i>Brukt</span><span><i class="dc-sw-ref"></i>Vanlig</span></div></div></section>`;
  }

  // Hvilke forbrukere sparingen kommer fra
  _vacSources(e) {
    const s = this._vacShown(e);
    const rows = Object.entries(s?.by || {}).filter(([, kwh]) => Math.abs(kwh) >= 0.05).sort((a, b) => b[1] - a[1]);
    if (!rows.length) return "";
    const top = Math.max(...rows.map(([, kwh]) => Math.abs(kwh)));
    return `<section class="card"><header><ha-icon icon="mdi:podium"></ha-icon><h2>Hvor sparingen kommer fra</h2>${this._infoTip("Forbrukere med effektsensor, mot det de vanligvis bruker de samme timene. «Mer enn vanlig» er rødt, for eksempel når noe sto på mens dere var borte.")}</header>
      <div class="uses">${rows
        .map(([name, kwh]) => `<div class="use ${kwh < 0 ? "more" : ""}"><div class="use-head"><span>${esc(name)}</span><b class="${kwh < 0 ? "neg" : ""}">${fmt(Math.abs(kwh), 1, "kWh")}${kwh < 0 ? " mer" : ""}</b></div><div class="use-bar"><div style="width:${((Math.abs(kwh) / top) * 100).toFixed(1)}%"></div></div></div>`)
        .join("")}</div></section>`;
  }

  _vacTotals(e) {
    const list = e.vacation.history || [];
    if (!list.length) return "";
    const sum = (k) => list.reduce((n, h) => n + (h[k] || 0), 0);
    return `<section class="card"><header><ha-icon icon="mdi:sigma"></ha-icon><h2>Alle turer</h2></header><div class="stats">
      <div><span>Turer</span><b>${list.length}</b><small>${fmt(sum("days"), 0)} døgn borte</small></div>
      <div><span>Spart</span><b>${fmt(sum("saved_kwh"), 0, "kWh")}</b></div>
      <div><span>Kroner</span><b>${sum("saved_kr") ? fmt(sum("saved_kr"), 0, "kr") : "–"}</b></div>
    </div></section>`;
  }

  // Valgene som før bare lå under Konfigurer på nytt → Ferie
  // notify: på innstillingssiden står mottakerne allerede blant de andre feltene
  _vacSetup(notify = false) {
    const c = this._vacConfigured();
    const states = this._hass?.states || {};
    const calendars = Object.keys(states).filter((id) => id.startsWith("calendar."));
    if (c.calendar && !calendars.includes(c.calendar)) calendars.push(c.calendar);
    const name = (id) => states[id]?.attributes?.friendly_name || id;
    const row = (label, about, control) => `<div class="vac-set"><b>${label}</b><span class="muted small">${about}</span>${control}</div>`;
    const pick = (field, list, domains) => this._entPicker(list || [], domains, `data-field="${field}"`, "vac-ent", `dl-${field}`);
    const settings = this.entry?.settings || {};
    const to = settings.values?.vacation_notify_to || [];
    const receivers = (settings.receivers || []).length
      ? `<div class="checks">${settings.receivers.map((r) => `<label class="check" title="${esc(r.id)}"><input type="checkbox" data-change="opt-list" data-key="vacation_notify_to" value="${esc(r.id)}" ${to.includes(r.id) ? "checked" : ""}><span>${esc(r.name)}</span></label>`).join("")}</div>`
      : `<span class="muted small">Fant ingen push-mottakere i TTS-soner.</span>`;
    return `<section class="card"><header><ha-icon icon="mdi:cog-outline"></ha-icon><h2>Når ferien starter og slutter</h2>${this._infoTip("Endringene samles, og lagres når du trykker «Lagre og start på nytt» nederst. Omstarten tar noen sekunder. En ferie som pågår, fortsetter.\n\nVil du at ferien bare skal følge kalenderen, lar du Personer og Avstand hjem stå tomme.")}</header>
      ${row("Kalender", "Hendelser med nøkkelordet i tittelen blir turer.", `<select data-change="vac-setup" data-field="vacation_calendar"><option value="">Ingen</option>${calendars.map((id) => `<option value="${esc(id)}" ${id === c.calendar ? "selected" : ""}>${esc(name(id))}</option>`).join("")}</select>`)}
      ${row("Nøkkelord", "Store og små bokstaver er det samme.", `<input type="text" data-change="vac-setup" data-field="vacation_keyword" value="${esc(c.keyword || "")}">`)}
      ${row("Personer", "Er noen hjemme i 10 minutter, avsluttes ferien. Tomt: ferien varer til den er over i kalenderen.", pick("vacation_persons", c.persons, ["person"]))}
      ${row("Avstand hjem", "Avstandssensorer fra Proximity. Er dere innenfor 35 km og har kommet minst 10 km nærmere på 20 minutter, varmes huset opp, og dere får et varsel. Ferien avsluttes når dere er fremme. Snur dere, senkes varmen igjen.", pick("vacation_proximity", c.proximity, ["sensor"]))}
      ${notify ? row("Varsel på vei hjem", "Telefoner og biler som får varselet, med knappen «Avslutt ferien». Lagres med en gang. Ingen valgt: de som får info-varsler.", receivers) : ""}
    </section>`;
  }

  // «17:21» i dag, ellers med dato
  _sinceWhen(iso) {
    const d = new Date(iso);
    return d.toDateString() === new Date().toDateString() ? clock(d) : this._vacWhen(iso);
  }

  _vacWhen(iso) {
    if (!iso) return "–";
    const d = new Date(iso);
    return `${d.toLocaleDateString("nb-NO", { weekday: "short", day: "numeric", month: "short" })} ${clock(d)}`;
  }

  _vacStatus(e) {
    const v = e.vacation;
    const a = v.active;
    const next = (v.trips || []).find((t) => !a || t.id !== a.id);
    let head;
    let body;
    if (a && v.away) {
      head = `<span class="chip warn">ferie nå</span>`;
      body = `<p><b>${esc(a.name)}</b> · borte siden ${this._vacWhen(a.start)} · hjemme ${a.end ? this._vacWhen(a.end) : "når noen kommer hjem"}</p>${v.eta ? `<p class="muted small">På vei hjem: beregnet ${this._vacWhen(v.eta)} (Proximity)</p>` : ""}`;
    } else if (a) {
      head = `<span class="chip">forbereder</span>`;
      body = `<p><b>${esc(a.name)}</b> · avreise ${this._vacWhen(a.start)}. Gulvvarmen er slått av før avreise.</p>`;
    } else if (next) {
      head = `<span class="chip">planlagt</span>`;
      body = `<p>Neste: <b>${esc(next.name)}</b> · ${this._vacWhen(next.start)} – ${this._vacWhen(next.end)}</p>`;
    } else {
      head = `<span class="chip ok">hjemme</span>`;
      body = `<p class="muted">Ingen ferie planlagt.</p>`;
    }
    const btn = v.away
      ? `<button class="btn" data-action="vac-stop"><ha-icon icon="mdi:home-import-outline"></ha-icon>Avslutt ferie</button>`
      : `<button class="btn" data-action="vac-now"><ha-icon icon="mdi:island"></ha-icon>Borte nå</button>`;
    const cfg = v.configured || {};
    const sources = [cfg.calendar ? `kalender ${esc(cfg.calendar)} («${esc(cfg.keyword)}»)` : "", cfg.persons.length ? `${cfg.persons.length} personer` : "", cfg.proximity.length ? "Proximity" : ""].filter(Boolean).join(" · ");
    return `<section class="card wide"><header><ha-icon icon="mdi:island"></ha-icon><h2>Ferie</h2>${head}${this._infoTip("Før avreise senkes eller slås termostatene av, etter det du har valgt under Oppsett. Gulvvarme slås av noen timer før, fordi den holder på varmen. Før hjemkomst starter hver termostat så den er varm til dere er hjemme: badene med gulvvarme mye tidligere enn ovnene. Kommer noen hjem før, eller Proximity ser at dere er på vei hjem, varmes alt opp. Ferien avsluttes når noen har vært hjemme i 10 minutter.")}</header>
      ${body}
      <div class="controls">${btn}</div>
      <p class="muted small">${sources ? `Bruker ${sources}.` : "Velg kalender og personer under Oppsett, så starter og slutter ferien av seg selv."}</p>
    </section>`;
  }

  _vacPlan(e) {
    const rows = e.vacation.plan || [];
    if (!rows.length) return "";
    const STATE = { home: ["hjemme", ""], lower: ["senket", "warn"], off: ["av", "warn"], heating: ["varmer opp", "ok"] };
    const body = rows
      .filter((r) => r.action !== "keep")
      .map((r) => {
        const [label, cls] = STATE[r.state] || [r.state, ""];
        return `<tr><td>${esc(r.name)} <span class="tag">${{ floor: "gulvvarme", pump: "varmepumpe" }[r.type] || "ovn"}</span></td><td><span class="chip ${cls}">${label}</span></td><td class="num">${this._vacWhen(r.down)}</td><td class="num">${this._vacWhen(r.up)}</td><td class="num">${fmt(r.now, 1, "°")} → ${fmt(r.setpoint, 1, "°")}</td></tr>`;
      })
      .join("");
    return `<section class="card wide"><header><ha-icon icon="mdi:timeline-clock-outline"></ha-icon><h2>Plan</h2>${this._infoTip("«Ned» er når termostaten senkes eller slås av. «Opp» er beregnet ut fra hvor mange grader rommet må opp og hvor raskt det varmes (lært per termostat), pluss en halv time. Varmepumpen starter i tillegg noen timer før ovnene i rommene den når. Tiden flytter seg etter hvert som rommet kjøles ned, og når dere er på vei hjem.")}</header>
      <div class="cs-table-wrap"><table class="cs-table"><thead><tr><th>Termostat</th><th>Nå</th><th class="num">Ned</th><th class="num">Opp</th><th class="num">Temp → mål</th></tr></thead><tbody>${body}</tbody></table></div>
    </section>`;
  }

  _vacTrips(e) {
    const v = e.vacation;
    const d = this._vacDraftValues();
    const list = (v.trips || [])
      .map(
        (t) =>
          `<li class="vac-trip"><div><b>${esc(t.name)}</b> <span class="tag">${t.source === "calendar" ? "kalender" : t.source === "now" ? "borte nå" : "lagt inn"}</span><div class="muted small">${this._vacWhen(t.start)} – ${t.end ? this._vacWhen(t.end) : "til noen er hjemme"}</div></div>${t.source === "calendar" ? "" : `<button class="text-btn" data-action="vac-del" data-id="${esc(t.id)}" title="Fjern turen">Fjern</button>`}</li>`
      )
      .join("");
    const input = (field, type, value, label) => `<label class="vac-in"><span>${label}</span><input type="${type}" data-change="vac-draft" data-field="${field}" value="${esc(value)}"></label>`;
    return `<section class="card"><header><ha-icon icon="mdi:calendar-range"></ha-icon><h2>Turer</h2>${this._infoTip(`Legg inn når dere drar og når dere er hjemme. Hendelser i kalenderen med «${v.configured.keyword}» i tittelen kommer inn av seg selv. Heldagshendelser får avreise kl. ${d.fromTime} første dag og hjemkomst kl. ${d.toTime} siste dag. Huset skal være varmt til hjemkomsttiden, så sett den tidligste tiden dere kan komme.`)}</header>
      ${list ? `<ul class="vac-trips">${list}</ul>` : `<div class="nodata">Ingen turer</div>`}
      <div class="vac-form">
        ${input("name", "text", d.name, "Navn")}
        <div class="vac-row">${input("from", "date", d.from, "Avreise")}${input("fromTime", "time", d.fromTime, "kl.")}</div>
        <div class="vac-row">${input("to", "date", d.to, "Hjemme")}${input("toTime", "time", d.toTime, "kl.")}</div>
        <div class="controls"><button class="btn" data-action="vac-add"><ha-icon icon="mdi:plus"></ha-icon>Legg til tur</button></div>
      </div>
    </section>`;
  }

  _vacDevices(e) {
    const v = e.vacation;
    const pump = (v.devices || []).some((r) => r.type === "pump" && r.action !== "keep");
    const rows = (v.devices || [])
      .map((r) => {
        const sel = (field, value, opts) => `<select data-change="vac-dev" data-entity="${esc(r.entity_id)}" data-field="${field}">${opts.map(([o, l]) => `<option value="${o}" ${o === value ? "selected" : ""}>${l}</option>`).join("")}</select>`;
        return `<tr><td>${esc(r.name)}</td><td data-label="Type">${sel("device_type", r.type, [["heater", "Ovn"], ["floor", "Gulvvarme"], ["pump", "Varmepumpe"]])}</td><td data-label="Ved ferie">${sel("device_action", r.action, [["lower", "Senk"], ["off", "Av"], ["keep", "Ikke endre"]])}</td>${r.action === "lower" ? `<td data-label="Bortetemp"><input class="vac-temp" type="number" step="0.5" min="5" max="30" data-change="vac-dev" data-entity="${esc(r.entity_id)}" data-field="temp" value="${r.temp}"> °</td>` : `<td data-label="Bortetemp" class="na"><span class="muted small">–</span></td>`}${pump ? (r.type === "heater" && r.action !== "keep" ? `<td data-label="Får varme fra pumpen"><input type="checkbox" aria-label="${esc(r.name)}: får varme fra varmepumpen" data-change="vac-dev" data-entity="${esc(r.entity_id)}" data-field="pumped" ${r.pumped ? "checked" : ""}><span class="vac-pumped">Får varme fra pumpen</span></td>` : `<td data-label="Får varme fra pumpen" class="na"><span class="muted small">–</span></td>`) : ""}</tr>`;
      })
      .join("");
    const lead = e.settings?.values?.vacation_pump_lead_h ?? 3;
    const pumpLead = pump
      ? `<div class="set-row"><span>Varmepumpen starter før ovnene${this._infoTip("Kryss av «Får varme fra pumpen» for ovnene i rommene varmepumpen når. Ved planlagt hjemkomst starter pumpen så mange timer før den første av dem, så ovnene bare tar resten. Døren til rommet må stå åpen. Kommer dere hjem før planen, er det ikke noe forsprang. 0: av.")}</span><span class="input"><input type="number" inputmode="decimal" data-change="opt" data-type="number" data-key="vacation_pump_lead_h" value="${esc(lead)}" min="0" max="12" step="0.5"><em>t</em></span></div>`
      : "";
    const water = e.settings?.values?.vacation_water || v.water.mode;
    const waterSel = `<select data-change="opt" data-key="vacation_water"><option value="normal" ${water === "normal" ? "selected" : ""}>Som vanlig</option><option value="cheap" ${water === "cheap" ? "selected" : ""}>Bare billige timer</option><option value="off" ${water === "off" ? "selected" : ""}>Av, varm før hjemkomst</option></select>`;
    const cheapH = e.settings?.values?.vacation_water_cheap_h ?? 5;
    const blocks = (v.water.blocks || []).filter(([, end]) => new Date(end) > new Date());
    const waterCheap =
      water === "cheap"
        ? `${v.water.spot ? `<div class="set-row"><span>Billigste timer i døgnet</span><span class="input"><input type="number" inputmode="numeric" data-change="opt" data-type="number" data-key="vacation_water_cheap_h" value="${esc(cheapH)}" min="1" max="12" step="1"><em>t</em></span></div>` : ""}${blocks.length ? `<p class="muted small">Får gå: ${blocks.map(([s, end]) => `${this._vacWhen(s)}–${clock(new Date(end))}`).join(", ")}</p>` : ""}`
        : "";
    return `<section class="card"><header><ha-icon icon="mdi:thermostat"></ha-icon><h2>Termostater og bereder</h2>${this._infoTip("Type: ovn varmer raskt, gulvvarme tregt. Senk: settes til bortetemperaturen (ikke for lavt, ellers tar oppvarmingen lang tid). Av: slås helt av (f.eks. sauna). Ikke endre: ferien rører den ikke. Ovnene i listen er alltid med. Berederen: «Bare billige timer» går i den billige perioden (natt), eller i de billigste timene i døgnet med spotavtale. «Av, varm før hjemkomst» står av og fyller hele tanken før dere kommer hjem, og varmes helt opp hver 7. dag mot legionella.")}</header>
      <div class="cs-table-wrap"><table class="cs-table vac-dev cs-stack"><thead><tr><th>Termostat</th><th>Type</th><th>Ved ferie</th><th>Bortetemp</th>${pump ? "<th>Får varme fra pumpen</th>" : ""}</tr></thead><tbody>${rows}</tbody></table></div>
      ${pumpLead}
      <div class="vac-set"><b>Flere termostater</b><span class="muted small">Varmepumpe, gulvvarme på bad og annet som ikke er i ovnslisten. Bare ferien senker dem.</span>${this._entPicker(this._vacConfigured().extra, ["climate"], `data-field="vacation_extra"`, "vac-ent", "dl-vacation_extra")}</div>
      ${e.water?.configured !== false ? `<div class="set-row"><span>Bereder</span>${waterSel}</div>${waterCheap}` : ""}
    </section>`;
  }

  _vacHistory(e) {
    const list = e.vacation.history || [];
    if (!list.length) return "";
    const body = list
      .map((h) => {
        const late = Object.values(h.devices || {}).filter((x) => x.late_min > 15);
        return `<tr><td>${esc(h.name)}</td><td>${this._vacWhen(h.start)} – ${this._vacWhen(h.end)}</td><td class="num">${fmt(h.days, 1)}</td><td class="num">${h.saved_kwh !== null && h.saved_kwh !== undefined ? fmt(h.saved_kwh, 0, "kWh") : "–"}${h.counting ? `<br><small class="muted">teller fortsatt</small>` : ""}</td><td class="num">${h.saved_kr ? fmt(h.saved_kr, 0, "kr") : "–"}</td><td>${late.length ? `<span class="chip warn">sent: ${esc(late.map((x) => `${x.name} ${x.late_min} min`).join(", "))}</span>` : `<span class="chip ok">varmt i tide</span>`}</td></tr>`;
      })
      .join("");
    return `<section class="card wide"><header><ha-icon icon="mdi:history"></ha-icon><h2>Tidligere turer</h2>${this._infoTip("Spart er forbruket mot det huset vanligvis bruker de samme timene (arbeidsdag og fridag hver for seg), med prisen du hadde. Oppvarmingen etter hjemkomst trekkes fra til rommene er omtrent som før, i høyst ett døgn. «Sent» viser termostater som ikke var varme ved hjemkomst; neste gang starter de tidligere.")}</header>
      <div class="cs-table-wrap"><table class="cs-table"><thead><tr><th>Tur</th><th>Når</th><th class="num">Døgn</th><th class="num">Spart</th><th class="num">kr</th><th>Varmt?</th></tr></thead><tbody>${body}</tbody></table></div>
    </section>`;
  }

  // ------------------------------------------------------------------ grafer

  _graphEntities(e) {
    const ids = [
      e.sources.house,
      e.sources.charger_power,
      e.entities.allowed_power,
      e.entities.charger_current,
      e.entities.hour_energy,
      e.sources.current,
      e.entities.load_level,
      e.sources.water_power,
      e.sources.water_heater,
      e.outdoor?.source,
    ];
    for (const h of e.heaters) {
      ids.push(h.entity_id, e.entities[`${h.entity_id}_temperature`], e.entities[`${h.entity_id}_setpoint`], h.power_source);
    }
    for (const f of e.floors || []) ids.push(f.entity_id, f.power_source);
    if (e.ventilation) ids.push(e.ventilation.fan, ...Object.values(e.ventilation.entities || {}));
    for (const h of e.heaters) ids.push(...(h.openings || []));
    ids.push(e.entities.heater_power);
    return [...new Set(ids.filter(Boolean))];
  }

  async _loadGraphs(e) {
    const hours = this._gRange || 24;
    const key = `${e.entry_id}:${hours}`;
    if (this._gLoading || (this._gLoaded === key && Date.now() - (this._gAt || 0) < 5 * 60 * 1000)) return;
    this._gLoading = true;
    const ids = this._graphEntities(e);
    const end = new Date();
    const start = new Date(end.getTime() - hours * 3600 * 1000);
    try {
      const result = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        entity_ids: ids,
        minimal_response: true,
        no_attributes: true,
        significant_changes_only: false,
      });
      const values = {};
      const states = {};
      for (const id of ids) {
        const rows = result[id] || [];
        const pts = rows
          .map((r) => [Math.round((r.lu ?? r.lc ?? 0) * 1000) || Date.parse(r.last_updated || r.last_changed), r.s ?? r.state])
          .filter((p) => Number.isFinite(p[0]));
        states[id] = pts;
        values[id] = pts.map(([t, v]) => [t, num(v)]);
      }
      this._gh = values;
      this._ghStates = states;
      this._gLoaded = key;
      this._gAt = Date.now();
    } catch (err) {
      this._gh = this._gh || {};
      this._ghStates = this._ghStates || {};
    }
    this._gLoading = false;
    this._schedule(true);
  }

  // Perioder der en bryter/ovn sto på (alt annet enn av)
  // Dør eller vindu åpent (binary_sensor «on»)
  _bandSeries(bands, value, hours) {
    const end = Date.now();
    const start = end - hours * 3600 * 1000;
    const out = [[start, 0]];
    for (const [a, b] of bands) {
      if (b <= start) continue;
      const s = Math.max(a, start);
      out.push([s, 0], [s, value], [Math.min(b, end), value], [Math.min(b, end), 0]);
    }
    out.push([end, out[out.length - 1][1]]);
    return out;
  }

  _doorBands(id) {
    const rows = (this._ghStates?.[id] || []).slice();
    const live = this._str(id);
    if (live !== null) rows.push([Date.now(), live]);
    const bands = [];
    let start = null;
    for (const [t, s] of rows) {
      if (s === "on" && start === null) start = t;
      if (s !== "on" && start !== null) {
        bands.push([start, t]);
        start = null;
      }
    }
    if (start !== null) bands.push([start, Date.now()]);
    return bands;
  }

  _onBands(id, hours) {
    const rows = (this._ghStates?.[id] || []).slice();
    const live = this._str(id);
    if (live !== null) rows.push([Date.now(), live]);
    const bands = [];
    let start = null;
    for (const [t, s] of rows) {
      const on = s !== "off" && s !== "unavailable" && s !== "unknown";
      if (on && start === null) start = t;
      if (!on && start !== null) {
        bands.push([start, t]);
        start = null;
      }
    }
    if (start !== null) bands.push([start, Date.now()]);
    return bands;
  }

  // Perioder over en effekt (ovn med effektsensor: på = trekker strøm)
  _powerBands(id, hours, min = 100) {
    const rows = (this._gh?.[id] || []).slice();
    const live = this._val(id);
    if (live !== null) rows.push([Date.now(), live]);
    const bands = [];
    let start = null;
    for (const [t, v] of rows) {
      const on = v !== null && v >= min;
      if (on && start === null) start = t;
      if (!on && start !== null) {
        bands.push([start, t]);
        start = null;
      }
    }
    if (start !== null) bands.push([start, Date.now()]);
    return bands;
  }

  _onOffChart(e, hours) {
    const rows = e.heaters.map((h) => ({
      name: h.name,
      color: COLORS.house,
      bands: h.power_source ? this._powerBands(h.power_source, hours) : this._onBands(h.entity_id, hours),
      door: (h.openings || []).flatMap((id) => this._doorBands(id)),
    }));
    if (e.sources.water_heater) {
      rows.push({
        name: "Bereder",
        color: COLORS.water,
        bands: e.sources.water_power ? this._powerBands(e.sources.water_power, hours) : this._onBands(e.sources.water_heater, hours),
      });
    }
    if (e.ventilation?.heater) {
      const id = e.ventilation.heater;
      rows.push({ name: "Ettervarmer (vent.)", color: COLORS.water, bands: id.startsWith("binary_sensor.") ? this._doorBands(id) : this._powerBands(id, hours, 0.5) });
    }
    // Uten effektsensor står termostaten på «varme» hele tiden, så bare de med sensor vises
    (e.floors || []).filter((f) => f.power_source).forEach((f, i) => {
      rows.push({
        name: f.name,
        color: COLORS.b,
        sep: i === 0,
        bands: this._powerBands(f.power_source, hours),
      });
    });
    if (!rows.length) return `<div class="nodata">Ingen ovner</div>`;
    const w = this._chartW("onoff");
    const narrow = w < 520;
    const longest = Math.max(...rows.map((r) => textWidth(r.name)));
    const label = Math.min(narrow ? 104 : 170, Math.max(70, longest + 14));
    const maxChars = Math.floor((label - 14) / 6.9);
    const rowH = narrow ? 22 : 24;
    const top = 4;
    const axis = 24;
    const sepAt = rows.findIndex((r) => r.sep);
    const gap = sepAt > 0 ? 12 : 0;
    const rowY = (i) => top + i * rowH + (sepAt > 0 && i >= sepAt ? gap : 0);
    const bottomY = top + rows.length * rowH + gap;
    const height = bottomY + axis;
    const end = Date.now();
    const start = end - hours * 3600 * 1000;
    const right = 52;
    const x = (ts) => label + ((Math.max(ts, start) - start) / (end - start)) * (w - label - right);
    let svg = "";
    const ticks = timeTicks(start, end, w - label - right);
    for (const { t, text, major } of ticks) {
      const xx = x(t).toFixed(1);
      svg += `<line x1="${xx}" x2="${xx}" y1="${top}" y2="${bottomY}" class="oo-grid${major ? " major" : ""}"/><text x="${xx}" y="${height - 7}" class="axis${major ? " strong" : ""}" text-anchor="middle">${esc(text)}</text>`;
    }
    rows.forEach((r, i) => {
      const y = rowY(i);
      if (r.sep && i > 0) svg += `<line x1="4" x2="${w - 4}" y1="${y - gap / 2}" y2="${y - gap / 2}" class="oo-sep"/>`;
      svg += `<rect x="${label}" y="${y + 4}" width="${w - label - right}" height="${rowH - 8}" rx="3" class="oo-track"/>`;
      svg += `<text x="${label - 10}" y="${y + rowH / 2 + 4}" class="axis oo-name" text-anchor="end">${esc(r.name.length > maxChars ? r.name.slice(0, maxChars - 1) + "…" : r.name)}<title>${esc(r.name)}</title></text>`;
      let onMs = 0;
      for (const [a, b] of r.bands) {
        if (b <= start) continue;
        const x1 = x(a);
        const x2 = x(b);
        onMs += Math.min(b, end) - Math.max(a, start);
        svg += `<rect x="${x1.toFixed(1)}" y="${y + 4}" width="${Math.max(x2 - x1, 1.5).toFixed(1)}" height="${rowH - 8}" rx="2" fill="${r.color}"><title>${esc(r.name)}: ${clock(new Date(Math.max(a, start)))}–${clock(new Date(b))}</title></rect>`;
      }
      for (const [a, b] of r.door || []) {
        if (b <= start) continue;
        const x1 = x(a);
        const x2 = x(b);
        svg += `<rect x="${x1.toFixed(1)}" y="${y + rowH - 5}" width="${Math.max(x2 - x1, 1.5).toFixed(1)}" height="3" rx="1" class="oo-door"><title>${esc(r.name)}: dør åpen ${clock(new Date(Math.max(a, start)))}–${clock(new Date(b))}</title></rect>`;
      }
      r.share = onMs / (end - start);
      // Andel av tiden på, til høyre for raden
      svg += `<text x="${w - 4}" y="${y + rowH / 2 + 4}" class="axis oo-share" text-anchor="end">${fmt(r.share * 100, 0)} %</text>`;
    });
    return `<div class="chart" data-cw="onoff" data-w="${w}"><svg viewBox="0 0 ${w} ${height}" width="${w}" height="${height}" role="img" aria-label="Av og på">${svg}</svg>
      <div class="legend"><span><i style="background:${COLORS.house}"></i>Ovn på</span>${rows.some((r) => r.color === COLORS.water) ? `<span><i style="background:${COLORS.water}"></i>Bereder / ettervarmer på</span>` : ""}${rows.some((r) => r.color === COLORS.b) ? `<span><i style="background:${COLORS.b}"></i>Gulvvarme varmer</span>` : ""}${rows.some((r) => (r.door || []).length) ? `<span><i class="oo-door-sw"></i>Dør åpen</span>` : ""}<span class="muted">Tallet til høyre: andel av tiden på</span></div></div>`;
  }

  // Hus uten bil = totalt minus lader, regnet på felles tidspunkter
  _baseSeries(e, h) {
    const house = this._series(e.sources.house, h, this._gh);
    if (!e.sources.charger_power) return house;
    const car = this._series(e.sources.charger_power, h, this._gh);
    return house.map(([t, v]) => {
      const c = valueAt(car, t);
      return [t, v === null ? null : Math.max(v - (c || 0), 0)];
    });
  }

  // Valg av tidsrom for grafene (felles for alle grafsidene)
  _rangeControl() {
    const h = this._gRange || 24;
    return `<div class="segmented small">${[
      [6, "6 t"],
      [24, "24 t"],
      [168, "7 døgn"],
    ]
      .map(([r, label]) => `<button class="${h === r ? "on" : ""}" data-action="graph-range" data-value="${r}">${label}</button>`)
      .join("")}</div>`;
  }

  // Grafkortene for et tema: power, heat, water eller car
  _graphCards(e, topic) {
    const h = this._gRange || 24;
    this._loadGraphs(e);
    if (!this._gh || this._gLoaded !== `${e.entry_id}:${h}`) {
      return [`<section class="card"><div class="nodata">Henter historikk …</div></section>`];
    }
    const G = this._gh;
    const card = (icon, title, body, sub = "", tip = "") =>
      `<section class="card"><header><ha-icon icon="${icon}"></ha-icon><h2>${title}</h2>${sub ? `<span class="muted">${sub}</span>` : ""}${tip ? this._infoTip(tip) : ""}</header>${body}</section>`;
    const flat = (val, color, name) => ({ name, color, dash: true, points: [[Date.now() - h * 3600000, val], [Date.now(), val]] });

    if (topic === "power") {
      const power = [
        { name: "Hus uten bil", color: COLORS.house, points: this._baseSeries(e, h), fill: true },
        { name: "Billader", color: COLORS.car, points: this._series(e.sources.charger_power, h, G) },
        { name: "Totalt", color: "#9e9e9e", points: this._series(e.sources.house, h, G) },
        { name: "Tillatt", color: COLORS.allowed, points: this._series(e.entities.allowed_power, h, G), dash: true },
      ].filter((s) => s.points.length);
      const v = e.settings?.values || {};
      const current = [
        { name: "Strøm", color: "#2196f3", points: this._series(e.sources.current, h, G) },
        flat(e.fuse, "var(--es-bad)", `Sikring ${e.fuse} A`),
        ...(v.max_current ? [flat(v.max_current, COLORS.allowed, `Maks strøm ${v.max_current} A`)] : []),
      ].filter((s) => s.points.length);
      const level = [{ name: "Trinn", color: "var(--es-warn)", points: this._series(e.entities.load_level, h, G) }].filter((s) => s.points.length);
      const quiet = level.length && level.every((s) => s.points.every(([, x]) => !x));
      return [
        card("mdi:flash", "Effekt", this._lineChart("g_power", power, h, { unit: "W", height: 260 }), "hele huset, billaderen og grensen"),
        e.sources.current ? card("mdi:current-ac", "Strøm mot sikringen", this._lineChart("g_current", current, h, { unit: "A", height: 200, format: (x) => fmt(x, 1, "A") })) : "",
        e.entities.load_level
          ? card("mdi:stairs", "Utkoblingstrinn", quiet ? `<div class="nodata">Ingen utkobling i perioden: trinn 0 hele tiden</div>` : this._lineChart("g_level", level, h, { unit: "", height: 140, yMax: 3, ticks: [0, 1, 2, 3], format: (x) => fmt(x, 0) }), "", "Nødbremsen: 1 = «lav» koblet ut, 2 = også «medium», 3 = alt.")
          : "",
      ];
    }
    if (topic === "water") {
      if (!e.sources.water_power) return [];
      const water = [{ name: "Bereder", color: COLORS.water, points: this._series(e.sources.water_power, h, G), fill: true }];
      return [card("mdi:water-boiler", "Bereder: effekt", this._lineChart("g_water", water, h, { unit: "W", height: 180, bands: this._onBands(e.sources.water_heater, h) }), "skravert = reléet på")];
    }
    if (topic === "heat") {
      const outdoor = e.outdoor?.source ? this._series(e.outdoor.source, h, G) : [];
      const heaterCharts = e.heaters
        .map((heater, i) => {
          const temp = this._series(e.entities[`${heater.entity_id}_temperature`], h, G);
          const set = this._series(e.entities[`${heater.entity_id}_setpoint`], h, G);
          const series = [
            { name: "Temperatur", color: GRAPH_COLORS[i % GRAPH_COLORS.length], points: temp },
            { name: "Settpunkt", color: "#9e9e9e", points: set, dash: true },
          ].filter((s) => s.points.length);
          if (!series.length) return "";
          const now = series[0].points.length ? series[0].points[series[0].points.length - 1][1] : null;
          return `<div class="graph-heater"><h3>${esc(heater.name)}${now !== null ? `<b>${fmt(now, 1, "°")}</b>` : ""}</h3>${this._lineChart(`heater_${i}`, series, h, {
            unit: "°",
            autoMin: true,
            height: 160,
            legend: false,
            bands: this._onBands(heater.entity_id, h),
            format: (val) => fmt(val, 1, "°"),
          })}</div>`;
        })
        .join("");
      // Hver ovn: målt effekt, eller merkeeffekt når den står på (uten sensor). Stablet, så toppen er summen.
      const heaterPower = e.heaters
        .map((heater, i) => {
          const color = GRAPH_COLORS[i % GRAPH_COLORS.length];
          if (heater.power_source) return { name: heater.name, color, points: this._series(heater.power_source, h, G) };
          const rated = heater.manual_power || heater.learned_power;
          if (!rated) return null;
          return { name: `${heater.name} (anslått)`, color, points: this._bandSeries(this._onBands(heater.entity_id, h), rated, h) };
        })
        .filter((s) => s && s.points.length);
      return [
        card("mdi:toggle-switch-outline", "Av og på", this._onOffChart(e, h), `når ovnene${e.sources.water_heater ? " og berederen" : ""} har stått på`, `Hver rad er en ovn. Fargen viser når den sto på (målt effekt over 100 W, eller termostaten på uten effektsensor).${(e.floors || []).some((f) => f.power_source) ? " Gulvvarmen står under streken." : ""}${e.heaters.some((x) => x.has_openings) ? " Tynn mørk strek nederst: døren eller vinduet var åpent." : ""}`),
        heaterPower.length ? card("mdi:flash-outline", "Ovner: effekt", this._lineChart("g_heater_power", heaterPower, h, { unit: "W", height: 240, stack: true }), "stablet, så toppen er summen", "Hver farge er en ovn, lagt oppå hverandre. Ovner uten effektsensor er anslått fra merkeeffekten når de står på.") : "",
        heaterCharts ? card("mdi:thermometer", "Temperatur og settpunkt", `<div class="legend top"><span><i style="background:var(--es-a)"></i>Temperatur</span><span><i class="dash" style="background:#9e9e9e"></i>Settpunkt</span><span><i class="sw-band"></i>Ovnen på</span></div><div class="graph-heaters">${heaterCharts}</div>`) : "",
        outdoor.length ? card("mdi:thermometer-lines", "Ute", this._lineChart("g_outdoor", [{ name: "Ute", color: "#1a5fd0", points: outdoor }], h, { unit: "°", autoMin: true, height: 150, legend: false, format: (val) => fmt(val, 1, "°C") })) : "",
      ];
    }
    if (topic === "vacation") {
      const v = e.vacation;
      const spans = (v.history || []).map((t) => [Date.parse(t.start), Date.parse(t.end)]);
      if (v.active && v.away) spans.push([Date.parse(v.active.start), Date.now()]);
      const rooms = e.heaters
        .map((x, i) => ({ name: x.name, color: GRAPH_COLORS[i % GRAPH_COLORS.length], points: this._series(e.entities[`${x.entity_id}_temperature`], h, G) }))
        .filter((s) => s.points.length);
      const outdoor = e.outdoor?.source ? this._series(e.outdoor.source, h, G) : [];
      const house = [{ name: "Hus uten bil", color: COLORS.house, points: this._baseSeries(e, h), fill: true }].filter((s) => s.points.length);
      return [
        card("mdi:thermometer", "Rommene", this._lineChart("g_vac_rooms", rooms, h, { unit: "°", autoMin: true, height: 280, bands: spans, format: (x) => fmt(x, 1, "°") }), "skravert = ferie", "Her ser du hvor raskt hvert rom kjøles ned når ferien starter, og om det er varmt igjen til hjemkomst."),
        card("mdi:flash", "Huset", this._lineChart("g_vac_house", house, h, { unit: "W", height: 220, bands: spans }), "skravert = ferie"),
        outdoor.length ? card("mdi:thermometer-lines", "Ute", this._lineChart("g_vac_outdoor", [{ name: "Ute", color: "#1a5fd0", points: outdoor }], h, { unit: "°", autoMin: true, height: 150, legend: false, format: (x) => fmt(x, 1, "°C") })) : "",
      ];
    }
    if (topic === "car") {
      if (!e.charging) return [];
      const markers = ((e.charge_stats && e.charge_stats.log) || []).map((i) => ({ t: Date.parse(i.time), up: i.direction === "up" }));
      const amps = [{ name: "Ladestrøm", color: COLORS.car, points: this._series(e.entities.charger_current, h, G) }].filter((s) => s.points.length);
      return [
        `<section class="card"><header><ha-icon icon="mdi:ev-station"></ha-icon><h2>Ladestrøm</h2>${this._infoTip("Strekene nederst er justeringer: grønn opp, gul ned.")}<span class="spacer"></span>${this._rangeControl()}</header>${this._lineChart("g_amps", amps, h, { unit: "A", height: 180, markers, format: (val) => fmt(val, 0, "A") })}</section>`,
      ];
    }
    return [];
  }

  // Grafsiden for et tema: tidsrom øverst, så kortene under hverandre
  _graphsView(e, topic, extra = []) {
    const cards = [...this._graphCards(e, topic), ...extra].filter(Boolean);
    return `<div class="page">
      <div class="page-bar"><span class="muted">Viser siste ${(this._gRange || 24) === 168 ? "7 døgn" : `${this._gRange || 24} timer`}. Hold over eller trykk i en graf for verdiene.</span><span class="spacer"></span>${this._rangeControl()}</div>
      ${cards.join("")}
    </div>`;
  }

  // ------------------------------------------------------------------ ladestatistikk

  _chargeStatsPage(e) {
    const st = e.charge_stats;
    const c = e.charging || {};
    if (!st) return `<div class="empty"><p>Ingen lader er satt opp.</p></div>`;
    const tile = (label, value, sub = "") => `<div class="cs-tile"><span>${label}</span><b>${value}</b>${sub ? `<small>${sub}</small>` : ""}</div>`;
    const tiles = [
      tile("Siste minutt", fmt(st.per_minute, 0)),
      tile("Siste time", fmt(st.per_hour, 0)),
      tile("I dag", fmt(st.today, 0), `snitt ${fmt(st.avg_per_hour_today, 1)} per time`),
      tile("Flest på ett minutt", fmt(st.max_per_minute_today, 0), "i dag"),
      tile("Kall til Easee", fmt(c.commands_last_hour, 0), "siste time · grense 30"),
      tile("Hus (snitt)", c.base_avg_w !== null && c.base_avg_w !== undefined ? kw(c.base_avg_w) : "–", c.settling ? "venter på målingene" : "målingene stemmer"),
      tile("Timen ender på", c.hour_estimate !== null && c.hour_estimate !== undefined ? fmt(c.hour_estimate, 2, "kWh") : "–", c.adjust_cause ? `styres av ${CAUSES[c.adjust_cause] || c.adjust_cause}` : ""),
    ].join("");
    // Søyler per time, siste 24 timer
    const hourly = st.hourly || [];
    const top = Math.max(4, ...hourly.map((h) => h.count));
    const bars = hourly
      .map((h) => {
        const d = new Date(h.start);
        const pct = (h.count / top) * 100;
        return `<div class="cs-bar" title="${clock(d)}: ${h.count} justeringer"><div style="height:${pct.toFixed(1)}%" class="${h.count > 20 ? "bad" : h.count > 10 ? "warn" : ""}"></div><span>${d.getHours() % 3 === 0 ? String(d.getHours()).padStart(2, "0") : ""}</span></div>`;
      })
      .join("");
    const held = Object.entries(st.held || {})
      .sort((a, b) => b[1] - a[1])
      .map(([k, n]) => `<li><span>${esc(HOLDS[k] || k)}</span><b>${n}</b></li>`)
      .join("");
    const filter = this._csFilter || "all";
    const filters = { all: "Alle", down: "Ned", up: "Opp", smart: "Smart" };
    const rows = (st.log || [])
      .filter((i) => filter === "all" || (filter === "smart" ? i.mode === "smart" : i.direction === filter))
      .slice(0, 200)
      .map(
        (i) => `<tr class="${i.direction}">
          <td>${clock(new Date(i.time))}</td>
          <td class="num">${i.from ?? "–"} → <b>${i.to}</b> A</td>
          <td>${esc(CAUSES[i.cause] || i.cause || "–")}${i.top ? `<small class="muted cs-top">${esc(i.top)}</small>` : ""}</td>
          <td class="num muted">${i.house_w !== undefined ? kw(i.house_w) : ""}</td>
          <td class="num muted">${i.hour_estimate !== null && i.hour_estimate !== undefined ? fmt(i.hour_estimate, 2, "kWh") : ""}</td>
        </tr>`
      )
      .join("");
    const chips = Object.entries(filters)
      .map(([k, v]) => `<button class="${k === filter ? "on" : ""}" data-action="cs-filter" data-value="${k}">${v}</button>`)
      .join("");
    return `<section class="card"><header><ha-icon icon="mdi:counter"></ha-icon><h2>Justeringer av laderen</h2></header><div class="cs-tiles">${tiles}</div></section>
      <div class="row c2 k2">
        <section class="card"><header><ha-icon icon="mdi:chart-bar"></ha-icon><h2>Justeringer per time</h2><span class="muted">siste 24 timer</span></header><div class="cs-bars">${bars}</div></section>
        <section class="card"><header><ha-icon icon="mdi:timer-sand"></ha-icon><h2>Holdt igjen i dag</h2></header>${
          held ? `<ul class="cs-held">${held}</ul>` : `<div class="nodata">Ingen endringer holdt igjen i dag</div>`
        }</section>
      </div>
      <section class="card"><header><ha-icon icon="mdi:format-list-bulleted"></ha-icon><h2>Logg</h2><span class="muted">${(st.log || []).length} siste</span><span class="spacer"></span><div class="segmented small">${chips}</div></header>
        ${
          rows
            ? `<div class="cs-table-wrap"><table class="cs-table"><thead><tr><th>Tid</th><th class="num">Fra → til</th><th>Hvorfor</th><th class="num">Hus</th><th class="num">Timen</th></tr></thead><tbody>${rows}</tbody></table></div>`
            : `<div class="nodata">Ingen justeringer ennå</div>`
        }
      </section>`;
  }

  _coolingCard(e) {
    const list = (e.heaters || []).filter((h) => h.cool_rate).sort((a, b) => b.cool_rate - a.cool_rate);
    if (!list.length) return "";
    const max = list[0].cool_rate;
    const mid = list[Math.floor(list.length / 2)].cool_rate;
    const rows = list
      .map((h, i) => {
        const fast = list.length >= 3 && h.cool_rate >= 2 * mid;
        return `<div class="cool-row"><span class="cool-rank">${i + 1}</span><span class="cool-name">${esc(h.name)}</span><div class="cool-bar"><div class="${fast ? "fast" : ""}" style="width:${((h.cool_rate / max) * 100).toFixed(1)}%"></div></div><span class="cool-val">−${fmt(h.cool_rate, 1)}°/t</span><span class="muted small">↻ ${h.on_today || 0} i dag${h.door_on_today ? ` (🚪 ${h.door_on_today})` : ""} · ${h.cool_n} målinger${h.cool_cold != null ? ` · ved −10 °C ute: −${fmt(h.cool_cold, 1)}°/t` : ""}</span></div>`;
      })
      .join("");
    const out = e.outdoor && e.outdoor.temperature != null ? e.outdoor.temperature : null;
    return `<section class="card wide"><header><ha-icon icon="mdi:thermometer-chevron-down"></ha-icon><h2>Hvor varmen forsvinner raskest</h2>${out != null ? `<span class="muted">ute ${fmt(out, 1)} °C</span>` : ""}${this._infoTip("Når en ovn har vært av i 10 minutter, måles hvor mange grader rommet faller i timen, til ovnen slår seg på igjen (høyst 3 timer, minst 30 minutter). Perioder der rommet blir varmere (peis, sol), med åpen dør, ferie eller brannalarm, teller ikke. Tallet er et glidende snitt. Med utetemperatur lærer den også hvor fort rommet faller per grad forskjell inne–ute. Etter 5 slike målinger vises hva rommet vil falle ved −10 °C ute. Sammenlign rommene med hverandre: et rom som faller dobbelt så fort som snittet, har ofte en dør, et vindu, en ventil eller dårlig tetting.")}</header>
      <div class="cool-list">${rows}</div>
    </section>`;
  }

  // Læring: traff «Klar til avreise»? Én rad per tur
  _planLogCard(e) {
    const p = e.learning?.plan_log;
    if (!p) return "";
    const day = (iso) => new Date(iso).toLocaleDateString("nb-NO", { weekday: "short", day: "numeric", month: "short" });
    const kr = (v) => (v === null || v === undefined ? "–" : fmt(v, 2));
    const why = { departure: "avreise", disconnected: "koblet fra", mode: "annen lademodus" };
    const rows = (p.trips || [])
      .slice(0, 14)
      .map((t) => {
        const status = t.ready
          ? `<span class="chip ok">Klar${t.done_at ? ` ${clock(new Date(t.done_at))}` : ""}</span>`
          : `<span class="chip bad" title="Nådde ${fmt(t.soc_end, 0, "%")} av ${fmt(t.target, 0, "%")}">Ikke klar</span>`;
        const saved = t.saved === null || t.saved === undefined ? "" : `<small class="${t.saved >= 0 ? "ok-text" : "bad-text"}">${t.saved >= 0 ? "spart" : "dyrere"} ${fmt(Math.abs(t.saved), 0, "kr")}</small>`;
        return `<tr><td>${esc(day(t.departure))}<small class="muted block">${esc(why[t.reason] || t.reason)} ${clock(new Date(t.end))}</small></td><td class="num">${fmt(t.soc_start, 0)} → ${fmt(t.soc_end, 0)} %<small class="muted block">mål ${fmt(t.target, 0, "%")}</small></td><td class="num">${fmt(t.kwh, 1, "kWh")}</td><td class="num">${kr(t.price)}<small class="muted block">straks ${kr(t.now_price)}</small></td><td class="num">${t.cost !== null && t.cost !== undefined ? fmt(t.cost, 0, "kr") : "–"}${saved}</td><td>${status}</td></tr>`;
      })
      .join("");
    const c = p.current;
    const current = c
      ? `<div class="plan-now"><ha-icon icon="mdi:progress-clock"></ha-icon><span>Pågår: ${fmt(c.soc_start, 0)} → ${fmt(c.soc, 0)} % av ${fmt(c.target, 0, "%")}, ${fmt(c.kwh, 1, "kWh")} så langt, avreise ${day(c.departure)} ${clock(new Date(c.departure))}${c.done_at ? ` · ferdig ${clock(new Date(c.done_at))}` : ""}</span></div>`
      : "";
    const share = p.count ? Math.round((p.ready / p.count) * 100) : null;
    return `<section class="card wide">
      <header><ha-icon icon="mdi:calendar-check"></ha-icon><h2>Ladeplan: traff den?</h2><span class="muted">${p.count ? `siste ${p.count} turer` : ""}</span>${this._infoTip("Én rad per tur med «Klar til avreise»: fra bilen er koblet til i planmodus til avreise, til den kobles fra eller til lademodus endres. «Pris» er snittet ladingen faktisk kostet (hele prisen i hvert øyeblikk). «Straks» er snittet om bilen hadde ladet for fullt fra den ble koblet til. «Spart» er forskjellen ganget med kWh.")}</header>
      <div class="stats">
        <div><span>Klar til avreise</span><b>${p.count ? `${p.ready} av ${p.count}` : "–"}</b><small>${share !== null ? `${share} %` : "ingen turer ennå"}</small></div>
        <div><span>Spart mot å lade straks</span><b>${p.saved !== null && p.saved !== undefined ? fmt(p.saved, 0, "kr") : "–"}</b><small>sum for turene</small></div>
        <div><span>Ladet</span><b>${fmt(p.kwh, 0, "kWh")}</b><small>sum for turene</small></div>
      </div>
      ${current}
      ${
        rows
          ? `<div class="cs-table-wrap"><table class="cs-table"><thead><tr><th>Avreise</th><th class="num">Batteri</th><th class="num">Ladet</th><th class="num">Pris kr/kWh</th><th class="num">Kostnad</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
          : `<div class="nodata">Første tur kommer når «Klar til avreise» har vært på frem til avreise.</div>`
      }
    </section>`;
  }

  _batteryCard(e, withForget = false) {
    const b = e.learning?.charging?.battery;
    if (!b) return "";
    const rows = (b.sessions || [])
      .slice(0, 10)
      .map(
        (s) =>
          `<tr class="${s.used ? "" : "muted"}"><td>${esc(new Date(s.date).toLocaleDateString("nb-NO", { day: "numeric", month: "short" }))}</td><td class="num">${s.from} → ${s.to} %</td><td class="num">${fmt(s.kwh, 1, "kWh")}</td><td class="num">${fmt(s.per_100, 0, "kWh")}</td><td class="num">${fmt(s.battery, 0, "kWh")}</td><td>${s.used ? "brukt" : esc(s.why)}</td></tr>`
      )
      .join("");
    const now = b.auto && b.learned ? `${fmt(b.learned, 0, "kWh")} <small class="muted">lært</small>` : `${fmt(b.set, 0, "kWh")} <small class="muted">satt</small>`;
    return `<section class="card ${withForget ? "wide" : ""}"><header><ha-icon icon="mdi:car-battery"></ha-icon><h2>Batteristørrelse</h2>${this._infoTip("Etter hver lading der batteriet steg minst 20 %: kWh fra nettet delt på økningen. «Per 100 %» er med ladetap; batteriet er det samme ganget med 0,9. Snittet av de 5 siste brukes i ladeplanen og «kWh igjen».")}<span class="spacer"></span>${withForget ? this._forgetBtn("battery") : ""}</header>
      <div class="stats"><div><span>Brukes nå</span><b>${now}</b></div><div><span>Satt i innstillingene</span><b>${fmt(b.set, 0, "kWh")}</b></div><div><span>Lært</span><b>${b.learned ? fmt(b.learned, 0, "kWh") : "–"}</b><small>${b.auto ? "automatisk på" : "automatisk av"}</small></div></div>
      ${
        rows
          ? `<div class="cs-table-wrap"><table class="cs-table"><thead><tr><th>Dato</th><th class="num">Batteri</th><th class="num">Fra nettet</th><th class="num">Per 100 %</th><th class="num">Batteri</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
          : `<div class="nodata">Ingen ladinger med kjent batterinivå ennå</div>`
      }
    </section>`;
  }

  _tuningCard(e, withForget = false) {
    const t = e.tuning;
    if (!t) return "";
    const v = e.settings?.values || {};
    const auto = (key) => (v[key] ? "automatisk" : "fast");
    const names = { stable: "Stabiliseringsbuffer", buffer: "Buffer timesgrense", step: "Minste endring" };
    const rows = (t.log || [])
      .slice(0, 30)
      .map(
        (i) => `<li><time>${new Date(i.time).toLocaleDateString("nb-NO", { day: "numeric", month: "short" })} ${clock(new Date(i.time))}</time><span><b>${esc(names[i.kind] || i.kind)}</b> ${fmt(i.from, i.unit === "A" ? 0 : 2)} → ${fmt(i.to, i.unit === "A" ? 0 : 2, i.unit)}</span><small class="muted">${esc(i.why)}</small></li>`
      )
      .join("");
    return `<section class="card"><header><ha-icon icon="mdi:tune-variant"></ha-icon><h2>Lading: automatisk justering</h2><span class="spacer"></span>${withForget ? this._forgetBtn("charging") : `<span class="muted">lærer av hver time med lading</span>`}</header>
      <div class="cs-tiles">
        <div class="cs-tile"><span>Stabiliseringsbuffer</span><b>${fmt(t.stable_now, 2, "kWh")}</b><small>${auto("charge_stable_auto")}</small></div>
        <div class="cs-tile"><span>Buffer timesgrense</span><b>${fmt(t.buffer_now, 2, "kWh")}</b><small>${auto("hour_buffer_auto")}</small></div>
        <div class="cs-tile"><span>Minste endring</span><b>${fmt(t.step_now, 0, "A")}</b><small>${auto("car_step_auto")}</small></div>
        <div class="cs-tile"><span>Timer over grensen</span><b>${fmt(t.hours_over, 0)}</b><small>siste uke</small></div>
        <div class="cs-tile"><span>Justeringer per time</span><b>${t.avg_adjustments === null ? "–" : fmt(t.avg_adjustments, 1)}</b><small>snitt, ${t.hours_counted} timer · mål ${fmt(v.charge_adjust_target, 0)}</small></div>
      </div>
      ${rows ? `<ul class="tune-log">${rows}</ul>` : `<div class="nodata">Ingenting lært ennå. Det skjer etter hver hele time der bilen har ladet i minst 30 minutter med timesgrense.</div>`}
    </section>`;
  }

  _bell(e) {
    const unread = e.notifications?.unread || 0;
    const label = unread ? `Varsler, ${unread} uleste` : "Varsler";
    return `<button class="icon-btn bell" data-action="open-notifications" aria-label="${label}" title="${label}">
      <ha-icon icon="${unread ? "mdi:bell-badge-outline" : "mdi:bell-outline"}"></ha-icon>${unread ? `<span class="badge">${unread > 9 ? "9+" : unread}</span>` : ""}
    </button>`;
  }

  _notifications(e) {
    const list = e.notifications || { items: [], unread: 0 };
    const icon = { alarm: "mdi:alert-octagon", advarsel: "mdi:alert", info: "mdi:information-outline" };
    const name = { alarm: "Alarm", advarsel: "Advarsel", info: "Info" };
    const when = (iso) => {
      const d = new Date(iso);
      const today = new Date().toDateString() === d.toDateString();
      return today ? clock(d) : `${d.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })} ${clock(d)}`;
    };
    const rows = list.items.length
      ? `<ul class="notif-list">${list.items
          .map(
            (n) => `<li class="notif ${esc(n.priority)}${n.read ? "" : " unread"}">
              <ha-icon icon="${icon[n.priority] || icon.info}" title="${name[n.priority] || ""}"></ha-icon>
              <div class="notif-text"><div class="notif-title"><span>${esc(n.title)}</span><time>${esc(when(n.time))}</time></div>
              <div class="notif-msg">${esc(n.message)}</div></div>
            </li>`
          )
          .join("")}</ul>`
      : `<p class="muted empty">Ingen varsler ennå. Alt som sendes vises her, også når ingen mobil eller skript er valgt.</p>`;
    return `<div class="dialog-backdrop" data-action="close-notifications"></div>
    <div class="dialog" role="dialog" aria-modal="true" aria-label="Varsler">
      <div class="dialog-head"><h2>Varsler</h2><span class="spacer"></span>
        ${list.unread ? `<button class="text-btn" data-action="mark-read">Merk alle som lest</button>` : ""}
        <button class="icon-btn" data-action="close-notifications" aria-label="Lukk"><ha-icon icon="mdi:close"></ha-icon></button></div>
      <div class="dialog-body">${rows}</div>
    </div>`;
  }

  // ------------------------------------------------------------------ kort: bereder og komfort

  _ventPage(e) {
    const v = e.ventilation;
    if (!v) return `<div class="empty"><p>Velg ventilasjonen under Innstillinger → Ventilasjon.</p></div>`;
    const h = this._gRange || 24;
    this._loadGraphs(e);
    const ranges = [
      [6, "6 t"],
      [24, "24 t"],
      [168, "7 døgn"],
    ]
      .map(([r, label]) => `<button class="${h === r ? "on" : ""}" data-action="graph-range" data-value="${r}">${label}</button>`)
      .join("");
    const head = `<div class="page-bar"><span class="muted">Viser siste ${h === 168 ? "7 døgn" : `${h} timer`}. Hold over eller trykk i en graf for verdiene.</span><span class="spacer"></span><div class="segmented small">${ranges}</div></div>`;
    if (!this._gh || this._gLoaded !== `${e.entry_id}:${h}`) return this._page([this._cardVent(e), head, `<section class="card"><div class="nodata">Henter historikk …</div></section>`]);
    const G = this._gh;
    const ent = v.entities || {};
    const card = (icon, title, body, sub = "") => `<section class="card"><header><ha-icon icon="${icon}"></ha-icon><h2>${title}</h2>${sub ? `<span class="muted">${sub}</span>` : ""}</header>${body}</section>`;
    const series = (id, name, color) => (id ? { name, color, points: this._series(id, h, G) } : null);
    const ok = (list) => list.filter((s) => s && s.points.length);
    const mean = (pts) => (pts.length ? pts.reduce((s, p) => s + (p[1] || 0), 0) / pts.length : null);
    const temps = ok([series(ent.outdoor, "Ute", COLORS.b), series(ent.supply, "Tilluft", COLORS.house), series(ent.extract, "Avtrekk", COLORS.bad || "#e53935")]);
    const eff = ok([series(ent.efficiency, "Gjenvinner", COLORS.ok || "#43a047")]);
    const heater = ok([series(ent.heater, "Ettervarmer", COLORS.water)]);
    const power = ok([series(ent.power, "Effekt", COLORS.house)]);
    // Viftetrinn: trinnets nummer i listen (1, 2, 3 …)
    const opts = v.options || [];
    const fanPts = (this._ghStates?.[v.fan] || []).map(([t, s]) => [t, opts.indexOf(s) + 1]).filter(([, n]) => n > 0);
    if (fanPts.length) fanPts.push([Date.now(), fanPts[fanPts.length - 1][1]]);
    const fanSeries = fanPts.length ? [{ name: "Viftetrinn", color: COLORS.house, points: this._stepPoints(fanPts) }] : [];
    // Sammendrag for perioden
    const kwh = power.length ? (mean(power[0].points) * h) / 1000 : null;
    const effMean = eff.length ? mean(eff[0].points) : null;
    const heaterOn = heater.length ? heater[0].points.filter((p) => (p[1] || 0) > 0.5).length / heater[0].points.length : null;
    const away = fanPts.length && v.away_option ? fanPts.filter((p) => opts[p[1] - 1] === v.away_option).length : 0;
    const stats = [
      effMean !== null ? ["Gjenvinner, snitt", `${fmt(effMean, 0)} %`] : null,
      heaterOn !== null ? ["Ettervarmer på", `${fmt(heaterOn * 100, 0)} % av tiden`] : null,
      kwh !== null ? ["Forbruk", fmt(kwh, kwh < 10 ? 1 : 0, "kWh")] : null,
      kwh !== null && e.cost?.prices?.agreement?.total ? ["Kostnad", fmt(kwh * e.cost.prices.agreement.total, 0, "kr")] : null,
    ]
      .filter(Boolean)
      .map(([l, val]) => `<div><span class="muted">${l}</span><b>${val}</b></div>`)
      .join("");
    const range = h === 168 ? "siste 7 døgn" : `siste ${h} timer`;
    return this._page([
      this._row([this._cardVent(e), stats ? `<section class="card"><header><ha-icon icon="mdi:sigma"></ha-icon><h2>Sammendrag</h2><span class="muted">${range}</span></header><div class="vent-grid">${stats}</div></section>` : ""]),
      head,
      temps.length ? card("mdi:thermometer", "Temperaturer", this._lineChart("g_vent_temp", temps, h, { unit: "°", height: 220, autoMin: true, format: (x) => fmt(x, 1, "°C") }), "ute, tilluft inn i huset og avtrekk ut") : "",
      this._row([
        eff.length ? card("mdi:recycle", "Gjenvinner", this._lineChart("g_vent_eff", eff, h, { unit: "%", height: 170, yMax: 100, ticks: [0, 25, 50, 75, 100], legend: false, format: (x) => fmt(x, 0, "%") }), "andel av varmen i avtrekket som går tilbake") : "",
        fanSeries.length ? card("mdi:fan", "Viftetrinn", this._lineChart("g_vent_fan", fanSeries, h, { unit: "", height: 170, yMax: opts.length, ticks: opts.map((_, i) => i + 1), axis: (x) => opts[x - 1] || "", legend: false, format: (x) => opts[Math.round(x) - 1] || fmt(x, 0) }), away ? "lavt trinn = bortemodus" : "") : "",
      ]),
      this._row([
        heater.length ? card("mdi:radiator", "Ettervarmer", this._lineChart("g_vent_heat", heater, h, { unit: ent.heater && ent.heater.startsWith("binary_sensor.") ? "" : "%", height: 160, legend: false }), "varmer tilluften det siste stykket") : "",
        power.length ? card("mdi:flash", "Effekt", this._lineChart("g_vent_power", power, h, { unit: "W", height: 160, legend: false }), "hele aggregatet") : "",
      ]),
    ]);
  }

  // Trappetrinn: holder verdien til neste punkt
  _stepPoints(pts) {
    const out = [];
    for (let i = 0; i < pts.length; i++) {
      if (i > 0) out.push([pts[i][0], pts[i - 1][1]]);
      out.push(pts[i]);
    }
    return out;
  }

  _cardVent(e) {
    const v = e.ventilation;
    if (!v) return "";
    const num = (x, d, u) => (x === null || x === undefined ? "–" : fmt(x, d, u));
    const state = v.applied
      ? `${v.vacation ? `<span class="tag vac" title="Ferien holder viften på ${esc(v.away_option || "borte-trinnet")} til den er over"><ha-icon icon="mdi:island"></ha-icon>ferie${v.home_option ? ` · vanlig ${esc(v.home_option)}` : ""}</span>` : ""}<span class="tag warn">bortemodus${v.applied_since ? ` siden ${this._sinceWhen(v.applied_since)}` : ""}</span>`
      : v.away_since && v.enabled
        ? `<span class="tag" title="Settes ned etter ${fmt(v.delay, 0)} min">alle ute · venter</span>`
        : v.home_signals?.length
          ? `<span class="tag" title="${esc(v.home_signals.map((id) => this._hass?.states[id]?.attributes?.friendly_name || id).join(", "))}">noen hjemme</span>`
          : v.released
            ? `<span class="tag" title="Trinnet ble satt for hånd mens alle var ute. Det får stå til noen kommer hjem.">satt for hånd</span>`
            : "";
    const steps = (v.options || [])
      .map((o) => `<span class="vent-step ${o === v.option ? "on" : ""}" title="${o === v.home_option ? "hjemme-trinn" : o === v.away_option ? "borte-trinn" : ""}">${esc(o)}</span>`)
      .join("");
    const rows = [
      ["Ute", num(v.outdoor, 1, "°")],
      ["Tilluft", num(v.supply, 1, "°")],
      ["Avtrekk", num(v.extract, 1, "°")],
      ["Gjenvinner", v.efficiency === null || v.efficiency === undefined ? "–" : `${fmt(v.efficiency, 0)} %`],
      v.heater ? ["Ettervarmer", `${v.heater_on ? "<b class=\"warn-t\">på</b>" : "av"} · ${fmt(v.heater_hours_today, 1)} t i dag`] : null,
      v.power_source ? ["Effekt nå", v.power === null ? "–" : kw(v.power)] : null,
    ]
      .filter(Boolean)
      .map(([l, val]) => `<div><span class="muted">${l}</span><b>${val}</b></div>`)
      .join("");
    return `<section class="card vent-card">
      <header><ha-icon icon="mdi:fan"></ha-icon><h2>Ventilasjon</h2>${state}${v.filter_alarm ? `<span class="tag bad">filter</span>` : ""}<span class="spacer"></span>${this._infoTip(`Når alle er ute i ${fmt(v.delay, 0)} min, settes viften fra ${v.home_option || "hjemme-trinnet"} til ${v.away_option || "borte-trinnet"}, og tilbake når noen kommer hjem. Står viften på et annet trinn (for eksempel forsert når noen dusjer, eller satt for hånd), røres den ikke. ${v.enabled ? "" : "Bortemodus er slått av under ⚙."}`)}</header>
      <div class="vent-steps" data-action="more" data-entity="${esc(v.fan)}">${steps}</div>
      <div class="vent-grid">${rows}</div>
    </section>`;
  }

  _cardWater(e) {
    const w = e.water;
    if (!w) return "";
    const reason = this._str(e.entities.water_status) || w.reason;
    const on = this._str(e.sources.water_heater) === "on";
    const temp = e.sources.water_temp ? this._val(e.sources.water_temp) : null;
    const power = e.sources.water_power ? this._val(e.sources.water_power) : null;
    const hours = this._val(e.entities.water_hours) ?? w.hours_today;
    return `<section class="card">
      <header><ha-icon icon="mdi:water-boiler"></ha-icon><h2>Bereder</h2><span class="chip ${on ? "ok" : reason === "shed" ? "warn" : ""}">${esc(WATER[reason] || reason)}</span></header>
      <div class="stats">
        <div><span>Relé</span><b>${on ? "På" : "Av"}</b></div>
        <div><span>Effekt</span><b>${power !== null ? kw(power) : "–"}</b><small>lært ${kw(w.rated)}</small></div>
        <div><span>Driftstid i døgnet</span><b>${fmt(hours, 1, "t")}</b></div>
        ${e.sources.water_temp ? `<div><span>Vann</span><b>${fmt(temp, 0, "°C")}</b>${w.full_temp ? `<small>full ${fmt(w.full_temp, 0, "°C")}</small>` : ""}</div>` : ""}
      </div>
      ${this._waterPlan(w)}
    </section>`;
  }

  _waterPlan(w) {
    if (!["smart", "spot", "learned"].includes(w.mode)) return "";
    const hm = (iso) => clock(new Date(iso));
    const dur = (m) => (m >= 60 ? `${Math.floor(m / 60)} t ${String(m % 60).padStart(2, "0")} min` : `${m} min`);
    const now = Date.now();
    const blocks = Object.entries(w.plan || {})
      .filter(([, [, end]]) => new Date(end).getTime() > now)
      .sort((a, b) => new Date(a[1][0]) - new Date(b[1][0]))
      .map(([name, [start, end]]) => {
        const label = name === "night" ? "Natt" : name === "day" ? "Dag" : name === "morning" ? "Før kl. 06" : "Billigst";
        const active = new Date(start).getTime() <= now;
        const price = w.plan_reason?.[name]?.price;
        return `<span class="wblock ${active ? "now" : ""}"><b>${label}</b> ${hm(start)}–${hm(end)}${price !== undefined && price !== null ? ` · ${fmt(price, 2)} kr` : ""}</span>`;
      })
      .join("");
    const learned = (k) => (w.learned?.[k] ? `${dur(w.needs[k])}` : "lærer");
    const info =
      w.mode === "spot"
        ? `Behov per døgn: ${learned("spot")} · hele prisen etter avtalen din`
        : w.mode === "learned"
        ? `Lært: natt ${learned("night")} · før kl. 06 ${learned("morning")} · av ${fmt(w.evening_off, 1)} t før kl. 22 på hverdager · sjekkes om dagen`
        : `Lært: natt ${learned("night")} · dag ${w.learned?.day ? dur(w.needs.day) : "sjekkes"} (klar kl. ${fmt(w.day_end, 0)})`;
    return `<div class="wplan">${blocks || `<span class="muted">Ingen plan ennå</span>`}</div>
      <div class="muted small">${info}${w.last_full ? ` · sist full ${this._sinceWhen(w.last_full)}` : ""}</div>`;
  }

  _cardComfort(e) {
    const c = e.comfort;
    if (!c) return "";
    const onOff = (id, label) => (c.vacation && this._str(id) === "on" ? `${label} venter (ferie)` : this._onOff(id, label));
    const entity = e.sources.comfort;
    const s = this._state(entity);
    const now = new Date();
    const minutes = now.getHours() * 60 + now.getMinutes();
    const points = (c.points || []).map((p) => ({ ...p, m: Number(p.time.slice(0, 2)) * 60 + Number(p.time.slice(3, 5)) }));
    // Ferien holder pumpen: planen og nattsenk rører den ikke før den slippes
    const vac = c.vacation;
    const back = vac?.up ? this._vacWhen(vac.up) : "hjemkomst";
    let current = points.length ? points[points.length - 1] : null;
    for (const p of points) if (minutes >= p.m) current = p;
    const timeline = points
      .map((p) => `<div class="tl-point ${current === p && !vac ? "now" : ""}" style="left:${(p.m / 1440) * 100}%"><span>${esc(p.time)}</span><b>${fmt(num(p.temp), 1, "°")}</b></div>`)
      .join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:home-thermometer"></ha-icon><h2>Komfort</h2>${vac ? `<span class="chip vac">Ferie</span>` : ""}${c.setback_active ? `<span class="chip warn">Nattsenk</span>` : ""}</header>
      ${
        s
          ? `<div class="stats"><div data-action="more" data-entity="${esc(entity)}"><span>${esc(s.attributes.friendly_name || entity)}</span><b>${fmt(num(s.attributes.current_temperature), 1, "°")}</b><small>${vac?.action === "off" ? "holdes av" : `settpunkt ${fmt(num(s.attributes.temperature), 1, "°")}`}</small></div></div>`
          : ""
      }
      ${vac ? `<div class="vac-note"><ha-icon icon="mdi:island"></ha-icon><span><b>Ferien ${vac.action === "off" ? "holder den av" : `holder den på ${fmt(num(s?.attributes.temperature) ?? vac.target, 1, "°")}`} til ${back}</b>${points.length && this._str(e.entities.comfort) === "on" ? ". Komfortplanen under venter, og endrer ikke temperaturen før det" : ""}.</span></div>` : ""}
      ${points.length ? `<div class="timeline ${vac ? "paused" : ""}"><div class="tl-now" style="left:${(minutes / 1440) * 100}%"></div>${timeline}</div>` : ""}
      <div class="muted small top-gap">${onOff(e.entities.comfort, "Komfortplan")}${e.entities.setback ? ` · ${onOff(e.entities.setback, "nattsenk")}` : ""}</div>
    </section>`;
  }

  // ------------------------------------------------------------------ grafer

  _cardCharts(e) {
    const h = this._range;
    const series = [
      { name: "Hus totalt", color: COLORS.house, points: this._series(e.sources.house, h), fill: true },
      { name: "Tillatt", color: COLORS.allowed, points: this._series(e.entities.allowed_power, h), dash: true },
      { name: "Billader", color: COLORS.car, points: this._series(e.sources.charger_power, h) },
      { name: "Bereder", color: COLORS.water, points: this._series(e.sources.water_power, h) },
    ].filter((s) => s.points.length);
    const heaters = [{ name: "Ovner", color: COLORS.a, points: this._series(e.entities.heater_power, h), fill: true }].filter((s) => s.points.length);
    const ranges = [6, 24]
      .map((r) => `<button class="${this._range === r ? "on" : ""}" data-action="range" data-value="${r}">${r} t</button>`)
      .join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:chart-line"></ha-icon><h2>Forbruk</h2><span class="muted">siste ${h} timer</span><span class="spacer"></span><div class="segmented small">${ranges}</div></header>
      ${this._lineChart("power", series, h, { unit: "W", height: 240 })}
      ${heaters.length ? `<h3>Ovner totalt</h3>${this._lineChart("heaters", heaters, h, { unit: "W", height: 150 })}` : ""}
    </section>`;
  }

  // Linjegraf over tid. Tegnes i bredden den får (målt etter forrige tegning), med pene akser.
  _lineChart(id, series, hours, opts = {}) {
    if (!series.length) return `<div class="nodata">Ingen historikk ennå</div>`;
    const w = this._chartW(id);
    const height = opts.height || 220;
    const narrow = w < 420;
    const right = 12;
    const top = 12;
    const bottom = 26;
    const t1 = Date.now();
    const t0 = t1 - hours * 3600 * 1000;
    // Stablet: hver serie legges oppå den forrige på et felles tidsrutenett
    let stacked = null;
    if (opts.stack) {
      const n = Math.max(60, Math.min(400, Math.round(w / 2)));
      const grid = [...Array(n + 1).keys()].map((i) => t0 + (i / n) * (t1 - t0));
      let base = grid.map(() => 0);
      stacked = series.map((s) => {
        const vals = sampleAt(s.points, grid);
        const lo = base;
        const hi = lo.map((b, i) => b + (vals[i] || 0));
        base = hi;
        return { lo, hi };
      });
      stacked.grid = grid;
    }
    let max = -Infinity;
    let min = Infinity;
    if (stacked) {
      for (const v of stacked[stacked.length - 1].hi) max = Math.max(max, v);
      min = 0;
    } else {
      for (const s of series)
        for (const [, v] of s.points)
          if (v !== null) {
            if (v > max) max = v;
            if (v < min) min = v;
          }
    }
    if (!Number.isFinite(max)) max = 1;
    if (!Number.isFinite(min)) min = 0;
    // Temperatur o.l.: y-aksen starter nær laveste verdi, ikke på 0
    const scale = opts.ticks
      ? { min: opts.ticks[0], max: opts.yMax ?? opts.ticks[opts.ticks.length - 1], ticks: opts.ticks }
      : opts.autoMin
        ? niceTicks(Math.floor(min - 0.5), Math.ceil(max + 0.5), height < 170 ? 3 : 4)
        : niceTicks(Math.min(0, min), opts.yMax ?? Math.max(max, 1e-9) * 1.04, height < 170 ? 3 : 4);
    const yMin = scale.min;
    const yMax = opts.yMax ?? scale.max;
    const span = yMax - yMin || 1;
    const label = opts.axis || axisFormat(opts.unit, scale.ticks);
    const left = Math.max(30, Math.max(...scale.ticks.map((v) => textWidth(label(v)))) + 12);
    const x = (t) => left + ((t - t0) / (t1 - t0)) * (w - left - right);
    const y = (v) => top + (1 - (v - yMin) / span) * (height - top - bottom);
    const grid = scale.ticks
      .filter((v) => v >= yMin - 1e-9 && v <= yMax + 1e-9)
      .map((v) => `<line x1="${left}" x2="${w - right}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}" class="gridline${v === 0 && yMin < 0 ? " zero" : ""}"/><text x="${left - 8}" y="${(y(v) + 4).toFixed(1)}" class="axis" text-anchor="end">${esc(label(v))}</text>`)
      .join("");
    const xTicks = timeTicks(t0, t1, w - left - right)
      .map(({ t, text, major }) => `<line x1="${x(t).toFixed(1)}" x2="${x(t).toFixed(1)}" y1="${top}" y2="${height - bottom}" class="gridline ${major ? "" : "faint"}"/><text x="${x(t).toFixed(1)}" y="${height - 7}" class="axis${major ? " strong" : ""}" text-anchor="middle">${esc(text)}</text>`)
      .join("");
    const bands = (opts.bands || [])
      .map(([a, b]) => {
        const xa = x(Math.max(a, t0));
        const xb = x(Math.min(b, t1));
        return xb > xa ? `<rect x="${xa.toFixed(1)}" y="${top}" width="${(xb - xa).toFixed(1)}" height="${height - top - bottom}" class="band"/>` : "";
      })
      .join("");
    const markers = (opts.markers || [])
      .filter((m) => m.t >= t0 && m.t <= t1)
      .map((m) => `<line x1="${x(m.t).toFixed(1)}" x2="${x(m.t).toFixed(1)}" y1="${height - bottom - 8}" y2="${height - bottom}" class="marker ${m.up ? "up" : "down"}"/>`)
      .join("");
    let paths;
    if (stacked) {
      const g = stacked.grid;
      paths = series
        .map((s, i) => {
          const { lo, hi } = stacked[i];
          // Trappeform: verdien holder til neste punkt
          const steps = (vals) => g.flatMap((t, k) => (k ? [`${x(t).toFixed(1)},${y(vals[k - 1]).toFixed(1)}`, `${x(t).toFixed(1)},${y(vals[k]).toFixed(1)}`] : [`${x(t).toFixed(1)},${y(vals[0]).toFixed(1)}`]));
          const upper = steps(hi);
          const lower = steps(lo).reverse();
          return `<polygon points="${upper.concat(lower).join(" ")}" fill="${s.color}" class="stack-area"/><polyline points="${upper.join(" ")}" stroke="${s.color}" class="line thin"/>`;
        })
        .join("");
    } else {
      paths = series
        .map((s) => {
          const pts = s.points.filter((p) => p[1] !== null);
          if (!pts.length) return "";
          let d = `M${x(Math.max(pts[0][0], t0)).toFixed(1)},${y(pts[0][1]).toFixed(1)}`;
          for (let i = 1; i < pts.length; i++) {
            d += `H${x(pts[i][0]).toFixed(1)}V${y(pts[i][1]).toFixed(1)}`;
          }
          d += `H${x(t1).toFixed(1)}`;
          const area = s.fill ? `<path d="${d}V${y(Math.max(yMin, 0)).toFixed(1)}H${x(Math.max(pts[0][0], t0)).toFixed(1)}Z" fill="${s.color}" class="area"/>` : "";
          return `${area}<path d="${d}" stroke="${s.color}" class="line ${s.dash ? "dash" : ""}"/>`;
        })
        .join("");
    }
    const format = opts.format || ((v) => (opts.unit === "W" ? kw(v) : fmt(v, 1, opts.unit)));
    this._charts[id] = { kind: "line", series, t0, t1, w, left, right, format, days: hours > 24, stack: !!stacked };
    const legend = opts.legend === false ? "" : `<div class="legend">${series.map((s) => `<span><i class="${s.dash ? "dash" : ""}" style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>`;
    return `<div class="chart${narrow ? " narrow" : ""}" data-chart="${id}" data-cw="${id}" data-w="${w}">
      <svg viewBox="0 0 ${w} ${height}" width="${w}" height="${height}" role="img" aria-label="Graf">${bands}${grid}${xTicks}${paths}${markers}<line class="cursor" x1="0" x2="0" y1="${top}" y2="${height - bottom}"/></svg>
      <div class="tip"></div>
      ${legend}
    </div>`;
  }

  // ------------------------------------------------------------------ side: kostnad

  // ------------------------------------------------------------------ side: læring

  _learningPage(e) {
    const L = e.learning;
    if (!L) return `<div class="empty"><p>Ingen data ennå.</p></div>`;
    const parts = [
      this._learnOverview(e),
      this._cardTips(e, ["heaters", "water", "data"], "Tips om ovner og bereder"),
      this._learnWater(e),
      this._learnFloors(e),
      this._learnHeaters(e),
      this._coolingCard(e),
      e.learning.charging ? this._tuningCard(e, true) : "",
      this._planLogCard(e),
      e.learning.charging ? this._batteryCard(e, true) : "",
      this._learnMeter(e),
      this._learnProfile(e),
      this._learnLog(e),
    ].filter(Boolean);
    return `<div class="grid">${parts.join("")}</div>`;
  }

  // Læring: en verdi per døgn (før het denne også _series og overstyrte grafene)
  _learnSeries(key) {
    const days = this.entry?.learning?.days || {};
    return Object.keys(days)
      .sort()
      .map((d) => days[d][key])
      .filter((v) => v !== undefined && v !== null);
  }

  _learnVal(v, unit) {
    if (v === null || v === undefined) return "–";
    if (unit === "min") return v >= 60 ? `${Math.floor(v / 60)} t ${String(Math.round(v % 60)).padStart(2, "0")} min` : `${Math.round(v)} min`;
    if (unit === "W") return kw(v);
    if (unit === "døgn") return `${fmt(v, 0)} døgn`;
    if (unit === "t") return `${fmt(v, 1)} t`;
    if (unit === "°/t") return `${fmt(v, 2)} °/t`;
    if (unit === "s" || unit === "%") return fmt(v, 0, unit);
    return fmt(v, unit === "A" ? 0 : unit === "°C" ? 1 : 2, unit);
  }

  _learnOverview(e, areas = null, title = "Hva integrasjonen har lært") {
    const L = e.learning;
    const items = (L.items || []).filter((i) => !areas || areas.includes(i.area));
    if (!items.length) return "";
    const AREAS = [
      ["water", "Bereder", "mdi:water-boiler"],
      ["heaters", "Ovner: effekt", "mdi:radiator"],
      ["cooling", "Ovner: nedkjøling", "mdi:thermometer-minus"],
      ["floors", "Gulvvarme", "mdi:heating-coil"],
      ["vacation", "Ferie", "mdi:beach"],
      ["charging", "Lading", "mdi:ev-station"],
      ["shed", "Utkobling", "mdi:transmission-tower-off"],
      ["house", "Huset", "mdi:home-clock-outline"],
    ];
    const first = items.filter((i) => i.phase === "first");
    const ongoing = items.filter((i) => i.phase === "ongoing");
    const banner = first.length
      ? `<div class="learn-banner first"><ha-icon icon="mdi:school-outline"></ha-icon><div><b>Første læring pågår: ${first.length} av ${first.length + ongoing.length} er ikke ferdige</b><span>Til da brukes startverdier. ${esc(first.slice(0, 4).map((i) => i.name).join(", "))}${first.length > 4 ? " …" : ""}</span></div></div>`
      : `<div class="learn-banner ok"><ha-icon icon="mdi:check-circle-outline"></ha-icon><div><b>Alt er lært</b><span>Verdiene justeres underveis når noe endrer seg.</span></div></div>`;
    const chip = (i) => {
      if (i.phase === "first") return `<span class="chip info" title="Første læring: ${i.n} av ${i.need} målinger">Første læring · ${i.n}/${i.need}</span>`;
      if (i.phase === "ongoing") return `<span class="chip ok" title="Har nok data og justerer seg underveis">Lærer underveis</span>`;
      if (i.phase === "manual") return `<span class="chip">${esc(i.note || "satt av deg")}</span>`;
      return `<span class="chip warn">${esc(i.note || "mangler")}</span>`;
    };
    const sub = (i) => {
      const parts = [];
      if (i.phase === "first" && i.n === 0 && i.start !== null && i.start !== undefined) parts.push(`bruker ${this._learnVal(i.start, i.unit)} til det er lært`);
      else if (i.phase === "first" && i.value !== null && i.value !== undefined && i.n > 0) parts.push("foreløpig");
      if (i.changed) {
        const d = new Date(i.changed.time);
        const ch = i.changed.from === null || i.changed.from === undefined ? (i.changed.to === null || i.changed.to === undefined ? "" : `→ ${this._learnVal(i.changed.to, i.changed.unit)}`) : `${this._learnVal(i.changed.from, i.changed.unit)} → ${this._learnVal(i.changed.to, i.changed.unit)}`;
        parts.push(`sist endret ${d.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })} ${clock(d)}${ch ? `: ${ch}` : ""}`);
      }
      if (i.note && i.phase !== "manual" && i.phase !== "missing") parts.push(i.note);
      return parts.length ? `<small class="muted">${esc(parts.join(" · "))}</small>` : "";
    };
    const progress = (i) => (i.phase === "first" ? `<div class="lt-prog"><div style="width:${Math.min(100, (i.n / Math.max(i.need, 1)) * 100).toFixed(0)}%"></div></div>` : "");
    const groups = AREAS.map(([area, areaTitle, icon]) => {
      const list = items.filter((i) => i.area === area);
      if (!list.length) return "";
      return `<div class="lt-group"><div class="lt-head"><ha-icon icon="${icon}"></ha-icon>${areaTitle}</div>${list
        .map((i) => {
          const shown = i.phase === "first" && i.n === 0 && i.start !== null && i.start !== undefined ? i.start : i.value;
          return `<div class="lt-row"><span class="lt-name">${esc(i.name)}${sub(i)}</span><b>${this._learnVal(shown, i.unit)}</b><span class="lt-spark">${i.spark ? spark(this._learnSeries(i.spark)) : ""}</span><span>${chip(i)}${progress(i)}</span></div>`;
        })
        .join("")}</div>`;
    }).join("");
    return `<section class="card wide">
      <header><ha-icon icon="mdi:school-outline"></ha-icon><h2>${title}</h2><span class="muted">kurven viser siste 90 døgn</span>${this._infoTip("Første læring: verdien er ikke målt nok ganger ennå, og en startverdi eller foreløpig verdi brukes. Lærer underveis: har nok data og justerer seg hele tiden, med snitt av de siste målingene. «Sist endret» viser siste endring fra Endringer nederst.")}</header>
      ${banner}
      <div class="learn-table">${groups}</div>
    </section>`;
  }

  _learnFloors(e) {
    const a = e.learning.floor_alt;
    if (!a || !Object.keys(a.floors || {}).length) return "";
    const rows = Object.entries(a.floors)
      .map(([id, f]) => {
        const runs = (f.run_list || []).slice(-10);
        const max = Math.max(60, ...runs);
        const bars = runs.length ? `<div class="lbars small">${runs.map((m) => `<div class="lbar" title="${Math.round(m)} min"><div class="full" style="height:${Math.max(4, (m / max) * 100)}%"></div></div>`).join("")}</div>` : `<span class="muted small">ingen hele perioder ennå</span>`;
        return `<div class="fl-row"><span><b>${esc(a.names?.[id] || id)}</b><small class="muted">${runs.length >= 3 ? `varmer ca. ${this._learnVal(f.expected_run, "min")} per gang` : `første læring ${runs.length}/3 · bruker 50 min`}${f.normal !== null && f.normal !== undefined ? ` · fast ${fmt(f.normal, 1, "°")}` : ""}${f.expected_off ? ` · står av ca. ${this._learnVal(f.expected_off, "min")}` : " · pausen læres"}${f.cool_rate ? ` · faller ${fmt(f.cool_rate, 1)} °/t, venter høyst ${f.max_wait} min` : ` · venter høyst ${f.max_wait || 30} min`}</small></span>${bars}</div>`;
      })
      .join("");
    const days = Object.entries(a.days || {}).slice(-14);
    const today = ["i dag", { overlap: a.overlap_today || 0, waited: a.waited_today || 0, peak: a.peak_today || 0 }];
    const all = [...days.map(([d, v]) => [`${Number(d.slice(8, 10))}.`, v]), today];
    const top = Math.max(30, ...all.map(([, v]) => v.overlap || 0));
    const overlap = `<div class="lbars">${all.map(([label, v]) => `<div class="lbar" title="${label}: samtidig ${v.overlap || 0} min, ventet ${v.waited || 0} min${v.peak ? `, av det ${v.peak} min for effekttopp` : ""}"><small class="lbar-val opt">${v.overlap || 0}</small><div class="short" style="height:${Math.max(2, ((v.overlap || 0) / top) * 100)}%"></div><small>${label === "i dag" ? "nå" : label}</small></div>`).join("")}</div>`;
    return `<section class="card">
      <header><ha-icon icon="mdi:heating-coil"></ha-icon><h2>Gulvvarme</h2><span class="muted">${this._floorMode(a).replace("gulvvarme, ", "")}</span>${this._infoTip("Varmetid og pause per gang (de siste 10). Starter et gulv mens et annet varmer, senkes det siste 2 grader og settes tilbake når det første er ferdig. Ser timen ut til å gå over timesgrensen, venter gulvet som startet sist til det er plass (ofte neste time). Har det ventet så lenge at gulvet ventes å ha falt en halv grad (lært nedkjøling, 15–60 min), slipper det inn uansett og går først; blir det mer enn grensen under den faste temperaturen, slipper det inn med en gang. Varmetiden brukes også til å regne hvor mye et gulv tar av timen.")}<span class="spacer"></span>${this._forgetBtn("floors")}</header>
      <p class="muted small">Varmetid og pause per gang, de siste 10.</p>
      ${rows}
      <div class="fl-sub"><b>Minutter samtidig per døgn</b><span class="muted small">i dag ${this._dur(a.overlap_today || 0)} · ventet ${this._dur(a.waited_today || 0)}${a.peak_today ? ` · effekttopp ${this._dur(a.peak_today)}` : ""}</span></div>
      ${overlap}
    </section>`;
  }

  _forgetBtn(area) {
    const armed = this._forgetArmed === area;
    return `<button class="text-btn ${armed ? "danger" : ""}" data-action="forget" data-area="${area}" title="Starter læringen på nytt">${armed ? "Trykk igjen for å glemme" : "Glem det lærte"}</button>`;
  }

  _learnChecks(w) {
    if (!w.checks_on) return "";
    const list = (w.checks || []).slice(-14);
    const dots = list
      .map((c) => {
        const d = new Date(c.time);
        return `<span class="chk ${c.needed ? "need" : "full"}" title="${esc(`${d.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })} ${clock(d)}${c.quiet ? " (av-tid)" : ""}: ${c.needed ? `trengte varme, ${c.minutes} min` : "var full"}`)}"></span>`;
      })
      .join("");
    const next = w.next_check ? clock(new Date(w.next_check)) : "–";
    return `<div class="chk-row"><b>Sjekkrunder</b>${this._infoTip("Utenfor blokkene slås berederen på i inntil 5 minutter i en time med lavt forbruk. Trekker den strøm, får den varme til termostaten bryter. Trekker den ikke, var den full. Avstanden læres: kortere når den trengte varme, lengre når den var full (1–12 timer). I av-perioder og travle timer (f.eks. hverdagskvelden) sjekkes den når den ikke har varmet på en stund. Også den tiden læres (3–12 timer).")}<span class="muted small">hver ${fmt(w.check_interval, 1)} t · i av-tid etter ${fmt(w.quiet_after, 1)} t uten varme · neste tidligst ${next}</span>${dots ? `<span class="chk-dots">${dots}</span>` : ""}</div>${dots ? `<div class="legend"><span><i class="sw-short"></i>Trengte varme</span><span><i class="sw-full"></i>Var full</span></div>` : ""}`;
  }

  _learnWater(e) {
    const w = e.learning.water;
    if (!w) return "";
    const hist = (w.history || []).slice(-14);
    const max = Math.max(60, ...hist.map((h) => h.minutes));
    const bars = hist.length
      ? `<div class="lbars">${hist
          .map((h) => {
            const d = new Date(h.time);
            const label = `${d.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })} ${h.block === "night" ? "natt" : h.block === "day" ? "dag" : "døgn"}`;
            return `<div class="lbar" title="${esc(label)}: ${h.minutes} min${h.full ? ", full" : ", ble ikke full"}"><small class="lbar-val opt">${h.minutes}</small><div class="${h.full ? "full" : "short"} ${h.block}" style="height:${Math.max(4, (h.minutes / max) * 100)}%"></div><small>${d.getDate()}.</small></div>`;
          })
          .join("")}</div>
        <div class="legend"><span><i class="sw-full"></i>Natt, ble full</span><span><i class="sw-day"></i>Dag</span><span><i class="sw-short"></i>Ble ikke full</span></div>`
      : `<div class="nodata">Første måling kommer når berederen har varmet i en planlagt periode${w.mode === "smart" || w.mode === "spot" ? "" : " (velg Smart under ⚙ → Bereder)"}.</div>`;
    const why = Object.entries(w.reason || {})
      .map(([block, r]) => {
        const p = (w.plan || {})[block];
        if (!p) return "";
        const when = `${clock(new Date(p[0]))}–${clock(new Date(p[1]))}`;
        if (block.startsWith("spot")) {
          return r.price !== undefined && r.price !== null ? `<li><b>Billigst ${when}</b>: snitt ${fmt(r.price, 2)} kr/kWh, hele prisen etter avtalen din.</li>` : "";
        }
        const name = block === "night" ? "Natt" : "Dag";
        return `<li><b>${name} ${when}</b>: huset bruker ${fmt(r.at_block, 1, "kWh/t")} her, mot ${fmt(r.busiest, 1, "kWh/t")} kl. ${String(r.busiest_hour).padStart(2, "0")}.</li>`;
      })
      .join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:water-boiler"></ha-icon><h2>Bereder</h2><span class="spacer"></span>${this._forgetBtn("water")}</header>
      <p class="muted small">Varmetid til tanken er full (termostaten bryter). Neste blokk = snitt av de siste 7, pluss margin.</p>
      ${bars}
      ${why ? `<ul class="why">${why}</ul>` : ""}
      ${this._learnChecks(w)}
    </section>`;
  }

  _learnHeaters(e) {
    const list = e.learning.heaters.filter((h) => h.power_source || h.manual);
    if (!list.length) return "";
    return `<section class="card">
      <header><ha-icon icon="mdi:radiator"></ha-icon><h2>Ovner: merkeeffekt</h2>${this._infoTip("Høyeste effekt hver ovn har trukket. Brukes i effektgrensen for listen. Faller den plutselig, kan ovnen ha feil eller stå på et lavere trinn.")}<span class="spacer"></span>${this._forgetBtn("heaters")}</header>
      <div class="learn-table">${list
        .map((h) => `<div class="lt-row"><span>${esc(h.name)}</span><b>${h.manual ? `${kw(h.manual)} <small class="muted">satt</small>` : kw(h.learned)}</b><span class="lt-spark">${spark(this._learnSeries(`heater:${h.entity_id}`))}</span><span></span></div>`)
        .join("")}</div>
    </section>`;
  }

  _learnMeter(e) {
    if (!e.meter) return "";
    const L = e.learning;
    const days = Object.entries(L.meter_days || {}).sort().slice(-30);
    const vals = days.map(([, [est, met]]) => (met > 0 ? ((est - met) / met) * 100 : 0));
    const top = Math.max(2, ...vals.map(Math.abs));
    const bars = days.length
      ? `<div class="dev-bars">${days
          .map(([d], i) => {
            const v = vals[i];
            const h = (Math.abs(v) / top) * 50;
            return `<div class="dev" title="${d.slice(8, 10)}.${d.slice(5, 7)}: ${fmt(v, 1, "%")}"><div class="${v < 0 ? "neg" : "pos"}" style="height:${h.toFixed(1)}%;${v < 0 ? "top:50%" : "bottom:50%"}"></div></div>`;
          })
          .join("")}</div>`
      : `<div class="nodata">Kommer etter første hele time med målerens teller.</div>`;
    return `<section class="card">
      <header><ha-icon icon="mdi:meter-electric-outline"></ha-icon><h2>Effektsensor mot måler</h2></header>
      <div class="stats">
        <div><span>Siste 7 døgn</span><b>${L.meter_deviation === null ? "–" : `${L.meter_deviation > 0 ? "+" : ""}${fmt(L.meter_deviation, 1, "%")}`}</b><small>negativ: sensoren måler for lite</small></div>
        <div><span>Rettet opp totalt</span><b>${fmt(L.meter_corrected, 1, "kWh")}</b><small>Husets energi</small></div>
        <div><span>Foran måleren nå</span><b>${fmt(L.meter_ahead, 2, "kWh")}</b></div>
      </div>
      ${bars}
    </section>`;
  }

  _learnProfile(e) {
    const p = e.learning.profile;
    const work = p.workday || {};
    const off = p.offday || {};
    const hours = [...Array(24).keys()];
    const max = Math.max(1, ...hours.map((h) => Math.max(work[h] || 0, off[h] || 0)));
    if (!Object.keys(work).length && !Object.keys(off).length) return `<section class="card"><header><ha-icon icon="mdi:home-clock-outline"></ha-icon><h2>Husprofil</h2></header><div class="nodata">Kommer etter et døgn med timelogg.</div></section>`;
    const bars = hours
      .map((h) => `<div class="pbar2" title="kl. ${String(h).padStart(2, "0")}: hverdag ${fmt(work[h], 1, "kWh")}, fridag ${fmt(off[h], 1, "kWh")}"><div class="w" style="height:${(((work[h] || 0) / max) * 100).toFixed(1)}%"></div><div class="o" style="height:${(((off[h] || 0) / max) * 100).toFixed(1)}%"></div>${h % 3 === 0 ? `<small>${h}</small>` : ""}</div>`)
      .join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:home-clock-outline"></ha-icon><h2>Husprofil</h2><span class="muted">kWh per klokketime · ${p.days} døgn</span>${this._infoTip("Vanlig forbruk per klokketime uten berederen. Timer dere er på ferie, er holdt utenfor. Berederen bruker dette til å finne de roligste timene.")}</header>
      <div class="pbars">${bars}</div>
      <div class="legend"><span><i class="sw-work"></i>Hverdag</span><span><i class="sw-off"></i>Fridag</span></div>
    </section>`;
  }

  _learnLog(e, first = 30, only = null) {
    const icon = { water: "mdi:water-boiler", heaters: "mdi:radiator", charging: "mdi:ev-station", meter: "mdi:meter-electric-outline", floors: "mdi:heating-coil", vacation: "mdi:beach" };
    const names = { all: "Alle", water: "Bereder", heaters: "Ovner", floors: "Gulv", charging: "Lading", vacation: "Ferie", meter: "Måler" };
    const events = (e.learning.events || []).filter((i) => !only || i.area === only);
    const present = new Set(events.map((i) => i.area));
    const filters = Object.entries(names).filter(([k]) => k === "all" || present.has(k));
    const filter = present.has(this._learnFilter) ? this._learnFilter : "all";
    const matching = events.filter((i) => filter === "all" || i.area === filter);
    const items = matching.slice(0, this._learnMore ? 200 : first);
    const chips = filters.length > 2 ? `<div class="segmented small">${filters.map(([k, v]) => `<button class="${k === filter ? "on" : ""}" data-action="learn-filter" data-value="${k}">${v}</button>`).join("")}</div>` : "";
    const val = (v, unit) => (v === null || v === undefined ? "" : unit === "min" ? (v >= 60 ? `${Math.floor(v / 60)} t ${String(Math.round(v % 60)).padStart(2, "0")} min` : `${Math.round(v)} min`) : unit === "W" ? kw(v) : fmt(v, unit === "A" ? 0 : 2, unit));
    const rows = items
      .map((i) => {
        const d = new Date(i.time);
        const change = i.from === null && i.to === null ? "" : i.from === null ? `→ ${val(i.to, i.unit)}` : `${val(i.from, i.unit)} → ${val(i.to, i.unit)}`;
        return `<li><ha-icon icon="${icon[i.area] || "mdi:school-outline"}"></ha-icon><time>${d.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })} ${clock(d)}</time><span><b>${esc(i.name)}</b> ${change}</span><small class="muted">${esc(i.why || "")}</small></li>`;
      })
      .join("");
    return `<section class="card wide">
      <header><ha-icon icon="mdi:history"></ha-icon><h2>Endringer</h2><span class="muted">nyest først · ${matching.length}</span><span class="spacer"></span>${chips}</header>
      ${rows ? `<ul class="learn-log">${rows}</ul>` : `<div class="nodata">Ingen endringer ennå.</div>`}
      ${matching.length > items.length ? `<button class="text-btn" data-action="learn-more">Vis alle ${matching.length}</button>` : ""}
    </section>`;
  }

  _cardTips(e, areas, title = "Tips") {
    const tips = (e.tips || []).filter((t) => areas.includes(t.area));
    if (!tips.length) return "";
    const icon = { warn: "mdi:alert-outline", tip: "mdi:lightbulb-on-outline", info: "mdi:information-outline", good: "mdi:check-circle-outline" };
    return `<section class="card wide advice">
      <header><ha-icon icon="mdi:lightbulb-on-outline"></ha-icon><h2>${esc(title)}</h2><span class="muted">fra dine egne tall</span></header>
      <ul class="advice-list">${tips
        .map((t) => `<li class="adv lv-${t.level}"><ha-icon icon="${icon[t.level]}"></ha-icon><div><b>${esc(t.title)}</b>${t.value ? `<span class="adv-value">${t.level === "warn" ? "" : "ca. "}${fmt(t.value, 0, "kr/mnd")}</span>` : ""}<p>${esc(t.text)}</p></div></li>`)
        .join("")}</ul>
    </section>`;
  }

  _tabs(e) {
    const view = this._view || "";
    const items = [
      ["", "Oversikt", "mdi:view-dashboard-outline"],
      ["power", "Strøm", "mdi:lightning-bolt-outline"],
      e.heaters.length || e.water || (e.floors || []).length ? ["heat", "Varme", "mdi:radiator"] : null,
      e.charging ? ["car", "Bil", "mdi:car-electric-outline"] : null,
      e.ventilation ? ["vent", "Ventilasjon", "mdi:fan"] : null,
      e.vacation ? ["vacation", "Ferie", "mdi:island"] : null,
    ].filter(Boolean);
    return `<nav class="tabs n${items.length}" role="tablist">${items
      .map(
        ([v, label, icon]) =>
          `<button role="tab" class="tab ${v === view ? "active" : ""}" aria-selected="${v === view}" data-action="tab" data-view="${v}"><ha-icon icon="${icon}"></ha-icon><span>${label}</span></button>`
      )
      .join("")}</nav>`;
  }

  // Underfanene som har noe å vise for dette oppsettet
  _subtabList(e, view) {
    const has = {
      bereder: !!e.water,
      laert: !!e.learning,
      statistikk: !!e.charge_stats || !!e.learning?.plan_log,
    };
    return (SUBTABS[view] || []).filter(([k]) => !k || has[k] !== false);
  }

  _subtabs(e) {
    const view = this._view || "";
    const list = this._subtabList(e, view);
    if (list.length < 2) return "";
    const sub = this._sub || "";
    return `<nav class="subtabs" aria-label="Velg visning">${list
      .map(([k, label, icon]) => `<button class="${k === sub ? "on" : ""}" aria-current="${k === sub ? "page" : "false"}" data-action="subtab" data-sub="${k}"><ha-icon icon="${icon}"></ha-icon><span>${label}</span></button>`)
      .join("")}</nav>`;
  }

  // ------------------------------------------------------------------ oppsett

  // En side: kortene under hverandre i lesefølge
  _page(parts) {
    return `<div class="page">${parts.filter(Boolean).join("")}</div>`;
  }

  // En rad med kort side om side (to eller tre på stor skjerm, ett på mobil).
  // Et element som er en liste blir en stabel av kort i samme kolonne.
  _row(items, cls = "c2") {
    const cells = items
      .map((x) => (Array.isArray(x) ? (x.filter(Boolean).length ? `<div class="stack">${x.filter(Boolean).join("")}</div>` : "") : x))
      .filter(Boolean);
    if (!cells.length) return "";
    if (cells.length === 1) return cells[0];
    return `<div class="row ${cls} k${cells.length}">${cells.join("")}</div>`;
  }

  _overviewPage(e) {
    return this._page([
      this._cardFire(e),
      this._cardNow(e),
      this._row([this._themeCard(e, "power"), this._themeCard(e, "heat"), this._themeCard(e, "car")], "c3 even"),
      this._cardCharts(e),
      this._row([this._cardTimeline(e), [this._cardWeek(e), this._cardCooking(e), e.learning ? this._learnLog(e, 6) : ""]]),
    ]);
  }

  // Strøm: nå, kapasitetsleddet, kostnaden, grafer og det som er lært
  _powerPage(e, sub) {
    const learned = !!e.learning;
    if (sub === "kapasitet") return this._page([this._tierLadder(e), this._cardMonth(e)]) || "";
    if (sub === "kostnad")
      return this._page([
        this._row([this._cardEstimate(e), [this._cardUses(e), this._cardTips(e, ["tier", "meter", "cost", "charging"], "Hva kan spares")]]),
        e.cost?.has_spot ? this._cardNorges(e) : this._cardNoSpot(),
        e.cost?.has_spot ? this._savedChart(e.cost) : "",
      ]);
    if (sub === "grafer") return this._graphsView(e, "power");
    if (sub === "laert" && learned)
      return this._page([this._learnOverview(e, ["shed", "house"], "Lært om strømmen"), this._row([this._learnMeter(e), this._learnProfile(e)])]);
    return this._page([this._powerKpis(e), this._cardPowerNow(e), this._cardHourUse(e), this._row([this._cardPriceNow(e), this._tierSummary(e)])]);
  }

  // Varme: rommene, berederen, grafer og det som er lært
  _heatPage(e, sub) {
    const learned = !!e.learning;
    if (sub === "bereder" && e.water)
      return this._page([
        this._row([this._cardWater(e), learned ? this._waterEnoughCard(e) : ""]),
        learned ? this._learnWater(e) : "",
        ...this._graphCards(e, "water"),
        learned ? this._learnOverview(e, ["water"], "Lært om berederen") : "",
      ]);
    if (sub === "grafer") return this._graphsView(e, "heat");
    if (sub === "laert" && learned)
      return this._page([
        this._coolingCard(e),
        this._row([this._learnFloors(e), this._learnHeaters(e)]),
        this._learnOverview(e, ["heaters", "cooling", "floors"], "Lært om varmen"),
        this._learnLog(e),
      ]);
    return this._page([this._cardHeaters(e), this._row([this._cardComfort(e), this._cardTips(e, ["heaters", "water", "data"], "Hva kan gjøres")])]);
  }

  // Bil: lading og plan, statistikk og det som er lært
  _carPage(e, sub) {
    if (!e.charging) return `<div class="empty"><p>Ingen lader er satt opp.</p></div>`;
    const learned = !!e.learning;
    if (sub === "statistikk") return this._page([learned ? this._planLogCard(e) : "", e.charge_stats ? this._chargeStatsPage(e) : ""]);
    if (sub === "laert" && learned)
      return this._page([this._row([this._learnOverview(e, ["charging"], "Lært om bilen"), e.learning.charging ? this._tuningCard(e, true) : ""]), e.learning.charging ? this._batteryCard(e, true) : ""]);
    return this._page([this._row([this._cardCharging(e), this._graphCards(e, "car")])]);
  }

  // Strøm › Nå: kort oppsummering av kapasitetsleddet, med lenke til hele
  _tierSummary(e) {
    const t = e.tariff;
    if (!t) return "";
    const est = this._val(e.entities.hour_projected);
    const share = t.hour_allows ? Math.min(1.2, (est ?? 0) / t.hour_allows) : 0;
    const f = e.forecast?.tier;
    return `<section class="card clickable" data-action="subtab" data-sub="kapasitet">
      <header><ha-icon icon="mdi:stairs"></ha-icon><h2>Kapasitetsledd</h2><span class="spacer"></span><ha-icon class="chev" icon="mdi:chevron-right"></ha-icon></header>
      <div class="stats">
        <div><span>Trinn nå</span><b>${esc(t.label)}</b><small>${fmt(t.cost, 0, "kr")}/mnd</small></div>
        <div><span>Snitt topp 3</span><b>${fmt(t.average, 2, "kWh")}</b><small>${t.days} døgn med data</small></div>
        <div><span>Ved månedsslutt</span><b>${f ? esc(f.label) : t.likely_tier > t.tier ? esc(t.likely_label) : esc(t.label)}</b><small>${f ? `${fmt(((f.probabilities.find((p) => p.tier === f.tier) || {}).share || 0) * 100, 0)} % sannsynlig` : "prognose etter en uke"}</small></div>
      </div>
      <div class="row-split inline"><span>Denne timen</span><b>${fmt(est, 2, "kWh")} av ${fmt(t.hour_allows, 2, "kWh")}</b></div>
      ${meter(share, share > 1 ? "bad" : share > 0.85 ? "warn" : "ok")}
    </section>`;
  }

  // Oversikt: ett kort per tema med status (fanene øverst åpner temaet)
  _themeCard(e, which) {
    const chip = (text, cls = "") => `<span class="chip ${cls}">${esc(text)}</span>`;
    // Hele kortet åpner fanen; knapper inni gjør sitt eget
    const card = (icon, title, status, big, lines, extra = "") =>
      `<section class="card theme clickable" data-action="tab" data-view="${which}" title="Åpne ${title}"><header><ha-icon icon="${icon}"></ha-icon><h2>${title}</h2>${status}<span class="spacer"></span><ha-icon class="chev" icon="mdi:chevron-right"></ha-icon></header><div class="theme-big">${big}</div>${lines ? `<div class="muted small">${lines}</div>` : ""}${extra}</section>`;
    if (which === "power") {
      const t = e.tariff;
      const est = this._val(e.entities.hour_projected);
      const level = this._val(e.entities.load_level) ?? e.level;
      const over = t && est !== null && est > t.hour_allows;
      const status = level ? chip(`Trinn ${level}`, "warn") : over ? chip("Over timen", "warn") : chip("I orden", "ok");
      const share = t && est !== null ? Math.min(est / Math.max(t.hour_allows, 0.01), 1.2) : null;
      return card(
        "mdi:lightning-bolt-outline",
        "Strøm",
        status,
        t ? `${fmt(est, 1, "kWh")} <small>av ${fmt(t.hour_allows, 1, "kWh")} denne timen</small>` : kw(this._val(e.sources.house) ?? e.measured.house_w),
        t ? `${share !== null ? meter(share, share > 1 ? "bad" : share > 0.85 ? "warn" : "ok") : ""}Trinn ${esc(t.label)} · ${fmt(t.cost, 0, "kr")}/mnd${t.likely_tier > t.tier ? ` · ligger an til ${esc(t.likely_label)}` : ""}` : ""
      );
    }
    if (which === "heat") {
      if (!e.heaters.length && !e.water) return "";
      const held = [...e.heaters, ...(e.floors || [])].filter((x) => x.vacation).length + (e.comfort?.vacation ? 1 : 0);
      const devs = e.heaters
        .filter((h) => h.vacation?.action !== "off")
        .map((h) => ({ h, dev: this._val(e.entities[`${h.entity_id}_deviation`]) ?? h.deviation }))
        .filter((x) => x.dev !== null && x.dev !== undefined);
      const behind = devs.filter((x) => x.h.alarm || x.dev <= -1);
      const worst = devs.slice().sort((a, b) => a.dev - b.dev)[0];
      const allowed = e.heaters.filter((h) => !["off", "unavailable", "unknown", null].includes(this._str(h.entity_id))).length;
      const drawing = e.heaters.filter((h) => h.power_source && (this._val(h.power_source) ?? 0) > 20).length;
      const lines = [];
      if (held) lines.push(`Ferie: ${held} termostater er senket eller holdes av`);
      if (e.heaters.length) lines.push(`${allowed} av ${e.heaters.length} ovner tillatt · ${drawing} varmer nå`);
      if (worst && worst.dev < -0.3) lines.push(`${esc(worst.h.name)} ${fmt(Math.abs(worst.dev), 1)}° under settpunkt`);
      if (e.water) {
        const wr = this._str(e.entities.water_status) || e.water.reason;
        const next = Object.values(e.water.plan || {})
          .map(([start]) => new Date(start))
          .filter((d) => d.getTime() > Date.now())
          .sort((a, b) => a - b)[0];
        lines.push(`Bereder ${esc((WATER[wr] || wr || "").toLowerCase())}${next ? `, neste kl. ${clock(next)}` : ""}`);
      }
      const autoOff = this._str(e.entities.auto_heaters || e.entities.enabled) === "off";
      const out = e.outdoor?.temperature;
      const g = e.heat;
      const total = g ? ["heaters", "floors", "water"].reduce((s, k) => s + (g.now[k] || 0), 0) : null;
      const max = g ? ["heaters", "floors", "water"].reduce((s, k) => s + Math.max(g.max[k] || 0, g.now[k] || 0), 0) : 0;
      return `<section class="card theme clickable" data-action="tab" data-view="heat" title="Åpne Varme">
        <header><ha-icon icon="mdi:radiator"></ha-icon><h2>Varme</h2>${behind.length ? chip(`${behind.length} avvik`, "warn") : chip("I orden", "ok")}${held ? chip("Ferie", "vac") : ""}<span class="spacer"></span>${out !== null && out !== undefined ? `<span class="theme-out" title="Utetemperatur"><ha-icon icon="mdi:thermometer"></ha-icon>ute ${fmt(out, 1, "°C")}</span>` : ""}<ha-icon class="chev" icon="mdi:chevron-right"></ha-icon></header>
        ${max > 0 ? `<div class="theme-big">${kw(total)} <small>varmer nå, av ${kw(max)} mulig</small></div>${this._heatGauge(e, { top: false })}` : ""}
        <div class="muted small theme-lines">${lines.join("<br>")}</div>
        ${autoOff && e.entities.all_on ? `<div class="controls" data-action="noop">${this._button(e.entities.all_on, "Slå på alle ovner", "mdi:radiator")}</div>` : ""}
      </section>`;
    }
    if (which === "car") {
      if (!e.charging) return "";
      const c = e.charging;
      const reason = this._str(e.entities.charge_status) || c.reason;
      const soc = this._val(e.sources.soc) ?? c.soc;
      const target = this._val(e.entities.target_soc) ?? e.options.target_soc;
      const departure = this._str(e.entities.departure);
      const charging = ["charging", "limited", "planned"].includes(reason);
      const modeEntity = e.entities.charge_mode;
      const mode = this._str(modeEntity) || e.options.charge_mode;
      const amps = this._val(e.entities.charger_current) ?? c.amps;
      const carW = this._val(e.sources.charger_power);
      const plan = c.plan || {};
      const finishState = this._str(e.entities.charge_finish);
      const finish = finishState && !["unknown", "unavailable"].includes(finishState) ? new Date(finishState) : null;
      const planFinish = !finish && mode === "plan" && reason !== "full" && plan.need_kwh > 0 && plan.amps ? this._planFinish(plan) : null;
      const shown = finish || planFinish;
      // Klokkeslett, med ukedag bare når det er mer enn et døgn frem
      const when = (d) => (d.getTime() - Date.now() > 20 * 3600000 ? `${d.toLocaleDateString("nb-NO", { weekday: "short" })} ${clock(d)}` : clock(d));
      // Én linje om hva som skjer nå
      const status = [];
      if (charging) status.push(`Lader ${fmt(amps, 0, "A")}${carW ? ` · ${kw(carW)}` : ""}`);
      else if (mode === "plan" && plan.start && Date.parse(plan.start) > Date.now() && reason !== "disconnected") status.push(`Starter ${when(new Date(plan.start))}${plan.amps ? ` (${plan.amps} A)` : ""}`);
      if (shown && reason !== "full") status.push(`ferdig ca. ${when(shown)}`);
      if (mode === "plan" && c.ready_by_departure === false && reason !== "disconnected") status.push(`<b class="neg">rekker ikke avreise</b>`);
      else if (mode === "plan" && c.ready_by_departure && reason !== "disconnected") status.push("rekker avreise");
      if (!status.length && c.kwh_left) status.push(`trenger ${fmt(c.kwh_left, 0, "kWh")}`);
      const modes = modeEntity
        ? `<div class="segmented">${MODES.map(([value, label]) => `<button class="${mode === value ? "on" : ""}" data-action="mode" data-entity="${esc(modeEntity)}" data-value="${value}">${label}</button>`).join("")}</div>`
        : "";
      const inputs = [
        e.entities.departure ? `<label>Avreise<input type="time" data-change="time" data-entity="${esc(e.entities.departure)}" value="${esc((departure || "").slice(0, 5))}"></label>` : "",
        this._numberInput(e.entities.target_soc, "Lad til", "%"),
      ].join("");
      return `<section class="card theme clickable" data-action="tab" data-view="car" title="Åpne Bil">
        <header><ha-icon icon="mdi:car-electric-outline"></ha-icon><h2>Bil</h2>${chip(REASONS[reason] || reason || "–", charging ? "ok" : ["emergency", "sensor_fault", "fire"].includes(reason) ? "bad" : "")}<span class="spacer"></span><ha-icon class="chev" icon="mdi:chevron-right"></ha-icon></header>
        <div class="theme-big">${fmt(soc, 0, "%")} <small>batteri, mål ${fmt(target, 0, "%")}</small></div>
        <div class="soc-bar small"><div class="soc-fill" style="width:${Math.max(0, Math.min(soc ?? 0, 100))}%"></div><div class="soc-target" style="left:${Math.min(target ?? 100, 100)}%"></div></div>
        ${status.length ? `<div class="small theme-status">${status.join(" · ")}</div>` : ""}
        <div class="theme-ctl" data-action="noop">${modes}${inputs ? `<div class="controls">${inputs}</div>` : ""}</div>
      </section>`;
    }
    return "";
  }

  // Varme: fikk berederen nok? Varmetid per natt de siste 7 nettene
  _waterEnoughCard(e) {
    const w = e.learning?.water;
    const hist = (w?.history || []).filter((h) => ["night", "morning", "spot"].includes(h.block));
    if (!hist.length) return "";
    const nights = {};
    for (const h of hist) {
      // Natten regnes til morgenen den slutter: kl. 22 i går og kl. 03 i dag er samme natt
      const d = new Date(Date.parse(h.time) + 12 * 3600000);
      const key = d.toISOString().slice(0, 10);
      const n = (nights[key] = nights[key] || { minutes: 0, short: false, date: d });
      n.minutes += h.minutes || 0;
      if (!h.full) n.short = true;
    }
    const list = Object.values(nights)
      .sort((a, b) => a.date - b.date)
      .slice(-7);
    const max = Math.max(60, ...list.map((n) => n.minutes));
    const dur = (m) => (m >= 60 ? `${fmt(m / 60, 1)} t` : `${Math.round(m)} min`);
    const bars = list
      .map(
        (n) =>
          `<div class="lbar" title="${n.date.toLocaleDateString("nb-NO", { day: "numeric", month: "short" })}: ${dur(n.minutes)}${n.short ? ", ble ikke full i blokken" : ", ble full"}"><small class="lbar-val">${dur(n.minutes)}</small><div class="${n.short ? "short" : "full"}" style="height:${Math.max(4, (n.minutes / max) * 100)}%"></div><small>${n.date.getDate()}.${n.date.getMonth() + 1}</small></div>`
      )
      .join("");
    const extra = w.mode === "learned" ? ` · av ${fmt(e.water?.evening_off ?? w.evening_off, 1)} t før kl. 22 på hverdager` : "";
    return `<section class="card">
      <header><ha-icon icon="mdi:water-check-outline"></ha-icon><h2>Fikk berederen nok?</h2><span class="muted">varmetid per natt${extra}</span>${this._infoTip("Lange netter etter en hverdagskveld betyr at mye varmt vann ble brukt. Sjekkrundene og av-perioden justerer seg etter dette.")}</header>
      <div class="lbars">${bars}</div>
      <div class="legend"><span><i class="sw-full"></i>Ble full</span><span><i class="sw-short"></i>Ikke full i blokken, fortsatte</span></div>
    </section>`;
  }

  _powerKpis(e) {
    const t = e.tariff;
    const c = e.cost || {};
    const m = c.month;
    const bill = e.forecast?.bill;
    const used = this._val(e.entities.hour_energy);
    const est = this._val(e.entities.hour_projected);
    const allows = t ? t.hour_allows : null;
    const monthName = new Date().toLocaleDateString("nb-NO", { month: "long" });
    const tile = (label, value, note, cls = "") =>
      `<div class="kpi"><span>${label}</span><b class="${cls}">${value}</b><small>${note}</small></div>`;
    const tiles = [];
    const paid = m ? (m.actual ?? m.norges) : null;
    tiles.push(
      tile(
        `Regningen i ${monthName}`,
        bill ? `ca. ${fmt(bill.expected, 0, "kr")}` : paid !== null ? fmt(paid, 0, "kr") : "–",
        bill ? `${paid !== null ? `${fmt(paid, 0, "kr")} så langt · ` : ""}trolig ${fmt(bill.low, 0)}–${fmt(bill.high, 0, "kr")}` : "så langt (prognose etter en uke)"
      )
    );
    if (t) {
      const diff = t.next_cost !== null && t.cost !== null ? t.next_cost - t.cost : null;
      tiles.push(
        tile(
          "Kapasitetstrinn",
          esc(t.label),
          `${fmt(t.cost, 0, "kr")}/mnd${t.to_next !== null ? ` · ${fmt(t.to_next, 1, "kWh")} til neste${diff !== null ? ` (+${fmt(diff, 0, "kr")})` : ""}` : ""}`
        )
      );
    }
    if (c.has_spot && m && m.saved !== null && m.saved !== undefined) {
      tiles.push(tile("Spart med Norgespris", `${m.saved >= 0 ? "" : "−"}${fmt(Math.abs(m.saved), 0, "kr")}`, `denne måneden, mot spotpris${c.today?.saved != null ? ` · ${fmt(c.today.saved, 0, "kr")} i dag` : ""}`, m.saved >= 0 ? "pos" : "neg"));
    } else if (c.today) {
      tiles.push(tile("Kostnad i dag", fmt(c.today.actual ?? c.today.norges, 0, "kr"), `${fmt(c.today.kwh, 1, "kWh")} så langt`));
    }
    if (used !== null) {
      const share = allows ? Math.min(used / allows, 1) : 0;
      const estShare = allows && est !== null ? Math.min(est / allows, 1) : 0;
      const cls = allows && est !== null && est > allows ? "bad" : allows && est !== null && est > allows * 0.85 ? "warn" : "ok";
      tiles.push(
        `<div class="kpi"><span>Denne timen</span><b>${fmt(used, 1)} <small class="muted">${allows ? `av ${fmt(allows, 0, "kWh")}` : "kWh"}</small></b>${
          allows ? `<div class="kpi-bar ${cls}"><i style="width:${(share * 100).toFixed(1)}%"></i><i class="est" style="left:${(share * 100).toFixed(1)}%;width:${Math.max(0, (estShare - share) * 100).toFixed(1)}%"></i></div>` : ""
        }<small>${est !== null ? `ligger an til ${fmt(est, 1, "kWh")}` : ""}</small></div>`
      );
    }
    return `<section class="card wide kpis">${tiles.join("")}</section>`;
  }

  // Hva bruker strøm akkurat nå: én stolpe delt etter forbruker, og hva som venter
  _cardPowerNow(e) {
    const p = e.power_now;
    if (!p || p.house === null || p.house === undefined) return "";
    const COLORS = { heaters: "var(--es-b)", floors: "#c2185b", water: "var(--es-water)", charger: "var(--es-car)" };
    const extra = ["#7cb342", "#00897b", "#8d6e63", "#5c6bc0", "#f9a825"];
    let n = 0;
    const items = (p.groups || []).filter((g) => g.w >= 20).map((g) => ({ ...g, color: COLORS[g.key] || extra[n++ % extra.length] }));
    if (p.rest > 0) items.push({ key: "rest", name: "Resten av huset", w: p.rest, color: "var(--es-house)" });
    const total = Math.max(p.house, items.reduce((a, x) => a + x.w, 0), 1);
    const bar = items
      .map((x) => {
        const share = (x.w / total) * 100;
        return `<div class="pn-seg" style="width:${share.toFixed(2)}%;background:${x.color}" title="${esc(x.name)} ${fmt(x.w / 1000, 2, "kW")}">${share >= 12 ? `<span>${esc(x.name)} ${fmt(x.w / 1000, 1, "kW")}</span>` : ""}</div>`;
      })
      .join("");
    const legend = items
      .map((x) => `<span><i style="background:${x.color}"></i>${esc(x.name)} <b>${fmt(x.w / 1000, 2, "kW")}</b></span>`)
      .join("");
    // Hva som står og venter, med navn
    const notes = [];
    if (e.charging) {
      const reason = this._str(e.entities.charge_status) || e.charging.reason;
      if (reason) notes.push(`Bil: ${esc((REASONS[reason] || reason).toLowerCase())}`);
    }
    if (e.water) {
      const reason = this._str(e.entities.water_status) || e.water.reason;
      if (reason) notes.push(`Bereder: ${esc((WATER[reason] || reason).toLowerCase())}`);
    }
    for (const [id, f] of Object.entries(e.floor_alt?.floors || {})) {
      if (!f.waiting) continue;
      const name = this._hass.states[id]?.attributes?.friendly_name || id;
      notes.push(`${esc(name)}: ${f.reason === "peak" ? "venter på effekttopp" : "venter på tur"}`);
    }
    if (e.level) notes.push(`Laststyring trinn ${e.level}`);
    return `<section class="card wide">
      <header><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon><h2>Hva bruker strøm akkurat nå</h2><span class="muted">${fmt(p.house / 1000, 2, "kW")} totalt</span>${this._infoTip("Ovner, gulvvarme, bereder, billader og forbrukerne du har valgt å følge, med effekten de måler nå. Resten av huset er det som ikke måles for seg: husets effekt minus de andre.")}</header>
      <div class="pn-bar">${bar}</div>
      <div class="pn-legend">${legend}</div>
      ${notes.length ? `<div class="pn-notes">${notes.map((x) => `<span>${x}</span>`).join("")}</div>` : ""}
    </section>`;
  }

  _cardUses(e) {
    const c = e.cost;
    if (!c) return "";
    const period = this._usePeriod || "month";
    const sort = this._useSort || "kr";
    const rows = Object.entries(c.uses?.[period] || {})
      .filter(([, v]) => v.kwh > 0.0005)
      .map(([k, v]) => ({ key: k, name: c.names?.[k] || k, ...v }));
    const rest = rows.filter((x) => x.key === "rest");
    const list = rows.filter((x) => x.key !== "rest").sort((a, b) => b[sort] - a[sort]);
    const all = [...list, ...rest];
    const total = all.reduce((s, x) => s + x[sort], 0);
    const top = Math.max(0, ...all.map((x) => x[sort]));
    const seg = (name, items, cur) =>
      `<div class="seg-btns">${items
        .map(([v, label]) => `<button class="${v === cur ? "active" : ""}" data-action="${name}" data-value="${v}">${label}</button>`)
        .join("")}</div>`;
    const body = all.length
      ? `<div class="uses">${all
          .map((x) => {
            const share = total > 0 ? (x[sort] / total) * 100 : 0;
            const width = top > 0 ? (x[sort] / top) * 100 : 0;
            return `<div class="use ${x.key === "rest" ? "rest" : ""}">
              <div class="use-head"><span>${esc(x.name)}</span><b>${sort === "kr" ? fmt(x.kr, 0, "kr") : fmt(x.kwh, 1, "kWh")}</b><small>${fmt(share, 0, "%")}</small></div>
              <div class="use-bar"><div style="width:${width.toFixed(1)}%"></div></div>
              <small class="muted">${sort === "kr" ? fmt(x.kwh, 1, "kWh") : fmt(x.kr, 0, "kr")}</small>
            </div>`;
          })
          .join("")}</div>`
      : `<div class="nodata">Ingen målinger for perioden ennå</div>`;
    return `<section class="card wide">
      <header><ha-icon icon="mdi:podium"></ha-icon><h2>Hva bruker mest</h2>${this._infoTip("Ovner, bereder og lader tas med automatisk. Flere apparater velges under Innstillinger → Strøm og priser. «Resten av huset» er det som ikke måles for seg.")}<span class="spacer"></span>${seg("use-period", [["today", "I dag"], ["month", "Måned"], ["last_month", "Forrige"]], period)}${seg("use-sort", [["kr", "kr"], ["kwh", "kWh"]], sort)}</header>
      ${body}
    </section>`;
  }

  _cardPriceNow(e) {
    const c = e.cost;
    const p = c?.prices?.agreement;
    if (!p) return "";
    const parts = p.parts || {};
    const energyName = { norgespris: "Norgespris", spot: "Spotpris", fixed: "Fastpris" }[c.agreement] || "Strøm";
    const øre = (v) => `${fmt(v * 100, 2)} øre`;
    const groups = [
      [c.supplier_name, [["energy", energyName], ["markup", "Påslag"]]],
      [c.grid_name, [["grid", c.prices.night ? "Energiledd natt/helg" : "Energiledd dag"]]],
      ["Staten", [["consumption_tax", "Forbruksavgift"], ["enova", "Enova-avgift"], ["support", "Strømstøtte"]]],
    ];
    const body = Object.keys(parts).length
      ? groups
          .map(([name, items]) => {
            const rows = items.filter(([k]) => Math.abs(parts[k] || 0) > 0.00005);
            if (!rows.length) return "";
            const sum = rows.reduce((a, [k]) => a + parts[k], 0);
            return `<div class="pp-group"><div class="pp-row head"><span>${esc(name)}</span><b>${øre(sum)}</b></div>${rows
              .map(([k, label]) => `<div class="pp-row"><span>${esc(label)}</span><span>${øre(parts[k])}</span></div>`)
              .join("")}</div>`;
          })
          .join("")
      : `<p class="muted small">Fra sensoren du har valgt.</p>`;
    return `<section class="card">
      <header><ha-icon icon="mdi:tag-outline"></ha-icon><h2>Pris nå</h2><span class="muted">${c.prices.night ? "natt/helg" : "dag"}, med mva</span></header>
      <div class="value big-price">${fmt(p.total, 2, "kr/kWh")}</div>
      ${body}
      <p class="muted small top-gap">${parts.of_which_vat ? `Herav mva ${øre(parts.of_which_vat)}. ` : ""}Satsene endres under ⚙ → Strømselskap, Nettselskap og Staten.</p>
    </section>`;
  }

  _cardNoSpot() {
    return `<section class="card wide">
      <header><ha-icon icon="mdi:cash-multiple"></ha-icon><h2>Norgespris mot spotpris</h2></header>
      <p>Velg en spotpris-sensor for å se hva Norgespris sparer deg mot spotpris.</p>
      <p class="muted small">Innstillinger (tannhjulet) → Strøm og priser → Spotpris</p>
      <div class="controls"><a class="text-btn" href="/config/integrations/integration/effektstyring" target="_top"><ha-icon icon="mdi:cog"></ha-icon> Åpne integrasjonen</a></div>
    </section>`;
  }

  _cardEstimate(e) {
    const t = e.tariff;
    const m = e.cost?.month;
    if (!t && !m) return "";
    const now = new Date();
    const days = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();
    const elapsed = now.getDate() - 1 + (now.getHours() * 60 + now.getMinutes()) / 1440;
    const factor = elapsed > 0.25 ? days / elapsed : null;
    const fc = e.forecast || {};
    const bill = fc.bill;
    const energy = m ? (m.actual ?? m.norges) : null;
    const energyFull = fc.energy?.cost ?? (energy !== null && factor ? energy * factor : null);
    const kwhFull = fc.energy?.kwh ?? (m && factor ? m.kwh * factor : null);
    const cap = t ? t.cost : null;
    const capFull = bill ? bill.capacity : cap;
    const capNote = fc.tier ? `nå ${esc(t.label)} · ved månedsslutt ${esc(fc.tier.label)}` : t ? esc(t.label) : "";
    const fee = e.cost?.fixed_fee || null;
    const monthly = e.cost?.supplier_monthly || null;
    const agreement = { norgespris: "Norgespris", spot: "spotpris", fixed: "fastpris" }[e.cost?.agreement] || "Norgespris";
    const sum = (...v) => (v.every((x) => x === null) ? null : v.reduce((a, x) => a + (x || 0), 0));
    const row = (label, so, full, note = "") =>
      `<div class="est-row"><span>${label}${note ? `<small>${note}</small>` : ""}</span><b>${so === null ? "–" : fmt(so, 0, "kr")}</b><b>${full === null ? "–" : fmt(full, 0, "kr")}</b></div>`;
    return `<section class="card wide">
      <header><ha-icon icon="mdi:calculator-variant-outline"></ha-icon><h2>Strømregning ${now.toLocaleDateString("nb-NO", { month: "long" })}</h2><span class="muted">estimat</span>${this._infoTip(`${bill
          ? "Hele måneden: forbruket så langt, pluss resten av måneden time for time ut fra hvordan du bruker strøm på arbeidsdager og fridager, med prisen du har hatt samme klokkeslett. Kapasitetsleddet er veid etter hvor sannsynlig hvert trinn er (se Kapasitetsledd over)."
          : "Hele måneden er regnet ut fra forbruket så langt. Prognosen kommer etter en uke med timelogg."} Strømmen er med påslag, energiledd, avgifter og mva${e.cost?.grid_set || e.cost?.norges_sensor ? "" : ", men energileddet er ikke lagt inn ennå (⚙ → Strømpris)"}.${fee ? "" : " Fastleddet legges inn under ⚙ → Strømpris."} ${bill ? "" : " Kapasitetsleddet er trinnet du er i nå, og kan bli høyere."}`)}</header>
      <div class="est">
        <div class="est-row head"><span></span><span>Så langt</span><span>Hele måneden</span></div>
        ${row(`Strøm med ${agreement}`, energy, energyFull, m ? `${fmt(m.kwh, 0, "kWh")} så langt${kwhFull ? ` · ca. ${fmt(kwhFull, 0, "kWh")} totalt` : ""}` : "måles fra nå")}
        ${row("Kapasitetsledd", cap, capFull, capNote)}
        ${fee ? row("Fastledd", fee, fee) : ""}
        ${monthly ? row("Fast beløp strømavtale", monthly, monthly) : ""}
        <div class="est-row total"><span>Sum${bill ? `<small>trolig ${fmt(bill.low, 0)}–${fmt(bill.high, 0, "kr")}</small>` : ""}</span><b>${fmt(sum(energy, cap, fee, monthly), 0, "kr")}</b><b>${fmt(bill ? bill.expected : sum(energyFull, capFull, fee, monthly), 0, "kr")}</b></div>
      </div>
      ${this._capLine(e)}
    </section>`;
  }

  _tierOutlook(e) {
    const f = e.forecast?.tier;
    if (!f) return "";
    const n = (e.tiers || []).length + 1;
    const cells = [];
    for (let i = 0; i < n; i++) {
      const p = (f.probabilities.find((x) => x.tier === i) || {}).share || 0;
      cells.push(`<div class="oc" style="--p:${p.toFixed(3)}" title="${fmt(p * 100, 0)} %">${p >= 0.05 ? `${fmt(p * 100, 0)} %` : ""}</div>`);
    }
    const list = f.probabilities
      .filter((x) => x.share >= 0.05)
      .sort((a, b) => b.share - a.share)
      .map((x) => `${esc(x.label)} ${fmt(x.share * 100, 0)} %`)
      .join(" · ");
    return `<div class="outlook"><div class="outlook-head"><span>Ved månedsslutt</span><b>${list}</b>${this._infoTip(`Resten av måneden er simulert ${"2000"} ganger med døgntopper fra de siste ${f.history_days} døgnene (arbeidsdager og fridager hver for seg). Snitt topp 3 ender mest sannsynlig rundt ${fmt(f.average_p50, 1, "kWh")}, i 9 av 10 under ${fmt(f.average_p90, 1, "kWh")}.`)}</div><div class="ladder oc-row">${cells.join("")}</div></div>`;
  }

  _capLine(e) {
    const c = e.forecast?.cap;
    if (!c) return "";
    const share = Math.min(1, c.kwh / c.cap);
    const text = c.over > 0
      ? `Ligger an til ${fmt(c.kwh, 0, "kWh")}, ${fmt(c.over, 0, "kWh")} over taket på ${fmt(c.cap, 0, "kWh")}. Det over taket koster spotpris.`
      : `Ligger an til ${fmt(c.kwh, 0, "kWh")} av ${fmt(c.cap, 0, "kWh")} med Norgespris${c.kwh_high > c.cap ? `, men kan nå taket (opptil ${fmt(c.kwh_high, 0, "kWh")})` : ""}.`;
    return `<div class="cap-line"><div class="row-split inline"><span>Norgespris-taket</span><b>${fmt(share * 100, 0)} %</b></div><div class="meter ${c.over > 0 ? "bad" : c.kwh_high > c.cap ? "warn" : "ok"}"><div style="width:${(share * 100).toFixed(1)}%"></div></div><p class="muted small">${text}</p></div>`;
  }

  _tierLadder(e) {
    const t = e.tariff;
    if (!t) return "";
    const tiers = e.tiers || [];
    const prices = e.tier_prices || [];
    const est = this._val(e.entities.hour_projected);
    // Øverste trinn får samme bredde som det under, så strekene får plass
    const top = tiers.length ? tiers[tiers.length - 1] + (tiers.length > 1 ? tiers[tiers.length - 1] - tiers[tiers.length - 2] : tiers[0]) : 10;
    const edges = [0, ...tiers, top];
    const n = edges.length - 1;
    // Lik bredde per trinn, plassering innen trinnet etter kWh
    const pos = (v) => {
      if (v === null || v === undefined) return null;
      for (let i = 0; i < n; i++) {
        if (v <= edges[i + 1] || i === n - 1) return ((i + Math.min(1, Math.max(0, (v - edges[i]) / (edges[i + 1] - edges[i])))) / n) * 100;
      }
      return 100;
    };
    const found = tiers.findIndex((x) => t.average < x);
    const idx = found === -1 ? tiers.length : found;
    const segs = edges
      .slice(0, -1)
      .map((lo, i) => {
        const label = i === n - 1 ? `${lo}+` : `${lo}–${edges[i + 1]}`;
        const likely = t.likely_tier > idx && i === t.likely_tier;
        return `<div class="seg ${i === idx ? "now" : i < idx ? "past" : ""}${likely ? " likely" : ""}"><b>${label}</b><span>${prices[i] !== undefined ? `${fmt(prices[i], 0)} kr` : ""}</span></div>`;
      })
      .join("");
    const mark = (v, cls, title) => {
      const p = pos(v);
      return p === null ? "" : `<i class="mk ${cls}" style="left:${p.toFixed(1)}%" title="${esc(title)}"></i>`;
    };
    const diff = t.next_cost !== null && t.cost !== null ? t.next_cost - t.cost : null;
    return `<section class="card wide tiers-card">
      <header><ha-icon icon="mdi:stairs"></ha-icon><h2>Kapasitetsledd</h2><span class="muted">kWh, ${t.days} døgn med data</span></header>
      <div class="ladder">${segs}</div>
      <div class="ladder-track">${mark(t.average, "avg", `Snitt ${fmt(t.average, 2, "kWh")}`)}${mark(t.hour_allows, "allow", `Timen tåler ${fmt(t.hour_allows, 2, "kWh")}`)}${mark(est, "est", `Estimat denne timen ${fmt(est, 2, "kWh")}`)}</div>
      <div class="legend"><span><i class="sw-mavg"></i>Snitt topp 3</span><span><i class="sw-est"></i>Estimat denne timen</span><span><i class="sw-allow"></i>Timen tåler</span></div>
      ${this._tierOutlook(e)}
      <div class="stats">
        ${
          e.forecast?.tier
            ? `<div><span>Ved månedsslutt</span><b>${esc(e.forecast.tier.label)}</b><small>nå ${esc(t.label)}${t.days < 3 ? ` (${t.days} av 3 døgn)` : ""}</small></div>`
            : t.likely_tier > t.tier
              ? `<div><span>Ligger an til</span><b>${esc(t.likely_label)}</b><small>så langt ${esc(t.label)} (${t.days} av 3 døgn)</small></div>`
              : `<div><span>Trinn nå</span><b>${esc(t.label)}</b><small>${fmt(t.cost, 0, "kr")}/mnd</small></div>`
        }
        <div><span>Snitt topp 3</span><b>${fmt(t.average, 2, "kWh")}</b></div>
        <div><span>Til neste trinn</span><b>${t.to_next !== null ? fmt(t.to_next, 2, "kWh") : "–"}</b><small>${diff !== null ? `+${fmt(diff, 0, "kr")}/mnd` : ""}</small></div>
        <div><span>Timen tåler</span><b>${fmt(t.hour_allows, 2, "kWh")}</b><small>estimat ${fmt(est, 2, "kWh")}${t.target_label ? ` · mål ${esc(t.target_label)}` : ""}</small></div>
      </div>
      <p class="muted small top-gap">${esc(t.reason)}</p>
    </section>`;
  }

  _cardNorges(e) {
    const c = e.cost;
    if (!c) return "";
    const kr = (v) => fmt(v, 0, "kr");
    const signed = (v) => `<b class="${v >= 0 ? "pos" : "neg"}">${v >= 0 ? "" : "−"}${kr(Math.abs(v))}</b>`;
    const col = (title, b) => {
      if (!b) return `<div class="cost-col"><span>${title}</span><b>–</b><small>ingen data ennå</small></div>`;
      if (b.saved === null || b.saved === undefined)
        return `<div class="cost-col"><span>${title}</span><b>–</b><small>${fmt(b.kwh, 0, "kWh")} · Norgespris ${kr(b.norges)}</small></div>`;
      const raw = b.raw !== null && b.raw !== undefined;
      const rows = [
        ["Norgespris", `<b>${kr(b.norges)}</b>`],
        ["Spot med strømstøtte", `<b>${kr(b.spot)}</b>`],
        ["Spot uten støtte", raw ? `<b>${kr(b.raw)}</b>` : "<b>–</b>"],
        ["Strømstøtten", raw ? `<b>${kr(b.support)}</b>` : "<b>–</b>"],
        ["Spart mot spot med støtte", signed(b.saved)],
        ["Spart mot spot uten støtte", raw ? signed(b.saved_raw) : "<b>–</b>"],
      ]
        .map(([l, v]) => `<div><span>${l}</span>${v}</div>`)
        .join("");
      const note = !raw
        ? "uten støtte telles fra versjon 3.24"
        : b.raw_partial
          ? `uten støtte gjelder ${fmt(b.raw_kwh, 0, "kWh")} av ${fmt(b.kwh, 0, "kWh")} (telles fra 3.24)`
          : "";
      return `<div class="cost-col"><span>${title}</span><b class="${b.saved >= 0 ? "pos" : "neg"}">${b.saved >= 0 ? "spart " : "tapt "}${kr(Math.abs(b.saved))}</b><small>${fmt(b.kwh, 0, "kWh")} · mot spot med strømstøtte</small>
        <div class="cc-rows">${rows}</div>${note ? `<small>${esc(note)}</small>` : ""}</div>`;
    };
    let spotLine = "Spotprisen er ikke tilgjengelig";
    const ps = c.prices?.spot?.total;
    const pr = c.prices?.spot_raw?.total;
    const pn = c.prices?.norgespris?.total;
    if (ps !== undefined && ps !== null && pn !== undefined && pn !== null) {
      const d = Math.abs(ps - pn) * 100;
      const sup = pr !== undefined && pr !== null ? (pr - ps) * 100 : null;
      spotLine = `Nå, alt inkludert: Norgespris ${fmt(pn, 2)} kr/kWh, spot med støtte ${fmt(ps, 2)}${pr !== undefined && pr !== null ? `, spot uten støtte ${fmt(pr, 2)}` : ""} kr/kWh. ${ps > pn ? `Norgespris sparer ${fmt(d, 0)} øre/kWh` : `Norgespris er ${fmt(d, 0)} øre/kWh dyrere`}${sup !== null ? (sup > 0.05 ? `, strømstøtten er ${fmt(sup, 0)} øre/kWh nå` : ", ingen strømstøtte nå (spot under terskelen)") : ""}`;
    }
    const capLeft = c.month && c.cap > 0 ? c.cap - c.month.kwh : null;
    return `<section class="card wide">
      <header><ha-icon icon="mdi:cash-multiple"></ha-icon><h2>Norgespris, spot og strømstøtte</h2><span class="muted">hele prisen per kWh, alt inkludert</span>${this._infoTip("Norgespris er det du betaler (opp til taket). Spot med strømstøtte er hva samme forbruk hadde kostet med spotpris, der staten dekker en andel av spotprisen over terskelen (⚙ → Staten). Spot uten støtte er ren spotpris. Strømstøtten er forskjellen mellom de to. Alt med nettleie, avgifter og mva, regnet hvert minutt.")}</header>
      <p class="muted small">${esc(spotLine)}${capLeft !== null ? ` · ${fmt(Math.max(0, capLeft), 0, "kWh")} igjen av taket denne måneden` : ""}</p>
      <div class="cost-cols">${col(`I dag <small class="muted">så langt, kl. ${clock(new Date())}</small>`, c.today)}${col("Denne måneden", c.month)}${col("Forrige måned", c.last_month)}</div>
    </section>`;
  }

  // Felles ramme for søylegrafer: y-akse med enheter, bredde fra målingen, plass per søyle
  _barFrame(key, count, maxVal, opts = {}) {
    const w = this._chartW(key);
    const height = opts.height || 220;
    const top = 18;
    const bottom = 26;
    const scale = niceTicks(0, Math.max(maxVal, 1e-9) * 1.04, height < 170 ? 3 : 4);
    const label = axisFormat(opts.unit, scale.ticks);
    const left = Math.max(30, Math.max(...scale.ticks.map((v) => textWidth(label(v)))) + 12);
    const right = opts.right ?? 12;
    const step = (w - left - right) / Math.max(count, 1);
    const yMax = scale.max;
    const y = (v) => top + (1 - Math.min(v, yMax * 1.2) / yMax) * (height - top - bottom);
    const grid = scale.ticks
      .map((v) => `<line x1="${left}" x2="${w - right}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}" class="gridline${v === 0 ? " base" : ""}"/><text x="${left - 8}" y="${(y(v) + 4).toFixed(1)}" class="axis" text-anchor="end">${esc(label(v))}</text>`)
      .join("");
    // Hver n-te etikett på x-aksen, så de ikke kolliderer
    const every = (minGap) => Math.max(1, Math.ceil(minGap / step));
    return { w, height, top, bottom, left, right, step, y, yMax, grid, every, label };
  }

  // Tall over søylen, når det er plass (eller den er viktig)
  _barValue(f, i, v, digits = 1, cls = "") {
    const cx = f.left + (i + 0.5) * f.step;
    return `<text x="${cx.toFixed(1)}" y="${(f.y(v) - 5).toFixed(1)}" class="bar-val ${cls}" text-anchor="middle">${fmt(v, digits)}</text>`;
  }

  // Hva hver dag kostet: Norgespris (blå) mot samme forbruk med spot (grått omriss)
  _savedChart(c) {
    const now = new Date();
    const last = this._costMonth === "last";
    const ref = new Date(now.getFullYear(), now.getMonth() - (last ? 1 : 0), 1);
    const days = new Date(ref.getFullYear(), ref.getMonth() + 1, 0).getDate();
    const monthName = ref.toLocaleDateString("nb-NO", { month: "long" });
    const raw = this._savedMode === "raw";
    const field = raw ? "saved_raw" : "saved";
    const source = (last ? c.last_days : c.days) || {};
    const values = {};
    for (const [d, v] of Object.entries(source)) if (v && v[field] !== null && v[field] !== undefined && v.norges !== null) values[Number(d.slice(8, 10))] = { ...v, saved: v[field], ref: v.norges + v[field] };
    const seg = (action, items, cur) => `<div class="seg-btns">${items.map(([v, label]) => `<button class="${v === cur ? "active" : ""}" data-action="${action}" data-value="${v}">${label}</button>`).join("")}</div>`;
    const controls = `<div class="dc-controls"><span class="muted small">Sammenlign med</span>${seg("saved-mode", [["spot", "spot med strømstøtte"], ["raw", "spot uten støtte"]], raw ? "raw" : "spot")}<span class="spacer"></span>${seg("cost-month", [["this", "Denne måneden"], ["last", "Forrige"]], last ? "last" : "this")}</div>`;
    const head = (extra = "") => `<header><ha-icon icon="mdi:calendar-month-outline"></ha-icon><h2>Hva hver dag kostet</h2><span class="muted">${monthName}${extra}</span>${this._infoTip("Blå søyle: det du betalte med Norgespris den dagen, alt inkludert. Grått omriss: hva det samme forbruket hadde kostet med spotpris. Grønn del: sparte kroner. Rød del: dager Norgespris var dyrere. Den stiplede linjen er spart så langt i måneden (skala til høyre). Trykk på en dag for detaljer.")}</header>`;
    if (!Object.keys(values).length)
      return `<section class="card">${head()}${controls}<div class="nodata">${raw ? "Spot uten støtte telles fra versjon 3.24, så søylene kommer fra og med i dag." : "Søylene kommer når et døgn er målt."}</div></section>`;
    let run = 0;
    const cum = {};
    for (let d = 1; d <= days; d++) if (values[d]) cum[d] = run += values[d].saved;
    const cumVals = Object.values(cum);
    const cScale = niceTicks(Math.min(0, ...cumVals), Math.max(1, ...cumVals) * 1.08, 4);
    const cLabel = axisFormat("kr", cScale.ticks);
    const right = Math.max(...cScale.ticks.map((v) => textWidth(cLabel(v)))) + 14;
    const f = this._barFrame("saved", days, Math.max(1, ...Object.values(values).map((v) => Math.max(v.norges, v.ref))), { unit: "kr", height: 230, right });
    const yc = (v) => f.top + ((cScale.max - v) / (cScale.max - cScale.min || 1)) * (f.height - f.top - f.bottom);
    let svg = f.grid;
    for (const v of cScale.ticks) svg += `<text x="${f.w - f.right + 8}" y="${(yc(v) + 4).toFixed(1)}" class="axis cum">${esc(cLabel(v))}</text>`;
    const bars = [];
    const pts = [];
    const every = f.every(26);
    for (let d = 1; d <= days; d++) {
      const v = values[d];
      const x0 = f.left + (d - 1) * f.step;
      const bw = Math.max(2, f.step * 0.66);
      const bx = x0 + (f.step - bw) / 2;
      const label = `${d}. ${monthName}`;
      if (!v) {
        bars.push({ label, value: null, unit: "kr", html: `<div class="muted">ingen data</div>` });
      } else {
        const lo = Math.min(v.norges, v.ref);
        const hi = Math.max(v.norges, v.ref);
        const y0 = f.y(0);
        svg += `<rect x="${bx.toFixed(1)}" y="${f.y(v.norges).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, y0 - f.y(v.norges)).toFixed(1)}" rx="2" class="dc-paid"/>`;
        if (hi - lo > 0) svg += `<rect x="${bx.toFixed(1)}" y="${f.y(hi).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, f.y(lo) - f.y(hi)).toFixed(1)}" rx="2" class="${v.saved >= 0 ? "dc-saved" : "dc-lost"}"/>`;
        svg += `<rect x="${bx.toFixed(1)}" y="${f.y(v.ref).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, y0 - f.y(v.ref)).toFixed(1)}" rx="2" class="dc-ref"/>`;
        pts.push([x0 + f.step / 2, yc(cum[d])]);
        const row = (l, val, cls = "") => `<div class="dc-tip"><span>${l}</span><b class="${cls}">${val}</b></div>`;
        bars.push({
          label,
          html: [
            row("Forbruk", fmt(v.kwh, 1, "kWh")),
            row("Norgespris", fmt(v.norges, 0, "kr")),
            row(raw ? "Spot uten støtte" : "Spot med støtte", fmt(v.ref, 0, "kr")),
            row(v.saved >= 0 ? "Spart" : "Dyrere", fmt(Math.abs(v.saved), 0, "kr"), v.saved >= 0 ? "pos" : "neg"),
            row("Spart så langt", fmt(cum[d], 0, "kr")),
          ].join(""),
        });
      }
      if (d === 1 || (d - 1) % every === 0) svg += `<text x="${(x0 + f.step / 2).toFixed(1)}" y="${f.height - 7}" class="axis" text-anchor="middle">${d}</text>`;
    }
    if (pts.length > 1) svg += `<polyline points="${pts.map(([a, b]) => `${a.toFixed(1)},${b.toFixed(1)}`).join(" ")}" class="dc-cum"/>`;
    if (pts.length) {
      const [lx, ly] = pts[pts.length - 1];
      svg += `<circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.5" class="dc-cum-dot"/>`;
    }
    this._charts.saved = { kind: "bar", bars, step: f.step, left: f.left, right: f.right, w: f.w };
    const total = run;
    return `<section class="card">${head(` · spart så langt <b class="${total >= 0 ? "pos" : "neg"}">${total >= 0 ? "" : "−"}${fmt(Math.abs(total), 0, "kr")}</b>`)}${controls}<div class="chart" data-chart="saved" data-cw="saved" data-w="${f.w}"><svg viewBox="0 0 ${f.w} ${f.height}" width="${f.w}" height="${f.height}" role="img" aria-label="Hva hver dag kostet">${svg}<line class="cursor" x1="0" x2="0" y1="0" y2="0"/></svg><div class="tip"></div>
      <div class="legend"><span><i class="dc-sw-paid"></i>Betalt med Norgespris</span><span><i class="dc-sw-ref"></i>Med ${raw ? "spot uten støtte" : "spot med støtte"}</span><span><i class="sw-pos"></i>Spart</span><span><i class="sw-neg"></i>Dyrere</span><span><i class="dc-sw-cum"></i>Spart så langt (høyre akse)</span></div></div></section>`;
  }

  _cardHourUse(e) {
    const t = e.tariff;
    if (!t || !t.hours) return "";
    const pad = (n) => String(n).padStart(2, "0");
    const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    const now = new Date();
    const yest = new Date(now);
    yest.setDate(now.getDate() - 1);
    const which = this._hourDay === "yesterday" ? "yesterday" : "today";
    const day = which === "today" ? iso(now) : iso(yest);
    const log = t.hours[day] || {};
    const est = which === "today" ? this._val(e.entities.hour_projected) : null;
    const nowHour = now.getHours();
    const values = [];
    for (let h = 0; h < 24; h++) {
      const item = log[pad(h)];
      if (item) values.push({ h, v: item[0], measured: item[1], live: false });
      else if (which === "today" && h === nowHour && est !== null) values.push({ h, v: est, measured: false, live: true });
      else values.push({ h, v: null });
    }
    let showFc = !this._fcOff;
    try {
      showFc = localStorage.getItem("es-hour-forecast") !== "off";
    } catch (err) {
      /* ingen lagring */
    }
    const fcHours = which === "today" && showFc ? e.forecast?.day?.hours || {} : {};
    const done = values.filter((x) => x.v !== null && !x.live);
    const peak = done.length ? Math.max(...done.map((x) => x.v)) : null;
    const allow = which === "today" ? t.hour_allows : null;
    const tiers = (e.tiers || []).slice();
    const maxVal = Math.max(1, ...values.map((x) => x.v || 0), ...Object.values(fcHours), allow || 0);
    const f = this._barFrame("hourUse", 24, maxVal * 1.06, { unit: "kWh", height: 240 });
    const showAll = f.step >= 30;
    const every = f.every(28);
    let svg = f.grid;
    // Trinngrensene som stiplede linjer med navn til høyre
    for (const v of tiers.filter((v) => v <= f.yMax)) svg += `<line x1="${f.left}" x2="${f.w - f.right}" y1="${f.y(v).toFixed(1)}" y2="${f.y(v).toFixed(1)}" class="tierline"/>${f.w >= 560 ? `<text x="${f.w - f.right - 4}" y="${(f.y(v) - 4).toFixed(1)}" class="axis tier-label" text-anchor="end">trinn ${fmt(v, 0)} kWh</text>` : ""}`;
    const bars = values.map((x) => {
      const xPos = f.left + x.h * f.step;
      const isPeak = !x.live && x.v !== null && x.v === peak;
      const bw = Math.max(2, f.step * 0.7);
      if (x.v !== null) {
        const cls = x.live ? `dbar live${allow && x.v > allow ? " over" : ""}` : allow && x.v > allow ? "dbar over" : isPeak ? "dbar top" : "dbar";
        svg += `<rect x="${(xPos + (f.step - bw) / 2).toFixed(1)}" y="${f.y(x.v).toFixed(1)}" width="${bw.toFixed(1)}" height="${(f.y(0) - f.y(x.v)).toFixed(1)}" rx="2" class="${cls}"/>`;
        if (showAll || isPeak || x.live) svg += this._barValue(f, x.h, x.v, 1, isPeak ? "strong" : "");
      }
      const fv = x.v === null ? fcHours[pad(x.h)] : undefined;
      if (fv !== undefined) {
        svg += `<rect x="${(xPos + (f.step - bw) / 2).toFixed(1)}" y="${f.y(fv).toFixed(1)}" width="${bw.toFixed(1)}" height="${(f.y(0) - f.y(fv)).toFixed(1)}" rx="2" class="dbar fc${allow && fv > allow ? " over" : ""}"/>`;
      }
      if (x.h % every === 0) svg += `<text x="${(xPos + f.step / 2).toFixed(1)}" y="${f.height - 7}" class="axis" text-anchor="middle">${pad(x.h)}</text>`;
      if (fv !== undefined) return { label: `kl. ${pad(x.h)}–${pad((x.h + 1) % 24)}`, value: fv, note: "prognose" };
      const note = x.v === null ? "" : x.live ? "pågår, estimat" : [isPeak ? "døgnets topp" : "", e.meter ? (x.measured ? "målt av måleren" : "estimert") : ""].filter(Boolean).join(" · ");
      return { label: `kl. ${pad(x.h)}–${pad((x.h + 1) % 24)}`, value: x.v, note };
    });
    if (allow) svg += `<line x1="${f.left}" x2="${f.w - f.right}" y1="${f.y(allow).toFixed(1)}" y2="${f.y(allow).toFixed(1)}" class="limitline"/><text x="${f.w - f.right - 4}" y="${(f.y(allow) + 15).toFixed(1)}" class="axis limit-label" text-anchor="end">timen tåler ${fmt(allow, 1, "kWh")}</text>`;
    this._charts.hourUse = { kind: "bar", bars, step: f.step, left: f.left, right: f.right, w: f.w };
    const fcBtn = which === "today" && e.forecast?.day?.peak ? `<button class="chip-btn ${showFc ? "active" : ""}" data-action="hour-forecast" title="Vis eller skjul prognosen for resten av dagen">Prognose</button>` : "";
    const seg = `<div class="seg-btns">${[["today", "I dag"], ["yesterday", "I går"]]
      .map(([v, label]) => `<button class="${v === which ? "active" : ""}" data-action="hour-day" data-value="${v}">${label}</button>`)
      .join("")}</div>`;
    const total = done.reduce((s, x) => s + x.v, 0);
    const facts = [
      peak !== null ? `<span>Døgnets topp <b>${fmt(peak, 2, "kWh")}</b></span>` : "",
      done.length ? `<span>Totalt <b>${fmt(total, 1, "kWh")}</b></span>` : "",
      which === "today" && showFc && e.forecast?.day?.peak ? `<span>Forventet topp <b>${fmt(e.forecast.day.peak, 1, "kWh")}</b> kl. ${pad(e.forecast.day.peak_hour)}</span>` : "",
    ].filter(Boolean).join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:chart-bar"></ha-icon><h2>Timeforbruk</h2>${this._infoTip("Bare døgnets høyeste time teller i kapasitetsleddet. Snittet av de tre høyeste døgnene i måneden gir trinnet. Den røde streken er hva denne timen tåler før snittet går opp et trinn.")}<span class="spacer"></span>${fcBtn}${seg}</header>
      ${facts ? `<div class="facts">${facts}</div>` : ""}
      ${
        done.length || est !== null
          ? `<div class="chart" data-chart="hourUse" data-cw="hourUse" data-w="${f.w}"><svg viewBox="0 0 ${f.w} ${f.height}" width="${f.w}" height="${f.height}" role="img" aria-label="Timeforbruk">${svg}<line class="cursor" x1="0" x2="0" y1="0" y2="0"/></svg><div class="tip"></div>
            <div class="legend"><span><i class="sw-top"></i>Døgnets topp (teller)</span><span><i class="sw-bar"></i>Andre timer</span><span><i class="sw-live"></i>Timen nå</span>${Object.keys(fcHours).length ? `<span><i class="sw-fc"></i>Prognose</span>` : ""}${allow ? `<span><i class="sw-over"></i>Over det timen tåler</span>` : ""}<span><i class="sw-tier"></i>Trinngrenser</span></div></div>`
          : `<div class="nodata">Ingen hele timer ${which === "today" ? "i dag" : "i går"} ennå</div>`
      }
    </section>`;
  }

  _cardMonth(e) {
    if (!e.tariff) return "";
    const peaks = Object.entries(e.daily_peaks || {});
    const now = new Date();
    const days = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();
    const month = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
    const values = {};
    for (const [d, v] of peaks) if (d.startsWith(month)) values[Number(d.slice(8, 10))] = v;
    const sorted = Object.values(values).sort((a, b) => b - a);
    const third = sorted.length >= 3 ? sorted[2] : sorted[sorted.length - 1];
    const topSet = new Set();
    Object.entries(values)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .forEach(([d]) => topSet.add(Number(d)));
    const tiers = (e.tiers || []).slice();
    const maxVal = Math.max(1, ...Object.values(values), e.tariff.average);
    const nextTier = tiers.find((t) => t > e.tariff.average);
    const f = this._barFrame("month", days, Math.max(maxVal, nextTier || 0) * 1.04, { unit: "kWh", height: 240 });
    const showAll = f.step >= 30;
    const every = f.every(24);
    const bars = [];
    let svg = f.grid;
    for (const t of tiers.filter((t) => t <= f.yMax)) svg += `<line x1="${f.left}" x2="${f.w - f.right}" y1="${f.y(t).toFixed(1)}" y2="${f.y(t).toFixed(1)}" class="tierline"/>${f.w >= 560 ? `<text x="${f.w - f.right - 4}" y="${(f.y(t) - 4).toFixed(1)}" class="axis tier-label" text-anchor="end">trinn ${fmt(t, 0)} kWh</text>` : ""}`;
    for (let d = 1; d <= days; d++) {
      const v = values[d];
      const xPos = f.left + (d - 1) * f.step;
      const bw = Math.max(2, f.step * 0.7);
      const iso = `${month}-${String(d).padStart(2, "0")}`;
      const h = (e.peak_hours || {})[iso];
      const at = h === undefined || h === null ? "" : `kl. ${String(h).padStart(2, "0")}–${String((h + 1) % 24).padStart(2, "0")}`;
      const measured = v === undefined || !e.meter ? "" : (e.peak_measured || {})[iso] ? "målt av måleren" : "estimert";
      const note = [at, measured].filter(Boolean).join(", ");
      bars.push({ label: `${d}. ${now.toLocaleDateString("nb-NO", { month: "long" })}`, value: v ?? null, top: topSet.has(d), note });
      if (v !== undefined) {
        svg += `<rect x="${(xPos + (f.step - bw) / 2).toFixed(1)}" y="${f.y(v).toFixed(1)}" width="${bw.toFixed(1)}" height="${(f.y(0) - f.y(v)).toFixed(1)}" rx="2" class="dbar ${topSet.has(d) ? "top" : ""}"/>`;
        if (showAll || topSet.has(d)) svg += this._barValue(f, d - 1, v, 1, topSet.has(d) ? "strong" : "");
      }
      if (d === 1 || (d - 1) % every === 0) svg += `<text x="${(xPos + f.step / 2).toFixed(1)}" y="${f.height - 7}" class="axis" text-anchor="middle">${d}</text>`;
    }
    svg += `<line x1="${f.left}" x2="${f.w - f.right}" y1="${f.y(e.tariff.average).toFixed(1)}" y2="${f.y(e.tariff.average).toFixed(1)}" class="avgline"/><text x="${f.w - f.right - 4}" y="${(f.y(e.tariff.average) + 15).toFixed(1)}" class="axis limit-label" text-anchor="end">snitt topp 3: ${fmt(e.tariff.average, 2, "kWh")}</text>`;
    this._charts.month = { kind: "bar", bars, step: f.step, left: f.left, right: f.right, w: f.w };
    const facts = [
      `<span>Snitt topp 3 <b>${fmt(e.tariff.average, 2, "kWh")}</b></span>`,
      `<span>Trinn <b>${esc(e.tariff.label)}</b> · ${fmt(e.tariff.cost, 0, "kr")}/mnd</span>`,
      e.tariff.to_next !== null ? `<span>Til neste trinn <b>${fmt(e.tariff.to_next, 2, "kWh")}</b></span>` : "",
      third !== undefined ? `<span>Tredje høyeste døgn <b>${fmt(third, 2, "kWh")}</b></span>` : "",
    ].filter(Boolean).join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:calendar-month-outline"></ha-icon><h2>Høyeste time per døgn</h2><span class="muted">${now.toLocaleDateString("nb-NO", { month: "long" })}</span>${this._infoTip("Hver søyle er døgnets høyeste time. De tre høyeste døgnene (mørke søyler) avgjør trinnet i kapasitetsleddet: snittet av dem, den røde streken, sammenlignes med trinngrensene.")}</header>
      <div class="facts">${facts}</div>
      ${
        Object.keys(values).length
          ? `<div class="chart" data-chart="month" data-cw="month" data-w="${f.w}"><svg viewBox="0 0 ${f.w} ${f.height}" width="${f.w}" height="${f.height}" role="img" aria-label="Døgntopper">${svg}<line class="cursor" x1="0" x2="0" y1="0" y2="0"/></svg><div class="tip"></div>
            <div class="legend"><span><i class="sw-top"></i>Topp 3 (teller)</span><span><i class="sw-bar"></i>Andre døgn</span><span><i class="sw-avg"></i>Snitt topp 3</span><span><i class="sw-tier"></i>Trinngrenser</span></div></div>`
          : `<div class="nodata">Ingen hele timer målt denne måneden ennå</div>`
      }
      ${this._lastMonth(e)}
    </section>`;
  }

  _lastMonth(e) {
    const m = e.last_month;
    if (!m) return "";
    const [year, month] = m.month.split("-").map(Number);
    const name = new Date(year, month - 1, 1).toLocaleDateString("nb-NO", { month: "long", year: "numeric" });
    const top = (m.top_days || []).map((d) => `${Number(d.date.slice(8, 10))}.${d.hour !== null && d.hour !== undefined ? ` kl. ${String(d.hour).padStart(2, "0")}` : ""}: ${fmt(d.kwh, 2, "kWh")}`).join(" · ");
    return `<div class="last-month"><b>Forrige måned (${esc(name)})</b><span>snitt ${fmt(m.average, 2, "kWh")} · ${esc(m.tier)} · ${fmt(m.cost, 0, "kr")}</span><span class="muted">${esc(top)}</span></div>`;
  }

  // ------------------------------------------------------------------ kort: tidslinje

  _cardTimeline(e) {
    const all = e.timeline || [];
    if (!all.length) return "";
    const filters = { all: "Alle", load: "Laster", heater: "Ovner", car: "Bil", water: "Bereder", comfort: "Komfort", ...(e.ventilation ? { vent: "Ventilasjon" } : {}) };
    const filter = this._tlFilter || "all";
    const since = Date.now() - 24 * 3600 * 1000;
    const items = all.filter((i) => Date.parse(i.time) >= since && (filter === "all" || i.group === filter || (filter === "load" && i.group === "alarm")));
    const limit = this._tlMore ? 200 : 12;
    const icons = { load: "mdi:transmission-tower", alarm: "mdi:alert-octagon", heater: "mdi:radiator", car: "mdi:ev-station", water: "mdi:water-boiler", tariff: "mdi:stairs-up", comfort: "mdi:home-thermometer", vent: "mdi:fan", other: "mdi:information-outline" };
    const reasonText = (i) => {
      if (!i.reason) return "";
      const text = i.group === "water" ? WATER[i.reason] : REASONS[i.reason];
      return text ? ` · ${text.toLowerCase()}` : "";
    };
    const rows = items
      .slice(0, limit)
      .map((i) => `<li class="tl g-${esc(i.group)}"><time>${clock(new Date(i.time))}</time><ha-icon icon="${icons[i.group] || icons.other}"></ha-icon><span>${esc(i.text)}${esc(reasonText(i))}</span></li>`)
      .join("");
    const chips = Object.entries(filters)
      .map(([k, v]) => `<button class="${k === filter ? "on" : ""}" data-action="tl-filter" data-value="${k}">${v}</button>`)
      .join("");
    return `<section class="card tl-card">
      <header><ha-icon icon="mdi:timeline-clock-outline"></ha-icon><h2>Siste døgn</h2><span class="muted">${items.length} hendelser</span><span class="spacer"></span><div class="segmented small">${chips}</div></header>
      ${rows ? `<ul class="tl-list">${rows}</ul>` : `<div class="nodata">Ingen hendelser her siste døgn</div>`}
      ${items.length > limit ? `<button class="text-btn" data-action="tl-more">Vis alle ${items.length}</button>` : ""}
    </section>`;
  }

  _cardCooking(e) {
    const c = e.cooking;
    if (!c || !c.month.count) return "";
    const dur = (m) => (m >= 60 ? `${Math.floor(m / 60)} t ${String(m % 60).padStart(2, "0")} min` : `${m} min`);
    const m = c.month;
    const names = { charger: "bil", water: "bereder", heaters: "ovner" };
    const rows = c.sessions
      .map((s) => {
        const d = new Date(s.start);
        const held = Object.keys(names).filter((k) => s[`${k}_s`] > 0).map((k) => names[k]);
        return `<li>${d.toLocaleDateString("nb-NO", { weekday: "short", day: "numeric", month: "short" })} ${clock(d)} · ${dur(Math.round(s.seconds / 60))}${s.automatic ? " · startet av komfyren" : ""} · ${held.length ? `${held.join(", ")} ventet` : "ingenting ventet"}</li>`;
      })
      .join("");
    const held = Object.keys(names)
      .filter((k) => m[`${k}_minutes`] > 0)
      .map((k) => `<div><span>${names[k][0].toUpperCase()}${names[k].slice(1)} ventet</span><b>${dur(m[`${k}_minutes`])}</b></div>`)
      .join("");
    return `<section class="card">
      <header><ha-icon icon="mdi:stove"></ha-icon><h2>Lager mat</h2><span class="muted">siste 30 dager</span></header>
      <div class="stats">
        <div><span>Brukt</span><b>${m.count} ${m.count === 1 ? "gang" : "ganger"}</b><small>denne uka ${c.week.count}</small></div>
        <div><span>Til sammen</span><b>${dur(m.minutes)}</b><small>snitt ${dur(m.average_minutes)}</small></div>
        <div><span>Noe måtte vike</span><b>${m.needed} av ${m.count}</b></div>
        ${m.automatic ? `<div><span>Startet av komfyren</span><b>${m.automatic}</b></div>` : ""}
        ${held}
        ${m.stove_kwh !== null ? `<div><span>Komfyren brukte</span><b>${fmt(m.stove_kwh, 1, "kWh")}</b></div>` : ""}
      </div>
      <details class="fuse-over"><summary>Siste ${c.sessions.length === 1 ? "gang" : `${c.sessions.length} ganger`}</summary><ul>${rows}</ul></details>
    </section>`;
  }

  _cardWeek(e) {
    const s = e.stats;
    if (!s) return "";
    const c = s.current || {};
    const names = Object.fromEntries(e.heaters.map((h) => [h.entity_id, h.name]));
    const struggle = Object.entries(c.struggle_hours || {})
      .sort((a, b) => b[1] - a[1])
      .slice(0, 4)
      .map(([id, h]) => `<li class="${h >= 3 ? "bad" : ""}">${esc(names[id] || id)} <b>${fmt(h, 1, "t")}</b></li>`)
      .join("");
    const prev = s.previous;
    return `<section class="card">
      <header><ha-icon icon="mdi:chart-box-outline"></ha-icon><h2>Uke ${esc((s.week || "").split("W")[1] || "")}</h2></header>
      <div class="stats">
        <div><span>Høyeste time</span><b>${fmt(c.peak_hour_kwh, 2, "kWh")}</b>${prev ? `<small>forrige uke ${fmt(prev.peak_hour_kwh, 2)}</small>` : ""}</div>
        <div><span>Utkoblinger</span><b>${fmt(c.sheds, 0)}</b>${prev ? `<small>forrige ${fmt(prev.sheds, 0)}</small>` : ""}</div>
        <div><span>Nødstopp</span><b>${fmt(c.emergencies, 0)}</b></div>
        <div><span>Bil</span><b>${fmt(c.car_kwh, 1, "kWh")}</b></div>
        ${e.water ? `<div><span>Bereder</span><b>${fmt(c.water_hours, 1, "t")}</b></div>` : ""}
        <div><span>Nye trinn</span><b>${fmt(c.tier_changes, 0)}</b></div>
      </div>
      ${struggle ? `<h3>Varmer for fullt uten å nå settpunktet</h3><ul class="struggle">${struggle}</ul>` : ""}

    </section>`;
  }
}

// ------------------------------------------------------------------ hjelpere

// Gjør «from» lik «to» uten å bytte ut noder som er like
function morph(from, to) {
  const old = Array.from(from.childNodes);
  const neu = Array.from(to.childNodes);
  neu.forEach((n, i) => {
    const o = old[i];
    if (!o) {
      from.appendChild(n);
    } else if (o.nodeType !== n.nodeType || o.nodeName !== n.nodeName) {
      from.replaceChild(n, o);
    } else if (o.nodeType === 1) {
      morphElement(o, n);
    } else if (o.nodeValue !== n.nodeValue) {
      o.nodeValue = n.nodeValue;
    }
  });
  for (let i = neu.length; i < old.length; i++) old[i].remove();
}

function morphElement(o, n) {
  const custom = o.tagName.includes("-");
  // Egne elementer (ha-icon o.l.) styrer sine egne attributter og innhold
  if (!custom) for (const { name } of Array.from(o.attributes)) if (!n.hasAttribute(name)) o.removeAttribute(name);
  for (const { name, value } of Array.from(n.attributes)) if (o.getAttribute(name) !== value) o.setAttribute(name, value);
  if (custom) return;
  const focused = o.getRootNode().activeElement === o;
  if (o.tagName === "INPUT") {
    const value = n.getAttribute("value") ?? "";
    if (!focused && o.value !== value) o.value = value;
    return;
  }
  let selected = null;
  if (o.tagName === "SELECT") {
    const opt = Array.from(n.children).find((c) => c.hasAttribute("selected")) || n.children[0];
    selected = opt ? opt.getAttribute("value") ?? opt.textContent : null;
  }
  morph(o, n);
  if (selected !== null && !focused && o.value !== selected) o.value = selected;
}

function meter(share, tone, peak = null, peakTitle = "") {
  const pct = Math.max(0, Math.min(share, 1.2)) / 1.2;
  const peakPct = peak === null || !Number.isFinite(peak) ? null : Math.max(0, Math.min(peak, 1.2)) / 1.2;
  const markPct = 1 / 1.2;
  // Toppen har vært over grensen: rødt felt fra grensen til toppen
  const over =
    peakPct !== null && peakPct > markPct
      ? `<span class="over" style="left:${(markPct * 100).toFixed(2)}%;width:${((peakPct - markPct) * 100).toFixed(2)}%"></span>`
      : "";
  return `<div class="meter ${tone}">${over}<div style="width:${(pct * 100).toFixed(1)}%"></div><span class="mark" style="left:${(100 / 1.2).toFixed(2)}%"></span>${
    peakPct !== null ? `<span class="peak" style="left:calc(${(peakPct * 100).toFixed(1)}% - 1px)" title="${esc(peakTitle)}"></span>` : ""
  }</div>`;
}

function spark(values, w = 90, h = 24) {
  if (!values || values.length < 2) return values && values.length === 1 ? `<svg width="${w}" height="${h}"><circle class="spark-dot" cx="${w - 3}" cy="${h / 2}" r="2.5"/></svg>` : "";
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const pts = values.map((v, i) => `${((i / (values.length - 1)) * (w - 6) + 3).toFixed(1)},${(h - 3 - ((v - lo) / span) * (h - 6)).toFixed(1)}`);
  const last = pts[pts.length - 1].split(",");
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline class="spark-line" points="${pts.join(" ")}"/><circle class="spark-dot" cx="${last[0]}" cy="${last[1]}" r="2.5"/></svg>`;
}

function niceMax(v) {
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * exp >= v) return m * exp;
  return 10 * exp;
}

// Pene trinn for y-aksen (0, 2, 4, 6 …) med omtrent «count» intervaller.
// Prøver ett intervall mer og mindre og tar den som gir minst tom plass over toppen.
function niceTicks(lo, hi, count = 4) {
  if (!(hi > lo)) hi = lo + 1;
  let best = null;
  for (const n of [count, count + 1, count - 1].filter((x) => x >= 2)) {
    const raw = (hi - lo) / n;
    const exp = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * exp).find((x) => x >= raw * 0.999) || 10 * exp;
    const start = Math.floor(lo / step + 1e-9) * step;
    const k = Math.max(1, Math.ceil((hi - start) / step - 1e-9));
    const ticks = [...Array(k + 1).keys()].map((i) => Number((start + i * step).toFixed(10)));
    const top = ticks[ticks.length - 1];
    if (!best || top - start < best.max - best.min - 1e-9) best = { min: start, max: top, ticks, step };
  }
  return best;
}

// Tekst på y-aksen med enhet: «4 kW», «21°», «16 A»
function axisFormat(unit, ticks = []) {
  const n = (v, d = 1) => v.toLocaleString("nb-NO", { maximumFractionDigits: d });
  const top = Math.max(...ticks.map(Math.abs), 0);
  if (unit === "W") return (v) => (v === 0 ? "0" : top >= 1000 ? `${n(v / 1000, 1)} kW` : `${n(v, 0)} W`);
  if (unit === "°" || unit === "°C") return (v) => `${n(v, 1)}°`;
  if (unit === "A" || unit === "kr" || unit === "kWh") return (v) => (v === 0 ? "0" : `${n(v, unit === "kWh" ? 1 : 0)} ${unit}`);
  if (unit === "%") return (v) => `${n(v, 0)} %`;
  return (v) => n(v, 1);
}

// Omtrentlig bredde på aksetekst (12 px), for å gi y-aksen nok plass
function textWidth(s) {
  return String(s).length * 6.9;
}

// Klokkeslett på x-aksen: så mange som får plass, hele døgn markert
function timeTicks(t0, t1, width) {
  const hours = (t1 - t0) / 3600000;
  const perHour = width / hours;
  const step = [1, 2, 3, 6, 12, 24, 48].find((s) => s * perHour >= 46) || 48;
  const long = step * perHour >= 66;
  const out = [];
  const first = new Date(t0);
  first.setMinutes(0, 0, 0);
  for (let t = first.getTime() + 3600000; t < t1 - 1000; t += 3600000) {
    const d = new Date(t);
    const h = d.getHours();
    if (step >= 24) {
      if (h !== 0 || (Math.round((t - first.getTime()) / 86400000) % (step / 24)) !== 0) continue;
      const day = d.toLocaleDateString("nb-NO", { weekday: "short" });
      out.push({ t, text: long ? `${day} ${d.getDate()}.` : day, major: true });
      continue;
    }
    if (h % step !== 0) continue;
    // Ved midnatt: ukedag i stedet for 00, når grafen går over flere døgn
    if (h === 0 && hours > 12) out.push({ t, text: d.toLocaleDateString("nb-NO", { weekday: "short" }), major: true });
    else out.push({ t, text: long ? `${String(h).padStart(2, "0")}:00` : String(h).padStart(2, "0"), major: false });
  }
  // Ikke etiketter helt i kanten
  return out.filter((x) => (x.t - t0) * (width / (t1 - t0)) > 12 && (t1 - x.t) * (width / (t1 - t0)) > 16);
}

// Verdien på hvert tidspunkt i «times» (sortert), fra en trappeserie
function sampleAt(points, times) {
  const out = [];
  let i = 0;
  let value = null;
  for (const t of times) {
    while (i < points.length && points[i][0] <= t) {
      value = points[i][1];
      i++;
    }
    out.push(value);
  }
  return out;
}

function axisLabel(v) {
  if (v >= 1000) return `${(v / 1000).toLocaleString("nb-NO", { maximumFractionDigits: 1 })}k`;
  return v.toLocaleString("nb-NO", { maximumFractionDigits: 1 });
}

function valueAt(points, t) {
  let value = null;
  for (const [pt, v] of points) {
    if (pt > t) break;
    value = v;
  }
  return value;
}

/* Gjennomsnitt per tidsbøtte (tidsvektet, siden verdien gjelder til neste endring). */
function bucket(points, t0, t1, count) {
  if (points.length <= count) return points;
  const size = (t1 - t0) / count;
  const out = [];
  let i = 0;
  let current = points[0][1];
  for (let b = 0; b < count; b++) {
    const start = t0 + b * size;
    const end = start + size;
    let sum = 0;
    let covered = 0;
    let cursor = start;
    while (i < points.length && points[i][0] < end) {
      const [t, v] = points[i];
      if (t > cursor && current !== null) {
        sum += current * (t - cursor);
        covered += t - cursor;
      }
      cursor = Math.max(cursor, t);
      current = v;
      i++;
    }
    if (current !== null) {
      sum += current * (end - cursor);
      covered += end - cursor;
    }
    out.push([start, covered ? sum / covered : null]);
  }
  return out;
}

const CSS = `
.oo-track { fill: var(--es-line); opacity: .45; }
.oo-grid { stroke: var(--es-line); stroke-width: 1; }
.oo-grid.major { stroke: var(--es-muted); opacity: .5; }
.oo-share { fill: var(--primary-text-color); }
.legend i.oo-door-sw { background: var(--primary-text-color, #444); opacity: .55; height: 3px; }
.oo-door { fill: var(--primary-text-color, #444); opacity: .55; }
.oo-sep { stroke: var(--es-muted); stroke-width: 1; stroke-dasharray: 3 3; opacity: .6; }
.oo-name { font-size: 12px; fill: var(--primary-text-color); }
.oo-legend span i { width: 10px; height: 10px; border-radius: 2px; }
.cool-list { display: flex; flex-direction: column; gap: 6px; }
.cool-row { display: grid; grid-template-columns: 22px minmax(90px, 160px) minmax(80px, 1fr) 72px minmax(0, 380px); gap: 10px; align-items: center; font-size: 14px; }
.cool-rank { color: var(--es-muted); text-align: right; }
.cool-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cool-bar { height: 10px; background: var(--es-line); border-radius: 5px; overflow: hidden; }
.cool-bar > div { height: 100%; background: var(--es-house); border-radius: 5px; }
.cool-bar > div.fast { background: var(--es-warn); }
.cool-val { text-align: right; font-variant-numeric: tabular-nums; }
@media (max-width: 600px) { .cool-row { grid-template-columns: 18px 1fr auto; row-gap: 3px; } .cool-row .cool-rank { grid-row: 1; grid-column: 1; } .cool-row .cool-name { grid-row: 1; grid-column: 2; } .cool-row .cool-val { grid-row: 1; grid-column: 3; } .cool-row .cool-bar { grid-row: 2; grid-column: 2 / -1; } .cool-row .small { grid-row: 3; grid-column: 2 / -1; } }
.problem-dialog .dialog-head { gap: 8px; padding-left: 16px; }
.problem-dialog .dialog-head > ha-icon { color: var(--es-bad); }
.problem-dialog .dialog-body { padding-top: 8px; }
.problem-dialog .alarms li { padding: 4px 0; }
.pb-links { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 12px; padding-top: 8px; border-top: 1px solid var(--es-line); }
.pb-part + .pb-part { margin-top: 10px; padding-top: 10px; border-top: 1px solid color-mix(in srgb, var(--es-bad) 25%, transparent); }
.pb-head { display: flex; align-items: center; gap: 6px; margin-top: 6px; font-size: 13px; font-weight: 600; color: var(--es-muted); --mdc-icon-size: 16px; }
.chip.chip-btn2 { font: inherit; border: 0; cursor: pointer; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
.info { position: relative; display: inline-flex; align-items: center; color: var(--es-muted); cursor: help; --mdc-icon-size: 16px; margin-left: 2px; outline: none; }
.info:hover, .info:focus { color: var(--primary-color); }
.info::after { content: attr(data-tip); position: absolute; left: -8px; top: calc(100% + 6px); width: min(320px, 80vw); padding: 10px 12px; border-radius: 8px; background: var(--es-card); color: var(--primary-text-color); border: 1px solid var(--es-line); box-shadow: 0 6px 18px rgba(0,0,0,.18); font-size: 12px; font-weight: 400; line-height: 1.45; white-space: pre-line; text-align: left; z-index: 5; display: none; pointer-events: none; }
.info:hover::after, .info:focus::after { display: block; }
.info.flip::after { left: auto; right: -8px; }
@media (max-width: 600px) { .info::after { position: fixed; left: 12px; right: 12px; top: 120px; width: auto; } }
.vac-trips { list-style: none; margin: 0; padding: 0; }
.vac-trip { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 8px 0; border-bottom: 1px solid var(--es-line); }
.vac-form { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.vac-row { display: flex; gap: 8px; flex-wrap: wrap; }
.vac-in { display: flex; flex-direction: column; gap: 2px; font-size: 12px; color: var(--es-muted); flex: 1; min-width: 120px; }
.vac-in input { width: 100%; box-sizing: border-box; font: inherit; font-size: 14px; padding: 6px 8px; border: 1px solid var(--es-line); border-radius: 6px; background: var(--es-card); color: var(--primary-text-color); }
.equip { margin-bottom: 10px; }
.equip .opt { border-top: 1px solid var(--es-line); }
.equip .opts { grid-template-columns: repeat(auto-fill, minmax(min(100%, 440px), 1fr)); column-gap: 32px; }
.equip input.wide { width: 100%; box-sizing: border-box; font: inherit; font-size: 14px; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--es-line); background: var(--primary-background-color); color: var(--primary-text-color); }
.eq-heater { display: grid; grid-template-columns: minmax(120px, 1fr) 2fr 2fr; gap: 6px 20px; padding: 10px 0; border-top: 1px solid var(--es-line); align-items: start; font-size: 14px; }
.eq-heater > div { display: grid; gap: 4px; min-width: 0; }
@media (max-width: 700px) { .eq-heater { grid-template-columns: 1fr; } }
.setup-bar { position: sticky; bottom: 12px; z-index: 3; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; margin-top: 16px; padding: 12px 16px; border: 1px solid var(--primary-color); border-radius: 12px; background: var(--es-card); box-shadow: 0 4px 16px rgba(0, 0, 0, .18); font-size: 14px; }
.vac-set { display: grid; gap: 4px; padding: 10px 0; border-top: 1px solid var(--es-line); }
.card .vac-set select, .card .vac-set input { width: 100%; box-sizing: border-box; }
.vac-set select, .vac-set input { font: inherit; padding: 6px 8px; border: 1px solid var(--es-line); border-radius: 6px; background: var(--es-card); color: var(--primary-text-color); max-width: 420px; }
.use.more .use-bar > div { background: var(--es-bad); }
.vac-dev select, .vac-temp { font: inherit; font-size: 13px; padding: 3px 4px; border: 1px solid var(--es-line); border-radius: 6px; background: var(--es-card); color: var(--primary-text-color); }
.vac-temp { width: 64px; }
.vac-pumped { display: none; }
.vac-dev input[type="checkbox"] { margin: 0; width: 16px; flex: none; }
:host {
  display: block;
  min-height: 100vh;
  background: var(--primary-background-color);
  color: var(--primary-text-color);
  font-family: var(--paper-font-body1_-_font-family, var(--ha-font-family-body, system-ui, sans-serif));
  --es-house: #4f8ff7;
  --es-limit: var(--error-color, #db4437);
  --es-car: #9b6be0;
  --es-a: #2f95e8;
  --es-b: #e8743b;
  --es-water: #14a8a0;
  --es-ok: var(--success-color, #43a047);
  --es-vac: #0097a7;
  --es-warn: var(--warning-color, #f4a100);
  --es-bad: var(--error-color, #db4437);
  --es-radius: var(--ha-card-border-radius, 12px);
  --es-card: var(--card-background-color, var(--ha-card-background, #fff));
  --es-line: var(--divider-color, rgba(127,127,127,.2));
  --es-muted: var(--secondary-text-color, #727272);
}
* { box-sizing: border-box; }
.toolbar {
  position: sticky; top: 0; z-index: 2;
  display: flex; align-items: center; gap: 8px;
  height: var(--header-height, 56px); padding: 0 12px 0 4px;
  background: var(--app-header-background-color, var(--primary-background-color));
  color: var(--app-header-text-color, var(--primary-text-color));
  border-bottom: var(--app-header-border-bottom, 1px solid var(--es-line));
}
.title { font-size: 20px; font-weight: 400; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-left: 8px; }
.title .muted { color: inherit; opacity: .7; }
.picker { font: inherit; padding: 6px 8px; border-radius: 8px; border: 1px solid var(--es-line); background: var(--es-card); color: var(--primary-text-color); }
.chips { display: flex; gap: 6px; align-items: center; }
.toolbar .chip { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; padding: 3px 10px; background: color-mix(in srgb, currentColor 16%, transparent); color: inherit; }
.toolbar .chip::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: currentColor; opacity: .6; }
.toolbar .chip.ok::before { background: #66bb6a; opacity: 1; }
.toolbar .chip.warn::before { background: #ffb300; opacity: 1; }
.toolbar .chip.bad { background: color-mix(in srgb, #e53935 85%, transparent); color: #fff; }
.toolbar .chip.ok, .toolbar .chip.warn { background: color-mix(in srgb, currentColor 16%, transparent); color: inherit; }
.toolbar .chip.bad::before { background: #fff; opacity: 1; }
.content { padding: 16px; max-width: 1400px; margin: 0 auto; }
/* Hovedfanene: i toppfeltet, faste når siden rulles */
.tabs { position: sticky; top: var(--header-height, 56px); z-index: 2; display: flex; gap: 2px; padding: 0 12px; overflow-x: auto; scrollbar-width: none; background: var(--app-header-background-color, var(--primary-background-color)); border-bottom: 1px solid var(--es-line); }
.tabs::-webkit-scrollbar { display: none; }
.tab { position: relative; flex: none; display: inline-flex; align-items: center; gap: 8px; padding: 12px 14px; border: 0; background: none; color: var(--app-header-text-color, var(--primary-text-color)); opacity: .78; font: inherit; font-size: 15px; cursor: pointer; --mdc-icon-size: 20px; white-space: nowrap; }
.tab:hover { opacity: 1; background: color-mix(in srgb, currentColor 8%, transparent); }
.tab.active { opacity: 1; font-weight: 600; }
.tab.active::after { content: ""; position: absolute; left: 10px; right: 10px; bottom: 0; height: 3px; border-radius: 3px 3px 0 0; background: var(--app-header-text-color, var(--primary-color)); }
/* Underfanene: piller øverst på siden */
.subtabs { display: flex; gap: 8px; margin: 0 0 16px; overflow-x: auto; scrollbar-width: none; padding: 2px; }
.subtabs::-webkit-scrollbar { display: none; }
.subtabs button { flex: none; display: inline-flex; align-items: center; gap: 6px; font: inherit; font-size: 14px; padding: 8px 14px; border-radius: 999px; border: 1px solid var(--es-line); background: var(--es-card); color: var(--primary-text-color); cursor: pointer; --mdc-icon-size: 18px; }
.subtabs button ha-icon { color: var(--es-muted); }
.subtabs button:hover { border-color: var(--primary-color); }
.subtabs button.on { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); font-weight: 500; }
.subtabs button.on ha-icon { color: inherit; }
.seg-btns { display: inline-flex; border: 1px solid var(--es-line); border-radius: 8px; overflow: hidden; margin-left: 6px; }
.seg-btns button { border: 0; background: none; padding: 4px 10px; font: inherit; font-size: 12px; color: var(--es-muted); cursor: pointer; }
.seg-btns button.active { background: color-mix(in srgb, var(--primary-color) 18%, transparent); color: var(--primary-text-color); font-weight: 500; }
.uses { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px 24px; margin-top: 4px; }
.use-head { display: flex; align-items: baseline; gap: 8px; }
.use-head span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.use-head b { font-weight: 500; font-variant-numeric: tabular-nums; }
.use-head small { width: 36px; text-align: right; color: var(--es-muted); }
.use-bar { height: 6px; margin: 4px 0 2px; border-radius: 3px; background: var(--es-line); overflow: hidden; }
.use-bar div { height: 100%; border-radius: 3px; background: var(--es-house); }
.use.rest .use-bar div { background: color-mix(in srgb, var(--es-house) 35%, transparent); }
.use small.muted { font-size: 12px; }
.wplan { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0 4px; }
.wblock { padding: 3px 10px; border-radius: 999px; background: var(--es-line); font-size: 13px; font-variant-numeric: tabular-nums; }
.wblock.now { background: color-mix(in srgb, var(--es-ok) 25%, transparent); }
.learn-table { display: grid; gap: 0; container-type: inline-size; }
@container (max-width: 620px) {
  .learn-table .lt-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
  .learn-table .lt-row .lt-name { flex: 1 1 0; min-width: 0; }
  .learn-table .lt-row > b { flex: none; }
  .learn-table .lt-row .lt-spark { display: none; }
  .learn-table .lt-row > span:last-child { flex: 1 0 100%; }
}
.lt-row { display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(90px, auto) 96px minmax(90px, auto); gap: 10px; align-items: center; padding: 8px 0; border-bottom: 1px solid var(--es-line); }
.lt-row:last-child { border-bottom: 0; }
.lt-group + .lt-group { margin-top: 14px; }
.lt-head { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; color: var(--es-muted); padding: 4px 0; border-bottom: 1px solid var(--es-line); }
.lt-head ha-icon { --mdc-icon-size: 16px; }
.lt-name { display: flex; flex-direction: column; gap: 2px; white-space: normal !important; }
.lt-name small { font-size: 12px; }
.lt-prog { height: 3px; border-radius: 2px; background: var(--es-line); margin-top: 4px; overflow: hidden; }
.lt-prog > div { height: 100%; background: var(--primary-color); }
.chip.info { background: color-mix(in srgb, var(--primary-color) 16%, transparent); color: var(--primary-color); }
.learn-banner { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border-radius: 10px; margin-bottom: 10px; }
.learn-banner div { display: flex; flex-direction: column; gap: 2px; font-size: 14px; }
.learn-banner span { font-size: 13px; color: var(--es-muted); }
.learn-banner.first { background: color-mix(in srgb, var(--primary-color) 10%, transparent); }
.learn-banner.first ha-icon { color: var(--primary-color); }
.learn-banner.ok { background: color-mix(in srgb, var(--es-ok) 12%, transparent); }
.learn-banner.ok ha-icon { color: var(--es-ok); }
.fl-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(120px, 1fr); gap: 10px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--es-line); }
.fl-row > span { display: flex; flex-direction: column; gap: 2px; }
.fl-sub { display: flex; justify-content: space-between; gap: 8px; margin: 12px 0 4px; font-size: 13px; flex-wrap: wrap; }
.lbars.small { height: 36px; }
.lt-row > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lt-row b { font-weight: 500; font-variant-numeric: tabular-nums; text-align: right; }
.lt-row > span:last-child { text-align: right; }
.lt-spark svg { display: block; }
.spark-line { fill: none; stroke: var(--primary-color); stroke-width: 1.5; }
.spark-dot { fill: var(--primary-color); }
.lbars { display: flex; align-items: flex-end; gap: 4px; height: 130px; margin: 10px 0 4px; container-type: inline-size; }
@container (max-width: 520px) { .lbar-val.opt { display: none; } }
.lbar { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; height: 100%; min-width: 0; }
.lbar > div { width: 100%; border-radius: 3px 3px 0 0; }
.lbar small { font-size: 11px; color: var(--es-muted); margin-top: 3px; white-space: nowrap; }
.lbar .full.night, .legend .sw-full { background: var(--es-ok); }
.lbar .full.day, .lbar .full.spot, .legend .sw-day { background: color-mix(in srgb, var(--es-ok) 55%, transparent); }
.lbar .short, .legend .sw-short { background: var(--es-warn); }
.plan-now { display: flex; gap: 8px; align-items: center; margin: 12px 0 4px; padding: 8px 10px; border-radius: 8px; background: color-mix(in srgb, var(--es-car) 12%, transparent); font-size: 13px; --mdc-icon-size: 18px; }
small.block { display: block; font-size: 11px; }
.ok-text { display: block; font-size: 11px; color: var(--es-ok); }
.bad-text { display: block; font-size: 11px; color: var(--es-bad); }
.why { margin: 8px 0 0; padding-left: 18px; font-size: 13px; color: var(--es-muted); }
.why b { color: var(--primary-text-color); font-weight: 500; }
.dev-bars { position: relative; display: flex; gap: 2px; height: 70px; margin-top: 10px; border-top: 1px dashed transparent; }
.dev-bars::after { content: ""; position: absolute; left: 0; right: 0; top: 50%; border-top: 1px solid var(--es-line); }
.dev { position: relative; flex: 1; height: 100%; }
.dev > div { position: absolute; left: 10%; right: 10%; border-radius: 2px; }
.dev .neg { background: var(--es-warn); }
.dev .pos { background: var(--es-house); }
.pbars { display: flex; align-items: flex-end; gap: 2px; height: 110px; margin: 10px 0 22px; }
.pbar2 { position: relative; flex: 1; display: flex; align-items: flex-end; gap: 1px; height: 100%; }
.pbar2 > div { flex: 1; border-radius: 2px 2px 0 0; }
.pbar2 .w, .legend .sw-work { background: var(--es-house); }
.pbar2 .o, .legend .sw-off { background: color-mix(in srgb, var(--es-house) 40%, transparent); }
.pbar2 small { position: absolute; bottom: -18px; left: 0; font-size: 11px; color: var(--es-muted); }
.learn-log { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
.learn-log li { display: grid; grid-template-columns: 20px 92px minmax(0, 1fr); column-gap: 8px; align-items: baseline; padding: 6px 0; border-bottom: 1px solid var(--es-line); --mdc-icon-size: 16px; }
.learn-log li small { grid-column: 3; }
.learn-log time { font-size: 12px; color: var(--es-muted); font-variant-numeric: tabular-nums; }
.text-btn.danger { color: var(--es-bad); }
.advice-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
.adv { display: grid; grid-template-columns: 22px 1fr; gap: 10px; align-items: start; padding: 10px 12px; border-radius: 10px; background: color-mix(in srgb, var(--es-line) 60%, transparent); --mdc-icon-size: 20px; }
.adv.lv-warn { background: color-mix(in srgb, var(--es-warn) 14%, transparent); }
.adv.lv-warn ha-icon { color: var(--es-warn); }
.adv.lv-tip ha-icon { color: var(--primary-color); }
.adv.lv-good ha-icon { color: var(--es-ok); }
.adv p { margin: 4px 0 0; font-size: 14px; line-height: 1.45; }
.adv-value { margin-left: 8px; font-size: 12px; font-weight: 500; color: var(--es-ok); }
@media (max-width: 600px) { .lt-row { grid-template-columns: minmax(0, 1fr) auto; row-gap: 4px; } .lt-row .lt-spark { display: none; } .lt-row > span:last-child { grid-column: 1 / -1; text-align: left; } .lt-row .lt-prog { max-width: 160px; } }
.big-price { font-size: 28px; font-weight: 500; margin: 4px 0 10px; font-variant-numeric: tabular-nums; }
.pp { display: grid; gap: 0; }
.pp-row { display: flex; justify-content: space-between; padding: 5px 0; border-bottom: 1px solid var(--es-line); font-size: 14px; }
.pp-row b { font-weight: 500; font-variant-numeric: tabular-nums; }
.pp-group { margin-bottom: 6px; }
.pp-row.head { border-bottom: 0; padding-bottom: 0; font-weight: 500; }
.pp-group .pp-row:not(.head) { padding-left: 12px; color: var(--es-muted); border-bottom: 0; padding-top: 2px; padding-bottom: 2px; }
.pp-group { border-bottom: 1px solid var(--es-line); padding-bottom: 6px; }
.est { display: grid; gap: 2px; }
.est-row { display: grid; grid-template-columns: 1fr 100px 110px; gap: 8px; align-items: baseline; padding: 8px 0; border-bottom: 1px solid var(--es-line); }
.est-row > :not(:first-child) { text-align: right; font-variant-numeric: tabular-nums; }
.est-row span small { display: block; color: var(--es-muted); font-size: 12px; }
.est-row.head { padding: 0 0 4px; font-size: 12px; color: var(--es-muted); }
.est-row.total { border-bottom: 0; font-size: 17px; }
.est-row b { font-weight: 500; }
.est-row.total b { font-weight: 600; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 12px; align-items: start; }
.card { background: var(--es-card); border-radius: var(--es-radius); box-shadow: var(--ha-card-box-shadow, none); border: var(--ha-card-border-width, 1px) solid var(--ha-card-border-color, var(--es-line)); padding: 16px 18px; min-width: 0; box-sizing: border-box; }
/* Sider: kortene under hverandre i lesefølge, rader med kort side om side */
.page { display: flex; flex-direction: column; gap: 16px; }
.row { display: grid; gap: 16px; align-items: start; grid-template-columns: minmax(0, 1fr); }
.row.even { align-items: stretch; }
.stack { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
@media (min-width: 900px) {
  .row.c2, .row.c3.k2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .row.c3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (min-width: 1200px) { .row.c3.k3 { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (min-width: 900px) and (max-width: 1199px) { .row.c3.k3 > :last-child { grid-column: 1 / -1; } }
.page-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; font-size: 14px; }
.facts { display: flex; flex-wrap: wrap; gap: 4px 20px; margin: -2px 0 8px; font-size: 14px; color: var(--es-muted); }
.facts b { color: var(--primary-text-color); font-weight: 600; font-variant-numeric: tabular-nums; }
.card.clickable { cursor: pointer; transition: border-color .15s, box-shadow .15s; }
.card.clickable:hover { border-color: var(--primary-color); }
.card .chev { color: var(--es-muted); --mdc-icon-size: 20px; }
.graph-heaters { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: 12px 24px; }
.graph-heater h3 { display: flex; align-items: baseline; gap: 8px; margin: 8px 0 2px; font-size: 14px; font-weight: 500; color: var(--primary-text-color); }
.graph-heater h3 b { font-weight: 600; font-variant-numeric: tabular-nums; }
.card.theme .theme-big { font-size: 24px; font-weight: 500; margin: -2px 0 4px; font-variant-numeric: tabular-nums; }
.card.theme .theme-big small { font-size: 14px; font-weight: 400; color: var(--secondary-text-color); }
.card.theme .segmented, .card.theme .controls { margin-top: 12px; }
.card.theme .theme-ctl { margin-top: 12px; cursor: default; display: flex; flex-direction: column; gap: 10px; align-items: flex-start; }
.card.theme .theme-ctl .segmented, .card.theme .theme-ctl .controls { margin-top: 0; }
.card.theme .theme-lines { line-height: 1.55; }
.card.theme .theme-status { margin-top: 6px; color: var(--primary-text-color); }
.card.theme .meter { margin: 8px 0 8px; }
.theme-out { display: inline-flex; align-items: center; gap: 3px; font-size: 14px; color: var(--primary-text-color); font-variant-numeric: tabular-nums; --mdc-icon-size: 16px; }
.theme-out ha-icon { color: var(--es-muted); }
.soc-bar.small { height: 10px; border-radius: 5px; margin: 6px 0 2px; }
.grid > .card.wide { grid-column: 1 / -1; }

.card header { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.card header ha-icon { color: var(--es-muted); --mdc-icon-size: 20px; }
.card h2 { font-size: 17px; font-weight: 500; margin: 0; }
.card h3 { font-size: 14px; font-weight: 500; color: var(--es-muted); margin: 16px 0 6px; }
.card header .muted { font-size: 13px; }
.muted { color: var(--es-muted); }
.spacer { flex: 1; }
.hint { display: flex; align-items: flex-start; gap: 8px; margin-top: 12px; padding: 8px 12px; border-radius: 8px; font-size: 13px; text-decoration: none; color: var(--primary-text-color); background: color-mix(in srgb, var(--es-warn) 12%, transparent); }
.hint ha-icon { --mdc-icon-size: 18px; color: var(--es-warn); flex: none; }
.hint b { color: var(--primary-color); font-weight: 500; }
.chip { font-size: 12px; padding: 2px 10px; border-radius: 999px; background: var(--es-line); color: var(--primary-text-color); white-space: nowrap; cursor: default; }
.big.over { box-shadow: inset 0 0 0 2px var(--es-bad); border-radius: 12px; padding: 8px; }
.value.neg { color: var(--es-bad); }
.fuse-over { margin-top: 6px; font-size: 0.9em; }
.fuse-over.now { display: flex; gap: 6px; align-items: flex-start; color: var(--es-bad); }
.fuse-over.now ha-icon { --mdc-icon-size: 18px; flex: none; }
.fuse-over summary { cursor: pointer; color: var(--secondary-text-color); }
.fuse-over ul { margin: 4px 0 0; padding-left: 18px; color: var(--secondary-text-color); }
.chip.ok { background: color-mix(in srgb, var(--es-ok) 18%, transparent); color: var(--es-ok); }
.chip.warn { background: color-mix(in srgb, var(--es-warn) 20%, transparent); color: color-mix(in srgb, var(--es-warn) 80%, var(--primary-text-color)); }
.chip.bad { background: color-mix(in srgb, var(--es-bad) 18%, transparent); color: var(--es-bad); cursor: pointer; }
.now-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 20px; }
.big .label { font-size: 13px; color: var(--es-muted); }
.big .value { font-size: 32px; font-weight: 500; letter-spacing: -.5px; line-height: 1.2; font-variant-numeric: tabular-nums; }
.big .muted { font-size: 13px; min-height: 18px; }
.row-split { display: flex; justify-content: space-between; gap: 8px; font-size: 13px; margin-top: 6px; color: var(--es-muted); }
.label-link { display: inline-flex; align-items: center; gap: 0; padding: 0; border: 0; background: none; font: inherit; color: inherit; cursor: pointer; --mdc-icon-size: 16px; }
.label-link ha-icon { opacity: 0; transition: opacity .15s; color: var(--es-muted); }
.label-link:hover ha-icon, .label-link:focus-visible ha-icon { opacity: 1; }
.label-link:hover { color: var(--primary-color); }
@media (hover: none) { .label-link ha-icon { opacity: .6; } }
.row-split.inline { justify-content: flex-start; align-items: center; }
.link-btn { margin-left: auto; display: inline-flex; align-items: center; padding: 0; border: 0; background: none; color: var(--primary-color); font: inherit; font-size: 13px; cursor: pointer; --mdc-icon-size: 16px; }
.ladder { display: flex; gap: 2px; margin: 8px 0 0; }
.ladder-track { position: relative; height: 10px; margin: 2px 0 6px; border-radius: 4px; background: color-mix(in srgb, var(--es-line) 60%, transparent); }
.ladder .seg { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; padding: 8px 2px; border-radius: 6px; background: var(--es-line); font-size: 12px; color: var(--es-muted); }
.ladder .seg b { color: var(--primary-text-color); font-weight: 500; white-space: nowrap; }
.ladder .seg.past { background: color-mix(in srgb, var(--es-ok) 18%, transparent); }
.ladder .seg.now { background: color-mix(in srgb, var(--primary-color) 22%, transparent); outline: 2px solid var(--primary-color); outline-offset: -2px; }
.ladder-track .mk { position: absolute; top: -3px; bottom: -3px; width: 4px; margin-left: -2px; border-radius: 2px; }
.mk.avg, .legend .sw-mavg { background: var(--primary-text-color); }
.mk.allow, .legend .sw-allow { background: var(--es-bad); }
.mk.est, .legend .sw-est { background: var(--es-warn); }
.cost-cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px 16px; margin: 12px 0; }
.cost-col { display: flex; flex-direction: column; min-width: 0; }
.cost-col span { font-size: 13px; color: var(--es-muted); }
.cost-col b { font-size: 22px; font-weight: 500; font-variant-numeric: tabular-nums; }
.cost-col b.pos { color: var(--es-ok); }
.cost-col b.neg { color: var(--es-bad); }
.cost-col small { color: var(--es-muted); font-size: 12px; }
.chk-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; font-size: 13px; }
.chk-dots { display: flex; gap: 3px; margin-left: auto; }
.chk { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.chk.full { background: var(--es-ok, #4caf50); }
.chk.need { background: var(--es-warn, #ff9800); }
.cc-rows { display: grid; gap: 2px; margin: 8px 0 4px; font-size: 13px; }
.cc-rows > div { display: flex; justify-content: space-between; gap: 8px; border-top: 1px solid var(--es-line); padding-top: 2px; }
.cost-col .cc-rows span { font-size: 13px; }
.cost-col .cc-rows b { font-size: 13px; font-weight: 600; }
.dc-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; margin: 18px 0 6px; padding-top: 12px; border-top: 1px solid var(--es-line); font-size: 15px; }
.dc-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-bottom: 8px; }
.dc-paid { fill: var(--es-house); }
.dc-ref { fill: none; stroke: var(--es-muted); stroke-width: 1.2; stroke-dasharray: 3 2; }
.dc-saved { fill: color-mix(in srgb, var(--es-ok) 55%, transparent); }
.dc-lost { fill: color-mix(in srgb, var(--es-bad) 70%, transparent); }
.dc-cum { fill: none; stroke: var(--primary-text-color, #444); stroke-width: 1.5; stroke-dasharray: 4 3; opacity: .7; }
.dc-cum-dot { fill: var(--primary-text-color, #444); }
.dc-tip { display: flex; justify-content: space-between; gap: 14px; font-size: 12px; }
.legend i.dc-sw-paid { background: var(--es-house); }
.legend i.dc-sw-ref { background: none; border: 1px dashed var(--es-muted); }
.legend i.dc-sw-cum { background: none; border-top: 2px dashed var(--primary-text-color, #444); height: 0; }
.bar-pos { fill: var(--es-ok); }
.bar-neg { fill: var(--es-bad); }
.legend .sw-pos { background: var(--es-ok); }
.legend .sw-neg { background: var(--es-bad); }
.row-split b { color: var(--primary-text-color); font-weight: 500; font-variant-numeric: tabular-nums; }
.neg { color: var(--es-bad) !important; }
.meter { position: relative; height: 8px; border-radius: 4px; background: var(--es-line); margin-top: 10px; overflow: visible; }
.meter > div { height: 100%; border-radius: 4px; background: var(--es-ok); transition: width .4s; }
.meter.warn > div { background: var(--es-warn); }
.meter.bad > div { background: var(--es-bad); }
.meter > div { position: relative; }
.meter .over { position: absolute; top: 0; height: 100%; background: color-mix(in srgb, var(--es-bad) 45%, transparent); border-radius: 0 4px 4px 0; }
.meter .peak { position: absolute; top: -3px; width: 2px; height: 14px; background: var(--es-bad); border-radius: 1px; }
.meter .mark { position: absolute; top: -3px; width: 2px; height: 14px; background: var(--primary-text-color); opacity: .5; border-radius: 1px; }
.reason { display: flex; gap: 8px; align-items: flex-start; margin: 16px 0 0; padding: 10px 12px; border-radius: 8px; background: color-mix(in srgb, var(--primary-color) 8%, transparent); font-size: 13px; line-height: 1.45; }
.reason ha-icon { --mdc-icon-size: 18px; color: var(--primary-color); flex: none; }
.segmented { display: inline-flex; border: 1px solid var(--es-line); border-radius: 999px; padding: 2px; gap: 2px; flex-wrap: wrap; }
.segmented button { font: inherit; font-size: 13px; border: 0; background: none; color: var(--primary-text-color); padding: 6px 12px; border-radius: 999px; cursor: pointer; }
.segmented button.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
.segmented.small button { padding: 3px 10px; font-size: 12px; }
.soc { margin: 14px 0 4px; }
.soc-bar { position: relative; height: 14px; border-radius: 7px; background: var(--es-line); overflow: hidden; }
.soc-fill { height: 100%; background: linear-gradient(90deg, color-mix(in srgb, var(--es-car) 70%, transparent), var(--es-car)); border-radius: 7px; transition: width .4s; }
.soc-target { position: absolute; top: 0; width: 2px; height: 100%; background: var(--primary-text-color); }
.stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 12px 16px; margin-top: 12px; }
.stats > div { display: flex; flex-direction: column; min-width: 0; }
.stats span { font-size: 12px; color: var(--es-muted); }
.stats b { font-size: 18px; font-weight: 500; font-variant-numeric: tabular-nums; }
.stats b.hero { font-size: 22px; color: var(--es-car); }
.stats small { font-size: 12px; color: var(--es-muted); }
.stats [data-action] { cursor: pointer; }
.plan { display: flex; gap: 10px; align-items: center; margin-top: 14px; padding: 10px 12px; border-radius: 8px; background: var(--es-line); font-size: 13px; }
.plan.ok { background: color-mix(in srgb, var(--es-ok) 14%, transparent); }
.plan.bad { background: color-mix(in srgb, var(--es-bad) 14%, transparent); }
.plan > div { flex: 1; min-width: 0; }
.themes { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
.theme-card { all: unset; box-sizing: border-box; cursor: pointer; display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; border-radius: 12px; border: 1px solid var(--divider-color, #e0e0e0); background: var(--card-background-color, #fff); color: var(--primary-text-color); min-height: 44px; }
.theme-card:hover, .theme-card:focus-visible { border-color: var(--primary-color); outline: none; }
.theme-head { display: flex; align-items: center; gap: 8px; }
.theme-open { color: var(--primary-color); font-size: 13px; }
.theme-big { font-size: 22px; font-weight: 500; }
.theme-big small { font-size: 13px; font-weight: 400; color: var(--secondary-text-color); }
.quick .segmented { margin-top: 4px; }
.lbar .lbar-val { font-size: 11px; color: var(--primary-text-color); margin-bottom: 2px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
.kpi { display: flex; flex-direction: column; gap: 4px; padding: 4px 2px; }
.kpi > span { font-size: 13px; color: var(--es-muted); }
.kpi > b { font-size: 26px; font-weight: 500; line-height: 1.15; }
.kpi > b.pos { color: var(--es-ok); }
.kpi > b.neg { color: var(--es-bad); }
.kpi > b small { font-size: 14px; font-weight: 400; }
.kpi > small { font-size: 12px; color: var(--es-muted); }
.kpi-bar { position: relative; height: 8px; border-radius: 4px; background: var(--es-line); overflow: hidden; margin: 4px 0 2px; }
.kpi-bar i { position: absolute; top: 0; bottom: 0; left: 0; background: var(--es-ok); }
.kpi-bar.warn i { background: var(--es-warn); }
.kpi-bar.bad i { background: var(--es-bad); }
.kpi-bar i.est { opacity: .35; }
.pn-bar { display: flex; height: 34px; border-radius: 8px; overflow: hidden; background: var(--es-line); margin-top: 6px; }
.pn-seg { display: flex; align-items: center; min-width: 2px; color: #fff; font-size: 12px; font-weight: 500; white-space: nowrap; overflow: hidden; }
.pn-seg span { padding: 0 8px; overflow: hidden; text-overflow: ellipsis; text-shadow: 0 1px 1px rgba(0,0,0,.25); }
.pn-legend { display: flex; flex-wrap: wrap; gap: 6px 16px; margin-top: 10px; font-size: 13px; }
.pn-legend span { display: inline-flex; align-items: center; gap: 6px; }
.pn-legend i { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
.pn-notes { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.pn-notes span { font-size: 12px; padding: 3px 10px; border-radius: 999px; background: color-mix(in srgb, var(--primary-text-color) 7%, transparent); color: var(--es-muted); }
.plan-strip { margin-top: 8px; }
.ps-bar { position: relative; height: 10px; border-radius: 5px; background: color-mix(in srgb, var(--primary-text-color) 10%, transparent); overflow: hidden; }
.ps-bar i { position: absolute; top: 0; bottom: 0; background: var(--es-car); border-radius: 3px; }
.ps-ticks { position: relative; height: 14px; margin-top: 2px; }
.ps-ticks small { position: absolute; transform: translateX(-50%); font-size: 11px; color: var(--es-muted); font-variant-numeric: tabular-nums; }
.ps-ticks small.end { transform: translateX(-100%); font-weight: 500; color: var(--primary-text-color); }
.plan ha-icon { --mdc-icon-size: 20px; flex: none; }
.controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-top: 16px; }
.controls.column { flex-direction: column; align-items: stretch; }
.controls label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--es-muted); }
.controls.column label { flex-direction: row; align-items: center; justify-content: space-between; font-size: 14px; color: var(--primary-text-color); }
.input { display: inline-flex; align-items: center; border: 1px solid var(--es-line); border-radius: 8px; background: var(--primary-background-color); }
.input em { font-style: normal; padding: 0 8px 0 2px; color: var(--es-muted); font-size: 13px; }
input { font: inherit; font-size: 14px; color: var(--primary-text-color); background: transparent; border: 0; padding: 7px 8px; width: 82px; outline: none; }
input[type=time] { border: 1px solid var(--es-line); border-radius: 8px; background: var(--primary-background-color); width: auto; }
.input:focus-within, input[type=time]:focus { border-color: var(--primary-color); }
.btn { font: inherit; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; padding: 7px 14px; border-radius: 999px; border: 1px solid var(--es-line); background: none; color: var(--primary-color); cursor: pointer; }
.btn:hover { background: color-mix(in srgb, var(--primary-color) 10%, transparent); }
.btn ha-icon { --mdc-icon-size: 18px; }
.toggle { font: inherit; font-size: 14px; display: inline-flex; align-items: center; gap: 10px; background: none; border: 0; color: var(--primary-text-color); cursor: pointer; padding: 4px 0; text-align: left; }
.toggle .knob { position: relative; width: 34px; height: 20px; border-radius: 10px; background: var(--es-line); flex: none; transition: background .2s; }
.toggle .knob::after { content: ""; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px; border-radius: 50%; background: var(--es-card); box-shadow: 0 1px 2px rgba(0,0,0,.3); transition: left .2s; }
.toggle.on .knob { background: var(--primary-color); }
.toggle.on .knob::after { left: 16px; }
.groups { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }
.group { border: 1px solid var(--es-line); border-radius: 10px; padding: 8px 10px; }
.groups:has(> .group.self) { grid-template-columns: 1fr; }
.group.self { border-style: dashed; }
.vent-steps { display: flex; gap: 6px; flex-wrap: wrap; margin: 4px 0 10px; cursor: pointer; }
.vent-step { padding: 4px 10px; border-radius: 999px; border: 1px solid var(--es-line); font-size: 13px; color: var(--es-muted); }
.vent-step.on { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); font-weight: 600; }
.vent-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 8px 14px; }
.vent-grid > div { display: flex; flex-direction: column; gap: 2px; font-size: 13px; }
.vent-grid b { font-size: 16px; }
.warn-t { color: var(--es-warn); }
.heat-gauge { margin: 2px 0 12px; }
.hg-top { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 14px; margin-bottom: 6px; }
.hg-bar { position: relative; height: 12px; border-radius: 6px; background: var(--es-track, rgba(127,127,127,.18)); overflow: hidden; display: flex; }
.hg-seg { height: 100%; }
.hg-mark { position: absolute; top: -2px; bottom: -2px; width: 0; border-left: 2px solid var(--primary-text-color, #444); }
.hg-mark.week { border-left-style: dashed; opacity: .7; }
.hg-legend { display: flex; flex-wrap: wrap; gap: 2px 14px; margin-top: 6px; font-size: 13px; color: var(--es-muted); }
.hg-legend span { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
.hg-legend span.off { opacity: .55; }
.hg-legend b { color: var(--primary-text-color); font-weight: 500; font-variant-numeric: tabular-nums; }
.hg-legend i { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
.hg-legend i.hg-sw { width: 2px; height: 12px; border-radius: 0; background: var(--primary-text-color, #444); }
.hg-legend i.hg-sw.week { background: none; border-left: 2px dashed var(--primary-text-color, #444); opacity: .7; }
.group.active { border-color: color-mix(in srgb, var(--primary-color) 50%, var(--es-line)); }
.g-head { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; padding: 4px 2px 8px; font-size: 14px; }
.g-head .muted { font-size: 13px; }
.g-head b { white-space: nowrap; }
.g-badge { width: 22px; height: 22px; border-radius: 6px; display: inline-grid; place-items: center; color: #fff; font-size: 12px; font-weight: 600; }
.heater { display: grid; grid-template-columns: minmax(120px, 180px) 132px 56px 150px minmax(0, 1fr); grid-template-areas: "name temp dev pow tags"; gap: 4px 14px; align-items: center; padding: 9px 4px; border-top: 1px solid var(--es-line); cursor: pointer; font-size: 15px; }
.heaters.editing .heater { grid-template-columns: minmax(120px, 180px) 172px 56px 150px minmax(0, 1fr); }
.heater .h-name { grid-area: name; }
.heater .h-tags { grid-area: tags; display: flex; flex-wrap: wrap; gap: 4px; min-width: 0; }
.heater .h-temp { grid-area: temp; }
.heater .h-dev { grid-area: dev; }
.heater .h-pow { grid-area: pow; }
.h-label { overflow: hidden; text-overflow: ellipsis; }
.heater:hover { background: color-mix(in srgb, var(--primary-color) 5%, transparent); }
.h-name { display: flex; align-items: center; gap: 6px; min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--es-line); flex: none; }
.dot.on { background: var(--es-b); box-shadow: 0 0 0 3px color-mix(in srgb, var(--es-b) 25%, transparent); }
.h-temp { display: flex; gap: 6px; align-items: baseline; font-variant-numeric: tabular-nums; }
.h-temp .muted { font-size: 12px; }
.h-dev { text-align: right; font-variant-numeric: tabular-nums; font-size: 13px; }
.h-dev.cold { color: var(--es-a); font-weight: 600; }
.h-dev.warm { color: var(--es-b); }
.h-dev.fine { color: var(--es-muted); }
.h-pow { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--es-muted); font-variant-numeric: tabular-nums; }
.pbar { flex: 1; height: 6px; border-radius: 3px; background: var(--es-line); overflow: hidden; }
.pbar > div { height: 100%; background: var(--es-b); border-radius: 3px; }
.mode-btn { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; margin: -4px 2px -4px -4px; padding: 0; border: 1px solid transparent; border-radius: 6px; background: none; color: var(--secondary-text-color); cursor: pointer; --mdc-icon-size: 16px; }
.mode-btn:hover { border-color: var(--es-line); }
.mode-btn.on { color: var(--es-warn, #e8833a); border-color: currentColor; }
.mode-btn.off { color: var(--es-bad, #db4437); border-color: currentColor; }
.tag { font-size: 11px; padding: 0 6px; border-radius: 4px; background: var(--es-line); }
.tag.ok { color: var(--es-ok); background: color-mix(in srgb, var(--es-ok) 14%, transparent); }
.tag.warn { color: color-mix(in srgb, var(--es-warn) 80%, var(--primary-text-color)); background: color-mix(in srgb, var(--es-warn) 18%, transparent); }
.tag.bad { color: var(--es-bad); background: color-mix(in srgb, var(--es-bad) 14%, transparent); }
.tag.vac, .chip.vac { color: color-mix(in srgb, var(--es-vac) 75%, var(--primary-text-color)); background: color-mix(in srgb, var(--es-vac) 18%, transparent); }
.tag.vac { display: inline-flex; align-items: center; gap: 3px; font-weight: 500; }
.tag.vac ha-icon { --mdc-icon-size: 13px; }
.heater.on-vac { box-shadow: inset 3px 0 0 var(--es-vac); padding-left: 12px; }
.vac-note { display: flex; align-items: flex-start; gap: 8px; margin: 12px 0; padding: 8px 12px; border-radius: 8px; font-size: 13px; background: color-mix(in srgb, var(--es-vac) 12%, transparent); }
.vac-note ha-icon { --mdc-icon-size: 18px; color: var(--es-vac); flex: none; }
.timeline.paused { border-top-style: dashed; }
.timeline.paused .tl-point { opacity: .45; }
.timeline { position: relative; height: 54px; margin: 18px 6px 4px; border-top: 2px solid var(--es-line); }
.tl-point { position: absolute; top: -7px; transform: translateX(-50%); display: flex; flex-direction: column; align-items: center; font-size: 12px; }
.tl-point::before { content: ""; width: 12px; height: 12px; border-radius: 50%; background: var(--es-card); border: 2px solid var(--es-muted); }
.tl-point.now::before { border-color: var(--primary-color); background: var(--primary-color); }
.tl-point span { color: var(--es-muted); margin-top: 2px; }
.tl-now { position: absolute; top: -10px; width: 2px; height: 18px; background: var(--es-bad); }
.chart { position: relative; }
.chart svg { width: 100%; height: auto; max-width: 100%; display: block; overflow: visible; }
.gridline { stroke: var(--es-line); stroke-width: 1; vector-effect: non-scaling-stroke; }
.gridline.faint { opacity: .55; }
.gridline.base, .gridline.zero { stroke: var(--es-muted); opacity: .5; }
.axis { fill: var(--es-muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.axis.strong { fill: var(--primary-text-color); font-weight: 600; }
.axis.cum { fill: var(--primary-text-color); opacity: .75; }
.tier-label { font-size: 11px; }
.limit-label { fill: var(--es-limit); font-size: 12px; font-weight: 500; paint-order: stroke; stroke: var(--es-card); stroke-width: 3px; }
.tier-label { paint-order: stroke; stroke: var(--es-card); stroke-width: 3px; }
.bar-val { fill: var(--primary-text-color); font-size: 11px; font-variant-numeric: tabular-nums; opacity: .8; }
.bar-val.strong { font-weight: 600; opacity: 1; font-size: 12px; }
.stack-area { opacity: .55; }
.line.thin { stroke-width: 1.2; }
.line { fill: none; stroke-width: 2; vector-effect: non-scaling-stroke; stroke-linejoin: round; }
.line.dash { stroke-dasharray: 6 4; }
.area { opacity: .12; }
.cursor { stroke: var(--primary-text-color); stroke-width: 1; opacity: 0; vector-effect: non-scaling-stroke; }
.dbar { fill: color-mix(in srgb, var(--es-house) 35%, transparent); }
.dbar.top { fill: var(--es-house); }
.dbar.over { fill: var(--es-bad); }
.dbar.live { fill: color-mix(in srgb, var(--es-house) 20%, transparent); stroke: var(--es-house); stroke-dasharray: 3 2; vector-effect: non-scaling-stroke; }
.dbar.live.over { fill: color-mix(in srgb, var(--es-bad) 20%, transparent); stroke: var(--es-bad); }
.legend .sw-live { background: color-mix(in srgb, var(--es-house) 20%, transparent); outline: 1px dashed var(--es-house); height: 10px; }
.legend .sw-over { background: var(--es-bad); height: 10px; }
.cs-top { display: block; }
.dbar.fc { fill: color-mix(in srgb, var(--es-house) 12%, transparent); stroke: color-mix(in srgb, var(--es-house) 50%, transparent); stroke-dasharray: 2 2; vector-effect: non-scaling-stroke; }
.dbar.fc.over { stroke: var(--es-bad); }
.legend .sw-fc { background: color-mix(in srgb, var(--es-house) 12%, transparent); outline: 1px dashed color-mix(in srgb, var(--es-house) 50%, transparent); height: 10px; }
.outlook { margin: 4px 0 8px; }
.outlook-head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; font-size: 13px; }
.outlook-head span { color: var(--es-muted); }
.oc-row { margin-top: 4px; }
.oc-row .oc { flex: 1; min-width: 0; height: 22px; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 11px; color: var(--primary-text-color); background: color-mix(in srgb, var(--es-warn) calc(var(--p) * 70%), var(--es-line)); }
.chip-btn { border: 1px solid var(--es-line); background: none; color: var(--es-muted); border-radius: 999px; padding: 3px 10px; font: inherit; font-size: 12px; cursor: pointer; margin-right: 6px; }
.chip-btn.active { color: var(--primary-color); border-color: var(--primary-color); }
.ladder .seg.likely { outline: 2px dashed var(--es-warn); outline-offset: -2px; }
.tierline { stroke: var(--es-muted); stroke-dasharray: 3 4; vector-effect: non-scaling-stroke; opacity: .7; }
.avgline { stroke: var(--es-limit); stroke-width: 2; vector-effect: non-scaling-stroke; }
.tip { position: absolute; top: 8px; pointer-events: none; opacity: 0; transition: opacity .1s; background: var(--es-card); border: 1px solid var(--es-line); border-radius: 8px; padding: 8px 12px; font-size: 13px; line-height: 1.4; box-shadow: 0 4px 14px rgba(0,0,0,.18); white-space: nowrap; z-index: 1; }
.tip div { display: flex; align-items: center; gap: 6px; margin-top: 2px; }
.tip b { font-variant-numeric: tabular-nums; }
.tip .tip-sum { border-top: 1px solid var(--es-line); margin-top: 4px; padding-top: 4px; }
.tip i, .legend i { width: 12px; height: 4px; border-radius: 2px; display: inline-block; }
.legend i.dash { background-image: linear-gradient(90deg, transparent 50%, var(--es-card) 50%) !important; background-size: 6px 4px; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13px; color: var(--es-muted); margin-top: 8px; }
.legend.top { margin: 0 0 4px; }
.legend .sw-band { background: color-mix(in srgb, var(--es-ok) 25%, transparent); height: 10px; }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend .sw-top { background: var(--es-house); height: 10px; }
.legend .sw-bar { background: color-mix(in srgb, var(--es-house) 45%, transparent); height: 10px; }
.legend .sw-avg { background: var(--es-limit); }
.legend .sw-tier { background: var(--es-muted); }
.nodata { padding: 28px 0; text-align: center; color: var(--es-muted); font-size: 14px; }
.struggle { margin: 0; padding-left: 18px; font-size: 14px; }
.struggle li.bad b { color: var(--es-bad); }
.small { font-size: 13px; line-height: 1.45; }
.top-gap { margin-top: 14px; }
.icon-btn { display: inline-grid; place-items: center; width: 40px; height: 40px; border-radius: 50%; border: 0; background: none; color: inherit; cursor: pointer; }
.icon-btn:hover { background: color-mix(in srgb, currentColor 10%, transparent); }
.dialog-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.45); z-index: 10; }
.dialog { position: fixed; z-index: 11; top: 50%; left: 50%; transform: translate(-50%, -50%); width: min(520px, calc(100vw - 32px)); max-height: calc(100vh - 48px); display: flex; flex-direction: column; background: var(--es-card); color: var(--primary-text-color); border-radius: 16px; box-shadow: 0 12px 40px rgba(0,0,0,.35); }
.dialog-head { display: flex; align-items: center; padding: 8px 8px 8px 20px; border-bottom: 1px solid var(--es-line); }
.dialog-head h2 { font-size: 18px; font-weight: 500; margin: 0; }
.dialog-body { overflow-y: auto; padding: 4px 20px 20px; }
.set-group { padding: 14px 0; border-bottom: 1px solid var(--es-line); }
.set-group h3 { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 500; color: var(--primary-text-color); margin: 0 0 4px; }
.set-group h3 ha-icon { --mdc-icon-size: 18px; color: var(--es-muted); }
.set-group .controls { margin-top: 8px; gap: 12px; }
.set-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 14px; }
.controls.column select { font: inherit; font-size: 14px; padding: 6px 8px; border-radius: 8px; border: 1px solid var(--es-line); background: var(--primary-background-color); color: var(--primary-text-color); }
.bell { position: relative; }
.bell .badge { position: absolute; top: 4px; right: 2px; min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--es-bad); color: #fff; font-size: 11px; font-weight: 600; line-height: 18px; text-align: center; }
.text-btn { font: inherit; font-size: 14px; font-weight: 500; border: 0; background: none; color: var(--primary-color); padding: 8px 10px; border-radius: 8px; cursor: pointer; }
.text-btn:hover { background: color-mix(in srgb, var(--primary-color) 10%, transparent); }
.notif-list { list-style: none; margin: 0; padding: 0; }
.notif { display: flex; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--es-line); }
.notif:last-child { border-bottom: 0; }
.notif > ha-icon { --mdc-icon-size: 20px; color: var(--es-muted); flex: none; margin-top: 1px; }
.notif.advarsel > ha-icon { color: var(--es-warn); }
.notif.alarm > ha-icon { color: var(--es-bad); }
.notif-text { min-width: 0; flex: 1; }
.notif-title { display: flex; justify-content: space-between; gap: 8px; font-size: 14px; }
.notif.unread .notif-title span { font-weight: 600; }
.notif-title time { color: var(--es-muted); font-size: 12px; white-space: nowrap; font-variant-numeric: tabular-nums; }
.notif-msg { color: var(--es-muted); font-size: 13px; margin-top: 2px; white-space: pre-line; overflow-wrap: anywhere; }
.empty { font-size: 14px; padding: 16px 0; }
.set-note { margin: 0; line-height: 1.4; }
.cs-page { display: grid; gap: 16px; }
.graphs-page { display: grid; gap: 16px; }
.graph-head { display: flex; justify-content: flex-end; }
.graph-heater h3 { margin: 12px 0 4px; font-size: 14px; font-weight: 500; }
.chart .band { fill: var(--es-ok); opacity: 0.12; }
.chart .marker { stroke-width: 2; }
.chart .marker.up { stroke: var(--es-ok); }
.chart .marker.down { stroke: var(--es-warn); }
.chart .bar { fill: var(--es-house); }
.chart .bar.over { fill: var(--es-bad); }
.chart .limitline { stroke: var(--es-limit); stroke-width: 1.5; stroke-dasharray: 4 3; }
.auto-val { display: inline-flex; align-items: baseline; gap: 4px; padding: 6px 0; font-size: 14px; }
.auto-val small { color: var(--es-muted); font-size: 11px; }
.tune-log { list-style: none; margin: 12px 0 0; padding: 0; }
.tune-log li { display: grid; grid-template-columns: 110px 1fr; gap: 2px 12px; padding: 6px 0; border-bottom: 1px solid var(--es-line); font-size: 13px; }
.tune-log li small { grid-column: 2; }
.tune-log time { color: var(--es-muted); font-variant-numeric: tabular-nums; }
.cs-tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 12px; }
.cs-tile { display: grid; gap: 2px; }
.cs-tile span { color: var(--es-muted); font-size: 13px; }
.cs-tile b { font-size: 24px; font-weight: 500; font-variant-numeric: tabular-nums; }
.cs-tile small { color: var(--es-muted); font-size: 12px; }
.cs-bars { display: grid; grid-template-columns: repeat(24, 1fr); gap: 3px; height: 140px; align-items: end; margin-top: 12px; }
.cs-bar { display: grid; grid-template-rows: 1fr 16px; height: 100%; }
.cs-bar div { align-self: end; background: var(--es-ok); border-radius: 3px 3px 0 0; min-height: 1px; }
.cs-bar div.warn { background: var(--es-warn); }
.cs-bar div.bad { background: var(--es-bad); }
.cs-bar span { font-size: 11px; color: var(--es-muted); text-align: center; }
.cs-held { list-style: none; margin: 12px 0 0; padding: 0; }
.cs-held li { display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid var(--es-line); font-size: 14px; }
.cs-table td.sleep-cell { white-space: normal; min-width: 200px; }
.cs-table td.night-cell { white-space: nowrap; }
.set-card h3.cs-sub { margin: 12px 0 0; font-size: 13px; font-weight: 600; color: var(--es-muted); }
.temp-table td.active { background: color-mix(in srgb, var(--primary-color, #03a9f4) 12%, transparent); border-radius: 6px; }
.temp-table .chip.night { background: color-mix(in srgb, #5c6bc0 20%, transparent); color: inherit; }
.cs-table td.night-cell input[type="time"] { width: 6.5em; }
.ent-pick { display: flex; flex-direction: column; gap: 6px; }
.ent-pick .chips { display: flex; flex-wrap: wrap; gap: 6px; }
.ent-pick .chip { display: inline-flex; align-items: center; gap: 4px; padding: 2px 4px 2px 10px; border: 1px solid var(--es-line); border-radius: 999px; font-size: 13px; }
.ent-pick .chip-x { border: 0; background: none; color: var(--es-muted); cursor: pointer; font-size: 15px; line-height: 1; padding: 0 4px; }
.cs-table-wrap { overflow-x: auto; max-height: 560px; overflow-y: auto; margin-top: 8px; }
.cs-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.cs-table th { text-align: left; font-weight: 500; color: var(--es-muted); padding: 6px 8px; border-bottom: 1px solid var(--es-line); position: sticky; top: 0; background: var(--ha-card-background, var(--card-background-color)); }
.cs-table td { padding: 6px 8px; border-bottom: 1px solid var(--es-line); white-space: nowrap; }
.cs-table th.num, .cs-table .num { text-align: right; font-variant-numeric: tabular-nums; }
.cs-table tr.down td:nth-child(2) b { color: var(--es-warn); }
.cs-table tr.up td:nth-child(2) b { color: var(--es-ok); }
.set-sub { display: grid; gap: 2px; margin-top: 6px; font-size: 14px; }
.set-sub small { font-size: 12px; }
.auto-groups { display: grid; gap: 8px; margin: 8px 0 4px; }
.auto-row { display: grid; grid-template-columns: 170px 1fr; gap: 12px; align-items: center; }
.auto-row small { font-size: 12px; }
@media (max-width: 600px) { .auto-row { grid-template-columns: 1fr; gap: 2px; } }
.tier-controls { align-items: center; }
.last-month { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--es-line); font-size: 13px; }
.tl-card header { flex-wrap: wrap; }
.tier-controls select { font: inherit; font-size: 14px; padding: 6px 8px; border-radius: 8px; border: 1px solid var(--es-line); background: var(--primary-background-color); color: var(--primary-text-color); }
.tl-list { list-style: none; margin: 8px 0 0; padding: 0; max-height: 520px; overflow-y: auto; }
.tl { display: grid; grid-template-columns: 44px 20px minmax(0, 1fr); gap: 8px; align-items: start; padding: 7px 0; border-bottom: 1px solid var(--es-line); font-size: 14px; }
.tl:last-child { border-bottom: 0; }
.tl time { color: var(--es-muted); font-variant-numeric: tabular-nums; }
.tl ha-icon { --mdc-icon-size: 18px; color: var(--es-muted); }
.tl.g-alarm ha-icon { color: var(--es-bad); }
.tl.g-load ha-icon { color: var(--es-warn); }
.tl.g-car ha-icon { color: var(--es-car); }
.tl.g-heater ha-icon { color: var(--es-b); }
.tl.g-water ha-icon { color: var(--es-water); }
.settings-page { max-width: 1400px; margin: 0 auto; }
.set-card.fold > header { cursor: pointer; user-select: none; -webkit-user-select: none; }
.set-card.fold:not(.open) > header { margin-bottom: 0; }
.set-card.fold .chev { color: var(--es-muted); transition: transform .15s; }
.set-card.fold.open .chev { transform: rotate(180deg); }
.fold-body { margin-top: 10px; }
.settings-page > .set-card.fold.wide { margin-bottom: 10px; }
.settings-page > .page-bar { margin-bottom: 12px; }
.h-edit { display: flex; align-items: center; gap: 6px; }
.h-edit b { min-width: 46px; text-align: center; }
.tstep { width: 30px; height: 30px; border-radius: 50%; border: 1px solid var(--es-line); background: var(--es-card); color: var(--primary-text-color); font-size: 18px; line-height: 1; cursor: pointer; }
.tstep:active { background: var(--es-line); }
.btn.active { color: var(--primary-color); border-color: var(--primary-color); }
.set-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 420px), 1fr)); gap: 16px; align-items: start; }
.set-grid.set-list { grid-template-columns: 1fr; gap: 10px; }
.set-list .fold.open .opts { grid-template-columns: repeat(auto-fill, minmax(min(100%, 440px), 1fr)); column-gap: 32px; }
.settings-page > .set-card.fold.wide { box-sizing: border-box; }
.set-card .controls { margin-top: 12px; gap: 14px; }
.opts { display: grid; gap: 0; margin-top: 8px; }
.opt { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 0; border-top: 1px solid var(--es-line); font-size: 14px; }
.opt:first-child { border-top: 0; }
.opt.stack { flex-direction: column; align-items: stretch; }
.opt-text { display: grid; gap: 2px; min-width: 0; }
.opt-text small { color: var(--es-muted); font-size: 12px; line-height: 1.35; }
.opt-ctl { flex: none; }
.opt.stack .opt-ctl { flex: 1; }
.opt select { font: inherit; font-size: 14px; padding: 6px 8px; border-radius: 8px; border: 1px solid var(--es-line); background: var(--primary-background-color); color: var(--primary-text-color); max-width: 220px; }
.opt input[type=time] { font: inherit; font-size: 14px; padding: 6px 8px; color: var(--primary-text-color); }
.opt input.wide { width: 100%; font: inherit; font-size: 14px; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--es-line); background: var(--primary-background-color); color: var(--primary-text-color); }
.opt input.wide:focus { border-color: var(--primary-color); }
.checks { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 4px 12px; }
.check { display: flex; align-items: center; gap: 8px; font-size: 13px; padding: 4px 0; cursor: pointer; overflow-wrap: anywhere; }
.check input { width: 18px; height: 18px; margin: 0; padding: 0; accent-color: var(--primary-color); flex: none; }
.vac-set .checks { width: 100%; }
.vac-set .check input { width: 18px; min-width: 0; min-height: 0; flex: none; }
.controls.column label.stack { flex-direction: column; align-items: stretch; gap: 6px; }
.more-link { display: inline-flex; align-items: center; gap: 8px; margin-top: 16px; font-size: 14px; color: var(--primary-color); text-decoration: none; }
.more-link ha-icon { --mdc-icon-size: 18px; }
@media (max-width: 600px) {
  .dialog { top: auto; bottom: 0; left: 0; transform: none; width: 100%; max-height: 88vh; border-radius: 16px 16px 0 0; }
}
.card.alarm { border-color: color-mix(in srgb, var(--es-bad) 45%, var(--es-line)); background: color-mix(in srgb, var(--es-bad) 6%, var(--es-card)); }
.card.alarm header ha-icon { color: var(--es-bad); }
.alarms { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
.alarms li { font-size: 14px; line-height: 1.4; cursor: pointer; }
.alarms li .muted { font-size: 12px; }
.empty { text-align: center; padding: 80px 16px; color: var(--es-muted); }
.empty ha-icon { --mdc-icon-size: 48px; }
@media (max-width: 600px) {
  .content { padding: 12px; }
  .grid { grid-template-columns: 1fr; gap: 12px; }
  .groups { grid-template-columns: 1fr; }
  .heater, .heaters.editing .heater { grid-template-columns: minmax(0, 1fr) auto 46px; grid-template-areas: "name temp dev" "tags pow pow"; font-size: 14px; }
  .heater .h-tags:empty { display: none; }
  .opt { flex-wrap: wrap; }
  .opt-text { flex: 1 1 160px; }
  .opt-ctl { margin-left: auto; }
  .opt.stack .opt-text, .opt.stack .opt-ctl { flex: none; margin-left: 0; }
  .cs-table.cs-stack thead { display: none; }
  .cs-table.cs-stack, .cs-table.cs-stack tbody, .cs-table.cs-stack tr, .cs-table.cs-stack td { display: block; width: 100%; }
  .cs-table.cs-stack tr { border-top: 1px solid var(--es-line); padding: 8px 0; }
  .cs-table-wrap:has(.cs-table.cs-stack) { max-height: none; }
  .cs-table.cs-stack td { display: flex; align-items: center; gap: 6px; padding: 4px 0; border: 0; }
  .cs-table.cs-stack td.na { display: none; }
  .vac-pumped { display: inline; }
  .cs-table.cs-stack td select, .cs-table.cs-stack td input { max-width: 60%; }
  .cs-table.stack td:first-child { font-weight: 600; }
  .cs-table.stack td[data-label]::before { content: attr(data-label); color: var(--es-muted); font-size: 12px; font-weight: 400; flex: 0 0 120px; }
  .big .value { font-size: 28px; }
  .card { padding: 14px; }
  .page, .row, .stack { gap: 12px; }
  /* Alle hovedfanene synlige: ikon over navnet, lik bredde */
  .tabs { padding: 0 4px; gap: 0; }
  .tab { flex: 1 1 0; min-width: 0; flex-direction: column; gap: 2px; padding: 8px 2px 7px; font-size: 11px; --mdc-icon-size: 22px; }
  .tab span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
  .tab.active::after { left: 18%; right: 18%; }
  .subtabs { margin: -2px -12px 12px; padding: 2px 12px; }
  .subtabs button { padding: 7px 12px; font-size: 13px; }
  .subtabs button ha-icon { display: none; }
  .toolbar .chip.quiet { display: none; }
  .title { font-size: 18px; }
  .card h2 { font-size: 16px; }
}
`;

if (!customElements.get("effektstyring-panel")) {
  customElements.define("effektstyring-panel", EffektstyringPanel);
}
