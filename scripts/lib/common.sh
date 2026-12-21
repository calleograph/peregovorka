#!/usr/bin/env bash
# Общие функции для scripts/*.sh. Подключается через `source`, сама ничего не выполняет.
#
# Принципы:
#  - работаем ТОЛЬКО с объектами текущего compose-проекта (-p COMPOSE_PROJECT_NAME);
#  - .env разбирается как данные (НЕ выполняется как shell), поэтому спецсимволы в
#    паролях безопасны;
#  - любая неопределённость = отказ (die), а не «попытка исправить».

if [ -n "${_VM_COMMON_LOADED:-}" ]; then return 0; fi
_VM_COMMON_LOADED=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env}"
COMPOSE_FILE_MAIN="$REPO_ROOT/deployment/compose.yml"
COMPOSE_FILE_GPU="$REPO_ROOT/deployment/compose.gpu.yml"
COMPOSE_FILE_LOCAL="$REPO_ROOT/deployment/compose.local.yml"
DRY_RUN="${DRY_RUN:-0}"

if [ -t 1 ]; then
  C_RED=$'\033[31m'; C_GRN=$'\033[32m'; C_YEL=$'\033[33m'; C_DIM=$'\033[2m'; C_OFF=$'\033[0m'
else
  C_RED=''; C_GRN=''; C_YEL=''; C_DIM=''; C_OFF=''
fi

