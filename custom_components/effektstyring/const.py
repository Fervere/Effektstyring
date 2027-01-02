"""Konstanter for Effektstyring."""

DOMAIN = "effektstyring"

CONF_HEATERS = "heaters"
CONF_HOUSE_POWER = "house_power"
CONF_HEATER_POWER = "heater_power"
# Fra versjon 2 (grupper): brukes bare når gamle oppføringer flyttes over
LEGACY_DATA = ("group_a", "group_b", "power_a", "power_b", "blockers")
LEGACY_OPTIONS = (
    "interval",
    "pause",
    "heater_mode",
    "demand",
    "notify_service",
    "auto_hour_limit",
    "water_power_w",
)

OPT_COLD_LIMIT = "cold_limit"
OPT_WARM_LIMIT = "warm_limit"
OPT_FIRE_TEMP = "fire_temp"  # romtemperatur som gir brannalarm, 0 = av
OPT_FLOOR_ALTERNATE = "floor_alternate"  # gulvvarmen tar hver sin tur
OPT_FLOOR_MAX_DROP = "floor_max_drop"  # grader under vanlig settpunkt før den får gå
OPT_FLOOR_PEAK = "floor_peak"  # gulvvarmen venter når timen går over timesgrensen
OPT_VENT_AWAY = "vent_away"  # lavere viftetrinn når alle er ute
OPT_VENT_DELAY = "vent_away_delay"  # minutter
OPT_ALARM_DELAY = "alarm_delay"
# Kaldt avvik bare når ovnen ikke varmer (kulde og vind er ikke feil på ovnen)
OPT_COLD_IDLE = "cold_only_idle"
OPT_HOUR_LIMIT = "hour_limit"

DEFAULTS = {
    OPT_COLD_LIMIT: 2.0,
    OPT_FIRE_TEMP: 40.0,
    OPT_FLOOR_ALTERNATE: True,
    OPT_FLOOR_MAX_DROP: 1.0,
    OPT_FLOOR_PEAK: True,
    OPT_VENT_AWAY: True,
    OPT_VENT_DELAY: 15,
    OPT_WARM_LIMIT: 3.0,
    OPT_ALARM_DELAY: 45,
    OPT_COLD_IDLE: True,
    OPT_HOUR_LIMIT: 10.0,
}

# ------------------------------------------------------------- laststyring
CONF_CURRENT = "current_sensor"
CONF_VOLTAGE = "voltage_sensor"
CONF_FUSE = "fuse_amps"
CONF_LABEL_LOW = "label_low"
CONF_LABEL_MEDIUM = "label_medium"
CONF_CHARGER = "charger_device"
CONF_CHARGER_STATUS = "charger_status"
CONF_CHARGER_POWER = "charger_power"
CONF_SOC = "soc_sensor"
CONF_WORKDAY = "workday_sensor"
CONF_CHARGER_CAP = "charger_cap"
CONF_OPENINGS = "openings"  # {ovn: [dør- og vindussensorer]}
CONF_SMOKE = "smoke_sensors"  # røykvarslere: alt av ved brannalarm

