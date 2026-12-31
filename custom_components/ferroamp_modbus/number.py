"""Number platform for Ferroamp Modbus (import/export threshold control)."""

from __future__ import annotations

import logging

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
    RestoreNumber,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_MAX_VALUE,
    CONF_MIN_VALUE,
    DEFAULT_MAX_VALUE,
    DEFAULT_MIN_VALUE,
    DOMAIN,
    GRID_POWER_SETPOINT_KEY,
    NUMBER_DEFINITIONS,
    PEAK_SHAVING_TARGET_KEY,
    NumberDefinition,
)
from .coordinator import FerroampModbusFastCoordinator
from .entity import FerroampModbusEntity
from .shared_state import SharedValueState

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    fast_coordinator: FerroampModbusFastCoordinator = data["fast"]
    peak_shaving: SharedValueState = data["peak_shaving"]
    grid_setpoint: SharedValueState = data["grid_power_setpoint"]
    config = {**entry.data, **entry.options}

    entities: list[NumberEntity] = [
        FerroampModbusNumber(fast_coordinator, entry.entry_id, defn, config)
        for defn in NUMBER_DEFINITIONS
    ]
    entities.append(
        FerroampModbusPeakShavingTarget(
            fast_coordinator, entry.entry_id, peak_shaving, config
        )
    )
    entities.append(
        FerroampModbusGridPowerSetpoint(
            fast_coordinator, entry.entry_id, grid_setpoint, config
        )
    )
    async_add_entities(entities)


class FerroampModbusNumber(FerroampModbusEntity, NumberEntity):
    """A writable number entity backed by a Modbus float32 register.

    Reads its current value from the fast coordinator (which polls the
    *System Value* read-back register).  Writes use HA's built-in modbus
    service (the same hub used by the configuration.yaml templates) to
    avoid TCP connection conflicts with the device.
    """

    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: FerroampModbusFastCoordinator,
        entry_id: str,
        defn: NumberDefinition,
        config: dict[str, float | str | int],
    ) -> None:
        super().__init__(coordinator, entry_id, defn.key, defn.name)
        self._defn = defn
        self._attr_native_unit_of_measurement = defn.unit
        self._attr_device_class = defn.device_class
        self._attr_native_min_value = config.get(CONF_MIN_VALUE, defn.min_value)
        self._attr_native_max_value = config.get(CONF_MAX_VALUE, defn.max_value)
        self._attr_native_step = defn.step
        if defn.icon:
            self._attr_icon = defn.icon

    def _get_other_value(self, key: str) -> float | None:
        """Return a rounded system value from the coordinator by sensor key."""
        raw = (self.coordinator.data or {}).get(key)
        if raw is None:
            return None
        return float(int(round(float(raw))))

    @property
    def native_min_value(self) -> float:
        """Import threshold floor is the current export threshold."""
        base = self._attr_native_min_value
        if self._defn.key == "import_threshold":
            export = self._get_other_value("export_threshold_system_value")
            if export is not None:
                return max(base, export)
        return base

    @property
    def native_max_value(self) -> float:
        """Export threshold ceiling is the current import threshold."""
        base = self._attr_native_max_value
        if self._defn.key == "export_threshold":
            imp = self._get_other_value("import_threshold_system_value")
            if imp is not None:
                return min(base, imp)
        return base

    @property
    def native_value(self) -> float | None:
        """Return the current value read back from the device."""
        if self.coordinator.data is None:
            return None
        sensor_key = f"{self._defn.key}_system_value"
        raw = self.coordinator.data.get(sensor_key)
        if raw is None:
            return None
        if self._defn.as_int:
            return float(int(round(float(raw))))
        return round(float(raw), 1)

    async def async_set_native_value(self, value: float) -> None:
        """Write the new threshold directly via the Ferroamp Modbus hub."""
        value = max(self.native_min_value, min(self.native_max_value, value))
        _LOGGER.debug(
            "ferroamp_modbus: writing %s = %s W (addr=%s apply=%s)",
            self._defn.key,
            value,
            self._defn.write_address,
            self._defn.apply_address,
        )
        try:
            await self.coordinator.hub.async_write_float32_word_swap(
                self._defn.write_address, float(value), self._defn.apply_address
            )
        except Exception as exc:
            _LOGGER.error(
                "ferroamp_modbus: write FAILED %s = %s: %s", self._defn.key, value, exc
            )
            raise
        _LOGGER.debug("ferroamp_modbus: write OK %s = %s", self._defn.key, value)
        await self.coordinator.async_request_refresh()


