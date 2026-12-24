"""Доставка материалов встречи по почте: что отправлять, кому, очередь и сборка письма.

Настройки доставки — на уровне комнаты (`rooms.mail_delivery`), их выбирает руководитель: какие материалы (протокол, стенограмма, резюме — реестр `MATERIALS`
расширяем) и кому (руководители, участники встречи, конкретные люди, свои адреса). SMTP-реквизиты и глобальные правила (разрешённые домены, предел вложений,
число повторов) — только у администратора; руководитель их не видит и не меняет.

Письма ставятся в очередь (`mail_messages`) и уходят фоновым работником с повторами — не внутри HTTP-запроса. В очереди нет ни текстов, ни документов: они
собираются в момент отправки из данных встречи; в журнал попадают только время, комната/встреча, получатель, результат и последняя ошибка.
Крупные материалы не вкладываются: в письме — ссылка на встречу в приложении (открывается после входа, доступ проверяется как обычно).
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..db import release
from ..models import Broadcast, GuestParticipant, LiveViewer, Meeting, MailMessage, Protocol, User, utcnow
from . import mail_templates as mt
from .export_docs import md_to_plain, to_docx, to_html, to_pdf
from .mail import MailError, MailService, build_message, send, valid_email
from .settings import MailPolicySettings, SettingsService
from .storage import safe_component
from .doc_render import with_incomplete_notice

log = logging.getLogger("app.maildelivery")

FORMATS = ("docx", "pdf", "html", "txt", "md")
FORMAT_MIME = {"html": "text/html; charset=utf-8", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "pdf": "application/pdf",
               "txt": "text/plain; charset=utf-8", "md": "text/markdown; charset=utf-8"}
MAX_MANUAL_EMAILS = 50
MAX_RECIPIENTS = 300
MODES = ("none", "leader", "owner", "organizer", "all", "selected", "emails")      # emails — только «Свои адреса» (они получают и любой другой включённый материал)
MODE_LABEL = {"none": "Не отправлять", "leader": "Руководителям комнаты", "owner": "Владельцу комнаты", "organizer": "Организатору встречи", "all": "Всем участникам встречи",
              "selected": "Выбранным пользователям", "emails": "Только на свои адреса"}


@dataclass
class Material:
    kind: str
    label: str
    title: str
    md: str
    html: bytes | None = None    # готовый автономный файл (карта разговора): вкладывается как есть, выбранные форматы документов на него не влияют
    incomplete: bool = False     # документ оборван по лимиту или построен не по всей встрече: автоматически как готовый не отправляется (вручную — с пометкой)


@dataclass
class MaterialDef:
    label: str
    describe: str
    load: Callable[["DeliveryService", AsyncSession, Meeting], Awaitable[Material | None]]


# ------------------------------------------------------------------------------------------------ реестр материалов
async def _protocol_like(svc: "DeliveryService", db: AsyncSession, meeting: Meeting, kind: str, label: str, default_title: str) -> Material | None:
    p = (await db.execute(select(Protocol).where(Protocol.meeting_id == meeting.id, Protocol.kind == kind, Protocol.status == "ready",
                                                 Protocol.content.is_not(None)).order_by(Protocol.updated_at.desc()))).scalars().first()
    if p is None or not (p.content or "").strip():
        return None
    return Material(kind, label, p.title or f"{default_title}: {meeting.room.name}", with_incomplete_notice(p.content, p.meta), incomplete=bool((p.meta or {}).get("truncated")))


async def _protocol(svc, db, meeting):
    return await _protocol_like(svc, db, meeting, "protocol", "Протокол", "Протокол встречи")


async def _summary(svc, db, meeting):
    return await _protocol_like(svc, db, meeting, "summary", "Резюме встречи", "Краткое резюме")


async def _transcript(svc, db, meeting):
    """Стенограмма в письме следует настройке комнаты, как протокол рядом с ней: письмо покидает сервер. Обезличить не удалось — материал не отправляется."""
    from ..privacy.engine import PrivacyError  # noqa: PLC0415
    from ..privacy.policy import room_privacy  # noqa: PLC0415

    ps = svc.protocols
    text = await ps.transcript_text(db, meeting, await ps._tz(db))   # noqa: SLF001
    if len([ln for ln in text.splitlines() if ln.strip()]) > 5 and room_privacy(await svc._svc.get(db, "anonymizer"), meeting.room)[0]:     # noqa: SLF001
        try:
            text = await ps.masked_transcript(db, meeting)
        except PrivacyError:
            return None
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) <= 5:      # одна шапка без реплик — отправлять нечего
        return None
    return Material("transcript", "Стенограмма", f"Стенограмма: {meeting.room.name}", "\n\n".join(lines))


async def _map(svc, db, meeting):
    """Карта разговора: всегда отдельный автономный HTML-файл (открывается у получателя без входа в систему)."""
    from ..models import ConversationMap  # noqa: PLC0415
    from .conv_map import apply_edits  # noqa: PLC0415
    from .map_export import standalone_html  # noqa: PLC0415

    m = (await db.execute(select(ConversationMap).where(ConversationMap.meeting_id == meeting.id, ConversationMap.status == "ready"))).scalars().first()
    if m is None or not m.data:
        return None
    title = f"Карта разговора: {meeting.room.name}"
    return Material("map", "Карта разговора", title, "", html=standalone_html(title, apply_edits(m.data, m.edits), m.meta),
                    incomplete=bool((m.data or {}).get("unprocessed")))


def not_ready_reason(kind: str) -> str:
    return {"protocol": "ещё не сформирован — создайте его на странице встречи", "summary": "ещё не сформировано — создайте его на странице встречи",
            "map": "ещё не сформирована — создайте её на вкладке «Карта разговора»"}.get(kind, "в этой встрече нет реплик")


MATERIALS: dict[str, MaterialDef] = {
    "protocol": MaterialDef("Протокол", "Официальный протокол совещания (формируется языковой моделью)", _protocol),
    "summary": MaterialDef("Резюме встречи", "Краткое резюме: суть, решения и поручения", _summary),
    "transcript": MaterialDef("Стенограмма", "Полный текст реплик участников с временем", _transcript),
    "map": MaterialDef("Карта разговора", "Отправляется отдельным HTML-файлом независимо от выбранных форматов документов; открывается без входа в систему", _map),
}


def effective_delivery(meeting: Meeting) -> dict | None:
    """Настройки рассылки для встречи — ТОЛЬКО настройки комнаты (с 0.64): второго уровня (своих настроек у встречи) больше нет, поэтому выключенная в комнате
    рассылка не уходит ни при каких условиях. Прежние настройки встреч (meetings.delivery_override) в базе остаются, но не действуют. По умолчанию — выключено."""
    return meeting.room.mail_delivery


def clean_spec(raw: dict | None) -> dict:
    """Приводит настройки доставки комнаты к безопасному виду; неверные значения — ValueError с текстом для пользователя."""
    raw = raw or {}
    spec = {"enabled": bool(raw.get("enabled")), "archive": bool(raw.get("archive")), "materials": [],
            "template_id": str(raw.get("template_id") or "") or None, "if_missing": "skip" if raw.get("if_missing") == "skip" else "send",
            "formats": [f for f in dict.fromkeys(raw.get("formats") or []) if f in FORMATS],
            "recipients": {"leaders": False, "owner": False, "organizer": False, "participants": False, "users": [], "emails": []}}
    mats = raw.get("materials") or []
    if not isinstance(mats, list):
        raise ValueError("Материалы рассылки — список")
    for k in mats:
        if not isinstance(k, str) or k not in MATERIALS:       # не строка (в том числе объект) — тоже понятный отказ, а не сбой сервера
            raise ValueError(f"Неизвестный материал: {str(k)[:40]}")
        if k not in spec["materials"]:
            spec["materials"].append(k)
    r = raw.get("recipients") or {}
    spec["recipients"]["leaders"] = bool(r.get("leaders"))
    spec["recipients"]["owner"], spec["recipients"]["organizer"] = bool(r.get("owner")), bool(r.get("organizer"))
    spec["recipients"]["participants"] = bool(r.get("participants"))
    seen: set[str] = set()
    for u in r.get("users") or []:
        ref = str((u or {}).get("ref") or "").strip()
        if not ref or len(ref) > 64 or ref.lower() in seen:
            continue
        seen.add(ref.lower())
        em = str((u or {}).get("email") or "").strip()
        spec["recipients"]["users"].append({"ref": ref, "name": str((u or {}).get("name") or "")[:300], "email": em if valid_email(em) else ""})
    if len(spec["recipients"]["users"]) > 100:
        raise ValueError("Выбранных людей не больше 100 — для большего числа используйте участников встречи или группу руководителей")
    emails: list[str] = []
    for e in r.get("emails") or []:
        e = str(e).strip()
        if not e:
            continue
        if not valid_email(e):
            raise ValueError(f"Некорректный адрес электронной почты: {e[:80]}")
        if e.lower() not in [x.lower() for x in emails]:
            emails.append(e)
    if len(emails) > MAX_MANUAL_EMAILS:
        raise ValueError(f"Свои адреса: не больше {MAX_MANUAL_EMAILS}")
    spec["recipients"]["emails"] = emails
    pm = raw.get("per_material")
    if pm is not None:
        # «Рассылка материалов встреч»: для КАЖДОГО материала свой получатель — все участники / выбранные пользователи / только руководитель / не отправлять.
        # Новые комнаты: «Не отправлять» для всех материалов — конфиденциальные документы автоматически не уходят.
        spec["per_material"] = {}
        for k in MATERIALS:
            e = (pm or {}).get(k) or {}
            mode = e.get("mode") if e.get("mode") in MODES else "none"
            users: list[dict] = []
            seen_u: set[str] = set()
            for u in (e.get("users") or []) if mode == "selected" else []:
                ref = str((u or {}).get("ref") or "").strip()
                if not ref or len(ref) > 64 or ref.lower() in seen_u:
                    continue
                seen_u.add(ref.lower())
                em = str((u or {}).get("email") or "").strip()
                users.append({"ref": ref, "name": str((u or {}).get("name") or "")[:300], "email": em if valid_email(em) else ""})
            if len(users) > 100:
                raise ValueError("Выбранных людей не больше 100 на материал — для большего числа выберите «Всем участникам встречи»")
            if mode == "selected" and not users:
                raise ValueError(f"«{MATERIALS[k].label}»: выберите хотя бы одного пользователя или другой вариант получателей")
            spec["per_material"][k] = {"mode": mode, "users": users}
        spec["materials"] = [k for k in MATERIALS if spec["per_material"][k]["mode"] != "none"]
        spec["enabled"] = bool(spec["materials"]) if raw.get("enabled") is not False else False
    if spec["enabled"] and not spec["materials"]:
        raise ValueError("Выберите хотя бы один материал для отправки")
    return spec


def view_spec(spec: dict) -> dict:
    """Настройки в виде «по материалам» для интерфейса: прежние (один набор получателей на все материалы) показываются приближённо — «всем участникам» при выбранных участниках,
    иначе «только руководителю», «организатору», «владельцу», «выбранным»; «Свои адреса» — как есть. Автоматическая рассылка идёт ровно по этому виду
    (что показано выключенным — не уходит)."""
    if spec.get("per_material"):
        return spec
    r = spec["recipients"]
    mode = ("all" if r["participants"] else "leader" if r["leaders"] else "organizer" if r.get("organizer") else "owner" if r.get("owner")
            else "selected" if r["users"] else "emails" if r.get("emails") else "none")
    users = r["users"] if mode == "selected" else []
    pm = {k: {"mode": mode if k in spec["materials"] else "none", "users": users if k in spec["materials"] else []} for k in MATERIALS}
    return {**spec, "per_material": pm, "converted_from_legacy": bool(spec["enabled"] or spec["materials"])}


def recipients_spec(spec: dict, kind: str) -> dict:
    """Получатели одного материала в формате прежних настроек (для `resolve`). Без per_material — одни и те же получатели у всех материалов (прежнее поведение)."""
    pm = spec.get("per_material")
    if not pm:
        return spec
    e = pm.get(kind) or {"mode": "none", "users": []}
    # «Свои адреса» редактора комнаты получают каждый включённый материал (поле видно в редакторе — значит, письма на эти адреса уходят)
    return {**spec, "recipients": {"leaders": e["mode"] == "leader", "owner": e["mode"] == "owner", "organizer": e["mode"] == "organizer", "participants": e["mode"] == "all",
                                   "users": e["users"] if e["mode"] == "selected" else [], "emails": list(spec["recipients"].get("emails") or []) if e["mode"] != "none" else []}}


def group_by_recipients(spec: dict, kinds: list[str], resolved: dict[str, list]) -> list[tuple[list[str], list]]:
    """Материалы с одинаковым набором получателей отправляются ОДНИМ письмом (а не по письму на материал): [(материалы, получатели)]."""
    groups: dict[frozenset, tuple[list[str], list]] = {}
    for k in kinds:
        rec = resolved.get(k) or []
        key = frozenset((r.email.lower() if r.email else f"!{r.name}") for r in rec)
        if not key:
            continue
        groups.setdefault(key, ([], rec))[0].append(k)
    return list(groups.values())


@dataclass
class Recipient:
    email: str
    name: str
    source: str            # leader | owner | organizer | participant | guest | viewer | user | manual
    problem: str | None = None   # no_email | no_consent | short_visit | invalid_email | domain_not_allowed

    def public(self) -> dict:
        return {"email": self.email, "name": self.name, "source": self.source, "problem": self.problem}


PROBLEM_TEXT = {"no_email": "в каталоге не указан адрес электронной почты", "no_consent": "гость не дал согласия получать материалы", "invalid_email": "адрес в каталоге некорректен",
                "domain_not_allowed": "домен адреса не разрешён политикой отправки", "short_visit": "гость пробыл во встрече меньше 5 минут"}
GUEST_MIN_STAY_S = 300


ATT_CACHE_S = 600


class DeliveryService:
    def __init__(self, sm: async_sessionmaker[AsyncSession], settings_svc: SettingsService, mail: MailService, protocols, directory, public_url, journal=None):
        self._sm = sm
        self._svc = settings_svc
        self.mail = mail
        self._att_cache: dict[tuple, tuple[float, tuple]] = {}      # вложения одной рассылки: собираются один раз, а не на каждого получателя
        self.protocols = protocols
        self.directory = directory
        # строка или функция: в приложении адрес для ссылок может смениться на ходу (services/selfaddr.py)
        self._public_url = public_url if callable(public_url) else (lambda u=public_url: u)
        self.journal = journal
        self.redis = None                      # Redis (общая блокировка «одна авто-рассылка на встречу» между экземплярами backend); задаётся при запуске приложения

    async def policy(self, db: AsyncSession) -> MailPolicySettings:
        return await self._svc.get(db, "mail_policy")  # type: ignore[return-value]

    # ------------------------------------------------------------------------------------------- получатели
    async def _group_members(self, dn: str) -> list[dict]:
        fn = getattr(self.directory, "members", None)
        if fn is None:
            return []
        try:
            return await asyncio.to_thread(fn, dn, 300)
        except Exception as exc:  # noqa: BLE001
            log.warning("Не удалось получить состав группы руководителей", extra={"error": getattr(exc, "code", type(exc).__name__)})
            return []

    async def resolve(self, db: AsyncSession, room, meeting: Meeting | None, spec: dict) -> list[Recipient]:
        out: dict[str, Recipient] = {}
        pol = await self.policy(db)
        domains = pol.domains()

        def add(email: str | None, name: str, source: str) -> None:
            email = (email or "").strip()
            if not email:
                out[f"!{source}:{name}"] = Recipient("", name, source, "no_email")
                return
            key = email.lower()
            if key in out:
                return
            problem = None
            if not valid_email(email):
                problem = "invalid_email"
            elif domains and email.rsplit("@", 1)[-1].lower() not in domains:
                problem = "domain_not_allowed"
            out[key] = Recipient(email, name, source, problem)

        r = spec["recipients"]
        leaders = [*room.moderators, *room.group_managers]           # комнатой группы руководят и её владельцы с операторами
        removed = {p.user_id for p in meeting.participants if p.removed_at is not None} if meeting is not None else set()      # удалённым руководителем материалы не уходят, как и гостям
        if r.get("owner"):
            # владелец комнаты — её создатель; у комнат без известного создателя — первый руководитель-пользователь (иначе в просмотре будет видно «нет адреса»)
            owner = await db.get(User, room.created_by_user_id) if room.created_by_user_id else None
            if owner is None:
                first = next((m for m in leaders if m.subject_type == "user"), None)
                owner = (await db.execute(select(User).where(func.lower(User.ad_guid) == first.subject_ref.lower()))).scalar_one_or_none() if first else None
            add(owner.email if owner else None, (owner.display_name if owner else None) or room.created_by_name or "владелец комнаты", "owner")
        if r.get("organizer") and meeting is not None and meeting.started_by_user_id not in removed:
            org = await db.get(User, meeting.started_by_user_id) if meeting.started_by_user_id else None
            add(org.email if org else None, (org.display_name if org else None) or "организатор встречи", "organizer")
        if r["leaders"]:
            for m in leaders:
                if m.subject_type == "user":
                    u = (await db.execute(select(User).where(func.lower(User.ad_guid) == m.subject_ref.lower()))).scalar_one_or_none()
                    add(u.email if u else None, (u.display_name if u else None) or m.display_name or m.subject_ref, "leader")
                else:
                    members = await self._group_members(m.subject_ref)
                    for mem in members:
                        add(mem.get("email"), mem.get("name") or mem.get("sam") or "", "leader")
        if r["participants"] and meeting is not None:
            seen: set[uuid.UUID] = set(removed)
            for p in sorted(meeting.participants, key=lambda x: x.joined_at):
                if p.user_id in seen or p.user is None:
                    continue
                seen.add(p.user_id)
                add(p.user.email, p.user.display_name, "participant")
            # гости и зрители эфира этой встречи — письмо только тем, кто сам указал почту и согласился получать материалы
            guests = select(GuestParticipant).where(GuestParticipant.meeting_id == meeting.id).order_by(GuestParticipant.joined_at)
            if not r.get("all_guests"):
                guests = guests.where(GuestParticipant.materials_consent.is_(True), GuestParticipant.email.is_not(None))
            rows = (await db.execute(guests)).scalars().all()
            end = meeting.ended_at or utcnow()
            # посидел и послушал: 5 минут, а во встрече короче 10 минут — половина её длительности; подключения одного адреса складываются
            need = min(GUEST_MIN_STAY_S, (end - meeting.started_at).total_seconds() / 2)
            stay: dict[str, float] = {}
            for g in rows:
                if g.email:
                    now_s = (end - g.connected_at).total_seconds() if g.left_at is None and g.connected_at is not None else 0
                    stay[g.email.lower()] = stay.get(g.email.lower(), 0) + (g.present_seconds or 0) + max(0, now_s)
            for g in rows:
                name = f"{g.display_name} (гость)"
                if g.email and g.materials_consent and stay[g.email.lower()] >= need:
                    add(g.email, name, "guest")
                elif g.email and g.materials_consent:
                    if g.email.lower() not in out:
                        out.setdefault(f"!guest:{g.display_name}", Recipient("", name, "guest", "short_visit"))
                else:                                # ручная отправка: организатор видит гостя и может указать адрес сам; адрес без согласия не показывается
                    out.setdefault(f"!guest:{g.display_name}", Recipient("", name, "guest", "no_consent" if g.email else "no_email"))
            for v in (await db.execute(select(LiveViewer).join(Broadcast, Broadcast.id == LiveViewer.broadcast_id).where(
                    Broadcast.meeting_id == meeting.id, LiveViewer.materials_consent.is_(True), LiveViewer.email.is_not(None)).order_by(LiveViewer.created_at))).scalars():
                add(v.email, f"{v.display_name} (зритель эфира)", "viewer")
        for u in r["users"]:
            row = (await db.execute(select(User).where(func.lower(User.ad_guid) == u["ref"].lower()))).scalar_one_or_none()
            add((row.email if row and row.email else None) or u.get("email"), (row.display_name if row else None) or u.get("name") or u["ref"], "user")
        for e in r["emails"]:
            add(e, e, "manual")
        return list(out.values())[: MAX_RECIPIENTS + 50]

    async def rule_emails(self, db: AsyncSession, meeting: Meeting, spec: dict) -> list[str]:
        """Адреса по правилу рассылки комнаты (как при автоматической отправке): их окно ручной отправки отмечает заранее. Пусто — правило никого не называет."""
        view = view_spec(spec)
        specs = [recipients_spec(view, k) for k in view["materials"]] if view.get("per_material") else [view]
        out: list[str] = []
        for s in specs:
            out += [r.email.lower() for r in await self.resolve(db, meeting.room, meeting, s) if r.email and not r.problem]
        return list(dict.fromkeys(out))

    # ------------------------------------------------------------------------------------------------ план
    async def plan(self, db: AsyncSession, meeting: Meeting, spec: dict, kinds: list[str] | None = None) -> dict:
        kinds = kinds or spec["materials"]
        mats = []
        for k in kinds:
            d = MATERIALS.get(k)
            if d is None:
                continue
            m = await d.load(self, db, meeting)
            mats.append({"kind": k, "label": d.label, "available": m is not None, "incomplete": bool(m and m.incomplete),
                         "reason": None if m else not_ready_reason(k)})
        by_mat: dict[str, list] = {}
        if spec.get("per_material"):
            for k in kinds:
                by_mat[k] = await self.resolve(db, meeting.room, meeting, recipients_spec(spec, k))
            seen_e: dict[str, "Recipient"] = {}
            for rs in by_mat.values():
                for r in rs:
                    seen_e.setdefault((r.email or f"!{r.name}").lower(), r)
            rec = list(seen_e.values())
        else:
            rec = await self.resolve(db, meeting.room, meeting, spec)
        prof = await self.mail.active(db)
        pol = await self.policy(db)
        return {"materials": mats, "recipients": [r.public() for r in rec], "by_material": {k: [r.public() for r in v] for k, v in by_mat.items()} or None, "mail_configured": prof is not None,
                "allowed_domains": pol.domains(), "max_attachment_mb": pol.max_attachment_mb, "attach_format": pol.attach_format}

    # ----------------------------------------------------------------------------------------------- очередь
    async def compose_for(self, db: AsyncSession, meeting: Meeting, template_id: str | None) -> tuple[str, str, str]:
        """(тема, текст письма, название шаблона) для встречи по шаблону (или по умолчанию)."""
        tz = await self.protocols._tz(db)   # noqa: SLF001
        t = await mt.get_template(db, template_id)
        ctx = await mt.meeting_context(db, meeting, tz)
        if t is None:
            return "", "", ""
        subject, body = mt.compose(t, ctx)
        return subject, body, t.name

    def _subject(self, pol: MailPolicySettings, meeting: Meeting, tz) -> str:
        when = meeting.started_at.astimezone(tz).strftime("%d.%m.%Y %H:%M")
        return f"{pol.subject_prefix + ' ' if pol.subject_prefix else ''}Материалы встречи «{meeting.room.name}» от {when}"[:300]

    async def enqueue(self, db: AsyncSession, meeting: Meeting, kinds: list[str], recipients: list[Recipient], *, trigger: str, by: str, archive: bool = False,
                      subject: str | None = None, body: str | None = None, formats: list[str] | None = None, template: str | None = None) -> dict:
        pol = await self.policy(db)
        options: dict = {}
        if archive:
            options["archive"] = True
        if body:
            options["body"] = body
        if formats:
            options["formats"] = [f for f in formats if f in FORMATS]
        if template:
            options["template"] = template
        tz = await self.protocols._tz(db)   # noqa: SLF001
        batch = uuid.uuid4()
        queued = 0
        skipped: list[dict] = []
        for r in recipients:
            if r.problem:
                skipped.append({"name": r.name, "email": r.email, "reason": PROBLEM_TEXT.get(r.problem, r.problem)})
                continue
            db.add(MailMessage(batch_id=batch, meeting_id=meeting.id, room_name=meeting.room.name, recipient=r.email, recipient_name=r.name[:300],
                               subject=mt.one_line(subject) if subject else self._subject(pol, meeting, tz), kinds=kinds, options=options or None, trigger=trigger, requested_by=by[:300], state="queued",
                               max_attempts=pol.max_attempts, next_attempt_at=utcnow()))
            queued += 1
        await db.flush()
        return {"batch_id": str(batch), "queued": queued, "skipped": skipped}

    async def run_auto(self, meeting_id: uuid.UUID) -> None:
        """После завершения встречи: дописать недостающие протокол/резюме (если выбраны и возможно) и поставить письма в очередь. Один раз на встречу."""
        try:
            async with self._sm() as db:
                meeting = await db.get(Meeting, meeting_id)
                if meeting is None or meeting.ended_at is None:
                    return
                try:
                    # только настройки комнаты и ровно в том виде, в каком их показывает редактор комнаты (прежний формат — через view_spec):
                    # всё, что там выключено, автоматически не уходит
                    spec = view_spec(clean_spec(effective_delivery(meeting)))
                except ValueError:
                    return
                if not spec["enabled"]:
                    return
                done = (await db.execute(select(func.count()).select_from(MailMessage).where(MailMessage.meeting_id == meeting_id, MailMessage.trigger == "auto"))).scalar_one()
                if done:
                    return
                need = [k for k in spec["materials"] if k in ("protocol", "summary") and await MATERIALS[k].load(self, db, meeting) is None]
                want_map = "map" in spec["materials"] and await MATERIALS["map"].load(self, db, meeting) is None
            if need and await self.protocols.has_materials(meeting_id):
                for k in need:
                    try:
                        await self.protocols.run_tracked(await self.protocols.create_protocol_row(meeting_id, k, "auto-mail", None))
                    except Exception:  # noqa: BLE001
                        log.warning("Не удалось сформировать материал для рассылки", extra={"kind": k})
            if want_map:
                await self._wait_for_map(meeting_id)
            async with self._sm() as db:
                meeting = await db.get(Meeting, meeting_id)
                plan = await self.plan(db, meeting, spec)
                have = [m["kind"] for m in plan["materials"] if m["available"]]
                # автоматически уходит только полный готовый документ: оборванный по лимиту или построенный не по всей встрече считается неготовым (вручную можно отправить с пометкой)
                partial = [m["kind"] for m in plan["materials"] if m["available"] and m.get("incomplete")]
                if partial:
                    self._emit("mail_material_incomplete", "warn", meeting, "Автоматически не отправлены неполные материалы: " + ", ".join(MATERIALS[k].label for k in partial) + " — отправьте вручную после проверки", {"incomplete": partial})
                have = [k for k in have if k not in partial]
                missing = [k for k in spec["materials"] if k not in have]
                recipients = [Recipient(r["email"], r["name"], r["source"], r["problem"]) for r in plan["recipients"]]
                by_kind = {k: [Recipient(r["email"], r["name"], r["source"], r["problem"]) for r in rs] for k, rs in (plan.get("by_material") or {}).items()}
                if missing:       # материал не готов (например, протокол завершился ошибкой): событие фиксируется всегда, дальше — по настройке комнаты
                    self._emit("mail_material_missing", "warn", meeting, "К рассылке не готовы материалы: " + ", ".join(MATERIALS[k].label for k in missing),
                               {"missing": missing, "policy": spec["if_missing"]})
                if not have or (missing and spec["if_missing"] == "skip"):
                    self._emit("mail_skipped", "warn", meeting, "Рассылка не выполнена: " + ("ни один из выбранных материалов не готов" if not have else "часть материалов не готова, а в настройках комнаты выбрано «не отправлять»"),
                               {"wanted": spec["materials"], "missing": missing})
                    return
                # один раз на встречу и на всех экземплярах backend. Замок ставится только здесь, у самой постановки писем: раньше он
                # ставился до формирования материалов (минуты), и перезапуск в этом окне оставлял встречу без рассылки на час и навсегда
                key = f"mail:auto:{meeting_id}"
                if self.redis is not None and not await self.redis.set(key, "1", nx=True, ex=600):
                    return
                try:
                    subject, body, tname = await self.compose_for(db, meeting, spec.get("template_id"))
                    pol = await self.policy(db)
                    groups = group_by_recipients(spec, have, by_kind) if spec.get("per_material") else [(have, recipients)]
                    queued_total, skipped_total, skipped_rows = 0, 0, []
                    for kinds_g, recs_g in groups:
                        res = await self.enqueue(db, meeting, kinds_g, recs_g, trigger="auto", by="автоматически", archive=spec["archive"], subject=subject, body=body,
                                                 formats=spec.get("formats") or [pol.attach_format], template=tname)
                        queued_total += res["queued"]
                        skipped_total += len(res["skipped"])
                        skipped_rows += res["skipped"]
                    await db.commit()
                except BaseException:
                    if self.redis is not None:
                        with contextlib.suppress(Exception):
                            await self.redis.delete(key)     # письма не поставлены: повтор обработки встречи должен их поставить
                    raise
                for s in skipped_rows:
                    self._emit("mail_recipient_skipped", "warn", meeting, f"{s['name'] or s['email'] or 'получатель'}: {s['reason']}", {})
                self._emit("mail_queued", "info", meeting, f"В очередь поставлено писем: {queued_total}", {"kinds": have, "skipped": skipped_total})
        except Exception:
            log.exception("Ошибка автоматической рассылки материалов")
            raise                                  # обработка встречи запланирует повтор (_finalize_result), а не сочтёт рассылку выполненной

    async def _wait_for_map(self, meeting_id: uuid.UUID, limit_s: int = 2700) -> None:
        """Карта нужна письму — ждём её (если её формирование включено/запущено); не ждём бесконечно."""
        maps = getattr(self.protocols, "maps", None)
        if maps is None:
            return
        async with self._sm() as db:
            rec = await maps.refresh(db, await maps.get(db, meeting_id))
            if rec is None or (rec.status == "failed" and (rec.meta or {}).get("interrupted")):      # не было или прервана перезапуском
                try:
                    rec = await maps.request(db, meeting_id, "автоматическая рассылка")
                except Exception:  # noqa: BLE001
                    return
                await maps.start(rec.id)
        waited = 0
        while waited < limit_s:
            async with self._sm() as db:
                rec = await maps.refresh(db, await maps.get(db, meeting_id))      # процесс, который её строил, мог упасть уже при нас
                if rec is None or rec.status in ("ready", "failed"):
                    return
            await asyncio.sleep(10)
            waited += 10

    def _emit(self, event: str, level: str, meeting: Meeting | None, message: str, data: dict) -> None:
        if self.journal is not None:
            self.journal.emit("mail", event, level=level, room=meeting.room.name if meeting else None, meeting_id=str(meeting.id) if meeting else None, message=message, data=data)

    # ----------------------------------------------------------------------------------------------- отправка
    @staticmethod
    def _zip(files: list[tuple[str, str, bytes]], name: str) -> list[tuple[str, str, bytes]]:
        """Все выбранные документы одним архивом (удобно, когда их несколько)."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for fname, _mime, data in files:
                z.writestr(fname, data)
        return [(name, "application/zip", buf.getvalue())]

    async def _render_attachments(self, db: AsyncSession, meeting: Meeting, kinds: list[str], fmts: list[str] | str, archive: bool = False) -> tuple[list[tuple[str, str, bytes]], list[Material]]:
        fmts = [fmts] if isinstance(fmts, str) else fmts
        files: list[tuple[str, str, bytes]] = []
        mats: list[Material] = []
        tz = await self.protocols._tz(db)  # noqa: SLF001
        date = meeting.started_at.astimezone(tz).strftime("%Y-%m-%d")
        for k in kinds:
            m = await MATERIALS[k].load(self, db, meeting)
            if m is None:
                continue
            mats.append(m)
            if m.html is not None:
                files.append((f"{safe_component(m.label)} - {safe_component(meeting.room.name)} - {date}.html", FORMAT_MIME["html"], m.html))
                continue
            for fmt in fmts:
                if fmt in ("docx", "pdf"):              # сборка длинного документа занимает секунды: не в цикле событий ведущего экземпляра
                    data = await asyncio.to_thread(to_docx if fmt == "docx" else to_pdf, m.md, m.title)
                else:
                    data = (to_html(m.md, m.title, kind="summary" if m.kind == "summary" else "protocol").encode("utf-8") if fmt == "html"
                            else (md_to_plain(m.md) if fmt == "txt" else m.md).encode("utf-8"))
                files.append((f"{safe_component(m.label)} - {safe_component(meeting.room.name)} - {date}.{fmt}", FORMAT_MIME[fmt], data))
        if archive and files:
            files = self._zip(files, f"Материалы встречи - {safe_component(meeting.room.name)} - {date}.zip")
        return files, mats

    async def _attachments(self, db: AsyncSession, row: MailMessage, meeting: Meeting, fmts: list[str], archive: bool):
        """Письма одной рассылки получают одинаковые вложения: собираем их один раз (на 300 участников — одно обезличивание и один PDF, а не 300)."""
        if row.batch_id is None:
            return await self._render_attachments(db, meeting, list(row.kinds or []), fmts, archive)
        now = time.monotonic()
        self._att_cache = {k: v for k, v in self._att_cache.items() if now - v[0] < ATT_CACHE_S}
        key = (row.batch_id, meeting.id, tuple(row.kinds or []), tuple(fmts), archive)
        if key not in self._att_cache:
            self._att_cache[key] = (now, await self._render_attachments(db, meeting, list(row.kinds or []), fmts, archive))
        return self._att_cache[key][1]

    async def deliver(self, message_id: uuid.UUID) -> None:
        """Отправка одного письма из очереди (вызывает работник). Состояние и ошибка записываются в строку очереди."""
        async with self._sm() as db:
            row = await db.get(MailMessage, message_id)
            if row is None or row.state != "sending":
                return
            try:
                profile = await self.mail.active(db)
                if profile is None:
                    raise MailError("config", "нет активного профиля исходящей почты (Администрирование → Электронная почта)", True)
                cfg = self.mail.config(profile)
                meeting = await db.get(Meeting, row.meeting_id) if row.meeting_id else None
                pol = await self.policy(db)
                if meeting is None:
                    raise MailError("content", "встреча удалена — отправлять нечего")
                opts = row.options or {}
                fmts = [f for f in (opts.get("formats") or [pol.attach_format]) if f in FORMAT_MIME] or [pol.attach_format]
                files, mats = await self._attachments(db, row, meeting, fmts, bool(opts.get("archive")))
                if not mats:
                    raise MailError("content", "выбранные материалы больше недоступны")
                total = sum(len(f[2]) for f in files)
                link = f"{(pol.link_base or self._public_url()).rstrip('/')}/history/{meeting.id}"
                big = total > pol.max_attachment_mb * 1024 * 1024
                tz = await self.protocols._tz(db)  # noqa: SLF001
                if opts.get("body"):          # письмо по шаблону (его могли поправить перед отправкой): текст готов, ниже — только перечень и ссылка
                    body = [str(opts["body"]), "", "Материалы:"]
                else:
                    body = [f"Здравствуйте{', ' + row.recipient_name if row.recipient_name and ' ' in row.recipient_name else ''}!", "",
                            f"Материалы встречи «{meeting.room.name}» от {meeting.started_at.astimezone(tz).strftime('%d.%m.%Y %H:%M')}:", ""]
                body += [f"  • {m.label}" for m in mats]
                body.append("")
                if not files:
                    body += [f"Страница встречи (потребуется вход): {link}"]
                elif big:
                    body += [f"Материалы большие (около {total // 1024 // 1024 or 1} МБ), поэтому не вложены в письмо. Откройте их на странице встречи (потребуется вход):", link]
                else:
                    body += ["Документы — во вложении.", f"Страница встречи (потребуется вход): {link}"]
                summary = next((m for m in mats if m.kind == "summary"), None)
                if summary and len(summary.md) <= 3000:
                    body += ["", "Краткое резюме:", "", md_to_plain(summary.md)]
                body += ["", "—", "Письмо отправлено автоматически системой Peregovorka. Отвечать на него не нужно."]
                msg = build_message(cfg, row.recipient, row.subject, "\n".join(body), None if big else files)
                await release(db)                              # отправка по SMTP может идти минуты: соединение PostgreSQL на это время не держим
                await asyncio.to_thread(send, cfg, msg)
                row.state, row.sent_at, row.last_error, row.delivery = "sent", utcnow(), None, "link" if big else "attachment"
                self._emit("mail_sent", "info", meeting, f"Отправлено: {row.recipient}", {"recipient": row.recipient, "delivery": row.delivery, "trigger": row.trigger})
            except MailError as err:
                await self._fail(row, err, meeting if "meeting" in locals() else None, pol if "pol" in locals() else None)
            except Exception as exc:  # noqa: BLE001
                log.exception("Сбой подготовки письма")
                await self._fail(row, MailError("internal", f"внутренняя ошибка ({type(exc).__name__})", True), None, None)
            await db.commit()

    async def _fail(self, row: MailMessage, err: MailError, meeting: Meeting | None, pol: MailPolicySettings | None) -> None:
        row.attempts += 1
        row.last_error = err.short()
        retry_base = pol.retry_minutes if pol else 5
        if err.transient and row.attempts < row.max_attempts:
            row.state = "queued"
            row.next_attempt_at = utcnow() + timedelta(minutes=retry_base * (2 ** (row.attempts - 1)))
            self._emit("mail_retry", "warn", meeting, f"{row.recipient}: {err.short()} (повтор {row.attempts}/{row.max_attempts})", {"recipient": row.recipient, "stage": err.stage})
        else:
            row.state = "failed"
            self._emit("mail_failed", "error", meeting, f"{row.recipient}: {err.short()}", {"recipient": row.recipient, "stage": err.stage})