OPT_MAX_CURRENT = "max_current"
OPT_MAX_POWER = "max_power"
OPT_MARGIN = "restore_margin"
OPT_RESTORE_DELAY = "restore_delay"
OPT_SHED_DELAY = "shed_delay"
OPT_CAR_MIN = "car_min_amps"
OPT_CAR_MAX = "car_max_amps"
OPT_PLAN_TOLERANCE = "plan_price_tolerance"  # øre/kWh: så like priser regnes som like
OPT_CAR_STEP = "car_step"
OPT_CHEAP_START = "cheap_start"
OPT_CHEAP_END = "cheap_end"
OPT_MIN_SOC = "min_soc"
OPT_CHARGE_MODE = "charge_mode"
# Varsler sendes med tts_soner.varsle (TTS-soner). Mottakere per prioritet.
TTS_DOMAIN = "tts_soner"
OPT_NOTIFY_ENABLED = "notify_enabled"
OPT_NOTIFY_MIN = "notify_min"  # laveste prioritet som sendes
OPT_NOTIFY_INFO_TO = "notify_to_info"
OPT_NOTIFY_WARNING_TO = "notify_to_advarsel"
OPT_NOTIFY_ALARM_TO = "notify_to_alarm"
OPT_NOTIFY_SPEAKERS = "notify_speakers"  # prioriteter som spilles (varsle_tts)
OPT_NOTIFY_IGNORE_SLEEP = "notify_ignore_sleep"
OPT_NOTIFY_ACK = "notify_ack"  # prioriteter som må kvitteres
OPT_NOTIFY_AUTO_ACK = "notify_auto_ack"  # kvitter når problemet er løst
OPT_NOTIFY_REPEAT = "notify_repeat"  # minutter, tomt = TTS-soner
OPT_NOTIFY_MAX = "notify_max_duration"  # minutter, tomt = TTS-soner
OPT_NOTIFY_ALARM_SPEAKERS = "notify_alarm_speakers"
OPT_NOTIFY_SAVE = "notify_save"  # prioriteter som lagres i varselloggen
OPT_NOTIFY_LINK = "notify_link"  # trykk på varselet åpner siden
OPT_NOTIFY_BUTTON = "notify_button"  # knapp «Åpne Effektstyring»
OPT_NOTIFY_SUBTITLE = "notify_subtitle"  # varseltypen som undertittel
OPT_NOTIFY_KINDS = "notify_kinds"
OPT_STALE_CHECK = "stale_check"  # varsle sensorer som ikke har svart på 6 timer
NOTIFY_KINDS = [
    "tier",
    "shed",
    "fuse",
    "meter",
    "sensor",
    "charger",
    "comfort",
    "week",
    "month",
    "door",
    "setpoint",
    "noheat",
]
NOTIFY_PRIORITIES = ["info", "advarsel", "alarm"]
NOTIFY_RECEIVERS = {
    "info": OPT_NOTIFY_INFO_TO,
    "advarsel": OPT_NOTIFY_WARNING_TO,
    "alarm": OPT_NOTIFY_ALARM_TO,
}
ALARM_SPEAKER_MODES = ["standard", "alle", "regler", "valgte", "av"]
# Fra før TTS-soner: script, egne notify-tjenester og faste varsler
LEGACY_NOTIFY_OPTIONS = (
    "notify_script",
    "notify_script_enabled",
    "notify_script_min",
    "notify_script_fields",
    "notify_tts_alarm",
    "notify_all",
    "notify_warning",
    "notify_alarm",
    "notify_persistent",
    "notify_sticky",
)

# Timen ligger an til å gå over grensen: vurderes tidligst så mange minutter ut i
# timen. Estimatet regner med effekten akkurat nå resten av timen, så tidlig i
# timen gir en kort topp (koking, dusj) et tall langt over det timen ender på.
TIER_WARN_FROM = 20
DEFAULT_FUSE = 50
NOMINAL_VOLTAGE = 230.0
CHARGE_MODES = ["off", "smart", "plan", "on"]

DEFAULTS.update(
    {
        OPT_MAX_CURRENT: 45.0,
        OPT_MAX_POWER: 0.0,
        OPT_MARGIN: 1500.0,
        OPT_RESTORE_DELAY: 10.0,
        OPT_SHED_DELAY: 10.0,
        OPT_CAR_MIN: 6.0,
        OPT_CAR_MAX: 32.0,
        OPT_PLAN_TOLERANCE: 5.0,
        OPT_CAR_STEP: 1.0,
        OPT_CHEAP_START: 22.0,
        OPT_CHEAP_END: 6.0,
        OPT_MIN_SOC: 20.0,
        OPT_CHARGE_MODE: "smart",
        OPT_NOTIFY_ENABLED: True,
        OPT_NOTIFY_MIN: "info",
        OPT_NOTIFY_INFO_TO: [],
        OPT_NOTIFY_WARNING_TO: [],
        OPT_NOTIFY_ALARM_TO: [],
        OPT_NOTIFY_SPEAKERS: ["alarm"],
        OPT_NOTIFY_IGNORE_SLEEP: [],
        OPT_NOTIFY_ACK: ["alarm"],
        OPT_NOTIFY_AUTO_ACK: True,
        OPT_NOTIFY_REPEAT: "",
        OPT_NOTIFY_MAX: "",
        OPT_NOTIFY_ALARM_SPEAKERS: "standard",
        OPT_NOTIFY_SAVE: list(NOTIFY_PRIORITIES),
        OPT_NOTIFY_LINK: True,
        OPT_NOTIFY_BUTTON: False,
        OPT_NOTIFY_SUBTITLE: True,
        OPT_NOTIFY_KINDS: list(NOTIFY_KINDS),
        OPT_STALE_CHECK: False,
    }
)

