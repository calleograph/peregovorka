#!/usr/bin/env bash
# backup.sh — резервная копия PostgreSQL ТЕКУЩЕГО экземпляра.
#   scripts/backup.sh [--env FILE] [--keep N] [--with-env] [--with-recordings]
#
# По умолчанию: pg_dump (custom format) -> ${BACKUP_DIR}/<проект>-db-<время>.dump
# --with-env         добавить копию .env (СОДЕРЖИТ СЕКРЕТЫ, включая APP_MASTER_KEY;
#                    храните архив с ограниченными правами) — без APP_MASTER_KEY
#                    зашифрованные настройки после восстановления нечитаемы.
# --with-recordings  добавить tar файлов встреч из DATA_ROOT: записи, выгрузки, вложения чата, аватарки, оформление, сертификаты CA, сертификат TLS
#                    (файлы во внешнем SMB-хранилище сюда не входят — их копирует владелец хранилища).
# --full             всё для восстановления на чистом сервере: дамп, .env, файлы.
# Дамп проверяется чтением (pg_restore --list); рядом пишется контрольная сумма <файл>.sha256 (копируется и в BACKUP_COPY_DIR).
# --keep N           оставить N последних наборов этого проекта (N >= 1, по умолчанию 14).
#                    Автоматическая копия перед обновлением (метка pre-…) вытесняет только такие же копии, обычные наборы не трогает.
# --no-rotate        не удалять предыдущие наборы при создании страховочной копии.
# --print-path       вывести в stdout только путь к готовому дампу, сообщения направить в stderr.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

KEEP=14; WITH_ENV=0; WITH_REC=0; LABEL=""; ROTATE=1; PRINT_PATH=0
while [ $# -gt 0 ]; do
  case "$1" in
    --env) ENV_FILE="$2"; shift 2 ;;
    --keep) KEEP="$2"; shift 2 ;;
    --no-rotate) ROTATE=0; shift ;;
    --print-path) PRINT_PATH=1; shift ;;
    --with-env) WITH_ENV=1; shift ;;
    --full) WITH_ENV=1; WITH_REC=1; shift ;;
    --with-recordings) WITH_REC=1; shift ;;
    --label) LABEL="-$2"; shift 2 ;;
    *) die "Неизвестный аргумент: $1" ;;
  esac
