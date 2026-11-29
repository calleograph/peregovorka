"""Транспорт RTMP с закреплением проверенных адресов на время попытки."""
from __future__ import annotations

import asyncio
import contextlib
import socket
import ssl
from dataclasses import dataclass
from urllib.parse import SplitResult

from ..services.live_destinations import DestinationError, check_host_allowed, rtmp_endpoint


@dataclass
class RelayTarget:
    url: str
    tcurl: str
    error: str = ""


def _tcurl(u: SplitResult, host: str, port: int, path: str) -> str:
    # Правило app/instance из FFmpeg сохраняет исходный виртуальный хост площадки.
    app, _, rest = path[1:].partition("/")
    instance, slash, _ = rest.partition("/")
    if "slist=" in u.query:
        app = path[1:]
    elif path.startswith("/ondemand/"):
        app = "ondemand"
    elif slash and ":" not in instance:
        app += f"/{instance}"
    authority = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{authority}:{port}/{app}"


async def _connect(addrs: list[str], host: str, port: int, tls: ssl.SSLContext | None):
    error = OSError()
    for addr in addrs:
        try:
            return await asyncio.wait_for(asyncio.open_connection(
                addr, port, flags=socket.AI_NUMERICHOST, ssl=tls, server_hostname=host if tls else None,
            ), 5)
        except (OSError, TimeoutError) as exc:
            error = exc
    raise error


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 1)
    except TimeoutError:
        writer.transport.abort()
    except OSError:
        pass


@contextlib.asynccontextmanager
async def external_target(url: str, *, allow_private: bool):
    u, host, port = rtmp_endpoint(url)
    try:
        addrs = await asyncio.wait_for(check_host_allowed(host, allow_private=allow_private), 5)
    except TimeoutError:
        raise DestinationError("dns", "Превышено время разрешения имени площадки.") from None
    tls = ssl.create_default_context() if u.scheme == "rtmps" else None
    path = u.path + (f"?{u.query}" if "?" in url else "")
    target = RelayTarget("", _tcurl(u, host, port, path))
    tasks: set[asyncio.Task] = set()
    closed = False

    async def forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        remote = None
        pipes = []
        try:
            target.error = ""
            source, remote = await _connect(addrs, host, port, tls)
            pipes = [asyncio.create_task(_pipe(reader, remote)), asyncio.create_task(_pipe(source, writer))]
            done, _ = await asyncio.wait(pipes, return_when=asyncio.FIRST_COMPLETED)
            await asyncio.gather(*done)
        except ssl.SSLCertVerificationError:
            target.error = "Сертификат площадки не прошёл проверку."
        except ssl.SSLError:
            target.error = "Не удалось установить защищённое соединение с площадкой."
        except TimeoutError:
            target.error = "Превышено время подключения к площадке."
        except (ConnectionResetError, BrokenPipeError):
            target.error = "Связь с площадкой прервана."
        except OSError:
            target.error = "Не удалось подключиться к площадке."
        finally:
            for pipe in pipes:
                pipe.cancel()
            await asyncio.gather(*pipes, return_exceptions=True)
            await _close(writer)
            if remote is not None:
                await _close(remote)

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if closed:
            writer.close()
            return
        task = asyncio.create_task(forward(reader, writer))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    # Слушатель доступен только локально и передаёт данные на уже проверенную площадку.
    listener = await asyncio.start_server(accept, "127.0.0.1", 0)
    try:
        target.url = f"rtmp://127.0.0.1:{listener.sockets[0].getsockname()[1]}{path}"
        yield target
    finally:
        closed = True
        async with listener:
            listener.close()
            active = tuple(tasks)
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)
