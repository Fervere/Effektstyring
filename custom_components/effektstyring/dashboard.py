"""Lager ferdig dashboard-YAML med brukerens egne entiteter."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, GROUPS, OPT_HOUR_LIMIT
from .controller import RotationController
from .entity import heater_name

GROUP_COLORS = {"a": "#008FFB", "b": "#FF4560"}
HOUSE_COLOR = "#7CB342"
LINE_COLORS = [
    "#008FFB",
    "#FF4560",
    "#7CB342",
    "#FEB019",
    "#775DD0",
    "#00BCD4",
    "#8D6E63",
    "#EC407A",
]
FULL = {"columns": "full"}


def build_dashboard(controller: RotationController, apex: bool) -> dict[str, Any]:
    """Bygg en komplett visning."""
    hass = controller.hass
    registry = er.async_get(hass)
    entry_id = controller.entry.entry_id

    def eid(platform: str, key: str) -> str | None:
        """Slå opp faktisk entity_id (tåler omdøping, hopper over deaktiverte)."""
        found = registry.async_get_entity_id(platform, DOMAIN, f"{entry_id}_{key}")
        if found is None or registry.entities[found].disabled:
            return None
        return found

    def present(*items: str | None) -> list[str]:
        return [i for i in items if i]

    def section(title: str, cards: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "type": "grid",
            "column_span": 4,
            "cards": [{"type": "heading", "heading": title}, *cards],
        }

    def chart(
        title: str,
        series: list[dict[str, Any]],
        span: str,
        unit: str,
        yaxis: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        grid: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        series = [s for s in series if s.get("entity")]
        if not apex:
            return {
                "type": "history-graph",
                "title": title,
                "hours_to_show": 24,
                "entities": [
                    {"entity": s["entity"], "name": s["name"]} for s in series
                ],
                "grid_options": grid or FULL,
            }
        return {
            "type": "custom:apexcharts-card",
            "header": {
                "show": True,
                "title": title,
                "show_states": True,
                "colorize_states": True,
            },
            "graph_span": span,
            "update_interval": "1m",
            "all_series_config": {
                "type": "line",
                "curve": "straight",
                "stroke_width": 2,
                "group_by": {"func": "avg", "duration": "1m"},
            },
            "yaxis": [
                {
                    "decimals": 0,
                    "apex_config": {"title": {"text": unit}},
                    **(yaxis or {}),
                }
            ],
            "series": series,
            "grid_options": grid or FULL,
            **(extra or {}),
        }

    unit = str(hass.config.units.temperature_unit)
    sections: list[dict[str, Any]] = []

    tiles = present(
        eid("sensor", "status"),
        eid("sensor", "active_group"),
        eid("sensor", "next_rotation"),
        eid("switch", "enabled"),
        eid("select", "interval"),
        eid("button", "rotate"),
        eid("button", "all_on"),
        eid("binary_sensor", "problem"),
        eid("switch", "demand"),
        eid("sensor", "heater_budget"),
        eid("sensor", "extra_heaters"),
    )
    sections.append(section("Styring", [{"type": "tile", "entity": e} for e in tiles]))

    load = controller.load
    if load.active:
        load_tiles = present(
            eid("binary_sensor", "load_active"),
            eid("sensor", "load_level"),
            eid("sensor", "allowed_power"),
            eid("sensor", "free_power"),
            eid("number", "max_current"),
            eid("number", "max_power"),
            eid("number", "hour_limit"),
            eid("sensor", "capacity"),
            eid("button", "restore_loads"),
            eid("binary_sensor", "measurement_fault"),
        )
        load_series = [
            {
                "entity": controller.house_source,
                "name": "Hus total",
                "color": HOUSE_COLOR,
            },
            {
                "entity": eid("sensor", "allowed_power"),
                "name": "Tillatt",
                "color": "#FF4560",
                **({"curve": "stepline"} if apex else {}),
            },
        ]
        if load.charger_power_source:
            load_series.append(
                {
                    "entity": load.charger_power_source,
                    "name": "Billader",
                    "color": "#775DD0",
                }
            )
        cards: list[dict[str, Any]] = [
            {"type": "tile", "entity": e} for e in load_tiles
        ]
        if controller.house_source:
            cards.append(
                chart(
                    "Forbruk mot grense (W)", load_series, "6h", "W", yaxis={"min": 0}
                )
            )
        sections.append(section("Laststyring", cards))
        if hour_allows := eid("sensor", "hour_allows"):
            tariff_tiles = present(
                eid("sensor", "capacity_tier"),
                eid("sensor", "capacity_cost"),
                hour_allows,
                eid("sensor", "capacity"),
                eid("switch", "auto_hour"),
                eid("sensor", "week_stats"),
                eid("button", "summary"),
            )
            sections.append(
                section(
                    "Kapasitetsledd",
                    [
                        *({"type": "tile", "entity": e} for e in tariff_tiles),
                        {
                            "type": "markdown",
                            "content": (
                                "{{ state_attr('" + hour_allows + "', 'reason') }}"
                            ),
                            "grid_options": FULL,
                        },
                    ],
                )
            )
        if load.water.configured:
            sections.append(
                section(
                    "Varmtvannsbereder",
                    [
                        {"type": "tile", "entity": e}
                        for e in present(
                            load.water.entity_id,
                            eid("sensor", "water_status"),
                            eid("sensor", "water_hours"),
                            load.water.temp_source,
                            load.water.power_source,
                        )
                    ],
                )
            )
        if load.comfort.configured:
            sections.append(
                section(
                    "Komfort",
                    [
                        {"type": "tile", "entity": e}
                        for e in present(
                            load.comfort.entity,
                            eid("switch", "comfort"),
                            eid("switch", "setback"),
                            eid("binary_sensor", "setback_active"),
                        )
                    ],
                )
            )
        if load.charger:
            charger_tiles = present(
                eid("select", "charge_mode"),
                eid("time", "departure"),
                eid("sensor", "charge_plan"),
                eid("sensor", "charge_status"),
                eid("sensor", "charger_current"),
                eid("number", "car_max_amps"),
                eid("number", "target_soc"),
                eid("number", "min_soc"),
                load.charger_status,
                load.soc_source,
            )
            charger_series = [
                {
                    "entity": eid("sensor", "charger_current"),
                    "name": "Satt",
                    "color": "#775DD0",
                    **({"curve": "stepline"} if apex else {}),
                }
            ]
            sections.append(
                section(
                    "Billading",
                    [
                        *({"type": "tile", "entity": e} for e in charger_tiles),
                        chart(
                            "Ladestrøm (A)",
                            charger_series,
                            "12h",
                            "A",
                            yaxis={"min": 0, "max": 32},
                        ),
                    ],
                )
            )

    power_series = []
    for group in GROUPS:
        if entity := eid("sensor", f"power_{group}"):
            power_series.append(
                {
                    "entity": entity,
                    "name": f"Gruppe {group.upper()} "
                    f"({len(controller.groups[group])} ovner)",
                    "color": GROUP_COLORS[group],
                }
            )
    if controller.house_source:
        power_series.append(
            {
                "entity": controller.house_source,
                "name": "Hus total (import)",
                "color": HOUSE_COLOR,
            }
        )
    if power_series:
        cards = [
            chart(
                "Ovner i rotasjon (W)",
                power_series,
                "2h",
                "W",
                yaxis={"min": 0, "max": "~2200"},
            )
        ]
        energy = [e for g in GROUPS if (e := eid("sensor", f"energy_{g}"))]
        if energy:
            cards.append(
                {
                    "type": "statistics-graph",
                    "title": "Energi per gruppe (kWh per dag)",
                    "chart_type": "bar",
                    "period": "day",
                    "days_to_show": 14,
                    "stat_types": ["change"],
                    "entities": energy,
                    "grid_options": FULL,
                }
            )
        sections.append(section("Effekt og energi", cards))

    if controller.house_source:
        projected = eid("sensor", "hour_projected")
        limit = float(controller.option(OPT_HOUR_LIMIT))
        extra = None
        if apex and limit > 0:
            extra = {
                "apex_config": {
                    "annotations": {
                        "yaxis": [
                            {
                                "y": limit,
                                "borderColor": "#FF4560",
                                "label": {"text": f"Grense {limit:g} kWh"},
                            }
                        ]
                    }
                }
            }
        sections.append(
            section(
                "Effekttopp denne timen",
                [
                    *(
                        {"type": "tile", "entity": e}
                        for e in present(
                            eid("sensor", "hour_energy"),
                            projected,
                            eid("binary_sensor", "peak_risk"),
                            eid("sensor", "heater_share"),
                        )
                    ),
                    chart(
                        "Timesforbruk (kWh)",
                        [
                            {
                                "entity": eid("sensor", "hour_energy"),
                                "name": "Brukt",
                                "color": HOUSE_COLOR,
                            },
                            {
                                "entity": projected,
                                "name": "Estimat",
                                "color": "#FEB019",
                            },
                        ],
                        "6h",
                        "kWh",
                        yaxis={
                            "min": 0,
                            "max": f"~{limit * 1.2:g}" if limit > 0 else "~5",
                            "decimals": 1,
                        },
                        extra=extra,
                    ),
                ],
            )
        )

    deviation_series = []
    alarm_ids = []
    heater_charts = []
    for index, heater_id in enumerate(controller.heaters):
        name = heater_name(hass, heater_id)
        color = LINE_COLORS[index % len(LINE_COLORS)]
        if entity := eid("sensor", f"{heater_id}_deviation"):
            deviation_series.append({"entity": entity, "name": name, "color": color})
        if entity := eid("binary_sensor", f"{heater_id}_alarm"):
            alarm_ids.append({"entity": entity, "name": name})
        group = controller.heaters[heater_id].group.upper()
        setpoint = {
            "entity": eid("sensor", f"{heater_id}_setpoint"),
            "name": "Settpunkt",
            "color": "#FF4560",
        }
        if apex:
            setpoint["curve"] = "stepline"
        heater_charts.append(
            chart(
                f"{name} (gruppe {group})",
                [
                    {
                        "entity": eid("sensor", f"{heater_id}_temperature"),
                        "name": "Temperatur",
                        "color": "#008FFB",
                    },
                    setpoint,
                ],
                "24h",
                unit,
                yaxis={"decimals": 1},
                grid={"columns": 12},
            )
        )

    sections.append(
        section(
            "Temperaturavvik",
            [
                {
                    "type": "entities",
                    "title": "Avviksvarsler",
                    "entities": alarm_ids,
                    "grid_options": FULL,
                },
                chart(
                    f"Avvik fra settpunkt ({unit})",
                    deviation_series,
                    "24h",
                    unit,
                    yaxis={"decimals": 1},
                ),
            ],
        )
    )
    sections.append(section("Temperatur og settpunkt per ovn", heater_charts))

    return {
        "views": [
            {
                "title": controller.entry.title,
                "path": entry_id.lower(),
                "icon": "mdi:radiator",
                "type": "sections",
                "max_columns": 4,
                "sections": sections,
            }
        ]
    }
