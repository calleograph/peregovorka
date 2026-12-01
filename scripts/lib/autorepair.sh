# shellcheck shell=bash
# Автопочинка обновления: всё, из-за чего update.sh раньше останавливался и ждал человека, исправляется само — без потери чего-либо.
# Правило: ничего не удаляется безвозвратно. Локальные правки, новые файлы и локальные коммиты СНАЧАЛА сохраняются в
# $DATA_ROOT/backups/local-changes-<время>/ (и в git), и только потом рабочая копия приводится к целевой версии.
# Подключается из common.sh (нужны REPO_ROOT, DATA_ROOT, log/ok/warn/info, upd_* из updatelib.sh).

# Git под другим пользователем, чем владелец каталога (помощник обновлений, sudo): «detected dubious ownership» останавливал любую команду git.
# Разрешаем ТОЛЬКО этот каталог и ТОЛЬКО для процесса обновления (переменными окружения, глобальный git-конфиг не меняется).
upd_git_env() {
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$REPO_ROOT"
  export GIT_TERMINAL_PROMPT=0                       # не ждать ввода пароля от удалённого репозитория
}

# Зависшие блокировки git (процесс git был убит: перезагрузка, нехватка памяти, прерванное обновление) — index.lock и *.lock в refs.
# Снимаются только если ни один процесс git сейчас не работает в этом каталоге и файлу блокировки больше минуты.
upd_git_unlock() {
  local gd f n=0
  gd="$(git -C "$REPO_ROOT" rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  pgrep -x git >/dev/null 2>&1 && return 0           # какой-то git сейчас работает — блокировка может быть живой
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    rm -f -- "$f" && n=$((n + 1))
  done < <(find "$gd" -maxdepth 4 -name '*.lock' -type f -mmin +1 2>/dev/null)
  [ "$n" -gt 0 ] && warn "Автопочинка: сняты зависшие блокировки git ($n) — прежний процесс git был прерван"
  return 0
}

# git fetch с починкой: обычные повторы (upd_git_fetch), затем принудительное обновление тегов (тег переставили в origin) и
# дозагрузка мелкого клона (shallow), затем повторное снятие блокировок. Нет сети — это не чинится: ошибка с понятной причиной.
upd_git_fetch_repair() {
  upd_git_fetch >/dev/null 2>&1 && return 0
  upd_git_unlock
  warn "Автопочинка: git fetch не прошёл — повтор с принудительным обновлением тегов"
  git -C "$REPO_ROOT" fetch --tags --force --prune origin >/dev/null 2>&1 && return 0
  if [ "$(git -C "$REPO_ROOT" rev-parse --is-shallow-repository 2>/dev/null)" = true ]; then
    warn "Автопочинка: мелкий клон — догружаю историю (git fetch --unshallow)"
    git -C "$REPO_ROOT" fetch --unshallow --tags --force origin >/dev/null 2>&1 && return 0
  fi
  GIT_RETRIES=2 upd_git_fetch >/dev/null 2>&1
}

upd_saved_dir() { # новый каталог для сохранения локальных изменений
  local d; d="${BACKUP_DIR:-$DATA_ROOT/backups}/local-changes-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$d" 2>/dev/null || { d="$DATA_ROOT/state/local-changes-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$d"; }
  chmod 700 "$d" 2>/dev/null
  printf '%s\n' "$d"
}