class FerroampModbusRestoredNumber(FerroampModbusEntity, RestoreNumber):
    """Base class for register-less number entities restored across restarts.

    The value is not backed by a Modbus register; it is persisted by Home
    Assistant's restore-state machinery (``RestoreNumber``) and exposed via
    ``native_value``.  Subclasses supply their range/unit/step/icon in the
    constructor and react to changes in ``_handle_value_changed``.
    """

    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: FerroampModbusFastCoordinator,
        entry_id: str,
        key: str,
        name: str,
    ) -> None:
        super().__init__(coordinator, entry_id, key, name)

    def _default_native_value(self) -> float:
        """Return the value used when nothing has been restored yet."""
        return self.native_min_value

    def _clamp(self, value: float) -> float:
        """Clamp *value* to the entity's configured range."""
        return max(self.native_min_value, min(self.native_max_value, value))

    async def async_added_to_hass(self) -> None:
        """Restore the last value (or fall back to the default)."""
        await super().async_added_to_hass()
        restored: float | None = None
        if (last_number_data := await self.async_get_last_number_data()) is not None:
            restored = last_number_data.native_value
        if (
            restored is None
            and (last_state := await self.async_get_last_state()) is not None
        ):
            try:
                restored = float(last_state.state)
            except (TypeError, ValueError):
                restored = None
        value = self._clamp(
            restored if restored is not None else self._default_native_value()
        )
        self._attr_native_value = value
        # Startup values (restored or defaulted) must never write to the device.
        self._handle_value_changed(value, restored=True)

    async def async_set_native_value(self, value: float) -> None:
        """Store a new value and persist it via restored state."""
        value = self._clamp(float(value))
        self._attr_native_value = value
        self.async_write_ha_state()
        self._handle_value_changed(value, restored=False)

    def _handle_value_changed(self, value: float, *, restored: bool) -> None:
        """React to a changed (or restored) value."""


class FerroampModbusPeakShavingTarget(FerroampModbusRestoredNumber):
    """Peak shaving target that caps positive mode thresholds.

    Range is ``0 .. abs(CONF_MAX_VALUE)`` and the default is the configured
    maximum grid limit (i.e. no extra restriction until the user lowers it).
    The value is shared with the Mode select via ``SharedValueState``.
    """

    def __init__(
        self,
        coordinator: FerroampModbusFastCoordinator,
        entry_id: str,
        peak_shaving: SharedValueState,
        config: dict[str, float | str | int],
    ) -> None:
        super().__init__(
            coordinator, entry_id, PEAK_SHAVING_TARGET_KEY, "Peak Shaving Target"
        )
        self._peak_shaving = peak_shaving
        self._attr_icon = "mdi:gauge"
        self._attr_native_unit_of_measurement = "W"
        self._attr_device_class = NumberDeviceClass.POWER
        self._attr_native_min_value = 0.0
        self._attr_native_max_value = abs(
            float(config.get(CONF_MAX_VALUE, DEFAULT_MAX_VALUE))
        )
        self._attr_native_step = 1.0

    def _default_native_value(self) -> float:
        """Default to the configured maximum grid limit (no restriction)."""
        return self.native_max_value

    def _handle_value_changed(self, value: float, *, restored: bool) -> None:
        """Publish the value; restored values must not write Modbus."""
        self._peak_shaving.set_value(value, user_initiated=not restored)


class FerroampModbusGridPowerSetpoint(FerroampModbusRestoredNumber):
    """Signed grid power setpoint used by the Grid Power Setpoint mode.

    Range is ``-abs(CONF_MIN_VALUE) .. abs(CONF_MAX_VALUE)`` with a default of
    ``0 W``.  The value is shared with the Mode select via ``SharedValueState``
    and is restored across restarts.
    """

    def __init__(
        self,
        coordinator: FerroampModbusFastCoordinator,
        entry_id: str,
        grid_setpoint: SharedValueState,
        config: dict[str, float | str | int],
    ) -> None:
        super().__init__(
            coordinator, entry_id, GRID_POWER_SETPOINT_KEY, "Grid Power Setpoint"
        )
        self._grid_setpoint = grid_setpoint
        self._attr_icon = "mdi:tune-vertical"
        self._attr_native_unit_of_measurement = "W"
        self._attr_device_class = NumberDeviceClass.POWER
        self._attr_native_min_value = -abs(
            float(config.get(CONF_MIN_VALUE, DEFAULT_MIN_VALUE))
        )
        self._attr_native_max_value = abs(
            float(config.get(CONF_MAX_VALUE, DEFAULT_MAX_VALUE))
        )
        self._attr_native_step = 1.0

    def _default_native_value(self) -> float:
        """Default to 0 W grid exchange."""
        return 0.0

    def _handle_value_changed(self, value: float, *, restored: bool) -> None:
        """Publish the setpoint; restored values must not write Modbus."""
        self._grid_setpoint.set_value(value, user_initiated=not restored)
