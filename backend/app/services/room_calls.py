"""Короткоживущие звонки сотрудникам из активной встречи. Redis разделяет состояние между процессами."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone

from redis.exceptions import WatchError

from .events import user_channel

RING_SECONDS = 45
STATE_SECONDS = 300


class CallError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _incoming(uid) -> str:
    return f"room_call:incoming:{uid}"


def _outgoing(uid) -> str:
    return f"room_call:outgoing:{uid}"


def _key(call_id) -> str:
    return f"room_call:state:{call_id}"


def _decode(raw) -> dict | None:
    if raw is None:
        return None
    call = json.loads(raw)
    if call["status"] == "pending" and call["expires_at"] <= time.time():
        call["status"] = "expired"
    return call


def view(call: dict) -> dict:
    return {**call, "expires_at": datetime.fromtimestamp(call["expires_at"], timezone.utc).isoformat()}


def _publish(pipe, users, kind: str, call: dict) -> None:
    # Redis фиксирует состояние и публикует оповещение по порядку, даже если два запроса пришли одновременно.
    text = json.dumps({"type": kind, "call": view(call)}, ensure_ascii=False)
    for uid in users:
        pipe.publish(user_channel(uid), text)


async def get(redis, call_id, user_id) -> dict:
    call = _decode(await redis.get(_key(call_id)))
    if call is None or str(user_id) not in (call["caller_id"], call["recipient_id"]):
        raise CallError("call_not_found", "Звонок не найден.", 404)
    return call


async def incoming(redis, user_id) -> list[dict]:
    cid = await redis.get(_incoming(user_id))
    call = _decode(await redis.get(_key(cid))) if cid else None
    return [call] if call and call["status"] == "pending" else []


async def start(redis, *, meeting_id, room_name: str, caller_id, caller_name: str, recipient_id, recipient_name: str) -> dict:
    call = {"id": str(uuid.uuid4()), "meeting_id": str(meeting_id), "room_name": room_name, "caller_id": str(caller_id),
            "caller_name": caller_name, "recipient_id": str(recipient_id), "recipient_name": recipient_name, "status": "pending"}
    inc, out = _incoming(recipient_id), _outgoing(caller_id)
    for _ in range(5):
        try:
            async with redis.pipeline() as pipe:
                await pipe.watch(inc, out)
                previous = await pipe.get(out)
                if previous:
                    old = _decode(await pipe.get(_key(previous)))
                    if old and old["status"] == "pending":
                        if (old["meeting_id"], old["recipient_id"]) == (str(meeting_id), str(recipient_id)):
                            return old
                        raise CallError("outgoing_busy", "Сначала завершите текущий звонок.")
                pending = await pipe.get(inc)
                if pending:
                    old = _decode(await pipe.get(_key(pending)))
                    if old and old["status"] == "pending":
                        raise CallError("recipient_busy", "Сотруднику уже звонят.")
                call["expires_at"] = time.time() + RING_SECONDS
                pipe.multi()
                pipe.set(_key(call["id"]), json.dumps(call), ex=STATE_SECONDS)
                pipe.set(inc, call["id"], ex=RING_SECONDS)
                pipe.set(out, call["id"], ex=RING_SECONDS)
                _publish(pipe, [recipient_id], "room_call", call)
                await pipe.execute()
            return call
        except WatchError:
            continue
    raise CallError("busy", "Звонок уже меняется. Повторите попытку.")


async def finish(redis, call_id, user_id, status: str) -> dict:
    key = _key(call_id)
    actor = "caller_id" if status == "cancelled" else "recipient_id"
    error = CallError("call_not_found", "Звонок не найден.", 404)
    for _ in range(5):
        try:
            async with redis.pipeline() as pipe:
                await pipe.watch(key)
                call = _decode(await pipe.get(key))
                if call is None or call[actor] != str(user_id):
                    raise error
                if call["status"] == status:
                    return call
                if call["status"] == "expired":
                    raise CallError("call_expired", "Время ответа на звонок истекло.", 410)
                if call["status"] != "pending":
                    raise CallError("call_closed", "Звонок уже завершён.")
                inc, out = _incoming(call["recipient_id"]), _outgoing(call["caller_id"])
                await pipe.watch(inc, out)
                own = [pointer for pointer in (inc, out) if await pipe.get(pointer) == call["id"]]
                if call["expires_at"] <= time.time():
                    raise CallError("call_expired", "Время ответа на звонок истекло.", 410)
                call["status"] = status
                pipe.multi()
                pipe.set(key, json.dumps(call), ex=STATE_SECONDS)
                if own:
                    pipe.delete(*own)
                _publish(pipe, [call["caller_id"], call["recipient_id"]], "room_call_update", call)
                await pipe.execute()
            return call
        except WatchError:
            continue
    raise CallError("busy", "Звонок уже меняется. Повторите попытку.")