log()  { printf '%s\n' "$*"; }
info() { printf '%s[i]%s %s\n' "$C_DIM" "$C_OFF" "$*"; }
ok()   { printf '%s[ok]%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
warn() { printf '%s[warn]%s %s\n' "$C_YEL" "$C_OFF" "$*" >&2; }
fail() { printf '%s[FAIL]%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; }
die()  { fail "$*"; exit 1; }

# Загружает KEY=VALUE из файла в переменные окружения процесса (без eval/source).
# Пустые строки и комментарии пропускаются; кавычки вокруг значения снимаются.
# Уже заданные в окружении переменные НЕ перезаписываются (окружение приоритетнее).
load_env() {
  local file="${1:-$ENV_FILE}" line key val
  [ -f "$file" ] || die "Файл конфигурации не найден: $file (создайте из .env.example)"
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*|' '*'#'*) continue ;; esac
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"; val="${line#*=}"
    key="${key//[[:space:]]/}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    if [[ "$val" == \"*\" && "$val" == *\" && ${#val} -ge 2 ]]; then val="${val:1:${#val}-2}"
    elif [[ "$val" == \'*\' && "$val" == *\' && ${#val} -ge 2 ]]; then val="${val:1:${#val}-2}"; fi
    if [ -z "${!key+x}" ]; then
      export "$key=$val"
      if [ "$key" = IMAGE_TAG ]; then IMAGE_TAG_FROM_FILE="$val"; fi
    fi
  done < "$file"
}

# Тег образов приложения для запуска без сборки (ctl.sh start, restore.sh, sip.sh, video.sh). install/update/rebuild/rollback задают IMAGE_TAG сами,
# а в .env обычно остаётся значение из образца (dev): docker compose up искал бы несуществующий образ «<проект>-backend:dev» (найдено на установке
# 2026-10-29: restore.sh останавливал сервисы и не мог запустить их снова). Если тег пришёл из .env и вызывающий его не менял — берётся тег образа,
# с которым создан контейнер backend этого проекта; нет контейнера — образ по commit кода; иначе значение .env остаётся.
resolve_image_tag() {
  [ -n "${IMAGE_TAG_FROM_FILE+x}" ] && [ "${IMAGE_TAG:-}" = "$IMAGE_TAG_FROM_FILE" ] || return 0
  unset IMAGE_TAG_FROM_FILE
  local id img c
  id="$(docker ps -aq --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}" --filter "label=com.docker.compose.service=backend" 2>/dev/null | head -1)"
  [ -n "$id" ] && img="$(docker inspect -f '{{.Config.Image}}' "$id" 2>/dev/null)"
  if [ -n "${img:-}" ] && [ "${img##*:}" != "$img" ] && docker image inspect "$img" >/dev/null 2>&1; then export IMAGE_TAG="${img##*:}"; return 0; fi
  c="$(git -C "$REPO_ROOT" rev-parse --short=12 HEAD 2>/dev/null || true)"
  if [ -n "$c" ] && docker image inspect "${COMPOSE_PROJECT_NAME}-backend:$c" >/dev/null 2>&1; then export IMAGE_TAG="$c"; fi
  return 0
}

# «Стерильное» окружение для жизненного цикла (install/update/updater/rebuild/ctl): параметры проекта берутся ТОЛЬКО из .env.
# Docker Compose отдаёт переменным окружения приоритет над --env-file, а load_env не перезаписывает уже заданные переменные —
# поэтому случайно унаследованные ASR_*, NGINX_*, LIVEKIT_* (из профиля пользователя, sudo -E, systemd Environment=) тихо подменяли .env
# (реальный случай: в .env ASR_MAX_CONCURRENT_INFERENCE=1, а в контейнер попадало 2). Вызывать ДО load_env.
# Сохраняются только управляющие переменные (PEREGOVORKA_KEEP_VARS) и всё, что явно перечислено в PEREGOVORKA_KEEP_ENV (через пробел);
# PEREGOVORKA_KEEP_ENV=all отключает очистку (для отладки и тестов).
PEREGOVORKA_KEEP_VARS="ENV_FILE IMAGE_TAG DRY_RUN BUILD_MODE FORCE_BUILD APP_BUILT_AT_OVERRIDE APP_BUILD_TIME UPDATE_SOURCE UPDATE_BY GIT_RETRIES UPD_POLL UPD_REPORT_EVERY ALLOW_DOCKER_RECOVERY"
sanitize_project_env() {
  [ "${PEREGOVORKA_KEEP_ENV:-}" = all ] && return 0
  local f n k keep
  for n in $(compgen -e); do
    case "$n" in
      ASR_*|NGINX_*|LIVEKIT_*|LDAP_*|POSTGRES_*|REDIS_*|GIGAAM_*|TRUSTED_PROXY_*|SESSION_*|LOGIN_*|DEFAULT_*|COOKIE_*|DOCS_*|LOG_LEVEL|LOG_FORMAT|WEB_*|MEETING_*|MIN_FREE_DISK_GB|MIN_RAM_GB|BACKUP_DIR|INTERNAL_API_TOKEN|APP_MASTER_KEY|APP_PUBLIC_URL|APP_ROOT|DATA_ROOT|INSTALL_PROFILE|COMPOSE_*) ;;
      *) continue ;;
    esac
    keep=0
    for k in $PEREGOVORKA_KEEP_VARS ${PEREGOVORKA_KEEP_ENV:-}; do [ "$k" = "$n" ] && keep=1 && break; done
    [ "$keep" -eq 1 ] || unset "$n"
  done
  # всё, что описано в самом .env / .env.example (на случай новых параметров вне перечисленных префиксов)
  for f in "$ENV_FILE" "$REPO_ROOT/.env.example"; do
    [ -r "$f" ] || continue
    while IFS= read -r n; do
      keep=0
      for k in $PEREGOVORKA_KEEP_VARS ${PEREGOVORKA_KEEP_ENV:-}; do [ "$k" = "$n" ] && keep=1 && break; done
      [ "$keep" -eq 1 ] || unset "$n"
    done < <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*=' "$f" | tr -d '=')
  done
  return 0
}

require_vars() {
  local missing=0 v
  for v in "$@"; do
    if [ -z "${!v:-}" ]; then fail "Не задана переменная $v в $ENV_FILE"; missing=1; fi
  done
  [ "$missing" -eq 0 ] || exit 1
}

validate_project_name() {
  [[ "${COMPOSE_PROJECT_NAME:-}" =~ ^[a-z][a-z0-9_-]{2,40}$ ]] \
    || die "COMPOSE_PROJECT_NAME должен быть уникальным: a-z0-9_- , начинаться с буквы, 3-41 символ"
  case "$COMPOSE_PROJECT_NAME" in
    postgres|redis|backend|frontend|web|app|livekit|asr|nginx|docker|default)
      die "COMPOSE_PROJECT_NAME='$COMPOSE_PROJECT_NAME' — слишком общее имя, возможен конфликт с другими проектами" ;;
  esac
}

# Массив аргументов compose для текущего экземпляра.
compose_args() {
  EXT_PROPAGATION="$(ext_propagation)"; export EXT_PROPAGATION
  resolve_image_tag
  COMPOSE_ARGS=(compose -p "$COMPOSE_PROJECT_NAME" --project-directory "$REPO_ROOT/deployment"
                --env-file "$ENV_FILE" -f "$COMPOSE_FILE_MAIN")
  if [ "${ASR_DEVICE:-cpu}" = "cuda" ]; then COMPOSE_ARGS+=(-f "$COMPOSE_FILE_GPU"); fi
  # дополнения этого сервера (extra_hosts, адреса DMZ): файла нет в git, поэтому обновление его не трогает и всегда учитывает
  if [ -f "$COMPOSE_FILE_LOCAL" ]; then COMPOSE_ARGS+=(-f "$COMPOSE_FILE_LOCAL"); fi
  # SIP-телефония (контейнер livekit-sip): только если включена (SIP_ENABLED=yes) и образ скачан
  if declare -F sip_active >/dev/null 2>&1 && sip_active; then COMPOSE_ARGS=("${COMPOSE_ARGS[0]}" --profile sip "${COMPOSE_ARGS[@]:1}"); fi
  # видеозапись (контейнер livekit-egress): только если включена (VIDEO_ENABLED=yes) и образ скачан
  if declare -F video_active >/dev/null 2>&1 && video_active; then
    COMPOSE_ARGS=("${COMPOSE_ARGS[0]}" --profile video "${COMPOSE_ARGS[@]:1}")
    if mediamtx_ready; then COMPOSE_ARGS=("${COMPOSE_ARGS[0]}" --profile lowlat "${COMPOSE_ARGS[@]:1}"); fi
  fi
}

# Том внешних хранилищ: rslave — новые тома появляются в работающем контейнере сами. На сервере без общих монтирований Docker отказал бы в запуске контейнера, поэтому там rprivate.
ext_propagation() { if findmnt -no PROPAGATION -T "${DATA_ROOT:-/}" 2>/dev/null | grep -Eq 'shared|slave'; then echo rslave; else echo rprivate; fi; }
dc() { compose_args; docker "${COMPOSE_ARGS[@]}" "$@"; }

# Выполняет команду либо только печатает её в режиме DRY_RUN=1.
run() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '%s[dry-run]%s %s\n' "$C_YEL" "$C_OFF" "$*"
  else
    "$@"
  fi
}

# Занят ли локальный порт ("tcp"|"udp"). Возвращает 0, если занят.
port_busy() {
  local proto="$1" port="$2"
  if ! command -v ss >/dev/null 2>&1; then return 2; fi
  if [ "$proto" = "tcp" ]; then
    ss -H -ltn "sport = :$port" 2>/dev/null | grep -q .
  else
    ss -H -lun "sport = :$port" 2>/dev/null | grep -q .
  fi
}

# Опубликован ли порт контейнерами ИМЕННО этого compose-проекта.
port_owned_by_project() {
  local port="$1"
  command -v docker >/dev/null 2>&1 || return 1
  docker ps --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}" \
    --format '{{.Ports}}' 2>/dev/null | grep -Eq "(:|^)${port}->|:${port}->"
}

