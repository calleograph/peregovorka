"""Группы комнат на главной странице: подразделение, отдел, «комнаты под проект».

Кто что может (проверяется здесь, интерфейс только прячет кнопки):
  * администратор — всё: создать и удалить группу, назначить владельцев, перенести в группу существующие комнаты (Администрирование → Комнаты);
  * владелец группы — название, описание, значок и цвет, операторы группы; создать и удалить комнату группы;
  * оператор группы — создать комнату в группе.
Владельцы и операторы руководят всеми комнатами группы (rooms.leads): «Настройки комнаты», доступ, руководители, встречи и их история.
Вход в комнаты группы (администратор и владельцы): «Кто может входить» и «Кому вход закрыт» — группа сильнее своих комнат (rooms.acl_allows).
Группу видит тот, кто видит хотя бы одну её комнату, и её люди. Невидимая и несуществующая группа неразличимы (404).
"""
from __future__ import annotations

import asyncio
import re
import secrets
import uuid
from functools import partial
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, client_ip, get_db, require_admin, require_user
from ..auth.directory import DirectoryError
from ..models import Room, RoomGroup, RoomGroupAccess, RoomGroupMember
from ..services import room_icons
from ..services.audit import write_audit
from ..services.rooms import _matches, accessible_room_views, slug_taken
from .admin import create_room, remove_room, subject_rows
from .schemas import AclEntryIn, RoomCreateIn
from ..auth.directory import ldap_call

router = APIRouter(prefix="/room-groups", tags=["room-groups"])
BASE = "/api/v1/room-groups"
ROLES = ("owner", "operator")


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    sort_order: int = Field(default=0, ge=-1000, le=1000)


class GroupPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    sort_order: int | None = Field(default=None, ge=-1000, le=1000)


class MembersIn(BaseModel):
    owners: list[AclEntryIn] | None = None        # только администратор
    operators: list[AclEntryIn] | None = None
    allow: list[AclEntryIn] | None = None         # кто может входить в комнаты группы; пусто — группа вход не ограничивает
    deny: list[AclEntryIn] | None = None          # кому вход в комнаты группы закрыт (сильнее разрешений комнат)


class GroupRoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    room_type: str = Field(default="regular", pattern="^(regular|presentation|broadcast)$")


def role_of(g: RoomGroup, su: SessionUser) -> str | None:
    for role in ROLES:
        if _matches([m for m in g.members if m.role == role], su):
            return role
    return None


def _out(g: RoomGroup, su: SessionUser, *, members: bool = False) -> dict[str, Any]:
    role = role_of(g, su)
    edit = su.is_admin or role == "owner"
    out = {"id": str(g.id), "name": g.name, "description": g.description, "sort_order": g.sort_order, "icon": room_icons.icon_out(g, BASE),
           "role": role, "can_edit": edit, "can_create": su.is_admin or role is not None, "can_owners": su.is_admin}
    if members and edit:
        out["members"] = [{"role": m.role, "subject_type": m.subject_type, "subject_ref": m.subject_ref, "display_name": m.display_name} for m in g.members]
        out["access"] = [{"effect": a.effect, "subject_type": a.subject_type, "subject_ref": a.subject_ref, "display_name": a.display_name} for a in g.access]
    return out


async def _visible(db: AsyncSession, gid: uuid.UUID, su: SessionUser) -> RoomGroup:
    g = await db.get(RoomGroup, gid)
    if g is not None and (su.is_admin or role_of(g, su) or any(v.group_id == gid for v in await accessible_room_views(db, su))):
        return g
    raise HTTPException(status_code=404, detail="Группа не найдена или недоступна")


async def _editable(db: AsyncSession, gid: uuid.UUID, su: SessionUser) -> RoomGroup:
    g = await db.get(RoomGroup, gid)
    if g is None or not (su.is_admin or role_of(g, su) == "owner"):
        raise HTTPException(status_code=404, detail="Группа не найдена или нет прав на изменение")
    return g


async def _audit(request: Request, db: AsyncSession, su: SessionUser, action: str, g: RoomGroup, **details) -> None:
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action=f"room_group.{action}", target_type="room_group", target_id=str(g.id),
                      ip=client_ip(request), details={"name": g.name, **details})


