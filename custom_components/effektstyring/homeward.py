"""Er dere på vei hjem? Avgjøres av hvor mye nærmere dere er kommet.

Retningen fra Proximity («towards») snur ved hver stopp og sving. Avstanden nå mot
avstanden for litt siden tåler både pauser og en liten tur feil vei.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

LOOK = timedelta(minutes=20)  # så langt tilbake sammenlignes avstanden
NEAR_KM = 35.0  # lenger unna enn dette regnes ikke
START_KM = 10.0  # så mye nærmere: på vei hjem
KEEP_KM = 1.0  # så mye nærmere: fortsatt på vei (kø, ferge)
JUMP_KM = 15.0  # nærmere enn dette på ett sprang: posisjonen er feil
HOME_KM = 0.5
SPEED_KMH = 40.0  # luftlinje


class Homeward:
    """Avstandene de siste minuttene, for én sensor."""

    def __init__(self) -> None:
        """Ingen målinger."""
        self._samples: deque[tuple[datetime, float]] = deque()

    def add(self, now: datetime, km: float) -> None:
        """Avstanden nå."""
        samples = self._samples
        if samples and samples[-1][1] - km > JUMP_KM:
            # En annen telefon på samme person, eller en gammel posisjon
            samples.clear()
        samples.append((now, km))
        while len(samples) > 1 and samples[1][0] <= now - LOOK:
            samples.popleft()

    @property
    def km(self) -> float | None:
        """Siste avstand."""
        return self._samples[-1][1] if self._samples else None

    def closer(self, km: float) -> bool:
        """Innenfor NEAR_KM, og minst så mye nærmere enn for litt siden."""
        if not self._samples or self._samples[-1][1] >= NEAR_KM:
            return False
        return self._samples[0][1] - self._samples[-1][1] >= km
