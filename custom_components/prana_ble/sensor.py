"""Optional measurements, plus link diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CONCENTRATION_PARTS_PER_BILLION,
    CONCENTRATION_PARTS_PER_MILLION,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfPressure,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import PranaConfigEntry, PranaCoordinator
from .entity import PranaEntity
from .prana_core import ConnectionStatus, PranaState

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PranaSensorDescription(SensorEntityDescription):
    """A measurement the unit may or may not report."""

    value_fn: Callable[[PranaState], float | int | None]


def _temperature(key: str) -> PranaSensorDescription:
    return PranaSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda state: getattr(state, key),
    )


MEASUREMENTS: tuple[PranaSensorDescription, ...] = (
    _temperature("temperature_indoor"),
    _temperature("temperature_outdoor"),
    _temperature("temperature_supply"),
    _temperature("temperature_exhaust"),
    PranaSensorDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: state.humidity,
    ),
    PranaSensorDescription(
        key="co2",
        device_class=SensorDeviceClass.CO2,
        native_unit_of_measurement=CONCENTRATION_PARTS_PER_MILLION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: state.co2,
    ),
    PranaSensorDescription(
        key="voc",
        device_class=SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS,
        native_unit_of_measurement=CONCENTRATION_PARTS_PER_BILLION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: state.voc,
    ),
    PranaSensorDescription(
        key="pressure",
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        native_unit_of_measurement=UnitOfPressure.MMHG,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: state.pressure,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PranaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up diagnostics now and measurements as the unit reports them.

    Units without a sensor board report nothing for these fields, so a
    measurement entity is only created once a value has actually been seen
    (or was seen in an earlier run and is therefore in the registry).
    """
    coordinator = entry.runtime_data
    async_add_entities([PranaStatusSensor(coordinator), PranaRssiSensor(coordinator)])

    registry = er.async_get(hass)
    added: set[str] = set()

    @callback
    def add_reported() -> None:
        state = coordinator.data
        new = [
            description
            for description in MEASUREMENTS
            if description.key not in added
            and (
                (state is not None and description.value_fn(state) is not None)
                or registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{coordinator.address}_{description.key}"
                )
            )
        ]
        if new:
            added.update(description.key for description in new)
            async_add_entities(PranaSensor(coordinator, description) for description in new)

    add_reported()
    entry.async_on_unload(coordinator.async_add_listener(add_reported))


class PranaSensor(PranaEntity, SensorEntity):
    """A measurement from the unit's sensor board."""

    entity_description: PranaSensorDescription

    def __init__(self, coordinator: PranaCoordinator, description: PranaSensorDescription) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | int | None:
        """Return the measurement."""
        return self.entity_description.value_fn(self.unit)


class PranaStatusSensor(PranaEntity, SensorEntity):
    """Where the Bluetooth link stands; always available."""

    _attr_translation_key = "connection_status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in ConnectionStatus]

    def __init__(self, coordinator: PranaCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "connection_status")

    @property
    def available(self) -> bool:
        """Always available: it explains why everything else is not."""
        return True

    @property
    def native_value(self) -> str:
        """Return the link status."""
        return self.coordinator.client.status.value


class PranaRssiSensor(PranaEntity, SensorEntity):
    """Signal strength of the unit's last advertisement.

    A Prana does not advertise while connected, so with a standing
    connection this is the value from before the link came up.
    """

    _attr_translation_key = "rssi"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: PranaCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "rssi")

    @property
    def available(self) -> bool:
        """Available once an advertisement has been heard."""
        return self.coordinator.rssi is not None

    @property
    def native_value(self) -> int | None:
        """Return the RSSI in dBm."""
        return self.coordinator.rssi
