"""Повторы уже найденных секретов: значение из поля «пароль: …» скрывается и там, где оно встречается без подписи."""
from __future__ import annotations

import re

MASK = "[секрет удалён]"


def mask_known_values(text: str, values) -> tuple[str, int]:
    """(текст, сколько повторов скрыто). Длинные значения проверяются первыми; уже скрытое не считается."""
    values = sorted({v for v in values if v}, key=len, reverse=True)
    if not values:
        return text, 0
    # shortcut: обычная альтернатива re без тайм-аута — в встрече значений единицы; при тысячах значений нужен префиксный поиск, как в IS Manager.
    rx = re.compile(re.escape(MASK) + r"|(?<!\w)(?:" + "|".join(map(re.escape, values)) + r")(?!\w)")
    count = 0

    def sub(m: re.Match) -> str:
        nonlocal count
        if m.group() != MASK:
            count += 1
        return MASK

    return rx.sub(sub, text), count
