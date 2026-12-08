"""Політика доступу до документів — запобіжник, якого користувач не вимикає.

Фільтри на сторінці — це зручність для користувача. Запобіжник — інше:
він застосовується кодом сервера до КОЖНОГО запиту, після того як прийшли
фільтри користувача, і їх не можна обійти ані сторінкою, ані прямим
запитом до API.

* Аудиторія. Публічний пошук бачить лише `audience: клієнти`. Внутрішні
  документи (`персонал`) доступні, тільки якщо сервер запущено з
  `SEARCH_ALLOW_INTERNAL=1` (наприклад, окремий екземпляр для операторів).
  Запит фільтром `audience: персонал` на публічному сервері — 403.
* Архівні редакції. За замовчуванням показуються лише `status: чинний`:
  клієнт, який питає «від якої суми безкоштовна доставка», має отримати
  чинну відповідь, а не архівну. Архів можна запросити ЯВНО фільтром
  `status: архів` — тоді результати позначені статусом у метаданих.
  Рішення ухвалює код (значення за замовчуванням), користувач може лише
  явно попросити інше.
"""

import os

PUBLIC_AUDIENCE = "клієнти"
ALLOW_INTERNAL = os.getenv("SEARCH_ALLOW_INTERNAL", "0").strip().lower() in ("1", "true", "yes")
DEFAULT_STATUS = os.getenv("SEARCH_DEFAULT_STATUS", "чинний").strip()


class AccessDenied(PermissionError):
    pass


def apply(filters: dict | None) -> tuple[dict, list[str]]:
    """Повернути фільтри з накладеною політикою і перелік приміток для сторінки."""
    result = dict(filters or {})
    notes: list[str] = []
    if not ALLOW_INTERNAL:
        requested = result.get("audience")
        values = requested if isinstance(requested, list) else [requested] if requested else []
        if any(str(v).strip().casefold() != PUBLIC_AUDIENCE for v in values):
            raise AccessDenied("Внутрішні документи недоступні в публічному пошуку.")
        result["audience"] = PUBLIC_AUDIENCE
    if DEFAULT_STATUS and not result.get("status"):
        result["status"] = DEFAULT_STATUS
        notes.append(f"показано лише документи зі статусом «{DEFAULT_STATUS}»; "
                     f"архівні редакції — фільтром status: архів")
    return result, notes
