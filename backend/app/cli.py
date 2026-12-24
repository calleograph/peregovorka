"""Служебные команды сервера (запускаются ВНУТРИ контейнера backend скриптами `scripts/…`, не через веб).

    python -m app.cli bootstrap-admin [--username admin]
        Создаёт локального администратора со случайным паролем, если его ещё нет. Печатает строки `USERNAME=…` и `PASSWORD=…`
        (пароль — только в stdout этой команды; в БД — хэш argon2id). Если администратор уже есть — печатает `EXISTS=1`.

    python -m app.cli admin-reset [--username admin] [--create] [--actor ИМЯ]
        Официальное восстановление доступа: новый случайный пароль (при первом входе его нужно сменить), завершение всех сессий этого
        администратора, снятие блокировки входа, запись в журнал аудита. LDAP не нужен. С --create создаёт администратора, если его нет.

    python -m app.cli network [--format text|md|csv|json|request]
        Печатает тот же перечень портов, что раздел «Сетевая доступность»: из окружения контейнера и настроек интеграций в базе.
        Без запущенных контейнеров используйте `scripts/ports.sh`: он читает только `.env`.

    python -m app.cli security-reset [--unblock-all] [--actor ИМЯ]
        Аварийное восстановление доступа: выключает ограничение по доверенным подсетям (список сетей сохраняется), снимает пробный срок и, с --unblock-all, все блокировки адресов.
        Работает без веб-интерфейса, прямо с базой (нужен доступ к контейнеру backend). Запись попадает в журнал аудита.

    python -m app.cli status
        Печатает, есть ли локальный администратор (без паролей).

Права: команда выполняется только тем, кто может запустить `docker compose exec` на сервере (т. е. администратором сервера).
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from redis.asyncio import Redis
from sqlalchemy import delete as sa_delete

from .security.loginguard import LoginGuard
from .config import Settings
from .db import create_engine, create_session_maker
from .models import UserBackupCode
from .services import local_admin as la


async def disable_ip_access(db, svc, *, actor: str) -> bool:
    """Выключает ограничение по доверенным подсетям (список сетей остаётся). True — оно было включено."""
    from .services.audit import write_audit  # noqa: PLC0415

    cur = await svc.get(db, "ip_access")
    was = bool(cur.enabled)
    await svc.update(db, "ip_access", {"enabled": False, "pending_until": None}, actor=f"console:{actor}")
    await write_audit(db, actor_user_id=None, actor_name=f"console:{actor}", action="security.ip_access.console_reset", target_type="settings", target_id="ip_access", actor_type="system", details={"was_enabled": was})
    await db.commit()
    return was


async def _run(args: argparse.Namespace) -> int:
    s = Settings()
    engine = create_engine(s)
    sm = create_session_maker(engine)
    redis = Redis.from_url(s.effective_redis_url, decode_responses=True)
    try:
        async with sm() as db:
            existing = await la.find_local(db)
            if args.cmd == "status":
                print(f"LOCAL_ADMIN={'1' if existing else '0'}")
                if existing:
                    print(f"USERNAME={existing.sam_account_name}")
                    print(f"MUST_CHANGE_PASSWORD={'1' if existing.must_change_password else '0'}")
                return 0

            if args.cmd == "security-reset":
                from .security.secretbox import SecretBox                     # noqa: PLC0415
                from .services.settings import SettingsService                # noqa: PLC0415
                svc = SettingsService(SecretBox(s.app_master_key) if s.app_master_key else None, ttl=0)
                was = await disable_ip_access(db, svc, actor=args.actor or "server")
                print(f"IP_ACCESS_WAS_ENABLED={'1' if was else '0'}")
                print("IP_ACCESS_NOW_ENABLED=0")
                if args.unblock_all:
                    g = LoginGuard(redis)
                    n = 0
                    for b in await g.list_blocks():
                        n += 1 if await g.unblock_ip(b["ip"].split("/")[0]) else 0
                    print(f"UNBLOCKED={n}")
                print("Изменение вступает в силу на всех экземплярах в течение нескольких секунд (перезапуск не нужен).")
                return 0

            if args.cmd == "network":
                from .api.admin_network import build_current                  # noqa: PLC0415
                from .security.secretbox import SecretBox                     # noqa: PLC0415
                from .services import netrules                                # noqa: PLC0415
                from .services.settings import SettingsService                # noqa: PLC0415
                svc = SettingsService(SecretBox(s.app_master_key) if s.app_master_key else None)
                print(netrules.FORMATS[args.format](await build_current(s, svc, db)), end="")
                return 0

            if args.cmd == "bootstrap-admin":
                if existing is not None:
                    print("EXISTS=1")
                    print(f"USERNAME={existing.sam_account_name}")
                    return 0
                name = la.validate_username(args.username)
                password = la.generate_password()
                user = await la.create_local_admin(db, name, password, must_change=True)
                la.audit(db, "installer", "local_admin.bootstrap", str(user.id), {"user": name})
                await db.commit()
                print(f"USERNAME={name}")
                print(f"PASSWORD={password}")
                return 0

            if args.cmd == "admin-reset":
                name = args.username or (existing.sam_account_name if existing else la.DEFAULT_USERNAME)
                user = await la.find_local(db, name)
                password = la.generate_password()
                if user is None:
                    if not args.create:
                        print("Локального администратора с таким именем нет. Добавьте --create, чтобы создать нового.", file=sys.stderr)
                        return 2
                    user = await la.create_local_admin(db, la.validate_username(name), password, must_change=True)
                    action = "local_admin.create_by_console"
                else:
                    await la.set_password(db, user, password, must_change=True)
                    user.totp_enabled, user.totp_secret_enc, user.totp_last_step = False, None, None      # утерянное устройство 2FA не должно закрывать доступ навсегда
                    await db.execute(sa_delete(UserBackupCode).where(UserBackupCode.user_id == user.id))
                    action = "local_admin.reset_by_console"
                    from .security.secretbox import SecretBox                 # noqa: PLC0415
                    from .services.settings import SettingsService            # noqa: PLC0415
                    # запасной вход не должен зависеть от внешней службы: снимаем и её требование к локальному администратору
                    svc = SettingsService(SecretBox(s.app_master_key) if s.app_master_key else None, ttl=0)
                    if (await svc.get(db, "multifactor")).local_admin:
                        await svc.update(db, "multifactor", {"local_admin": False}, actor="console")
                la.audit(db, f"console:{args.actor or 'server'}", action, str(user.id), {"user": user.sam_account_name})
                await db.commit()
                killed = await _drop_sessions(redis, str(user.id))
                await LoginGuard(redis).reset_account(user.sam_account_name)
                print(f"USERNAME={user.sam_account_name}")
                print(f"PASSWORD={password}")
                print(f"SESSIONS_CLOSED={killed}")
                return 0
    finally:
        await redis.aclose()
        await engine.dispose()
    return 1


async def _drop_sessions(redis: Redis, user_id: str) -> int:
    n = 0
    for k in await redis.smembers(f"usess:{user_id}"):
        n += await redis.delete(k)
    await redis.delete(f"usess:{user_id}")
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="Служебные команды Peregovorka")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap-admin")
    b.add_argument("--username", default=la.DEFAULT_USERNAME)
    r = sub.add_parser("admin-reset")
    r.add_argument("--username", default="")
    r.add_argument("--create", action="store_true")
    r.add_argument("--actor", default="")
    sr = sub.add_parser("security-reset")
    sr.add_argument("--unblock-all", action="store_true")
    sr.add_argument("--actor", default="")
    nw = sub.add_parser("network")
    nw.add_argument("--format", choices=["text", "md", "csv", "json", "request"], default="text")
    sub.add_parser("status")
    args = p.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except la.LocalAdminError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