# Локальные правки файлов проекта и новые файлы (раньше: «Обнаружены локальные изменения. Обновление остановлено»).
# Сохраняются: changes.patch (git diff --binary HEAD), untracked.tar.gz (новые файлы, кроме игнорируемых — .env и данные не трогаются),
# status.txt и README.txt с командами возврата; дополнительно — git stash. Затем рабочая копия чистая. Печатает каталог сохранения.
upd_save_local_changes() {
  local st d untracked f
  st="$(git -C "$REPO_ROOT" status --porcelain --untracked-files=all 2>/dev/null)"
  [ -n "$st" ] || return 0
  d="$(upd_saved_dir)"
  printf '%s\n' "$st" > "$d/status.txt"
  git -C "$REPO_ROOT" diff --binary HEAD > "$d/changes.patch" 2>/dev/null
  untracked="$(git -C "$REPO_ROOT" ls-files --others --exclude-standard -z 2>/dev/null | tr '\0' '\n')"
  if [ -n "$untracked" ]; then
    git -C "$REPO_ROOT" ls-files --others --exclude-standard -z | tar -C "$REPO_ROOT" --null -T - -czf "$d/untracked.tar.gz" 2>/dev/null
  fi
  cat > "$d/README.txt" <<EOF
Локальные изменения файлов проекта, найденные перед обновлением $(date -Is) на commit $(git -C "$REPO_ROOT" rev-parse --short=12 HEAD).
Обновление сохранило их здесь и продолжилось на чистой копии. Ничего не удалено.
  status.txt          — что было изменено (git status)
  changes.patch       — правки отслеживаемых файлов: вернуть — git -C $REPO_ROOT apply --3way $d/changes.patch
  untracked.tar.gz    — новые файлы: вернуть — tar -C $REPO_ROOT -xzf $d/untracked.tar.gz
Та же копия есть в git stash (git -C $REPO_ROOT stash list). Настройки установки хранятся в .env и не входят сюда — они не менялись.
EOF
  if git -C "$REPO_ROOT" stash push --include-untracked -m "peregovorka-update-$(date +%Y%m%d-%H%M%S)" >/dev/null 2>&1 \
     && [ -z "$(git -C "$REPO_ROOT" status --porcelain --untracked-files=all 2>/dev/null)" ]; then :
  else
    # stash не справился (права, необычные файлы): копия уже в каталоге — возвращаем отслеживаемые файлы, новые переносим туда же
    git -C "$REPO_ROOT" checkout -- . >/dev/null 2>&1
    while IFS= read -r f; do
      [ -n "$f" ] || continue
      mkdir -p "$d/untracked/$(dirname "$f")" && mv -f -- "$REPO_ROOT/$f" "$d/untracked/$f" 2>/dev/null
    done <<<"$untracked"
  fi
  printf '%s\n' "$d"
  [ -z "$(git -C "$REPO_ROOT" status --porcelain --untracked-files=all 2>/dev/null)" ]
}

# Локальные коммиты, которых нет в целевой версии (история разошлась): bundle в каталоге сохранения + ссылка refs/peregovorka/saved/<время>.
upd_save_local_commits() { # OLD TARGET → печатает каталог сохранения
  local old="$1" target="$2" d ref
  [ "$(git -C "$REPO_ROOT" rev-list --count "$target..$old" 2>/dev/null || echo 0)" -gt 0 ] || return 0
  d="$(upd_saved_dir)"; ref="refs/peregovorka/saved/$(date +%Y%m%d-%H%M%S)"
  git -C "$REPO_ROOT" update-ref "$ref" "$old" 2>/dev/null
  git -C "$REPO_ROOT" bundle create "$d/local-commits.bundle" "$ref" "^$target" >/dev/null 2>&1
  git -C "$REPO_ROOT" log --oneline "$target..$old" > "$d/local-commits.txt" 2>/dev/null
  cat > "$d/README.txt" <<EOF
Коммиты, сделанные на сервере и отсутствующие в устанавливаемой версии (история разошлась с origin), $(date -Is).
Обновление их сохранило и перешло на целевую версию. Ничего не удалено.
  local-commits.txt     — список
  local-commits.bundle  — сами коммиты (git -C $REPO_ROOT fetch $d/local-commits.bundle)
В репозитории они доступны по ссылке $ref (git -C $REPO_ROOT log $ref).
EOF
  printf '%s\n' "$d"
}

