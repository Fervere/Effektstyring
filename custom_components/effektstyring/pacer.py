"""Pause mellom kommandoer til termostatene.

Mange av dem er på Zigbee, og ti kommandoer samtidig kan gi tapte meldinger.
"""

from __future__ import annotations

import asyncio

COMMAND_GAP = 0.5  # s mellom hver kommando


class Pacer:
    """Slipper én kommando gjennom om gangen, med pause mellom."""

    def __init__(self) -> None:
        """Ingen kommando er sendt ennå."""
        self._lock = asyncio.Lock()
        self._last: float | None = None
        self.rush = False  # brannalarm: ikke vent

    async def wait(self, urgent: bool = False) -> None:
        """Vent til det er denne kommandoens tur. Haster det, går den med en gang."""
        if urgent or self.rush:
            return
        async with self._lock:
            loop = asyncio.get_running_loop()
            if self._last is not None:
                left = self._last + COMMAND_GAP - loop.time()
                if left > 0 and not self.rush:
                    await asyncio.sleep(left)
            self._last = loop.time()