# Версия сборки: VERSION (единственный источник) + commit из git + время сборки. Передаётся образам как APP_VERSION/APP_GIT_COMMIT/APP_BUILT_AT.
# commit «unknown» возникает только вне git-репозитория; update.sh/rebuild.sh в этом случае останавливаются, а не собирают образ без commit.
host_version_info() {
  APP_VERSION_FILE="$REPO_ROOT/VERSION"
  APP_VERSION="$(version_file_read "$APP_VERSION_FILE")"
  ver_valid "$APP_VERSION" || APP_VERSION="0.0.0"
  APP_GIT_COMMIT="$(git_head_commit "$REPO_ROOT")"
  [ -n "$APP_GIT_COMMIT" ] || APP_GIT_COMMIT="unknown"
  APP_BUILT_AT="${APP_BUILT_AT_OVERRIDE:-${APP_BUILD_TIME:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}}"
  export APP_VERSION APP_GIT_COMMIT APP_BUILT_AT
}

# Чистые функции (.env, пути, LDAP, RAM, сводка портов)
# shellcheck source=envlib.sh
source "$(dirname "${BASH_SOURCE[0]}")/envlib.sh"
# shellcheck source=versionlib.sh
source "$(dirname "${BASH_SOURCE[0]}")/versionlib.sh"

# shellcheck source=dockerlib.sh
source "$(dirname "${BASH_SOURCE[0]}")/dockerlib.sh"
# shellcheck source=dockerrecovery.sh
source "$(dirname "${BASH_SOURCE[0]}")/dockerrecovery.sh"
# shellcheck source=updatelib.sh
source "$(dirname "${BASH_SOURCE[0]}")/updatelib.sh"
# shellcheck source=autorepair.sh
source "$(dirname "${BASH_SOURCE[0]}")/autorepair.sh"
# shellcheck source=netcheck.sh
source "$(dirname "${BASH_SOURCE[0]}")/netcheck.sh"
# shellcheck source=updtxn.sh
source "$(dirname "${BASH_SOURCE[0]}")/updtxn.sh"
# shellcheck source=mask.sh
source "$(dirname "${BASH_SOURCE[0]}")/mask.sh"
# shellcheck source=modelslib.sh
source "$(dirname "${BASH_SOURCE[0]}")/modelslib.sh"

