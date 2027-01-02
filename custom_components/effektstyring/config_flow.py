"""Oppsett i brukergrensesnittet."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
import voluptuous as vol

from .const import (
    AGREEMENTS,
    ALARM_SPEAKER_MODES,
    CONF_CHARGER,
    CONF_CHARGER_CAP,
    CONF_CHARGER_POWER,
    CONF_CHARGER_STATUS,
    CONF_COMFORT,
    CONF_CONSUMERS,
    CONF_CURRENT,
    CONF_FUSE,
    CONF_HEATER_POWER,
    CONF_HEATERS,
    CONF_HOUSE_POWER,
    CONF_LABEL_LOW,
    CONF_LABEL_MEDIUM,
    CONF_METER_ENERGY,
    CONF_METER_MODE,
    CONF_NORGES_SENSOR,
    CONF_OPENINGS,
    CONF_OUTDOOR_TEMP,
    CONF_PRICE,
    CONF_SETBACK_ENTITIES,
    CONF_SMOKE,
    CONF_SOC,
    CONF_SPOT,
    CONF_STOVE,
    CONF_STOVE_DEVICES,
    CONF_VAC_CALENDAR,
    CONF_VAC_EXTRA,
    CONF_VAC_KEYWORD,
    CONF_VAC_PERSONS,
    CONF_VAC_PROXIMITY,
    CONF_VENT_AWAY_OPTION,
    CONF_VENT_EFFICIENCY,
    CONF_VENT_EXTRACT,
    CONF_VENT_FAN,
    CONF_VENT_FILTER,
    CONF_VENT_HEATER,
    CONF_VENT_HOME_ENTITIES,
    CONF_VENT_HOME_OPTION,
    CONF_VENT_OUTDOOR,
    CONF_VENT_PERSONS,
    CONF_VENT_POWER,
    CONF_VENT_SUPPLY,
    CONF_VOLTAGE,
    CONF_WATER_HEATER,
    CONF_WATER_POWER,
    CONF_WATER_TEMP,
    CONF_WORKDAY,
    DEFAULT_FUSE,
    DEFAULTS,
    DOMAIN,
    HOUR_MODES,
    LIST_BUDGET_MODES,
    LIST_LIMITS,
    LIST_SWAPS,
    METER_MODES,
    NOTIFY_KINDS,
    NOTIFY_PRIORITIES,
    NOTIFY_RECEIVERS,
    OPT_ADJUST_TARGET,
    OPT_AGREEMENT,
    OPT_ALARM_DELAY,
    OPT_AUTO_MAX_TIER,
    OPT_AUTO_TRY_LOWER,
    OPT_BASE_AVG,
    OPT_BATTERY_AUTO,
    OPT_BATTERY_KWH,
    OPT_BUFFER_AUTO,
    OPT_CAR_MAX,
    OPT_CAR_MIN,
    OPT_CAR_STEP,
    OPT_CHARGE_STABLE,
    OPT_CHEAP_END,
    OPT_CHEAP_START,
    OPT_COLD_IDLE,
    OPT_COLD_LIMIT,
    OPT_COMFORT_TEMPS,
    OPT_COMFORT_TIMES,
    OPT_CONSUMPTION_TAX,
    OPT_ENOVA,
    OPT_FIRE_TEMP,
    OPT_FIXED_FEE,
    OPT_FIXED_PRICE,
    OPT_FLOOR_ALTERNATE,
    OPT_FLOOR_MAX_DROP,
    OPT_FLOOR_PEAK,
    OPT_GRID_DAY,
    OPT_GRID_NAME,
    OPT_GRID_NIGHT,
    OPT_GRID_VAT,
    OPT_HOUR_BUFFER,
    OPT_HOUR_LIMIT,
    OPT_HOUR_MODE,
    OPT_LIST_BOOST,
    OPT_LIST_BOOST_AWAY,
    OPT_LIST_BUDGET,
    OPT_LIST_BUDGET_CAR,
    OPT_LIST_BUDGET_CAR_PCT,
    OPT_LIST_BUDGET_MAX_PCT,
    OPT_LIST_BUDGET_MIN_PCT,
    OPT_LIST_BUDGET_MODE,
    OPT_LIST_BUDGET_PCT,
    OPT_LIST_COUNT,
    OPT_LIST_FIXED_COUNTS,
    OPT_LIST_LIMIT,
    OPT_LIST_SWAP,
    OPT_LIST_SWAP_DIFF,
    OPT_MARGIN,
    OPT_MARKUP,
    OPT_MAX_CURRENT,
    OPT_MAX_POWER,
    OPT_MAX_TIER,
    OPT_NEED,
    OPT_NEW_FROM,
    OPT_NORGES_CAP,
    OPT_NORGES_EX,
    OPT_NOTIFY_ACK,
    OPT_NOTIFY_ALARM_SPEAKERS,
    OPT_NOTIFY_AUTO_ACK,
    OPT_NOTIFY_BUTTON,
    OPT_NOTIFY_ENABLED,
    OPT_NOTIFY_IGNORE_SLEEP,
    OPT_NOTIFY_KINDS,
    OPT_NOTIFY_LINK,
    OPT_NOTIFY_MAX,
    OPT_NOTIFY_MIN,
    OPT_NOTIFY_REPEAT,
    OPT_NOTIFY_SAVE,
    OPT_NOTIFY_SPEAKERS,
    OPT_NOTIFY_SUBTITLE,
    OPT_PLAN_TOLERANCE,
    OPT_RESTORE_DELAY,
    OPT_SETBACK_DEG,
    OPT_SETBACK_KWH,
    OPT_SETBACK_UNTIL,
    OPT_SHED_DELAY,
    OPT_SLEEP_END,
    OPT_SLEEP_ENTITIES,
    OPT_SLEEP_HEATERS,
    OPT_SLEEP_NIGHT,
    OPT_SLEEP_START,
    OPT_SPOT_INCL_VAT,
    OPT_SPOT_TOTAL,
    OPT_STABLE_AUTO,
    OPT_STALE_CHECK,
    OPT_STEP_AUTO,
    OPT_SUPPLIER_MONTHLY,
    OPT_SUPPLIER_NAME,
    OPT_SUPPLIER_VAT,
    OPT_SUPPORT_CAP,
    OPT_SUPPORT_SHARE,
    OPT_SUPPORT_THRESHOLD,
    OPT_TIER_PRICES,
    OPT_TIERS,
    OPT_VAC_DEPART,
    OPT_VAC_FLOOR_OFF,
    OPT_VAC_FLOOR_ON,
    OPT_VAC_HEATER_ON,
    OPT_VAC_NOTIFY,
    OPT_VAC_PUMP_LEAD,
    OPT_VAC_RETURN,
    OPT_VAC_WATER,
    OPT_VAC_WATER_CHEAP,
    OPT_VAC_WATER_ON,
    OPT_VAT,
    OPT_VENT_AWAY,
    OPT_VENT_DELAY,
    OPT_WARM_LIMIT,
    OPT_WATER_DAY,
    OPT_WATER_DAY_END,
    OPT_WATER_FINISH_W,
    OPT_WATER_HOURS,
    OPT_WATER_MAX_TEMP,
    OPT_WATER_MIN_TEMP,
    OPT_WATER_MODE,
    OPT_WATER_OFF_WINDOWS,
    OPT_WATER_ORDER,
    OPT_WATER_TEMP_DROP,
    OPT_WATER_YIELD,
    VAC_WATER_MODES,
    WATER_MODES,
)
from .controller import find_power_sensor
from .notify import receiver_list, tts_receivers
from .rates import NEW, NEW_KEYS, shown
from .tariff import parse_numbers, prices_fit, tier_label


def _entities(domain: str | list[str], **kwargs: Any) -> selector.EntitySelector:
    return selector.EntitySelector(
        selector.EntitySelectorConfig(domain=domain, **kwargs)
    )


def _heaters(exclude: list[str]) -> selector.EntitySelector:
    return _entities("climate", multiple=True, exclude_entities=sorted(exclude))


SENSOR_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_HOUSE_POWER): _entities("sensor", device_class="power"),
        vol.Optional(CONF_METER_ENERGY): _entities("sensor", device_class="energy"),
        vol.Optional(CONF_METER_MODE, default="hourly"): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=METER_MODES, translation_key="meter_mode"
            )
        ),
        vol.Optional(CONF_SPOT): _entities("sensor"),
        vol.Optional(CONF_NORGES_SENSOR): _entities("sensor"),
        vol.Optional(CONF_CONSUMERS): _entities(
            "sensor", device_class="power", multiple=True
        ),
        vol.Optional(CONF_STOVE): _entities(
            "sensor", device_class="power", multiple=True
        ),
        vol.Optional(CONF_STOVE_DEVICES): selector.DeviceSelector(
            selector.DeviceSelectorConfig(
                entity=[{"domain": "sensor", "device_class": "power"}], multiple=True
            )
        ),
    }
)


LOAD_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_CURRENT): _entities("sensor", device_class="current"),
        vol.Optional(CONF_VOLTAGE): _entities("sensor", device_class="voltage"),
        vol.Required(CONF_FUSE, default=DEFAULT_FUSE): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=10,
                max=125,
                step=1,
                unit_of_measurement="A",
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Optional(CONF_LABEL_LOW): selector.LabelSelector(),
        vol.Optional(CONF_LABEL_MEDIUM): selector.LabelSelector(),
    }
)

CHARGER_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_CHARGER): selector.DeviceSelector(
            selector.DeviceSelectorConfig(integration="easee")
        ),
        vol.Optional(CONF_CHARGER_STATUS): _entities("sensor"),
        vol.Optional(CONF_CHARGER_POWER): _entities("sensor", device_class="power"),
        vol.Optional(CONF_SOC): _entities("sensor", device_class="battery"),
        vol.Optional(CONF_WORKDAY): _entities("binary_sensor"),
        vol.Optional(CONF_CHARGER_CAP): _entities(["sensor", "input_number", "number"]),
        vol.Optional(CONF_PRICE): _entities("sensor"),
    }
)


EXTRAS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_WATER_HEATER): _entities(
            ["switch", "input_boolean", "water_heater", "climate"]
        ),
        vol.Optional(CONF_WATER_POWER): _entities("sensor", device_class="power"),
        vol.Optional(CONF_WATER_TEMP): _entities("sensor", device_class="temperature"),
        vol.Optional(CONF_COMFORT): _entities("climate"),
        vol.Optional(CONF_SETBACK_ENTITIES): _entities("climate", multiple=True),
        vol.Optional(CONF_OUTDOOR_TEMP): _entities(
            "sensor", device_class="temperature"
        ),
    }
)


SMOKE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_SMOKE): _entities(
            "binary_sensor", multiple=True, device_class=["smoke", "heat", "gas"]
        ),
    }
)

# Dører og vinduer for én ovn
OPENING = _entities(
    "binary_sensor",
    multiple=True,
    device_class=["door", "window", "opening", "garage_door"],
)

VENT_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_VENT_FAN): _entities("select"),
        vol.Optional(CONF_VENT_POWER): _entities("sensor", device_class="power"),
        vol.Optional(CONF_VENT_PERSONS): _entities("person", multiple=True),
        vol.Optional(CONF_VENT_HOME_ENTITIES): _entities(
            ["input_boolean", "switch", "binary_sensor"], multiple=True
        ),
    }
)


def vent_details_schema(options: list[str]) -> vol.Schema:
    """Trinn hjemme og borte, og sensorene fra aggregatet."""
    return vol.Schema(
        {
            vol.Optional(CONF_VENT_HOME_OPTION): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options)
            ),
            vol.Optional(CONF_VENT_AWAY_OPTION): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options)
            ),
            vol.Optional(CONF_VENT_HEATER): _entities(["sensor", "binary_sensor"]),
            vol.Optional(CONF_VENT_SUPPLY): _entities(
                "sensor", device_class="temperature"
            ),
            vol.Optional(CONF_VENT_OUTDOOR): _entities(
                "sensor", device_class="temperature"
            ),
            vol.Optional(CONF_VENT_EXTRACT): _entities(
                "sensor", device_class="temperature"
            ),
            vol.Optional(CONF_VENT_EFFICIENCY): _entities("sensor"),
            vol.Optional(CONF_VENT_FILTER): _entities("binary_sensor"),
        }
    )


def validate_load(data: dict[str, Any]) -> dict[str, str]:
    """Lader krever måling, status og effekt."""
    if not data.get(CONF_CHARGER):
        return {}
    if not (data.get(CONF_CURRENT) or data.get(CONF_HOUSE_POWER)):
        return {"base": "charger_needs_meter"}
    if not (data.get(CONF_CHARGER_STATUS) and data.get(CONF_CHARGER_POWER)):
        return {"base": "charger_incomplete"}
    return {}


def _number(minimum: float, maximum: float, step: float, unit: str) -> Any:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=step,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


class EffektstyringConfigFlow(ConfigFlow, domain=DOMAIN):
    """Veiviser: velg ovner, deretter sensorer, sikring, lader og ekstra."""

    VERSION = 2
    MINOR_VERSION = 5

    def __init__(self) -> None:
        """Samle data mellom stegene."""
        self._data: dict[str, Any] = {}
        self._title = "Effektstyring"

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Innstillinger."""
        return EffektstyringOptionsFlow()

    def _own_entry_id(self) -> str | None:
        if self.source == "reconfigure":
            return self._get_reconfigure_entry().entry_id
        return None

    def _used_elsewhere(self) -> set[str]:
        """Ovner som allerede er i en annen oppføring."""
        used: set[str] = set()
        for entry in self._async_current_entries():
            if entry.entry_id != self._own_entry_id():
                used |= set(entry.data.get(CONF_HEATERS) or [])
        return used

    def _validate_heaters(self, heaters: list[str] | None) -> dict[str, str]:
        chosen = set(heaters or [])
        if not chosen:
            return {"base": "empty_group"}
        if chosen & self._used_elsewhere():
            return {"base": "heater_in_use"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Steg 1: navn og ovner."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._validate_heaters(user_input.get(CONF_HEATERS))
            if not errors:
                self._title = user_input.pop(CONF_NAME).strip() or self._title
                self._data = {**self._data, **user_input}
                return await self.async_step_sensors()

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=self._title): str,
                vol.Required(CONF_HEATERS): _heaters(list(self._used_elsewhere())),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Steg 2: husets effekt (valgfritt)."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_heater_power()
        return self.async_show_form(step_id="sensors", data_schema=SENSOR_SCHEMA)

    def _power_schema(self, heaters: list[str]) -> vol.Schema:
        return vol.Schema(
            {
                vol.Optional(heater): _entities("sensor", device_class="power")
                for heater in heaters
            }
        )

    def _power_suggestions(
        self, heaters: list[str], current: dict[str, str]
    ) -> dict[str, str]:
        found = {}
        for heater in heaters:
            if sensor := current.get(heater) or find_power_sensor(self.hass, heater):
                found[heater] = sensor
        return found

    async def async_step_heater_power(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Effektsensor per ovn og gulvvarme (forslag fra samme enhet)."""
        heaters = list(self._data[CONF_HEATERS])
        heaters += [e for e in self._data.get(CONF_VAC_EXTRA) or [] if e not in heaters]
        current = self._data.get(CONF_HEATER_POWER) or {}
        found = self._power_suggestions(heaters, current)
        reconfigure = self.source == "reconfigure"
        # Første oppsett: spør bare om ovnene der sensoren ikke ble funnet
        ask = heaters if reconfigure else [h for h in heaters if h not in found]
        if user_input is None and not ask:
            user_input = {}
        if user_input is not None:
            chosen = {} if reconfigure else dict(found)
            chosen.update({k: v for k, v in user_input.items() if k in heaters and v})
            self._data[CONF_HEATER_POWER] = chosen
            if reconfigure:
                return await self.async_step_reconfigure()
            return await self.async_step_load()
        return self.async_show_form(
            step_id="heater_power",
            data_schema=self.add_suggested_values_to_schema(
                self._power_schema(ask), found
            ),
            description_placeholders={
                "found": ", ".join(self._name(h) for h in heaters if h in found) or "–"
            },
        )

    def _name(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    async def async_step_load(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Steg 3: sikring og prioriterte laster."""
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_charger()
        return self.async_show_form(step_id="load", data_schema=LOAD_SCHEMA)

    async def async_step_charger(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Steg 4: billader (valgfritt)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = validate_load({**self._data, **user_input})
            if not errors:
                self._data.update(user_input)
                return await self.async_step_extras()
        return self.async_show_form(
            step_id="charger",
            data_schema=self.add_suggested_values_to_schema(
                CHARGER_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_extras(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Steg 6: bereder og varmepumpe (valgfritt)."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._title,
                data={**self._data, **user_input},
                options=dict(DEFAULTS),
            )
        return self.async_show_form(step_id="extras", data_schema=EXTRAS_SCHEMA)

    # ------------------------------------------------------------ konfigurer på nytt

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Meny: velg hva som skal endres, lagre til slutt."""
        if not self._data or CONF_HEATERS not in self._data:
            self._data = dict(self._get_reconfigure_entry().data)
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=[
                "re_heaters",
                "re_sensors",
                "re_load",
                "re_charger",
                "re_extras",
                "re_safety",
                "re_vacation",
                "re_ventilation",
                "re_save",
            ],
        )

    def _re_form(
        self, step_id: str, schema: vol.Schema, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, self._data),
            errors=errors or {},
        )

    def _re_update(self, schema: vol.Schema, user_input: dict[str, Any]) -> None:
        """Ta inn skjemaet; tomme valgfrie felt fjernes."""
        for key in schema.schema:
            name = str(key)
            if name in user_input:
                self._data[name] = user_input[name]
            else:
                self._data.pop(name, None)

    async def async_step_re_heaters(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ovnene, så effektsensor per ovn."""
        schema = vol.Schema(
            {vol.Required(CONF_HEATERS): _heaters(list(self._used_elsewhere()))}
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._validate_heaters(user_input.get(CONF_HEATERS))
            if not errors:
                self._re_update(schema, user_input)
                return await self.async_step_heater_power()
        return self._re_form("re_heaters", schema, errors)

    async def async_step_re_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Måling, priser og forbrukere."""
        if user_input is not None:
            self._re_update(SENSOR_SCHEMA, user_input)
            return await self.async_step_reconfigure()
        return self._re_form("re_sensors", SENSOR_SCHEMA)

    async def async_step_re_load(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sikring og utkobling."""
        if user_input is not None:
            self._re_update(LOAD_SCHEMA, user_input)
            return await self.async_step_reconfigure()
        return self._re_form("re_load", LOAD_SCHEMA)

    async def async_step_re_charger(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Billader."""
        errors: dict[str, str] = {}
        if user_input is not None:
            trial = dict(self._data)
            for key in CHARGER_SCHEMA.schema:
                trial.pop(str(key), None)
            errors = validate_load({**trial, **user_input})
            if not errors:
                self._re_update(CHARGER_SCHEMA, user_input)
                return await self.async_step_reconfigure()
        return self._re_form("re_charger", CHARGER_SCHEMA, errors)

    async def async_step_re_extras(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Bereder, komfort og nattsenk."""
        if user_input is not None:
            self._re_update(EXTRAS_SCHEMA, user_input)
            return await self.async_step_reconfigure()
        return self._re_form("re_extras", EXTRAS_SCHEMA)

    async def async_step_re_safety(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Røykvarslere, og dører og vinduer per ovn."""
        heaters = list(self._data.get(CONF_HEATERS) or [])
        schema = SMOKE_SCHEMA.extend({vol.Optional(h): OPENING for h in heaters})
        if user_input is not None:
            smoke = user_input.get(CONF_SMOKE) or []
            if smoke:
                self._data[CONF_SMOKE] = smoke
            else:
                self._data.pop(CONF_SMOKE, None)
            openings = {h: user_input[h] for h in heaters if user_input.get(h)}
            if openings:
                self._data[CONF_OPENINGS] = openings
            else:
                self._data.pop(CONF_OPENINGS, None)
            return await self.async_step_reconfigure()
        current = {
            **(
                {CONF_SMOKE: self._data[CONF_SMOKE]}
                if self._data.get(CONF_SMOKE)
                else {}
            ),
            **(self._data.get(CONF_OPENINGS) or {}),
        }
        return self.async_show_form(
            step_id="re_safety",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            description_placeholders={
                "heaters": ", ".join(f"{self._name(h)} = {h}" for h in heaters) or "–"
            },
        )

    async def async_step_re_vacation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ferie: kalender, personer, Proximity og ekstra termostater."""
        heaters = list(self._data.get(CONF_HEATERS) or [])
        schema = vol.Schema(
            {
                vol.Optional(CONF_VAC_EXTRA): _entities(
                    "climate", multiple=True, exclude_entities=heaters
                ),
                vol.Optional(CONF_VAC_CALENDAR): _entities("calendar"),
                vol.Optional(CONF_VAC_KEYWORD): selector.TextSelector(),
                vol.Optional(CONF_VAC_PERSONS): _entities("person", multiple=True),
                vol.Optional(CONF_VAC_PROXIMITY): _entities(
                    "sensor", multiple=True, device_class="distance"
                ),
            }
        )
        if user_input is not None:
            self._re_update(schema, user_input)
            if self._data.get(CONF_VAC_EXTRA):
                # Effektsensor for gulvvarmen (vises i Ovner og Av og på)
                return await self.async_step_heater_power()
            return await self.async_step_reconfigure()
        return self._re_form("re_vacation", schema)

    async def async_step_re_ventilation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ventilasjon: viftetrinn, effekt og hvem som må være ute."""
        if user_input is not None:
            self._re_update(VENT_SCHEMA, user_input)
            if self._data.get(CONF_VENT_FAN):
                return await self.async_step_re_ventilation_details()
            for key in VENT_DETAILS:
                self._data.pop(key, None)
            return await self.async_step_reconfigure()
        return self._re_form("re_ventilation", VENT_SCHEMA)

    async def async_step_re_ventilation_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Trinn hjemme og borte, og sensorer fra aggregatet (foreslått)."""
        fan = self._data[CONF_VENT_FAN]
        state = self.hass.states.get(fan)
        options = list(state.attributes.get("options") or []) if state else []
        schema = vent_details_schema(options)
        if user_input is not None:
            self._re_update(schema, user_input)
            return await self.async_step_reconfigure()
        suggested = {**vent_suggestions(self.hass, fan, options), **self._data}
        return self.async_show_form(
            step_id="re_ventilation_details",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
        )

    async def async_step_re_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Lagre og start på nytt."""
        errors = validate_load(self._data)
        if errors:
            return self._re_form("re_charger", CHARGER_SCHEMA, errors)
        return self.async_update_and_abort(
            self._get_reconfigure_entry(), data=self._data
        )


VENT_DETAILS = (
    CONF_VENT_HOME_OPTION,
    CONF_VENT_AWAY_OPTION,
    CONF_VENT_HEATER,
    CONF_VENT_SUPPLY,
    CONF_VENT_OUTDOOR,
    CONF_VENT_EXTRACT,
    CONF_VENT_EFFICIENCY,
    CONF_VENT_FILTER,
)

# Ord i entitets-ID som peker på sensorene til et aggregat (norsk og engelsk)
_VENT_WORDS = {
    CONF_VENT_HEATER: ("varmer_kapasitet", "heater", "ettervarme", "reheat"),
    CONF_VENT_SUPPLY: ("tilluft_etter", "tilluft_temp", "supply_air", "tilluft"),
    CONF_VENT_OUTDOOR: ("_ute", "outdoor", "friskluft", "uteluft"),
    CONF_VENT_EXTRACT: ("t3_avtrekk", "avtrekk_temp", "extract_air", "avtrekk"),
    CONF_VENT_EFFICIENCY: ("gjenvinner_virkningsgrad", "virkningsgrad", "efficiency"),
    CONF_VENT_FILTER: ("filteralarm", "filter"),
}


def vent_suggestions(hass: Any, fan: str, options: list[str]) -> dict[str, Any]:
    """Foreslå sensorer fra samme enhet som viften, og trinnene."""
    out: dict[str, Any] = {}
    if len(options) >= 2:
        out[CONF_VENT_AWAY_OPTION] = options[0]
        out[CONF_VENT_HOME_OPTION] = options[1]
    entry = er.async_get(hass).async_get(fan)
    if entry is None or entry.device_id is None:
        return out
    siblings = [
        e.entity_id
        for e in er.async_entries_for_device(er.async_get(hass), entry.device_id)
    ]
    for key, words in _VENT_WORDS.items():
        domain = "binary_sensor" if key == CONF_VENT_FILTER else "sensor"
        for word in words:
            found = [
                e
                for e in siblings
                if e.startswith(f"{domain}.")
                and word in e
                and not e.endswith(("_hastighet", "_settpunkt", "_ra"))
            ]
            if found:
                out[key] = sorted(found)[0]
                break
    return out


def _time() -> Any:
    return selector.TimeSelector()


def _text() -> Any:
    return selector.TextSelector()


def _priority(multiple: bool = False) -> Any:
    """Info, advarsel og alarm (én eller flere)."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=NOTIFY_PRIORITIES,
            multiple=multiple,
            translation_key="notify_level" if multiple else "notify_priority",
        )
    )


OPTION_SECTIONS: dict[str, dict[str, Any]] = {
    "rotation": {
        OPT_LIST_LIMIT: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=LIST_LIMITS, translation_key="list_limit"
            )
        ),
        OPT_LIST_COUNT: _number(1, 30, 1, "ovner"),
        OPT_LIST_FIXED_COUNTS: selector.BooleanSelector(),
        OPT_LIST_BUDGET_MODE: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=LIST_BUDGET_MODES, translation_key="list_budget_mode"
            )
        ),
        OPT_LIST_BUDGET: _number(0, 30000, 100, "W"),
        OPT_LIST_BUDGET_CAR: _number(0, 30000, 100, "W"),
        OPT_LIST_BUDGET_PCT: _number(5, 100, 5, "%"),
        OPT_LIST_BUDGET_CAR_PCT: _number(0, 100, 5, "%"),
        OPT_LIST_BUDGET_MIN_PCT: _number(5, 100, 5, "%"),
        OPT_LIST_BUDGET_MAX_PCT: _number(5, 100, 5, "%"),
        OPT_LIST_BOOST: _number(0, 10000, 100, "W"),
        OPT_LIST_BOOST_AWAY: _number(0, 10000, 100, "W"),
        vol.Optional(OPT_SLEEP_HEATERS): _entities("climate", multiple=True),
        vol.Optional(OPT_SLEEP_ENTITIES): _entities(
            ["binary_sensor", "input_boolean", "switch"], multiple=True
        ),
        OPT_SLEEP_NIGHT: selector.BooleanSelector(),
        OPT_SLEEP_START: _time(),
        OPT_SLEEP_END: _time(),
        OPT_LIST_SWAP: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=LIST_SWAPS, translation_key="list_swap"
            )
        ),
        OPT_LIST_SWAP_DIFF: _number(0.2, 5, 0.1, "°"),
        OPT_NEED: _number(0, 3, 0.1, "°"),
        OPT_COLD_LIMIT: _number(0, 15, 0.1, "°"),
        OPT_WARM_LIMIT: _number(0, 15, 0.1, "°"),
        OPT_ALARM_DELAY: _number(0, 720, 1, "min"),
        OPT_COLD_IDLE: selector.BooleanSelector(),
        OPT_FIRE_TEMP: _number(0, 90, 1, "°C"),
        OPT_VENT_AWAY: selector.BooleanSelector(),
        OPT_VENT_DELAY: _number(0, 240, 1, "min"),
        OPT_FLOOR_ALTERNATE: selector.BooleanSelector(),
        OPT_FLOOR_MAX_DROP: _number(0.5, 3, 0.5, "°C"),
        OPT_FLOOR_PEAK: selector.BooleanSelector(),
    },
    "limits": {
        OPT_MAX_CURRENT: _number(10, 125, 1, "A"),
        OPT_MAX_POWER: _number(0, 50000, 100, "W"),
        OPT_HOUR_MODE: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=HOUR_MODES, translation_key="hour_mode"
            )
        ),
        OPT_HOUR_LIMIT: _number(0, 100, 0.1, "kWh"),
        # Trinnene kommer fra kapasitetsleddet (se tier_options)
        vol.Optional(OPT_MAX_TIER): None,
        vol.Optional(OPT_AUTO_MAX_TIER): None,
        OPT_AUTO_TRY_LOWER: selector.BooleanSelector(),
        OPT_BUFFER_AUTO: selector.BooleanSelector(),
        OPT_HOUR_BUFFER: _number(0, 5, 0.1, "kWh"),
        OPT_STABLE_AUTO: selector.BooleanSelector(),
        OPT_CHARGE_STABLE: _number(0, 5, 0.1, "kWh"),
        OPT_ADJUST_TARGET: _number(1, 60, 1, "per time"),
        OPT_BASE_AVG: _number(0.5, 10, 0.5, "min"),
        OPT_SHED_DELAY: _number(0, 300, 1, "s"),
        OPT_RESTORE_DELAY: _number(1, 120, 1, "min"),
        OPT_MARGIN: _number(0, 10000, 100, "W"),
    },
    # Strømselskapet: avtalen og påslaget
    "supplier": {
        OPT_SUPPLIER_NAME: _text(),
        OPT_AGREEMENT: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=AGREEMENTS, translation_key="agreement"
            )
        ),
        OPT_MARKUP: _number(0, 500, "any", "øre/kWh"),
        OPT_SUPPLIER_MONTHLY: _number(0, 2000, "any", "kr"),
        OPT_FIXED_PRICE: _number(0, 1000, "any", "øre/kWh"),
        OPT_SUPPLIER_VAT: selector.BooleanSelector(),
    },
    # Nettselskapet: energiledd, fastledd og kapasitetsledd
    "tariff": {
        OPT_GRID_NAME: _text(),
        OPT_GRID_DAY: _number(0, 500, "any", "øre/kWh"),
        OPT_GRID_NIGHT: _number(0, 500, "any", "øre/kWh"),
        OPT_FIXED_FEE: _number(0, 5000, "any", "kr"),
        OPT_TIERS: _text(),
        OPT_TIER_PRICES: _text(),
        OPT_GRID_VAT: selector.BooleanSelector(),
    },
    # Staten: Norgespris, avgifter, mva og strømstøtte
    "price": {
        OPT_NORGES_EX: _number(0, 500, "any", "øre/kWh"),
        OPT_NORGES_CAP: _number(0, 100000, 100, "kWh"),
        OPT_CONSUMPTION_TAX: _number(0, 100, "any", "øre/kWh"),
        OPT_ENOVA: _number(0, 100, "any", "øre/kWh"),
        OPT_VAT: _number(0, 50, 1, "%"),
        OPT_SUPPORT_THRESHOLD: _number(0, 500, "any", "øre/kWh"),
        OPT_SUPPORT_SHARE: _number(0, 100, 1, "%"),
        OPT_SUPPORT_CAP: _number(0, 100000, 100, "kWh"),
        OPT_SPOT_INCL_VAT: selector.BooleanSelector(),
        OPT_SPOT_TOTAL: selector.BooleanSelector(),
    },
    # Nye satser fra en dato, f.eks. ved nyttår. Tomme felt endres ikke.
    "new_rates": {
        vol.Optional(OPT_NEW_FROM): selector.DateSelector(),
        vol.Optional(NEW[OPT_TIER_PRICES]): _text(),
        vol.Optional(NEW[OPT_GRID_DAY]): _number(0, 500, "any", "øre/kWh"),
        vol.Optional(NEW[OPT_GRID_NIGHT]): _number(0, 500, "any", "øre/kWh"),
        vol.Optional(NEW[OPT_NORGES_EX]): _number(0, 500, "any", "øre/kWh"),
        vol.Optional(NEW[OPT_CONSUMPTION_TAX]): _number(0, 100, "any", "øre/kWh"),
        vol.Optional(NEW[OPT_SUPPORT_THRESHOLD]): _number(0, 500, "any", "øre/kWh"),
    },
    "car": {
        OPT_CAR_MIN: _number(6, 16, 1, "A"),
        OPT_CAR_MAX: _number(6, 32, 1, "A"),
        OPT_STEP_AUTO: selector.BooleanSelector(),
        OPT_CAR_STEP: _number(1, 10, 1, "A"),
        OPT_CHEAP_START: _number(0, 23, 1, "h"),
        OPT_CHEAP_END: _number(0, 23, 1, "h"),
        OPT_PLAN_TOLERANCE: _number(0, 100, 0.5, "øre/kWh"),
        OPT_BATTERY_AUTO: selector.BooleanSelector(),
        OPT_BATTERY_KWH: _number(10, 200, 1, "kWh"),
    },
    "water": {
        OPT_WATER_MODE: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=WATER_MODES, translation_key="water_mode"
            )
        ),
        OPT_WATER_DAY: selector.BooleanSelector(),
        OPT_WATER_DAY_END: _number(10, 22, 0.5, "kl."),
        OPT_WATER_TEMP_DROP: _number(2, 30, 1, "°C"),
        OPT_WATER_OFF_WINDOWS: _text(),
        OPT_WATER_ORDER: selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=["last", "first"], translation_key="water_order"
            )
        ),
        OPT_WATER_YIELD: selector.BooleanSelector(),
        OPT_WATER_FINISH_W: _number(0, 500, 5, "W"),
        OPT_WATER_HOURS: _number(0, 24, 0.5, "h"),
        OPT_WATER_MIN_TEMP: _number(30, 80, 1, "°C"),
        OPT_WATER_MAX_TEMP: _number(40, 90, 1, "°C"),
    },
    "comfort": {
        **{
            key: (_time() if key.endswith("time") else _number(5, 30, 0.5, "°C"))
            for pair in zip(OPT_COMFORT_TIMES, OPT_COMFORT_TEMPS, strict=True)
            for key in pair
        },
        OPT_SETBACK_DEG: _number(0.5, 6, 0.5, "°"),
        OPT_SETBACK_KWH: _number(1, 80, 1, "kWh"),
        OPT_SETBACK_UNTIL: _time(),
    },
    "notify": {
        vol.Required(OPT_NOTIFY_ENABLED): selector.BooleanSelector(),
        vol.Required(OPT_NOTIFY_MIN): _priority(),
        # Mottakerne fylles med push-mottakerne i TTS-soner (se async_step_init)
        **{vol.Optional(key): None for key in NOTIFY_RECEIVERS.values()},
        vol.Required(OPT_NOTIFY_SPEAKERS): _priority(multiple=True),
        vol.Required(OPT_NOTIFY_IGNORE_SLEEP): _priority(multiple=True),
        vol.Required(OPT_NOTIFY_ACK): _priority(multiple=True),
        vol.Required(OPT_NOTIFY_AUTO_ACK): selector.BooleanSelector(),
        vol.Optional(OPT_NOTIFY_REPEAT): _number(0, 60, 1, "min"),
        vol.Optional(OPT_NOTIFY_MAX): _number(0, 1440, 5, "min"),
        vol.Required(OPT_NOTIFY_ALARM_SPEAKERS): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=ALARM_SPEAKER_MODES, translation_key="notify_alarm_speakers"
            )
        ),
        vol.Required(OPT_NOTIFY_SAVE): _priority(multiple=True),
        vol.Required(OPT_NOTIFY_SUBTITLE): selector.BooleanSelector(),
        vol.Required(OPT_NOTIFY_LINK): selector.BooleanSelector(),
        vol.Required(OPT_NOTIFY_BUTTON): selector.BooleanSelector(),
        vol.Required(OPT_NOTIFY_KINDS): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=NOTIFY_KINDS, multiple=True, translation_key="notify_kinds"
            )
        ),
        vol.Required(OPT_STALE_CHECK): selector.BooleanSelector(),
    },
}