EVENT_LOAD = f"{DOMAIN}_load"

OPT_NEED = "need_heat"
OPT_TARGET_SOC = "target_soc"
OPT_HOUR_BUFFER = "hour_buffer"
DEFAULTS.update({OPT_NEED: 0.3, OPT_TARGET_SOC: 100.0, OPT_HOUR_BUFFER: 0.5})

EVENT_DEVIATION = f"{DOMAIN}_deviation"

# ------------------------------------------------------------- lager mat
# Komfyr, platetopp og stekeovn med egen måling: effektsensorer, eller enheter
CONF_STOVE = "stove_power"
CONF_STOVE_DEVICES = "stove_devices"
OPT_COOKING_MINUTES = "cooking_minutes"  # hvor lenge det holdes av plass
OPT_COOKING_AUTO = "cooking_auto"  # komfyren starter «Lager mat» selv
COOKING_MIN, COOKING_MAX, COOKING_STEP = 15, 180, 15
DEFAULTS.update({OPT_COOKING_MINUTES: 60.0, OPT_COOKING_AUTO: False})

# ------------------------------------------------------------- bereder
CONF_WATER_HEATER = "water_heater"
CONF_WATER_POWER = "water_power"
CONF_WATER_TEMP = "water_temp"
OPT_WATER_HOURS = "water_hours"
OPT_WATER_MIN_TEMP = "water_min_temp"
OPT_WATER_MAX_TEMP = "water_max_temp"
OPT_WATER_MODE = "water_mode"
OPT_WATER_OFF_WINDOWS = "water_off_windows"
OPT_WATER_FINISH_W = "water_finish_w"
OPT_WATER_ORDER = "water_order"  # "last" (etter ovnene) eller "first"
OPT_WATER_YIELD = "water_yield_car"
OPT_WATER_DAY = "water_day_block"
OPT_WATER_DAY_END = "water_day_end"
OPT_WATER_TEMP_DROP = "water_temp_drop"
WATER_MODES = ["auto", "schedule", "smart", "spot", "learned"]
WATER_ORDERS = ["last", "first"]

# ------------------------------------------------------------- kapasitetsledd
OPT_TIERS = "tiers"
OPT_TIER_PRICES = "tier_prices"
OPT_LIST_BUDGET = "list_budget_w"
OPT_LIST_BUDGET_CAR = (
    "list_budget_car_w"  # ovnsbudsjett når bilen trenger plassen, 0 = av
)
OPT_HEATER_RATED = "heater_rated"  # {ovn: W}, 0 = lær
OPT_LIST_SWAP = "list_swap"  # "setpoint" eller "deviation"
OPT_LIST_LIMIT = "list_limit"  # "power", "count" eller "both"
OPT_LIST_COUNT = "list_count"  # antall ovner på
OPT_LIST_FIXED_COUNTS = "list_fixed_counts"  # «alltid på» teller i grensen
LIST_LIMITS = ["power", "count", "both"]
LIST_SWAPS = ["setpoint", "deviation"]
OPT_LIST_SWAP_DIFF = "list_swap_diff"
OPT_LIST_BUDGET_MODE = "list_budget_mode"  # "fixed", "percent" eller "auto"
LIST_BUDGET_MODES = ["fixed", "percent", "auto", "learned"]
OPT_LIST_BUDGET_PCT = "list_budget_pct"  # % av lært merkeeffekt
OPT_LIST_BUDGET_CAR_PCT = "list_budget_car_pct"  # % når bilen trenger plassen
OPT_LIST_BUDGET_MIN_PCT = "list_budget_min_pct"  # Automatisk: gulv
OPT_LIST_BUDGET_MAX_PCT = "list_budget_max_pct"  # Automatisk: tak
# Ekstra når mange ovner er kalde, i % av lært merkeeffekt (0 = av)
OPT_LIST_BOOST = "list_boost_pct"  # komfyr, bereder og billader er av
OPT_LIST_BOOST_VACATION = "list_boost_vacation_pct"  # varmes opp etter ferie
OPT_SLEEP_HEATERS = "sleep_heaters"  # ovner som prioriteres når noen sover
OPT_SLEEP_ENTITIES = "sleep_entities"  # på = noen sover (bryter, sensor)
OPT_SLEEP_NIGHT = "sleep_night"  # nattvinduet teller også som søvn
OPT_SLEEP_START = "sleep_start"
OPT_SLEEP_END = "sleep_end"
OPT_MAX_TIER = "max_tier"  # "auto" eller trinnindeks
OPT_AUTO_MAX_TIER = "auto_max_tier"  # tak for Automatisk: "none" eller trinnindeks
OPT_AUTO_TRY_LOWER = "auto_try_lower"  # Automatisk: prøv trinnet under
TRY_LOWER_KWH = 1.5  # forrige måned så nær grensen under: prøv det trinnet
OPT_CHARGE_STABLE = "charge_stable_kwh"  # stabiliseringsbuffer for timen
OPT_BASE_AVG = "base_avg_min"
OPT_STABLE_AUTO = "charge_stable_auto"
OPT_BUFFER_AUTO = "hour_buffer_auto"
OPT_STEP_AUTO = "car_step_auto"
OPT_ADJUST_TARGET = (
    "charge_adjust_target"  # justeringer per time  # minutter snitt for husforbruket
)
OPT_HOUR_MODE = "hour_mode"  # "off", "fixed" eller "tier"
HOUR_MODES = ["off", "fixed", "tier"]

