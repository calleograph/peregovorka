# shellcheck shell=bash
# Подключается из run.sh после part_update.sh: одна операция над установкой за раз (op_lock), продолжение прерванного обновления помощником,
# возврат базы только пока новой версией никто не пользовался. Docker подставной. Используются: ROOT, TMP, UBIN, t, mkorigin, pushnew
OL="$TMP/oplock"; mkdir -p "$OL/state"; export OL UBIN
ol() { env DATA_ROOT="$OL" bash -c 'source "$1/scripts/lib/common.sh"; '"$1" _ "$ROOT" 2>&1; }; export -f ol     # ol 'КОМАНДЫ' — в отдельном процессе
olbusy() { ol 'op_busy'; }; export -f olbusy
until_free() { for _ in $(seq 40); do olbusy || return 0; sleep 0.1; done; return 1; }; export -f until_free

ol 'op_lock "обновление"; sleep 30' 2>/dev/null & disown; sleep 1
OUT="$(ol 'op_lock "откат" && echo ВЗЯТА')"
t "блокировка: вторая операция не начинается и названо, что идёт (что, процесс, время) и что делать" bash -c '! grep -q ВЗЯТА <<<"$1" && grep -Eq "Сейчас выполняется другая операция: обновление, процесс [0-9]+, начато .*Дождитесь" <<<"$1"' _ "$OUT"
t "блокировка: вложенный вызов (обновление → откат) проходит" bash -c '[ "$(PEREGOVORKA_OP_LOCKED=1 ol "op_lock откат && echo ВЗЯТА")" = ВЗЯТА ]'
kill -9 "$(sed -n 's/.*процесс \([0-9]*\),.*/\1/p' "$OL/state/operation.lock")"
t "блокировка: снимается сама, если процесс убит (kill -9)" until_free
ol 'op_lock "обновление"; exec bash -c "sleep 4"' & sleep 2
t "блокировка: exec во вторую фазу её сохраняет" olbusy
wait "$!"
ol 'op_lock "обновление"; setsid sleep 20 >/dev/null 2>&1 & echo $! > "$OL/bg"'
t "блокировка: долгоживущий дочерний процесс (фоновый git gc) её не удерживает, следующая команда ждёт не дольше 3 с" bash -c '[ "$(ol "op_lock откат && echo ВЗЯТА")" = ВЗЯТА ]'
kill "$(cat "$OL/bg")" 2>/dev/null
t "блокировка: берётся в update (обе фазы), rollback, restore, rebuild, repair и в действиях помощника" bash -c 'cd "$1/scripts"; [ "$(grep -c "op_lock \"" update.sh)" = 2 ] && [ "$(grep -c "op_lock \"" updater.sh)" = 2 ] && for f in rollback restore rebuild repair; do grep -q "op_lock \"" "$f.sh" || exit 1; done' _ "$ROOT"

# ---- прерванное обновление. Подставной docker помнит, остановлено ли приложение; BAD_ASR=1 — asr падает, BAD_BACK=1 — backend; MIG_SLEEP — миграция идёт столько секунд
mkdir -p "$OL/bin" "$OL/units"; printf '#!/bin/sh\nexit 1\n' > "$OL/bin/sudo"
cat > "$OL/bin/docker" <<'DOCK'
#!/usr/bin/env bash
case " $* " in
  *" alembic upgrade "*) sleep "${MIG_SLEEP:-0}" ;;
  *" stop web "*) touch "$OL/stopped" ;;
  *" up -d "* | *" start web "*) [[ "$*" == *" postgres redis" ]] || rm -f "$OL/stopped" ;;
  *" psql "*version_num*) cat "$FAKE_DB"; exit 0 ;;
  *" ps -q web "* | *" ps -q backend "* | *" ps -q asr "* | *" ps -q livekit "*) [ -e "$OL/stopped" ] || echo "cid-${@: -1}"; exit 0 ;;
  *State.Status*" cid-asr "*) [ -z "${BAD_ASR:-}" ] || { echo exited; exit 0; } ;;
  *State.Status*" cid-backend "*) [ -z "${BAD_BACK:-}" ] || [ "$(cat "$FAKE_DB")" != 0002 ] || { echo exited; exit 0; } ;;
esac
exec "$UBIN/docker" "$@"
DOCK
chmod +x "$OL/bin/"*
export FAKE_DB="$TMP/ol-db"
ou() { # ou [ПЕРЕМЕННАЯ=…] — update.sh отдельной группой процессов, вывод в $OL/out
  env PATH="$OL/bin:$PATH" HEALTHY_DB=1 UPDATE_SOURCE=web UPD_POLL=0 "$@" setsid bash "$TMP/cl/scripts/update.sh" --yes --skip-preflight --skip-models --skip-smoke --wait 3 > "$OL/out" 2>&1
}
oinit() { mkorigin; pushnew; OH0="$(git -C "$TMP/cl" rev-parse HEAD)"; OH1="$(git -C "$TMP/seed" rev-parse HEAD)"; rm -f "$OL/stopped"; echo 0001 > "$FAKE_DB"; : > "$FAKE_DB.sql"; }
in_migration() { for _ in $(seq 300); do grep -q "Миграции базы данных" "$OL/out" 2>/dev/null && return 0; sleep 0.1; done; return 1; }
upid() { sed -n 's/.*процесс \([0-9]*\),.*/\1/p' "$TMP/upd-data/state/operation.lock"; }

oinit; : > "$OL/out"; ou MIG_SLEEP=3 BAD_ASR=1 & in_migration; sleep 0.5; kill -HUP -- "-$(upid)"; wait "$!"
t "обрыв SSH (SIGHUP группе) посреди миграции: обновление дошло до запуска новой версии, сайт не остался выключенным" bash -c 'grep -q "Запуск сервисов и ожидание" "$1/out" && [ ! -e "$1/stopped" ]' _ "$OL"