# Ferie: tider og bereder (termostatene stilles på Ferie-fanen)
OPTION_SECTIONS["vacation"] = {
    OPT_VAC_DEPART: _time(),
    OPT_VAC_RETURN: _time(),
    OPT_VAC_WATER: selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=VAC_WATER_MODES, translation_key="vacation_water"
        )
    ),
    OPT_VAC_WATER_CHEAP: _number(1, 12, 1, "t"),
    OPT_VAC_WATER_ON: _number(1, 24, 0.5, "t"),
    OPT_VAC_FLOOR_OFF: _number(0, 24, 0.5, "t"),
    OPT_VAC_FLOOR_ON: _number(1, 48, 0.5, "t"),
    OPT_VAC_HEATER_ON: _number(0.5, 24, 0.5, "t"),
    OPT_VAC_PUMP_LEAD: _number(0, 12, 0.5, "t"),
    vol.Optional(OPT_VAC_NOTIFY): None,
}
NOTIFY_LISTS = (*NOTIFY_RECEIVERS.values(), OPT_VAC_NOTIFY)


def _notify_list(value: Any) -> list[str]:
    """Liste med mottakere (`mobile_app_x`) uten «notify.» foran."""
    return receiver_list(value)


TIER_FIRST = {
    OPT_MAX_TIER: ("auto", "Automatisk (bli i dagens trinn)"),
    OPT_AUTO_MAX_TIER: ("none", "Ingen grense"),
}