# ------------------------------------------------------------- avreiseplan
OPT_DEPARTURE = "departure"
OPT_BATTERY_KWH = "battery_kwh"
OPT_BATTERY_AUTO = "battery_auto"  # lær batteristørrelsen fra ladingene

# ------------------------------------------------------------- komfort
CONF_COMFORT = "comfort_entity"
CONF_SETBACK_ENTITIES = "setback_entities"
OPT_COMFORT = "comfort_enabled"
# Automatikk per gruppe (lagres med kontrolleren, ikke i innstillingene)
GROUPS = ("heaters", "floors", "water", "charger", "shed")
GROUP_NAMES = {
    "heaters": "Ovner",
    "floors": "Gulvvarme",
    "water": "Bereder",
    "charger": "Billader",
    "shed": "Laststyring",
}
OPT_COMFORT_TIMES = ("comfort_1_time", "comfort_2_time", "comfort_3_time")
OPT_COMFORT_TEMPS = ("comfort_1_temp", "comfort_2_temp", "comfort_3_temp")
OPT_SETBACK = "setback_enabled"
OPT_SETBACK_DEG = "setback_degrees"
OPT_SETBACK_KWH = "setback_kwh"
OPT_SETBACK_UNTIL = "setback_until"

DEFAULTS.update(
    {
        OPT_WATER_HOURS: 4.0,
        OPT_WATER_MIN_TEMP: 55.0,
        OPT_WATER_MAX_TEMP: 70.0,
        OPT_WATER_MODE: "auto",
        OPT_WATER_OFF_WINDOWS: "03:00-05:00,17:00-22:00",
        OPT_WATER_FINISH_W: 40.0,
        OPT_WATER_ORDER: "last",
        OPT_WATER_YIELD: True,
        OPT_WATER_DAY: True,
        OPT_WATER_DAY_END: 15.0,
        OPT_WATER_TEMP_DROP: 10.0,
        OPT_TIERS: "2,5,10,15,20",
        OPT_TIER_PRICES: "150,250,400,650,900,1150",
        OPT_HOUR_MODE: "off",
        OPT_CHARGE_STABLE: 1.0,
        OPT_BASE_AVG: 2.0,
        OPT_STABLE_AUTO: True,
        OPT_BUFFER_AUTO: True,
        OPT_STEP_AUTO: True,
        OPT_ADJUST_TARGET: 6.0,
        OPT_MAX_TIER: "auto",
        OPT_AUTO_MAX_TIER: "none",
        OPT_AUTO_TRY_LOWER: False,
        OPT_LIST_BUDGET: 2000.0,
        OPT_LIST_BUDGET_CAR: 0.0,
        OPT_HEATER_RATED: {},
        OPT_LIST_SWAP: "setpoint",
        OPT_LIST_LIMIT: "power",
        OPT_LIST_COUNT: 3,
        OPT_LIST_FIXED_COUNTS: False,
        OPT_LIST_SWAP_DIFF: 1.0,
        OPT_LIST_BUDGET_MODE: "fixed",
        OPT_LIST_BUDGET_PCT: 50.0,
        OPT_LIST_BUDGET_CAR_PCT: 30.0,
        OPT_LIST_BUDGET_MIN_PCT: 30.0,
        OPT_LIST_BUDGET_MAX_PCT: 70.0,
        OPT_LIST_BOOST: 0.0,
        OPT_LIST_BOOST_VACATION: 50.0,
        OPT_SLEEP_HEATERS: [],
        OPT_SLEEP_ENTITIES: [],
        OPT_SLEEP_NIGHT: False,
        OPT_SLEEP_START: "22:00",
        OPT_SLEEP_END: "07:00",
        OPT_DEPARTURE: "07:00",
        OPT_BATTERY_KWH: 78.0,
        OPT_BATTERY_AUTO: True,
        OPT_COMFORT: True,
        "comfort_1_time": "05:00",
        "comfort_1_temp": 22.0,
        "comfort_2_time": "08:00",
        "comfort_2_temp": 20.0,
        "comfort_3_time": "15:00",
        "comfort_3_temp": 22.0,
        OPT_SETBACK: False,
        OPT_SETBACK_DEG: 2.0,
        OPT_SETBACK_KWH: 10.0,
        OPT_SETBACK_UNTIL: "04:30",
    }
)

