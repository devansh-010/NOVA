"""Desktop UI package for N.O.V.A."""

from .app import PYSIDE6_AVAILABLE, NovaState, NovaUIController, run_ui_app

if PYSIDE6_AVAILABLE:
    from .app import NovaMainWindow, NovaMiniOverlay
else:  # pragma: no cover
    NovaMainWindow = None  # type: ignore[assignment,misc]
    NovaMiniOverlay = None  # type: ignore[assignment,misc]

__all__ = [
    "NovaMainWindow",
    "NovaMiniOverlay",
    "NovaState",
    "NovaUIController",
    "run_ui_app",
]