# Feltene med trinnpriser: må passe med trinngrensene
TIER_PRICE_KEYS = (OPT_TIER_PRICES, NEW[OPT_TIER_PRICES])


def _tier_prices_wrong(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Trinnpriser som ikke passer med grensene, når noe av det er endret."""
    keys = (OPT_TIERS, *TIER_PRICE_KEYS)
    if all(before.get(k) == after.get(k) for k in keys):
        return False
    return not all(prices_fit(after.get(k), after[OPT_TIERS]) for k in TIER_PRICE_KEYS)


def tier_options(tiers_text: Any, key: str = OPT_MAX_TIER) -> list[dict[str, str]]:
    """Valgene for maks trinn: automatisk eller et trinn (lagres som indeks)."""
    tiers = parse_numbers(tiers_text)
    first, label = TIER_FIRST[key]
    return [
        {"value": first, "label": label},
        *(
            {"value": str(i), "label": tier_label(i, tiers)}
            for i in range(len(tiers) + 1)
        ),
    ]


def _tier_selector(tiers_text: Any, key: str = OPT_MAX_TIER) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=tier_options(tiers_text, key),
            translation_key=key,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _receiver_selector(choices: list[str]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=choices,
            multiple=True,
            custom_value=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


class EffektstyringOptionsFlow(OptionsFlow):
    """Innstillinger i sammenleggbare seksjoner."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vis innstillinger."""
        errors: dict[str, str] = {}
        if user_input is not None:
            flat: dict[str, Any] = {}
            for key, value in user_input.items():
                if isinstance(value, dict):
                    flat.update(value)
                else:
                    flat[key] = value
            # Tømte valgfrie felt skal fjernes, ikke beholde gammel verdi
            for fields in OPTION_SECTIONS.values():
                for key in fields:
                    if isinstance(key, vol.Optional) and str(key) not in flat:
                        flat[str(key)] = ""
            # Urørte felt for nye satser lagres ikke: da følger de satsene som er
            # kjent, også i senere versjoner
            before = shown(self.config_entry.options)
            for key in NEW_KEYS:
                if flat.get(key) == before[key]:
                    flat.pop(key, None)
            stored = {**DEFAULTS, **self.config_entry.options}
            if _tier_prices_wrong(stored, {**stored, **flat}):
                errors["base"] = "tier_prices"
        if user_input is not None and not errors:
            for key in NOTIFY_LISTS:
                flat[key] = _notify_list(flat.get(key))
            for key, (first, _label) in TIER_FIRST.items():
                if flat.get(key) in (None, ""):
                    flat[key] = first
            for key in (OPT_SLEEP_HEATERS, OPT_SLEEP_ENTITIES):
                if flat.get(key) in (None, ""):
                    flat[key] = []
            for key in (
                OPT_SLEEP_START,
                OPT_SLEEP_END,
                OPT_SETBACK_UNTIL,
                *OPT_COMFORT_TIMES,
                OPT_VAC_DEPART,
                OPT_VAC_RETURN,
            ):
                if isinstance(flat.get(key), str):
                    flat[key] = flat[key][:5]
            # Behold verdier som styres fra entiteter (lademodus o.l.)
            return self.async_create_entry(data={**self.config_entry.options, **flat})
        options = self.config_entry.options
        current = {**DEFAULTS, **options, **shown(options)}
        chosen = [n for k in NOTIFY_LISTS for n in _notify_list(current.get(k))]
        choices = sorted({*tts_receivers(self.hass), *chosen})
        schema: dict[Any, Any] = {}
        suggested: dict[str, dict[str, Any]] = {}
        for name, fields in OPTION_SECTIONS.items():
            inner = {}
            for key, field in fields.items():
                raw = str(key)
                marker = key if isinstance(key, vol.Marker) else vol.Required(raw)
                if field is None and raw in TIER_FIRST:
                    field = _tier_selector(current.get(OPT_TIERS), raw)
                elif field is None:
                    field = _receiver_selector(choices)
                inner[marker] = field
            schema[vol.Required(name)] = section(
                vol.Schema(inner), {"collapsed": name not in ("limits",)}
            )
            suggested[name] = {
                str(k): current.get(str(k))
                for k in fields
                if current.get(str(k)) not in (None, "", [])
            }
        return self.async_show_form(
            step_id="init",
            # Ved feil: behold det som er skrevet
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), user_input or suggested
            ),
            errors=errors,
        )