# ------------------------------------------------------------- side i menyen
CONF_PRICE = "price_sensor"
PANEL_URL = "effektstyring"
PANEL_COMPONENT = "effektstyring-panel"
STATIC_URL = "/effektstyring_static"

CAR_CHARGING_W = 1000  # over dette lader bilen

# Styring per ovn
HEATER_MODES = ("auto", "on", "off")

# Norgespris mot spotpris
CONF_SPOT = "spot_sensor"
CONF_NORGES_SENSOR = "norgespris_sensor"
CONF_CONSUMERS = "consumers"
CONF_METER_ENERGY = "meter_energy"
CONF_METER_MODE = "meter_mode"
METER_MODES = ["hourly", "live"]
OPT_FIXED_FEE = "grid_fixed_fee"
OPT_NORGESPRIS = "norgespris"
OPT_NORGES_CAP = "norgespris_cap"
DEFAULTS.update(
    {
        OPT_FIXED_FEE: 0.0,
        OPT_NORGESPRIS: 0.5,
        OPT_NORGES_CAP: 5000.0,
    }
)

# Strømpris: beløp per kWh i øre, månedsbeløp i kr
OPT_AGREEMENT = "price_agreement"
OPT_NORGES_EX = "norgespris_ex"
OPT_FIXED_PRICE = "fixed_price"
OPT_MARKUP = "supplier_markup"
OPT_SUPPLIER_MONTHLY = "supplier_monthly"
OPT_GRID_DAY = "grid_day"
OPT_GRID_NIGHT = "grid_night"
OPT_CONSUMPTION_TAX = "consumption_tax"
OPT_ENOVA = "enova_tax"
OPT_VAT = "vat_percent"
OPT_SUPPORT_THRESHOLD = "support_threshold"
OPT_SUPPORT_SHARE = "support_share"
OPT_SUPPORT_CAP = "support_cap"
OPT_SPOT_INCL_VAT = "spot_incl_vat"
OPT_SPOT_TOTAL = "spot_is_total"
OPT_SUPPLIER_NAME = "supplier_name"
OPT_GRID_NAME = "grid_name"
OPT_SUPPLIER_VAT = "supplier_incl_vat"  # beløpene fra strømselskapet er med mva
OPT_GRID_VAT = "grid_incl_vat"  # beløpene fra nettselskapet er med mva
# Nye satser fra en dato (se rates.py), og de gamle etter byttet
OPT_NEW_FROM = "new_rates_from"
OPT_RATES_BEFORE = "rates_before"
AGREEMENTS = ["norgespris", "spot", "fixed"]
# Beløp per kWh oppgis i øre, slik selskapene og Skatteetaten viser dem
ORE_OPTIONS = (
    OPT_NORGES_EX,
    OPT_FIXED_PRICE,
    OPT_MARKUP,
    OPT_GRID_DAY,
    OPT_GRID_NIGHT,
    OPT_CONSUMPTION_TAX,
    OPT_ENOVA,
    OPT_SUPPORT_THRESHOLD,
)
DEFAULTS.update(
    {
        OPT_AGREEMENT: "norgespris",
        OPT_NORGES_EX: 40.0,
        OPT_FIXED_PRICE: 0.0,
        OPT_MARKUP: 5.9,
        OPT_SUPPLIER_MONTHLY: 55.0,
        OPT_GRID_DAY: 32.0,
        OPT_GRID_NIGHT: 17.0,
        OPT_CONSUMPTION_TAX: 7.13,
        OPT_ENOVA: 1.0,
        OPT_VAT: 25.0,
        OPT_SUPPORT_THRESHOLD: 77.0,
        OPT_SUPPORT_SHARE: 90.0,
        OPT_SUPPORT_CAP: 5000.0,
        OPT_SPOT_INCL_VAT: False,
        OPT_SPOT_TOTAL: False,
        # Eksempel: Lyse (Norgespris) og L-nett 2026, med mva. Endre til dine selskaper.
        # Satsene for 2027 ligger i rates.py og tar over 1. januar.
        OPT_SUPPLIER_NAME: "Lyse",
        OPT_GRID_NAME: "L-nett",
        OPT_SUPPLIER_VAT: True,
        OPT_GRID_VAT: True,
    }
)