# Куда обновляться, если канал не определяется по HEAD: релизные теги vX.Y.Z (штатный канал установщика), иначе ветка по умолчанию origin.
upd_default_target() {
  local t
  t="$(upd_release_target)"; [ -n "$t" ] && { printf '%s\n' "$t"; return 0; }
  t="$(git -C "$REPO_ROOT" rev-parse --verify --quiet 'refs/remotes/origin/HEAD^{commit}' 2>/dev/null)" && { printf '%s\n' "$t"; return 0; }
  git -C "$REPO_ROOT" rev-parse --verify --quiet 'refs/remotes/origin/main^{commit}' 2>/dev/null
}

# Действия ограничены кэшем сборки. Образы и файлы данных не участвуют в очистке.
_build_cache_gb() {
  docker_recovery_docker 45 system df --format '{{.Type}}|{{.Size}}' 2>/dev/null | awk -F'|' '$1=="Build Cache" {
    v=$2; n=v+0; u=v; gsub(/[0-9.]/, "", u); m=1/1e9
    if (u=="kB"||u=="KB") m=1/1e6; else if (u=="MB") m=1/1e3; else if (u=="GB") m=1; else if (u=="TB") m=1000
    g=n*m; printf "%d\n", (g==int(g) ? g : int(g)+1) }'
}

# Измерения строго по разделам. Пустое значение означает, что измерение недоступно.
upd_disk_lines() { docker_recovery_disk_lines "$DATA_ROOT" "${MIN_FREE_DISK_GB:-30}" "${UPD_MIN_FREE_GB:-15}"; }
upd_disk_shortage() { awk -F'|' '$3 ~ /^[0-9]+$/ && $4 ~ /^[0-9]+$/ && $3 < $4 {print}' <<< "$1"; }
upd_disk_format() {
  awk -F'|' '$3 ~ /^[0-9]+$/ && $4 ~ /^[0-9]+$/ {printf "%s (%s): %.2f ГиБ, нужно %.2f ГиБ; ", $1,$2,$3/1073741824,$4/1073741824}' <<< "$1"
}

upd_disk_maintenance() ( # install — очищаем только при нехватке места, update — ещё и подрезаем разросшийся кэш
  local mode="${1:-update}" limits report before cache step=0 keep_flag pressure=0
  local days="${UPD_BUILD_CACHE_KEEP_DAYS:-7}" keep="${UPD_BUILD_CACHE_KEEP_GB:-8}" max="${UPD_BUILD_CACHE_MAX_GB:-20}"
  local dr_lock_fd
  [ "${DRY_RUN:-0}" != 1 ] || return 0
  report="$(upd_disk_lines)" || return 0
  limits="$(upd_disk_shortage "$report")"
  before="$(upd_disk_format "$report")"
  if ! docker_recovery_local; then
    [ -z "$limits" ] && return 0
    warn "Места мало ($before). Очистка доступна только для локального системного Docker."
    return 1
  fi
  if [ -n "$limits" ]; then
    docker_recovery_pressure "$DATA_ROOT" "${MIN_FREE_DISK_GB:-30}" "${UPD_MIN_FREE_GB:-15}" true || pressure=$?
    if [ "$pressure" -eq 1 ]; then
      warn "На разделах Docker и containerd места достаточно. Кэш сборки не освободит место на отдельном разделе данных."
      return 1
    fi
  fi
  cache="$(_build_cache_gb)"
  [[ "$days" =~ ^[0-9]{1,5}$ ]] || days=7
  [[ "$keep" =~ ^[0-9]{1,5}$ ]] || keep=8
  [[ "$max" =~ ^[0-9]{1,5}$ ]] || max=20
  _goal() { [ -z "$limits" ] && { [ "$mode" = install ] || [ -z "$cache" ] || [ "$cache" -le "$max" ]; }; }
  _goal && return 0
  info "Диск перед очисткой: $before кэш сборки ${cache:-не измерен} ГБ."
  if [ "${UPD_DISK_MAINTENANCE:-1}" = 0 ]; then
    warn "Автоматическое обслуживание выключено (UPD_DISK_MAINTENANCE=0)."
    [ -z "$limits" ]; return
  fi
  if [ "$EUID" -eq 0 ] && ! _dr_lock; then
    warn "Обслуживание локального Docker уже выполняется или недоступна блокировка."
    [ -z "$limits" ]; return
  fi
  _step() {
    local what="$1"; shift
    step=$((step + 1))
    docker_recovery_docker 1800 builder prune -f "$@" >/dev/null 2>&1 || warn "Ступень $step ($what) не завершилась успешно."
    report="$(upd_disk_lines)" || report=""
    limits="$(upd_disk_shortage "$report")"; cache="$(_build_cache_gb)"
    info "Ступень $step — $what. $(upd_disk_format "$report") Кэш сборки ${cache:-не измерен} ГБ."
  }
  _step "очистка неиспользуемого кэша старше $days дней" --filter "until=$((10#$days * 24))h"
  if ! _goal; then
    if docker_recovery_docker 8 builder prune --help 2>&1 | grep -q -- '--reserved-space'; then keep_flag=--reserved-space; else keep_flag=--keep-storage; fi
    _step "подрезка кэша с сохранением ${keep} ГБ" "$keep_flag" "${keep}gb"
  fi
  [ -z "$limits" ] || _step "очистка всего неиспользуемого кэша сборки" -a
  if [ "$mode" = update ]; then upd_action "кэш сборки Docker: до очистки $before после очистки $(upd_disk_format "$report")"; fi
  [ -z "$limits" ] && return 0
  warn "После очистки всё ещё мало места. $(upd_disk_format "$limits") Освободите место на этих разделах."
  return 1
)