@router.get("")
async def list_groups(su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    groups = (await db.execute(select(RoomGroup).order_by(RoomGroup.sort_order, RoomGroup.name))).scalars().all()
    seen = {v.group_id for v in await accessible_room_views(db, su)} if groups and not su.is_admin else set()
    return [_out(g, su) for g in groups if su.is_admin or g.id in seen or role_of(g, su)]


@router.post("", status_code=201)
async def create_group(body: GroupIn, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    g = RoomGroup(name=body.name.strip(), description=(body.description or "").strip() or None, sort_order=body.sort_order, members=[], access=[])
    db.add(g)
    await db.flush()
    await _audit(request, db, su, "create", g)
    await db.commit()
    return _out(g, su, members=True)


@router.get("/{gid}")
async def get_group(gid: uuid.UUID, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    return _out(await _visible(db, gid, su), su, members=True)


@router.patch("/{gid}")
async def patch_group(gid: uuid.UUID, body: GroupPatch, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    g = await _editable(db, gid, su)
    fields = body.model_dump(exclude_unset=True)
    if "sort_order" in fields and not su.is_admin:
        raise HTTPException(status_code=403, detail="Порядок групп на главной задаёт администратор")
    if "name" in fields and fields["name"] is not None:
        g.name = fields["name"].strip()
    if "description" in fields:
        g.description = (fields["description"] or "").strip() or None
    if fields.get("sort_order") is not None:
        g.sort_order = fields["sort_order"]
    await _audit(request, db, su, "update", g, fields=sorted(fields))
    await db.commit()
    return _out(g, su, members=True)


@router.delete("/{gid}", status_code=204)
async def delete_group(gid: uuid.UUID, request: Request, su: SessionUser = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Комнаты группы остаются и снова показываются на главной отдельно; права владельцев и операторов на них пропадают."""
    g = await db.get(RoomGroup, gid)
    if g is None:
        raise HTTPException(status_code=404, detail="Группа не найдена")
    moved = (await db.execute(update(Room).where(Room.group_id == gid).values(group_id=None))).rowcount
    request.app.state.room_icons.delete(g.id)
    await _audit(request, db, su, "delete", g, rooms_released=moved)
    await db.delete(g)
    await db.commit()


def _copy(rows, model, **kw) -> list:
    return [model(**kw, subject_type=m.subject_type, subject_ref=m.subject_ref, display_name=m.display_name) for m in rows]


@router.put("/{gid}/members")
async def set_members(gid: uuid.UUID, body: MembersIn, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Владельцев назначает администратор, операторов и вход в комнаты группы — администратор и владельцы. Один человек — одна роль: владелец сильнее оператора."""
    g = await _editable(db, gid, su)
    if body.owners is not None and not su.is_admin:
        raise HTTPException(status_code=403, detail="Владельцев группы назначает администратор")
    def role_rows(role: str, entries: list[AclEntryIn] | None) -> list[RoomGroupMember]:
        return subject_rows(partial(RoomGroupMember, role=role), entries) if entries is not None else _copy([m for m in g.members if m.role == role], RoomGroupMember, role=role)
    owners = role_rows("owner", body.owners)
    taken = {(m.subject_type, m.subject_ref) for m in owners}
    keep = [*owners, *(m for m in role_rows("operator", body.operators) if (m.subject_type, m.subject_ref) not in taken)]
    access = [subject_rows(partial(RoomGroupAccess, effect=effect), entries) if entries is not None
              else _copy([a for a in g.access if a.effect == effect], RoomGroupAccess, effect=effect)
              for effect, entries in (("allow", body.allow), ("deny", body.deny))]
    g.members.clear()
    g.access.clear()
    await db.flush()                                   # сначала удалить прежние строки: уникальность (группа, субъект)
    g.members.extend(keep)
    g.access.extend(a for rows in access for a in rows)
    await _audit(request, db, su, "members", g, owners=[m.subject_ref for m in owners], operators=[m.subject_ref for m in keep if m.role == "operator"],
                 allow=[a.subject_ref for a in access[0]], deny=[a.subject_ref for a in access[1]])
    await db.commit()
    await db.refresh(g)
    return _out(g, su, members=True)


@router.get("/{gid}/directory")
async def directory(gid: uuid.UUID, request: Request, kind: str = Query(pattern="^(group|user)$"), q: str = Query(min_length=2, max_length=100),
                    su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Поиск людей и групп каталога для списка операторов — владельцам группы и администратору."""
    await _editable(db, gid, su)
    try:
        return await ldap_call(request.app.state.directory.search, kind, q, 20)
    except DirectoryError as exc:
        raise HTTPException(status_code=503, detail="Каталог не подключён. Администратор добавляет подключение в разделе «Каталог: подключения LDAP/AD»." if exc.code == "not_configured"
                            else f"Каталог недоступен ({exc.code})") from None


def _slug_base(name: str) -> str:
    t = str.maketrans({"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n",
                       "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "",
                       "э": "e", "ю": "yu", "я": "ya"})
    return re.sub(r"[^a-z0-9]+", "-", name.lower().translate(t)).strip("-")[:40].strip("-") or "room"


@router.post("/{gid}/rooms", status_code=201)
async def create_group_room(gid: uuid.UUID, body: GroupRoomIn, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Комната группы с настройками по умолчанию (как у новой комнаты администратора). Доступ, руководители и остальное — в «Настройках комнаты»."""
    g = await db.get(RoomGroup, gid)
    if g is None or not (su.is_admin or role_of(g, su)):
        raise HTTPException(status_code=404, detail="Группа не найдена или нет прав на создание комнат")
    base = _slug_base(body.name)
    slug = base if len(base) >= 2 and not await slug_taken(db, base) else ""
    for _ in range(8):
        if slug:
            break
        cand = f"{base[:33]}-{secrets.token_hex(3)}"
        slug = "" if await slug_taken(db, cand) else cand
    if not slug:
        raise HTTPException(status_code=503, detail="Не удалось подобрать адрес комнаты, повторите.")
    room = await create_room(RoomCreateIn(slug=slug, name=body.name.strip(), description=(body.description or "").strip() or None, room_type=body.room_type, group_id=g.id),
                             request, su, db)
    return {"id": str(room.id), "slug": room.slug, "name": room.name}


@router.delete("/{gid}/rooms/{room_id}", status_code=204)
async def delete_group_room(gid: uuid.UUID, room_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Удаляет комнату группы со всеми встречами и материалами — только администратор и владелец группы."""
    await _editable(db, gid, su)
    room = await db.get(Room, room_id)
    if room is None or room.group_id != gid:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    await remove_room(request, db, room, su)


# --- значок группы: так же, как значок комнаты (api/room_icons.py), файл — в том же хранилище по идентификатору группы

@router.get("/{gid}/icon")
async def get_icon(gid: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    g = await _visible(db, gid, su)
    data = await asyncio.to_thread(request.app.state.room_icons.read, g.id) if g.icon_kind == "image" else None
    if data is None:
        raise HTTPException(status_code=404, detail="Значка нет")
    etag = f'"{g.icon_rev}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(content=data, media_type=room_icons.MIME, headers={"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})


@router.put("/{gid}/icon")
async def upload_icon(gid: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    g = await _editable(db, gid, su)
    if int(request.headers.get("content-length") or 0) > room_icons.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"Файл больше {room_icons.MAX_UPLOAD_BYTES // (1024 * 1024)} МБ: уменьшите картинку.")
    try:
        webp = await asyncio.to_thread(room_icons.process, await request.body())
    except room_icons.RoomIconError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    request.app.state.room_icons.save(g.id, webp)
    g.icon_kind, g.icon_key, g.icon_rev = "image", None, room_icons.revision(webp)
    await _audit(request, db, su, "icon", g, mode="image", size_bytes=len(webp))
    await db.commit()
    return {"icon": room_icons.icon_out(g, BASE)}


@router.put("/{gid}/icon/library")
async def choose_library_icon(gid: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    g = await _editable(db, gid, su)
    key = str(body.get("key") or "")
    if key not in room_icons.library_keys():
        raise HTTPException(status_code=422, detail="Такого значка нет в библиотеке.")
    request.app.state.room_icons.delete(g.id)
    g.icon_kind, g.icon_key, g.icon_rev = "library", key, None
    await _audit(request, db, su, "icon", g, mode="library", key=key)
    await db.commit()
    return {"icon": room_icons.icon_out(g, BASE)}


@router.put("/{gid}/icon/color")
async def choose_icon_color(gid: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    g = await _editable(db, gid, su)
    hue = body.get("hue")
    if hue is not None and (not isinstance(hue, int) or isinstance(hue, bool) or not 0 <= hue <= 359):
        raise HTTPException(status_code=422, detail="Цвет значка: число 0–359 или null.")
    g.icon_hue = hue
    await _audit(request, db, su, "icon", g, mode="color", hue=hue)
    await db.commit()
    return {"icon": room_icons.icon_out(g, BASE)}


@router.delete("/{gid}/icon")
async def reset_icon(gid: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    g = await _editable(db, gid, su)
    request.app.state.room_icons.delete(g.id)
    g.icon_kind = g.icon_key = g.icon_rev = None
    g.icon_hue = None
    await _audit(request, db, su, "icon", g, mode="reset")
    await db.commit()
    return {"icon": None}
