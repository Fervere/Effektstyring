"""Importer alle modulene i integrasjonen og feil på utfasingsvarsler.

Home Assistant melder utfasede konstanter og hjelpere i loggen, Python melder
sine som DeprecationWarning. Begge deler fanges, men bare det som kommer fra
integrasjonens egen kode.
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
import pkgutil
import sys
import traceback
import warnings

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "custom_components.effektstyring"
WORDS = ("deprecated", "will be removed", "will stop working")


class Collector(logging.Handler):
    """Samler utfasingsmeldinger som gjelder integrasjonen."""

    def __init__(self) -> None:
        """Tom liste."""
        super().__init__(logging.WARNING)
        self.found: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Ta vare på meldingen hvis den handler om utfasing hos oss."""
        text = record.getMessage()
        if "effektstyring" in f"{record.name} {text}" and any(
            word in text for word in WORDS
        ):
            self.found.append(text)


def main() -> int:
    """Gir 1 når noe ikke lar seg importere eller er på vei ut."""
    sys.path.insert(0, str(ROOT))
    from homeassistant.const import __version__

    print(f"Home Assistant {__version__}, Python {sys.version.split()[0]}")
    collector = Collector()
    logging.getLogger().addHandler(collector)
    problems: list[str] = []
    folder = ROOT / PACKAGE.replace(".", "/")
    names = [PACKAGE] + [
        f"{PACKAGE}.{module.name}" for module in pkgutil.iter_modules([str(folder)])
    ]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for name in names:
            try:
                importlib.import_module(name)
            except Exception:  # noqa: BLE001 - alle feil skal med i rapporten
                problems.append(f"{name} kan ikke importeres:\n{traceback.format_exc()}")
    problems += [
        f"{w.filename}:{w.lineno}: {w.message}"
        for w in caught
        if issubclass(w.category, (DeprecationWarning, FutureWarning))
        and Path(w.filename).is_relative_to(folder)
    ]
    problems += collector.found
    for problem in problems:
        first, *rest = problem.splitlines()
        print(f"::error::{first}")
        print("\n".join(rest))
    print(f"{len(names)} moduler sjekket, {len(problems)} problemer")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
