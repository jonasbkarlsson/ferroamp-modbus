"""Shared user-adjustable control values for Ferroamp Modbus."""

from __future__ import annotations

from collections.abc import Callable

ValueListener = Callable[[float, bool], None]


class SharedValueState:
    """Holds a user-adjustable value and notifies listeners.

    Values owned by restored number entities (peak shaving target, grid power
    setpoint) are kept in small shared objects stored in ``hass.data`` so the
    number entity that owns the value and the select entity that consumes it
    do not depend on platform setup order.
    """

    def __init__(self, initial: float) -> None:
        self._value = float(initial)
        self._listeners: list[ValueListener] = []

    @property
    def value(self) -> float:
        """Return the current value in watts."""
        return self._value

    def add_listener(self, listener: ValueListener) -> Callable[[], None]:
        """Register *listener* and return a callable that removes it."""
        self._listeners.append(listener)

        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    def set_value(self, value: float, *, user_initiated: bool) -> None:
        """Set a new value and notify listeners.

        ``user_initiated`` is ``False`` when the value was restored at
        startup, so listeners can update their state without writing Modbus.
        """
        self._value = float(value)
        for listener in list(self._listeners):
            listener(self._value, user_initiated)