oinit; : > "$OL/out"; ou MIG_SLEEP=3 2>/dev/null & in_migration; sleep 0.5; kill -9 "$(upid)"; wait "$!"; sleep 3.5
t "обновление убито посреди миграции: приложение выключено, метка на месте, схема уже новая" bash -c '[ -e "$1/stopped" ] && [ -f "$2/upd-data/state/update-in-progress" ] && [ "$(cat "$3")" = 0002 ]' _ "$OL" "$TMP" "$FAKE_DB"
t "обновление убито: в состоянии «идёт», а не прежнее «успешно»" grep -qx "update_status=in_progress" "$TMP/upd-data/state/last-update.state"
ohelper() { # помощник, как после перезагрузки сервера; продолжение остановится раньше шага миграции: .env стенда не проходит Preflight
  env PATH="$OL/bin:$PATH" HEALTHY_DB=1 UPDATER_UNIT_DIR="$OL/units" UPDATER_PASS_ENV="OL UBIN FAKE_DB HEALTHY_DB UPD_POLL" UPD_POLL=0 \
    bash "$TMP/cl/scripts/updater.sh" run --env "$TMP/cl/.env" --interval 1 > "$OL/helper" 2>&1 &
  local p=$!; for _ in $(seq 600); do grep -q '"items"' "$TMP/upd-data/updater/repairs.json" 2>/dev/null && break; sleep 0.1; done; kill "$p"; wait "$p" 2>/dev/null
}
ohelper
t "помощник при запуске продолжил его сам и записал это в журнал" bash -c 'grep -q "прерванное на этапе «Миграции базы данных" "$1/helper" && grep -q "Найдено прерванное обновление" "$2/upd-data/updater/update.log" && grep -q "запросил: помощник (автоматически)" "$2/upd-data/updater/update.log"' _ "$OL" "$TMP"
t "продолжение остановилось до миграции, а схему сменил прошлый запуск — база возвращена к копии, затем прежний код, приложение включено" bash -c '[ "$(cat "$1")" = 0001 ] && grep -q "RENAME TO \"pgupd_failed_" "$1.sql" && [ "$(git -C "$2/cl" rev-parse HEAD)" = "$3" ] && [ ! -e "$4/stopped" ] && [ ! -e "$2/upd-data/state/update-in-progress" ]' _ "$FAKE_DB" "$TMP" "$OH0" "$OL"

# после миграции asr не поднялся, а web уже принимает людей: их записи в базе новее копии
oinit; ou BAD_ASR=1
t "web работает, asr — нет: база не возвращается к копии, остаётся новая версия, сайт включён, причина названа" bash -c '[ "$(cat "$1")" = 0002 ] && ! grep -q "RENAME TO" "$1.sql" && [ "$(git -C "$2/cl" rev-parse HEAD)" = "$3" ] && [ ! -e "$4/stopped" ] && grep -q "уже принимает пользователей" "$4/out" && grep -q "поднялись не все службы: asr" "$4/out"' _ "$FAKE_DB" "$TMP" "$OH1" "$OL"

oinit; ou BAD_BACK=1
t "backend новой версии упал: пользоваться нечем — база и код возвращены, сайт включён на прежней версии" bash -c '[ "$(cat "$1")" = 0001 ] && grep -q "RENAME TO \"pgupd_failed_" "$1.sql" && [ "$(git -C "$2/cl" rev-parse HEAD)" = "$3" ] && [ ! -e "$4/stopped" ]' _ "$FAKE_DB" "$TMP" "$OH0" "$OL"

# условия продолжения — по одному
ru() { bash -c 'source "$1/scripts/lib/common.sh"; eval "$(sed -n "/^resume_update()/,/^}/p" "$1/scripts/updater.sh")"; DATA_ROOT="$2"; ENV_FILE=/dev/null; fresh_env() { :; }; docker() { :; }; timeout() { :; }
  upd_svc_state() { echo "${WEB:-missing}"; }; do_update() { echo "ОБНОВЛЕНИЕ $*"; }; info() { :; }; resume_update' _ "$ROOT" "$OL" 2>&1; }
rst() { mkdir -p "$OL/state"; : > "$OL/state/update-in-progress"; printf 'app_stopped=%s\ntarget_git_commit=%s\n' "${1:-1}" "${2:-$(git -C "$ROOT" rev-parse HEAD)}" > "$OL/state/last-update.state"; }
rst; t "автопродолжение: метка есть, приложение выключено, код на месте — выполняется" eq "$(ru)" "ОБНОВЛЕНИЕ 0 0"
t "автопродолжение: вторая попытка по той же метке не делается" eq "$(ru)" ""
rst; t "автопродолжение: сайт работает — не нужно" eq "$(WEB=healthy ru)" ""
rst 0; t "автопродолжение: приложение не останавливалось — не нужно" eq "$(ru)" ""
rst 1 0000; t "автопродолжение: код уже не той версии (откат) — новое обновление само не запускается" eq "$(ru)" ""
rst; ol 'op_lock "восстановление"; sleep 5' & sleep 1
t "автопродолжение: идёт другая операция — не запускается, попытка не тратится" bash -c '[ -z "$1" ] && [ ! -s "$2/state/update-in-progress" ]' _ "$(ru)" "$OL"; wait "$!"
t "автопродолжение: проверяется при запуске помощника, до поиска проблем" bash -c 'sed -n "/^cmd_run()/,/^}/p" "$1/scripts/updater.sh" | grep -A1 "^  resume_update; reload_if_changed" | grep -q do_scan' _ "$ROOT"
unset FAKE_DB