# shellcheck source=verifylib.sh
source "$(dirname "${BASH_SOURCE[0]}")/verifylib.sh"
source "$(dirname "${BASH_SOURCE[0]}")/depslib.sh"

# shellcheck source=prereqlib.sh
source "$(dirname "${BASH_SOURCE[0]}")/prereqlib.sh"
# shellcheck source=repairlib.sh
source "$(dirname "${BASH_SOURCE[0]}")/repairlib.sh"
# shellcheck source=siplib.sh
source "$(dirname "${BASH_SOURCE[0]}")/siplib.sh"
# shellcheck source=imglib.sh
source "$(dirname "${BASH_SOURCE[0]}")/imglib.sh"
# shellcheck source=videolib.sh
source "$(dirname "${BASH_SOURCE[0]}")/videolib.sh"
# shellcheck source=complib.sh
source "$(dirname "${BASH_SOURCE[0]}")/complib.sh"

# Процессов backend по числу vCPU: отправная точка, а не обещание вместимости (замеры и их условия: docs/DB_AND_SCALING.md);
# на общем сервере ядра делят распознавание речи и языковая модель — процессов меньше. Каждый процесс — около 300 МБ памяти.
backend_workers() {
  local cpus="${1:-4}" profile="${2:-standalone}" w
  case "$cpus" in ''|*[!0-9]*) cpus=4 ;; esac
  if [ "$profile" = "shared-host" ]; then w=$(( cpus / 4 )); else w=$(( cpus / 2 )); fi
  [ "$w" -gt 8 ] && w=8
  [ "$w" -lt 1 ] && w=1
  printf '%s\n' "$w"
}

# max_connections PostgreSQL под пулы всех процессов backend (размеры — как backend/app/db.py pool_plan: запросы и фоновые, каждый ×2, +2 служебных) + 10;
# от 300 до 600 — сверх этого backend сам ужмёт пулы (pool_plan), чтобы не упереться в предел базы.
pg_max_connections() {
  local workers="${1:-1}" cpus="${2:-4}" api bg n
  case "$cpus" in ''|*[!0-9]*) cpus=4 ;; esac
  case "$workers" in ''|*[!0-9]*) workers=1 ;; esac
  api=$(( cpus * 3 )); [ "$api" -lt 10 ] && api=10; [ "$api" -gt 40 ] && api=40
  bg=$cpus; [ "$bg" -lt 4 ] && bg=4; [ "$bg" -gt 12 ] && bg=12
  n=$(( workers * (2 * api + 2 * bg + 2) + 10 ))
  [ "$n" -lt 300 ] && n=300
  [ "$n" -gt 600 ] && n=600
  printf '%s\n' "$n"
}

# Встроенная локальная модель (Qwen3, llama.cpp) удалена в 0.56.0: контейнер прежней версии и файлы модели (≈1,3 ГБ) больше не нужны.
# Настройки, выбиравшие её, переводит миграция 0056. Удаляются только известные файлы модели; другие файлы каталога не трогаются.
legacy_llm_cleanup() {
  local ids d f n=0
  ids="$(docker ps -aq --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-}" --filter "label=com.docker.compose.service=llm-local" 2>/dev/null || true)"
  if [ -n "$ids" ] && [ "${DRY_RUN:-0}" != "1" ]; then
    # shellcheck disable=SC2086
    docker rm -f $ids >/dev/null 2>&1 && info "Контейнер прежней встроенной модели (llm-local) удалён"
  fi
  d="${DATA_ROOT:-}/models/llm"
  { [ -n "${DATA_ROOT:-}" ] && [ -d "$d" ]; } || return 0
  for f in "$d/Qwen3-1.7B-Q4_K_M.gguf" "$d/Qwen3-0.6B-Q4_K_M.gguf" "$d/Qwen3-1.7B-Q4_K_M.gguf.part" "$d/Qwen3-0.6B-Q4_K_M.gguf.part"; do
    if [ -e "$f" ]; then
      if [ "${DRY_RUN:-0}" = "1" ]; then info "[dry-run] удалил бы $f"; else rm -f "$f" && n=$((n + 1)); fi
    fi
  done
  rmdir "$d" 2>/dev/null || true
  if [ "$n" -gt 0 ]; then info "Файлы прежней встроенной модели удалены: $n"; fi
  return 0
}
