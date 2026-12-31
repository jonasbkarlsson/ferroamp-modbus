"""Shared peak-shaving target state for Ferroamp Modbus."""

from __future__ import annotations

from collections.abc import Callable

PeakShavingListener = Callable[[float, bool], None]


class PeakShavingTargetState:
    """Holds the current peak shaving target and notifies listeners.

    The peak shaving target caps the *positive* (import/export) threshold
    magnitudes used by the Energy Hub mode select.  It is kept in a small
    shared object stored in ``hass.data`` so the number entity that owns the
    value and the select entity that consumes it do not depend on platform
    setup order.
    """

    def __init__(self, initial: float) -> None:
        self._value = float(initial)
        self._listeners: list[PeakShavingListener] = []

    @property
    def value(self) -> float:
        """Return the current peak shaving target in watts."""
        return self._value

    def add_listener(self, listener: PeakShavingListener) -> Callable[[], None]:
        """Register *listener* and return a callable that removes it."""
        self._listeners.append(listener)

        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    def set_value(self, value: float, *, user_initiated: bool) -> None:
        """Set a new target and notify listeners.

        ``user_initiated`` is ``False`` when the value was restored at
        startup, so listeners can update their state without writing Modbus.
        """
        self._value = float(value)
        for listener in list(self._listeners):
            listener(self._value, user_initiated)