# Ferie: senk eller slå av før avreise, varm opp før hjemkomst
CONF_VAC_CALENDAR = "vacation_calendar"
CONF_VAC_KEYWORD = "vacation_keyword"
CONF_VAC_PERSONS = "vacation_persons"
CONF_VAC_PROXIMITY = "vacation_proximity"  # avstandssensorer fra Proximity
CONF_VENT_FAN = "vent_fan"  # select med viftetrinn
CONF_VENT_POWER = "vent_power"
CONF_VENT_HEATER = "vent_heater"  # ettervarmer (% eller W eller på/av)
CONF_VENT_SUPPLY = "vent_supply"
CONF_VENT_OUTDOOR = "vent_outdoor"
# Utetemperatur for læringen (valgfri: ellers ventilasjonens uteluftsensor)
CONF_OUTDOOR_TEMP = "outdoor_temp"
CONF_VENT_EXTRACT = "vent_extract"
CONF_VENT_EFFICIENCY = "vent_efficiency"
CONF_VENT_FILTER = "vent_filter"
CONF_VENT_PERSONS = "vent_persons"
# Andre tegn på at noen er hjemme (gjester, barnevakt, baby sover, tilstedeværelse)
CONF_VENT_HOME_ENTITIES = "vent_home_entities"
CONF_VENT_HOME_OPTION = "vent_home_option"
CONF_VENT_AWAY_OPTION = "vent_away_option"
CONF_VAC_EXTRA = "vacation_extra"  # termostater bare ferien styrer (gulvvarme)
OPT_VAC_DEVICES = "vacation_devices"  # {entitet: {"type", "action", "temp", "pumped"}}
OPT_VAC_WATER = "vacation_water"  # «normal», «cheap» eller «off»
OPT_VAC_DEPART = "vacation_depart"
OPT_VAC_RETURN = "vacation_return"
OPT_VAC_FLOOR_OFF = "vacation_floor_off_h"
OPT_VAC_FLOOR_ON = "vacation_floor_on_h"
OPT_VAC_HEATER_ON = "vacation_heater_on_h"
# Timer varmepumpen starter før ovnene i rommene den når («pumped»)
OPT_VAC_PUMP_LEAD = "vacation_pump_lead_h"
OPT_VAC_WATER_ON = "vacation_water_on_h"
OPT_VAC_NOTIFY = "vacation_notify_to"  # mottakere av «på vei hjem», tomt = som info
OPT_VAC_WATER_CHEAP = "vacation_water_cheap_h"  # billigste timer med spotpris
VAC_WATER_MODES = ["normal", "cheap", "off"]
VAC_TYPES = ["heater", "floor", "pump"]
VAC_ACTIONS = ["lower", "off", "keep"]
DEFAULTS.update(
    {
        OPT_VAC_DEVICES: {},
        OPT_VAC_WATER: "off",
        OPT_VAC_DEPART: "10:00",
        OPT_VAC_RETURN: "12:00",
        OPT_VAC_FLOOR_OFF: 8.0,
        OPT_VAC_FLOOR_ON: 12.0,
        OPT_VAC_HEATER_ON: 3.0,
        OPT_VAC_PUMP_LEAD: 3.0,
        OPT_VAC_WATER_ON: 6.0,
        OPT_VAC_NOTIFY: [],
        OPT_VAC_WATER_CHEAP: 5.0,
    }
)

# Styring per ovn: {ovn: {"mode": "switch"|"setpoint", "lower", "sensor", "boost"}}
OPT_HEATER_CONTROL = "heater_control"
HEATER_CONTROLS = ["switch", "setpoint"]
DEFAULTS[OPT_HEATER_CONTROL] = {}
