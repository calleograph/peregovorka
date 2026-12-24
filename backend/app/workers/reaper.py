"""Регулярные шаги ведущего экземпляра: сверка присутствия и завершение опустевших встреч, обработка завершённых, сверки с внешними службами."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = logging.getLogger("app.reaper")


async def run_steps(session_maker: async_sessionmaker[AsyncSession], *steps: Callable[[AsyncSession], Awaitable[Any]], interval: float = 10.0) -> None:
    """Шаги идут по очереди, у каждого своя сессия: ошибка одного не отменяет остальные. Шагу, который подолгу ждёт чужую службу, нужен отдельный цикл."""
    while True:
        for step in steps:
            try:
                async with session_maker() as db:
                    await step(db)
            except Exception:  # noqa: BLE001
                log.exception("Ошибка фонового шага", extra={"step": step.__qualname__})
        await asyncio.sleep(interval)
