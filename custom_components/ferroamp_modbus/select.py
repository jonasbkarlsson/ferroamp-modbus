"""Select platform for Ferroamp Modbus (Energy Hub operating mode).

Unlike the sensor/number/switch platforms, the Energy Hub mode is not backed
by a single Modbus register.  It is a *composite* control that translates one
user-facing choice into a pair of grid threshold writes (import + export)
using the behaviour matrix described in
https://github.com/danielolsson100/ferroamp-modbus/issues/4
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_MAX_VALUE,
    CONF_MIN_VALUE,
    DEFAULT_MAX_VALUE,
    DEFAULT_MIN_VALUE,
    DOMAIN,
    EXPORT_THRESHOLD_ADDRESS,
    EXPORT_THRESHOLD_APPLY_ADDRESS,
    IMPORT_THRESHOLD_ADDRESS,
    IMPORT_THRESHOLD_APPLY_ADDRESS,
    MODE_DEFINITIONS,
    THRESHOLD_APPLY_DELAY,
    THRESHOLD_TOLERANCE,
    ModeDefinition,
    ThresholdRef,
)
from .coordinator import FerroampModbusFastCoordinator
from .entity import FerroampModbusEntity
from .shared_state import SharedValueState

_LOGGER = logging.getLogger(__name__)

_IMPORT_SYSTEM_VALUE_KEY = "import_threshold_system_value"
_EXPORT_SYSTEM_VALUE_KEY = "export_threshold_system_value"

_TRANSLATION_KEY = "energy_hub_mode"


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

    async_add_entities(
        [
            FerroampModbusModeSelect(
                fast_coordinator,
                entry.entry_id,
                config,
                peak_shaving,
                grid_setpoint,
            )
        ]
    )


class FerroampModbusModeSelect(FerroampModbusEntity, SelectEntity):
    """Select entity exposing the seven Energy Hub operating modes.

    The current option is *derived* from the live import/export threshold
    values read by the fast coordinator — there is no dedicated mode register
    on the device.  Selecting an option writes both thresholds in a
    dependency-safe order (never transiently violating
    ``import_threshold >= export_threshold``) with a ~6 s pause between the
    two writes, as required by the device's threshold guardrail.
    """

    _attr_translation_key = _TRANSLATION_KEY
    _attr_options = [defn.key for defn in MODE_DEFINITIONS]

    def __init__(
        self,
        coordinator: FerroampModbusFastCoordinator,
        entry_id: str,
        config: dict[str, float | str | int],
        peak_shaving: SharedValueState,
        grid_setpoint: SharedValueState,
    ) -> None:
        super().__init__(coordinator, entry_id, "energy_hub_mode", "Mode")
        self._modes: dict[str, ModeDefinition] = {
            defn.key: defn for defn in MODE_DEFINITIONS
        }
        # MAX is the absolute configured grid limit (matches main fuse rating).
        self._max_power = abs(float(config.get(CONF_MAX_VALUE, DEFAULT_MAX_VALUE)))
        # MIN is the absolute configured negative grid limit (default 12000 W).
        self._min_power = abs(float(config.get(CONF_MIN_VALUE, DEFAULT_MIN_VALUE)))
        # Positive threshold magnitudes are capped by the peak shaving target.
        self._peak_shaving = peak_shaving
        self._grid_setpoint = grid_setpoint
        self._active_option: str | None = None
        self._apply_lock = asyncio.Lock()
        self._reapply_task: asyncio.Task[None] | None = None
        self._pending_reapply_option: str | None = None
        self._attr_icon = "mdi:state-machine"

    async def async_added_to_hass(self) -> None:
        """Track shared control changes and the last selected mode."""
        await super().async_added_to_hass()
        if self.coordinator.data is not None:
            self._active_option = self._derive_option()
        self.async_on_remove(
            self._peak_shaving.add_listener(self._handle_shared_change)
        )
        self.async_on_remove(
            self._grid_setpoint.add_listener(self._handle_shared_change)
        )
        self.async_on_remove(self._cancel_reapply_task)

    def _cancel_reapply_task(self) -> None:
        """Cancel any pending re-apply task when the entity is removed."""
        self._pending_reapply_option = None
        if self._reapply_task is not None and not self._reapply_task.done():
            self._reapply_task.cancel()
        self._reapply_task = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _ref_value(self, ref: ThresholdRef) -> float:
        """Resolve a threshold reference to a watt value."""
        if ref == ThresholdRef.ZERO:
            return 0.0
        if ref == ThresholdRef.POS_MAX:
            return min(self._max_power, self._peak_shaving.value)
        if ref == ThresholdRef.NEG_MIN:
            return -self._min_power
        if ref == ThresholdRef.SETPOINT:
            # Arbitrary user value, constrained to the configured grid limits.
            return max(
                -self._min_power,
                min(self._max_power, self._grid_setpoint.value),
            )
        raise ValueError(f"Unknown threshold reference: {ref}")

    def _handle_shared_change(self, _value: float, user_initiated: bool) -> None:
        """React to a peak shaving target or setpoint change.

        Restored values only update the cap/setpoint; a user-initiated change
        re-applies the currently selected mode with the new threshold values.
        """
        if self.hass is None:
            return
        option = self._active_option if user_initiated else None
        if option is None:
            # No mode to re-apply: just refresh the derived state.
            self.async_write_ha_state()
            return
        # Coalesce re-applies: the loop always applies the latest target and
        # never cancels an in-flight Modbus write sequence.
        self._pending_reapply_option = option
        if self._reapply_task is None or self._reapply_task.done():
            self._reapply_task = self.hass.async_create_background_task(
                self._async_reapply_loop(),
                name="ferroamp_modbus_shared_reapply",
            )

    async def _async_reapply_loop(self) -> None:
        """Re-apply the active mode while target changes keep arriving."""
        while self._pending_reapply_option is not None:
            option = self._pending_reapply_option
            self._pending_reapply_option = None
            try:
                await self._async_write_option(option)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.error(
                    "ferroamp_modbus: failed to re-apply mode %s after shared "
                    "control change: %s",
                    option,
                    exc,
                )

    def _mode_thresholds(self, defn: ModeDefinition) -> tuple[float, float]:
        """Return the ``(import, export)`` thresholds for *defn* in watts."""
        import_value = round(self._ref_value(defn.import_ref))
        export_value = round(self._ref_value(defn.export_ref))
        return float(import_value), float(export_value)

    def _live_thresholds(self) -> tuple[float | None, float | None]:
        """Return the device's current ``(import, export)`` thresholds."""
        data = self.coordinator.data
        if not data:
            return None, None
        raw_import = data.get(_IMPORT_SYSTEM_VALUE_KEY)
        raw_export = data.get(_EXPORT_SYSTEM_VALUE_KEY)
        import_value = (
            float(int(round(float(raw_import)))) if raw_import is not None else None
        )
        export_value = (
            float(int(round(float(raw_export)))) if raw_export is not None else None
        )
        return import_value, export_value

    @staticmethod
    def _matches(actual: float | None, expected: float) -> bool:
        return actual is not None and abs(actual - expected) <= THRESHOLD_TOLERANCE

    # ------------------------------------------------------------------
    # SelectEntity API
    # ------------------------------------------------------------------

    def _derive_option(self) -> str | None:
        """Return the mode matching the live thresholds, if any.

        The last selected option is checked first so modes whose thresholds
        collapse when the peak shaving target is lowered stay distinguishable.
        """
        live_import, live_export = self._live_thresholds()
        if live_import is None or live_export is None:
            return None

        def _matches(defn: ModeDefinition) -> bool:
            expected_import, expected_export = self._mode_thresholds(defn)
            return self._matches(live_import, expected_import) and self._matches(
                live_export, expected_export
            )

        if self._active_option is not None:
            active = self._modes.get(self._active_option)
            if active is not None and _matches(active):
                return active.key

        for defn in MODE_DEFINITIONS:
            if _matches(defn):
                return defn.key
        return None

    @property
    def current_option(self) -> str | None:
        """Derive the active mode from the live thresholds (if it matches one)."""
        return self._derive_option()

    async def async_select_option(self, option: str) -> None:
        """Apply the selected Energy Hub mode by writing both thresholds."""
        if option not in self._modes:
            raise ValueError(f"Unknown Energy Hub mode: {option}")
        previous = self._active_option
        self._active_option = option
        try:
            await self._async_write_option(option)
        except Exception:
            self._active_option = previous
            raise

    async def _async_write_option(self, option: str) -> None:
        """Write both thresholds for *option* using the safe ordering."""
        defn = self._modes.get(option)
        if defn is None:
            raise ValueError(f"Unknown Energy Hub mode: {option}")

        async with self._apply_lock:
            new_import, new_export = self._mode_thresholds(defn)
            live_import, live_export = self._live_thresholds()

            import_writes = live_import is None or not self._matches(
                live_import, new_import
            )
            export_writes = live_export is None or not self._matches(
                live_export, new_export
            )
            if not import_writes and not export_writes:
                _LOGGER.debug(
                    "ferroamp_modbus: mode %s already active (import=%s export=%s)",
                    option,
                    new_import,
                    new_export,
                )
                return

            import_write = (
                IMPORT_THRESHOLD_ADDRESS,
                new_import,
                IMPORT_THRESHOLD_APPLY_ADDRESS,
            )
            export_write = (
                EXPORT_THRESHOLD_ADDRESS,
                new_export,
                EXPORT_THRESHOLD_APPLY_ADDRESS,
            )

            # Order the writes so the intermediate state never violates the
            # device guardrail import_threshold >= export_threshold:
            #   - raising (or unknown) import -> write import first, then export
            #   - lowering import             -> write export first, then import
            if import_writes and export_writes:
                if live_import is None or new_import >= live_import:
                    writes = [import_write, export_write]
                else:
                    writes = [export_write, import_write]
            elif import_writes:
                writes = [import_write]
            else:
                writes = [export_write]

            _LOGGER.debug(
                "ferroamp_modbus: selecting mode %s -> import=%s export=%s "
                "(writes=%s, live import=%s export=%s)",
                option,
                new_import,
                new_export,
                len(writes),
                live_import,
                live_export,
            )
            try:
                for index, (address, value, apply_address) in enumerate(writes):
                    if index > 0:
                        # Let the device register the first threshold before the
                        # second write is evaluated against the guardrail.
                        await asyncio.sleep(THRESHOLD_APPLY_DELAY)
                    await self.coordinator.hub.async_write_float32_word_swap(
                        address, value, apply_address
                    )
            except Exception as exc:
                _LOGGER.error(
                    "ferroamp_modbus: mode select FAILED %s (import=%s export=%s): %s",
                    option,
                    new_import,
                    new_export,
                    exc,
                )
                raise

            _LOGGER.debug("ferroamp_modbus: mode %s applied", option)
            await self.coordinator.async_request_refresh()
