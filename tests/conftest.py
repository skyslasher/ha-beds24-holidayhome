"""Macht die Fixtures aus den Testhilfen für alle Tests verfügbar."""

# Früh laden, sonst greift der leere Ordner gleichen Namens aus dem Testpaket.
import custom_components  # noqa: F401
from access_helpers import access  # noqa: F401
from base import _custom, _timezone, beds24, blueprints  # noqa: F401