upd_docker_no_active_meetings() {
  local pg n
  pg="$(docker_recovery_docker 10 ps -q --no-trunc --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}" \
    --filter label=com.docker.compose.service=postgres)" || return 1
  [[ "$pg" =~ ^[0-9a-f]{64}$ ]] || return 1
  n="$(docker_recovery_docker 12 exec "$pg" psql -X -v ON_ERROR_STOP=1 -At --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    -c 'SELECT count(*) FROM meetings WHERE ended_at IS NULL')" || return 1
  [ "$n" = 0 ]
}

upd_docker_install_no_active_meetings() {
  local containers
  containers="$(docker_recovery_docker 10 ps -aq --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}")" || return 1
  [ -z "$containers" ] || upd_docker_no_active_meetings
}

# Выполняется один раз перед основным Preflight. Повторный вызов очистки перед сборкой не получает разрешения на перезапуск.
upd_prepare_disk() {
  local allow="$1" mode="$2" pressure=0 recovery_rc=0 guard=upd_docker_no_active_meetings
  upd_disk_maintenance "$mode" && return 0
  if [ "${UPD_DISK_MAINTENANCE:-1}" = 0 ] ||
     ! docker_recovery_can_help "$DATA_ROOT" "${MIN_FREE_DISK_GB:-30}" "${UPD_MIN_FREE_GB:-15}"; then
    return 0  # Preflight проверит пороги и укажет, на каком разделе не хватает места.
  fi
  if [ "$allow" != 1 ]; then
    warn "Есть признаки сбоя учёта кэша Docker. Перезапуск требует разового разрешения администратора."
    return 0
  fi
  [ "$mode" != install ] || guard=upd_docker_install_no_active_meetings
  info "Одна попытка восстановления Docker и containerd с повторной очисткой кэша."
  docker_recovery_restart "$COMPOSE_PROJECT_NAME" "$DATA_ROOT" "${MIN_FREE_DISK_GB:-30}" "${UPD_MIN_FREE_GB:-15}" \
    "$guard" 1 || recovery_rc=$?
  case "$recovery_rc" in 0) ;; 3) return 0 ;; *) return 1 ;; esac
  docker_recovery_pressure "$DATA_ROOT" "${MIN_FREE_DISK_GB:-30}" "${UPD_MIN_FREE_GB:-15}" || pressure=$?
  if [ "$pressure" -ne 1 ]; then
    warn "После восстановления достаточный объём свободного места не подтверждён."
    return 1
  fi
  [ "$mode" != update ] || upd_action "Docker и containerd восстановлены, кэш очищен, свободное место проверено"
  return 0
}
