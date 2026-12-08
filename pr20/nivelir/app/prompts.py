"""Шаблони інструкцій: файли `prompts/<сценарій>/<версія>.md`.

Заголовок (між `---`) — параметри: `version`, `temperature`, `max_tokens`,
`schema`; тіло — стала частина інструкції з місцями `{{ назва }}`.
Підставляються лише значення (`render`), невідоме місце — помилка, щоб
опечатка в шаблоні не дійшла до моделі. Версія для журналу —
`<name>-<version>-<sha256[:8]>`: зміна тексту без зміни номера видна.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache

from .settings import ROOT

_PLACE = re.compile(r"\{\{\s*(\w+)\s*\}\}")


@dataclass(frozen=True)
class Template:
    name: str
    version: str
    temperature: float
    max_tokens: int
    schema: str
    body: str

    @property
    def full_version(self) -> str:
        return f"{self.name}-{self.version}-{hashlib.sha256(self.body.encode()).hexdigest()[:8]}"

    def render(self, **values: str) -> str:
        need = set(_PLACE.findall(self.body))
        extra, missing = set(values) - need, need - set(values)
        if missing or extra:
            raise KeyError(f"шаблон {self.name}: бракує {sorted(missing)}, зайві {sorted(extra)}")
        return _PLACE.sub(lambda m: str(values[m.group(1)]), self.body).strip()


@lru_cache(maxsize=None)
def load(name: str, version: str = "v1") -> Template:
    raw = (ROOT / "prompts" / name / f"{version}.md").read_text(encoding="utf-8")
    _, head, body = raw.split("---", 2)
    meta = dict(line.split(":", 1) for line in head.strip().splitlines())
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    return Template(name=meta["name"], version=meta["version"], temperature=float(meta["temperature"]),
                    max_tokens=int(meta["max_tokens"]), schema=meta["schema"], body=body.strip())