done
[[ "$KEEP" =~ ^[0-9]{1,18}$ ]] && (( 10#$KEEP > 0 )) || die "Для --keep укажите целое число от 1. Без ротации используйте --no-rotate."
[[ "$LABEL" != */* && "$LABEL" != *\\* && ! "$LABEL" =~ [[:cntrl:]] ]] || die "В метке резервной копии недопустимы разделители пути и управляющие символы."
if [ "$PRINT_PATH" = 1 ]; then exec 3>&1 1>&2; fi
sanitize_project_env; load_env "$ENV_FILE"; validate_project_name
require_vars DATA_ROOT POSTGRES_DB POSTGRES_USER
if ! pmsg="$(validate_env_paths)"; then printf '%s\n' "$pmsg" >&2; die "Некорректный путь в .env — резервная копия не создана (ничего не записано на диск)."; fi
DEST="${BACKUP_DIR:-$DATA_ROOT/backups}"
mkdir -p "$DEST"; chmod 700 "$DEST" 2>/dev/null || true
umask 077
exec 9>>"$DEST/.${COMPOSE_PROJECT_NAME}.backup.lock"
flock -n 9 || die "Не удалось заблокировать каталог копий. Проверьте, не идёт ли уже резервное копирование проекта."
backup_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ "${LOCAL_READY:-0}" != 1 ]; then backup_mark local failed; fi
  if [ -n "$STAGE" ]; then rm -rf -- "${STAGE:?}"; fi
}
STAGE=""; LOCAL_READY=0
trap backup_exit EXIT
TS="$(date +%Y%m%d-%H%M%S)"
OUT="$DEST/${COMPOSE_PROJECT_NAME}-db-${TS}${LABEL}.dump"
serial=0
while [ -e "$OUT" ]; do
  serial=$((serial+1)); TS="$(date +%Y%m%d-%H%M%S)-$serial"
  OUT="$DEST/${COMPOSE_PROJECT_NAME}-db-${TS}${LABEL}.dump"
done

[ -n "$(dc ps -q postgres)" ] || die "Контейнер postgres проекта ${COMPOSE_PROJECT_NAME} не запущен"
info "pg_dump → $OUT"
STAGE="$(mktemp -d "$DEST/.backup.XXXXXX")"
DUMP="$STAGE/${OUT##*/}"
if ! dc exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$DUMP"; then
  die "pg_dump завершился с ошибкой"
fi
[ -s "$DUMP" ] || die "Дамп пустой"
# pg_restore --list проверяет оглавление, целостность данных проверяется при восстановлении.
if ! dc exec -T postgres pg_restore --list < "$DUMP" > /dev/null 2>&1; then
  mv -f "$DUMP" "$OUT.bad"; die "Дамп не читается pg_restore — копия повреждена и отложена как $OUT.bad (места на диске достаточно? см. журнал postgres)"
fi
SET_KEY="${TS}${LABEL}"                # по этой части имени файлы одного набора находятся при ротации
SET_FILES=()
add_to_set() { # контрольная сумма рядом с файлом; файл входит в копию на другой ресурс
  ( cd "$STAGE" && sha256sum "$1" > "$1.sha256" ) || die "Не удалось записать контрольную сумму для $1. Проверьте место в $DEST."
  SET_FILES+=("$1.sha256" "$1")
}

if [ "$WITH_ENV" -eq 1 ]; then
  F="${COMPOSE_PROJECT_NAME}-env-${SET_KEY}.env"
  cp "$ENV_FILE" "$STAGE/$F" && chmod 600 "$STAGE/$F" || die "Копия .env не записана"
  add_to_set "$F"
  warn "Копия .env содержит секреты: $DEST/$F"
fi
if [ "$WITH_REC" -eq 1 ]; then
  FILES=(); for d in recordings exports chat-files avatars branding ca tls; do [ -d "$DATA_ROOT/$d" ] && FILES+=("$d"); done
  if [ "${#FILES[@]}" -gt 0 ]; then
    F="${COMPOSE_PROJECT_NAME}-files-${SET_KEY}.tar.gz"
    rc=0; tar -C "$DATA_ROOT" -czf "$STAGE/$F" "${FILES[@]}" || rc=$?
    # код 1 у tar — файл изменился при чтении (идёт встреча): архив цельный, просто этот файл мог попасть не последней версией
    [ "$rc" -le 1 ] || die "Архив файлов не создан (tar, код $rc): места на диске достаточно?"
    [ "$rc" -eq 0 ] || warn "Часть файлов менялась во время архивации: идёт встреча?"
    gzip -t "$STAGE/$F" 2>/dev/null || die "Архив файлов не читается: копия не сохранена"
    add_to_set "$F"
    ok "Файлы (${FILES[*]}): $DEST/$F ($(du -h "$STAGE/$F" | cut -f1))"
  else warn "В $DATA_ROOT нет каталогов файлов встреч — архив файлов не создан"; fi
fi

# Дамп служит признаком готового набора для ротации. В обоих каталогах он появляется последним.
publish_set() {
  local f
  for f in "${SET_FILES[@]}"; do
    mv -T "$1/$f" "$2/$f" || return 1
  done
}
add_to_set "${OUT##*/}"
publish_set "$STAGE" "$DEST" || die "Набор не удалось сохранить в $DEST. Предыдущие копии оставлены на месте."
LOCAL_READY=1
backup_mark local ok
ok "Дамп БД: $OUT ($(du -h "$OUT" | cut -f1)), проверен pg_restore --list"
copy_to_dir() (
  local f tmp
  tmp="$(mktemp -d "$BACKUP_COPY_DIR/.backup.XXXXXX")" || return 1
  trap 'rm -rf -- "${tmp:?}"' EXIT
  for f in "${SET_FILES[@]}"; do
    [ ! -e "$BACKUP_COPY_DIR/$f" ] || return 1
    cp "$DEST/$f" "$tmp/" || return 1
  done
  # До ротации убедимся, что с ресурса читаются те же байты, которые записаны локально.
  ( cd "$tmp" && sha256sum --quiet -c ./*.sha256 ) || return 1
  publish_set "$tmp" "$BACKUP_COPY_DIR"
)
COPIED=0
if [ -n "${BACKUP_COPY_DIR:-}" ]; then
  if mkdir -p "$BACKUP_COPY_DIR" 2>/dev/null && copy_to_dir; then
    COPIED=1
    backup_mark external ok
    ok "Копия набора с контрольными суммами: $BACKUP_COPY_DIR"
    [ "$WITH_ENV" -eq 1 ] || warn "В $BACKUP_COPY_DIR нет .env: без него зашифрованные настройки не прочитать. Полный набор — backup.sh --full"
  else
    backup_mark external failed
    warn "Не удалось скопировать набор в BACKUP_COPY_DIR=$BACKUP_COPY_DIR (смонтирован ли ресурс? права?). Локальная копия сохранена: $DEST"
  fi
else
  backup_mark external disabled
fi

# Ротация: только файлы ЭТОГО проекта по шаблону имени, и весь набор целиком, иначе архивы файлов копились бы без предела.
rotate() { # rotate КАТАЛОГ
  local d="$1" f key count=1
  while IFS= read -r f; do
    [ -f "$f" ] && [ "$f" != "$d/${OUT##*/}" ] || continue
    key="${f#"$d/${COMPOSE_PROJECT_NAME}-db-"}"; key="${key%.dump}"
    [[ "$key" =~ ^[0-9]{8}-[0-9]{6}(-.*)?$ ]] || continue
    # копия перед обновлением идёт со своим числом по умолчанию: с ним она стёрла бы наборы, которые расписание хранит дольше (--keep 60)
    [[ "$LABEL" != -pre-* || "$key" =~ ^[0-9-]+-pre- ]] || continue
    count=$((count+1)); (( count > 10#$KEEP )) || continue
    rm -f -- "$f" "$f.sha256" "$d/${COMPOSE_PROJECT_NAME}-env-$key.env" "$d/${COMPOSE_PROJECT_NAME}-env-$key.env.sha256" \
      "$d/${COMPOSE_PROJECT_NAME}-files-$key.tar.gz" "$d/${COMPOSE_PROJECT_NAME}-files-$key.tar.gz.sha256"
    info "удалён старый набор: $key"
  done < <(ls -1td "$d"/"${COMPOSE_PROJECT_NAME}"-db-*.dump 2>/dev/null)
}
if [ "$ROTATE" = 1 ]; then
  rotate "$DEST"
  [ "$COPIED" = 0 ] || rotate "$BACKUP_COPY_DIR"
fi
[ -s "$OUT" ] || die "Дамп не найден после ротации. Проверьте время на сервере и даты предыдущих копий."
ok "Резервное копирование завершено."
if [ "$PRINT_PATH" = 1 ]; then printf '%s\n' "$OUT" >&3; fi
