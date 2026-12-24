"""Ручная отправка материалов завершённой встречи: «Отправить материалы» → экран предварительного просмотра (получатели и документы) → подтверждение.

Доступно руководителям комнаты, организатору встречи и администраторам. Повторная отправка допускается и каждый раз пишется в аудит. SMTP-реквизиты здесь не видны.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.deps import SessionUser, client_ip, get_db, require_user
from ..auth.throttle import within_limit
from ..models import MailMessage, Meeting
from ..services import roles
from ..services.access import can_access_meeting
from ..services.audit import write_audit
from ..services.mail import valid_email
from ..services import mail_templates as mt
from ..services.mail_delivery import FORMATS, MATERIALS, Recipient, clean_spec, effective_delivery, not_ready_reason

router = APIRouter(prefix="/meetings/{meeting_id}/delivery", tags=["delivery"])
templates_router = APIRouter(prefix="/mail-templates", tags=["delivery"])


@templates_router.get("")
async def template_names(su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Названия шаблонов писем (для выбора в настройках комнаты): без текстов, только имя и признак «по умолчанию»."""
    items = [{"id": str(t.id), "name": t.name, "is_default": t.is_default} for t in await mt.list_templates(db)]
    await db.commit()
    return {"items": items, "formats": list(FORMATS)}


async def _sendable(request: Request, db: AsyncSession, meeting_id: uuid.UUID, su: SessionUser) -> Meeting:
    meeting = await db.get(Meeting, meeting_id)
    # руководителю комнаты доступ к материалам её встреч не требует участия в них; организатору — пока встреча ему доступна (удалённому руководителем — нет)
    if meeting is None or not (roles.can_manage_room(meeting.room, su)
                               or meeting.started_by_user_id == su.user_id and await can_access_meeting(db, request.app.state.redis, meeting, su)):
        raise HTTPException(status_code=404, detail="Встреча не найдена или доступ закрыт")
    return meeting


async def _meeting(request: Request, db: AsyncSession, meeting_id: uuid.UUID, su: SessionUser) -> Meeting:
    meeting = await _sendable(request, db, meeting_id, su)
    if meeting.ended_at is None:
        raise HTTPException(status_code=409, detail="Встреча ещё идёт — материалы можно отправить после её завершения")
    return meeting


def _spec(meeting: Meeting) -> dict:
    try:
        return clean_spec(effective_delivery(meeting) or {"enabled": False, "materials": [k for k in ("protocol", "summary")], "recipients": {"leaders": True, "participants": True}})
    except ValueError:
        return clean_spec(None)


