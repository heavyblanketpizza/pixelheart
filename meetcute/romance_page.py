"""Heart Events Studio workspace mounted under the MainWindow RomancePage contract."""
from __future__ import annotations

from .events.studio_page import HeartEventsStudioPage


class RomancePage(HeartEventsStudioPage):
    """MainWindow's Heart Events Studio page, preserving the RomancePage contract."""

    def __init__(self, window=None, parent=None):
        super().__init__(window=window, parent=parent)


__all__ = ["RomancePage", "HeartEventsStudioPage"]