@router.get("")
async def preview(meeting_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Что и кому будет отправлено (по настройкам комнаты) + что отправляли раньше."""
    meeting = await _meeting(request, db, meeting_id, su)
    spec = _spec(meeting)
    if not spec["materials"]:
        spec["materials"] = ["protocol", "summary"]
    delivery = request.app.state.delivery
    # Правило рассылки комнаты решает, кому письма уходят автоматически, но не сужает ручную отправку: организатор всегда видит всех людей встречи и выбирает сам.
    # Адреса берутся из учётных записей и контактов гостей, а не из документов: обезличивание материалов на список получателей не влияет.
    rule = await delivery.rule_emails(db, meeting, spec)
    plan = await delivery.plan(db, meeting, {k: v for k, v in spec.items() if k != "per_material"} | {"recipients": {**spec["recipients"], "leaders": True, "participants": True, "all_guests": True}})
    plan["preselected"] = rule or None
    plan["available_kinds"] = []
    for k, d in MATERIALS.items():      # готовность каждого вида: неготовый материал отметить нельзя, причина показана
        ok = await d.load(delivery, db, meeting) is not None
        plan["available_kinds"].append({"kind": k, "label": d.label, "describe": d.describe, "available": ok, "reason": None if ok else not_ready_reason(k)})
    plan["selected"] = spec["materials"]
    # шаблоны писем с уже подставленными данными этой встречи: пользователь правит тему и текст только для этого письма, шаблон не меняется
    tz = await delivery.protocols._tz(db)  # noqa: SLF001
    ctx = await mt.meeting_context(db, meeting, tz)
    templates = []
    for t in await mt.list_templates(db):
        subject, body = mt.compose(t, ctx)
        templates.append({"id": str(t.id), "name": t.name, "is_default": t.is_default, "subject": subject, "body": body, "materials": list(t.materials or [])})
    await db.commit()
    plan["templates"] = templates
    plan["template_id"] = spec.get("template_id") or next((t["id"] for t in templates if t["is_default"]), None)
    plan["formats"] = list(FORMATS)
    plan["selected_formats"] = spec.get("formats") or [plan["attach_format"]]
    return plan


@router.get("/log")
async def delivery_log(meeting_id: uuid.UUID, request: Request, su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Что и кому отправляли по этой встрече: когда, кем (человек или автоматически), шаблон, материалы, результат и ошибка. Тела писем и реквизиты SMTP не отдаются."""
    await _sendable(request, db, meeting_id, su)              # журнал видит тот, кто может отправлять
    rows = (await db.execute(select(MailMessage).where(MailMessage.meeting_id == meeting_id).order_by(MailMessage.created_at.desc()).limit(300))).scalars().all()
    return [{"id": str(r.id), "batch_id": str(r.batch_id) if r.batch_id else None, "at": r.created_at.isoformat(), "sent_at": r.sent_at.isoformat() if r.sent_at else None,
             "by": r.requested_by, "trigger": r.trigger, "recipient": r.recipient, "name": r.recipient_name, "state": r.state, "attempts": r.attempts, "error": r.last_error,
             "kinds": list(r.kinds or []), "template": (r.options or {}).get("template"), "formats": (r.options or {}).get("formats"), "delivery": r.delivery,
             "subject": r.subject} for r in rows]


@router.post("/send")
async def send_materials(meeting_id: uuid.UUID, request: Request, body: dict[str, Any] = Body(...), su: SessionUser = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """body: kinds — какие материалы; emails — кому (из списка предпросмотра и/или свои адреса)."""
    meeting = await _meeting(request, db, meeting_id, su)
    if not await within_limit(request.app.state.redis, f"rl:mailsend:{su.user_id}", 30, 3600):
        raise HTTPException(status_code=429, detail="Слишком много отправок за час. Повторите позже или обратитесь к администратору.", headers={"Retry-After": "600"})
    delivery = request.app.state.delivery
    if await request.app.state.mail.active(db) is None:
        raise HTTPException(status_code=409, detail="Исходящая почта не настроена. Обратитесь к администратору системы.")
    kinds = [k for k in (body.get("kinds") or []) if k in MATERIALS]
    if not kinds:
        raise HTTPException(status_code=422, detail="Выберите хотя бы один материал.")
    spec = _spec(meeting)
    spec["recipients"]["emails"] = []
    full = {r.email.lower(): r for r in await delivery.resolve(db, meeting.room, meeting, {**spec, "recipients": {**spec["recipients"], "leaders": True, "participants": True}})
            if r.email}
    # получатели по настройкам комнаты, плюс те, кого видно в предпросмотре
    chosen: list[Recipient] = []
    seen: set[str] = set()
    pol = await delivery.policy(db)
    domains = pol.domains()
    names = body.get("names") if isinstance(body.get("names"), dict) else {}         # адрес, добавленный вручную к участнику без почты: письмо обращается к нему по имени
    for raw in body.get("emails") or []:
        e = str(raw).strip()
        if not valid_email(e):
            raise HTTPException(status_code=422, detail=f"Некорректный адрес: {e[:80]}")
        if e.lower() in seen:
            continue
        seen.add(e.lower())
        known = full.get(e.lower())
        problem = "domain_not_allowed" if domains and e.rsplit("@", 1)[-1].lower() not in domains else None
        chosen.append(Recipient(e, known.name if known else str(names.get(e) or e)[:300], known.source if known else "manual", problem))
    if not chosen:
        raise HTTPException(status_code=422, detail="Выберите хотя бы одного получателя.")
    if len(chosen) > 300:
        raise HTTPException(status_code=422, detail="Слишком много получателей (не больше 300).")
    available = [k for k in kinds if await MATERIALS[k].load(delivery, db, meeting) is not None]
    if not available:
        raise HTTPException(status_code=409, detail="Выбранные материалы ещё не сформированы.")
    formats = [f for f in dict.fromkeys(body.get("formats") or []) if f in FORMATS] or spec.get("formats") or [pol.attach_format]
    tmpl = await mt.get_template(db, str(body.get("template_id") or "") or None)
    subject = mt.one_line(str(body.get("subject") or ""))
    text = str(body.get("body") or "").replace("\r\n", "\n").strip()
    if len(text) > mt.MAX_BODY:
        raise HTTPException(status_code=422, detail=f"Текст письма: не больше {mt.MAX_BODY} знаков")
    if not subject or not text:                       # без правок пользователя — по шаблону
        subject, text, _ = await delivery.compose_for(db, meeting, str(tmpl.id) if tmpl else None)
    res = await delivery.enqueue(db, meeting, available, chosen, trigger="manual", by=su.display_name, archive=bool(body.get("archive", spec.get("archive"))),
                                 subject=subject, body=text, formats=formats, template=tmpl.name if tmpl else None)
    await write_audit(db, actor_user_id=su.user_id, actor_name=su.display_name, action="meeting.materials.send", target_type="meeting", target_id=str(meeting.id),
                      ip=client_ip(request), details={"room": meeting.room.slug, "kinds": available, "formats": formats, "template": tmpl.name if tmpl else None, "queued": res["queued"], "skipped": len(res["skipped"]),
                                                      "unavailable": [k for k in kinds if k not in available]})
    await db.commit()
    return {**res, "kinds": available, "unavailable": [k for k in kinds if k not in available]}
