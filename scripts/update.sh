#!/usr/bin/env bash
# update.sh — ШТАТНОЕ обновление существующей установки Peregovorka. Единственный рекомендуемый способ обычного обновления:
#
#   ./scripts/check-updates.sh      # есть ли обновления (ничего не меняет)
#   ./scripts/update.sh             # обновить
#
#   scripts/update.sh [--env FILE] [--ref SHA|TAG] [--pull] [--force-build] [--yes] [--dry-run]
#                     [--stash] [--no-backup] [--skip-models] [--skip-preflight] [--no-nginx] [--skip-smoke] [--wait СЕК]
#                     [--allow-docker-recovery] # разрешить один перезапуск Docker и containerd при сбое очистки
#
# Что делает (по порядку): определяет проект и текущий commit → git fetch и список новых commit'ов → локальные изменения файлов проекта
# СОХРАНЯЕТ (scripts/lib/autorepair.sh: патч, архив, git stash — в BACKUP_DIR/local-changes-*) и продолжает → резервная копия .env и сравнение с новым .env.example (только имена, без значений) →
# git merge --ff-only → [новая версия скрипта продолжает работу] → безопасные новые параметры .env, закрепление LiveKit на проверенной
# версии → место на диске (обслуживание кэша сборки) → preflight → проверка моделей (ничего не скачивает повторно) → backup БД → сборка образов (retry сети, fallback BuildKit→legacy,
# commit/время сборки в образах) → Alembic upgrade head (current == head) → запуск и ожидание healthcheck → миграция собственного
# nginx-site → verify → smoke-test → итог.
#
# Никогда: git reset --hard, удаление DATA_ROOT/моделей/томов PostgreSQL, перезапись .env (только резервная копия и дописывание
# безопасных параметров), повторный install. Автопочинка (autorepair.sh): зависшие блокировки git, «dubious ownership», сбой fetch, мелкий клон,
# локальные правки и коммиты (сохраняются, затем — целевая версия), канал без upstream/не на теге (→ релизы), нехватка места для сборки.
# Сбой до перезапуска сервисов — код возвращается на прежнюю версию; сервисы не стали здоровыми — автоматический откат (rollback.sh).
# --stash оставлен для совместимости (сохранение теперь выполняется всегда).
# --dry-run: показывает план (fetch допустим), ничего не меняет. Прерванное обновление безопасно повторить той же командой.
#
# Весь рабочий код обёрнут в функции и читается целиком до выполнения: git merge может заменить этот файл на диске, не ломая запуск.
set -uo pipefail
trap '' HUP      # обрыв SSH не останавливает обновление на полпути, когда приложение выключено; дочерние процессы это наследуют
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

REF=""; PULL=0; YES=0; FORCE=0; NO_BACKUP=0; SKIP_SMOKE=0; SKIP_MODELS=0; SKIP_PREFLIGHT=0; NO_NGINX=0; STASH=0; WAIT=180; PHASE=1; SKIP_NETCHECK=0
ALLOW_DOCKER_RECOVERY=0
ARGV=("$@")
while [ $# -gt 0 ]; do
  case "$1" in
    --env) ENV_FILE="$2"; shift 2 ;;
    --ref) REF="$2"; shift 2 ;;
    --pull) PULL=1; shift ;;
    --force-build) FORCE=1; shift ;;
    --yes|-y) YES=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --stash) STASH=1; shift ;;
    --no-backup) NO_BACKUP=1; shift ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    --skip-preflight) SKIP_PREFLIGHT=1; shift ;;
    --allow-docker-recovery) ALLOW_DOCKER_RECOVERY=1; shift ;;
    --no-nginx) NO_NGINX=1; shift ;;
    --skip-smoke) SKIP_SMOKE=1; shift ;;
    --skip-netcheck) SKIP_NETCHECK=1; shift ;;
    --wait) WAIT="$2"; shift 2 ;;
    --phase2) PHASE=2; shift ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) die "Неизвестный аргумент: $1 (справка: scripts/update.sh --help)" ;;
  esac
done
export DRY_RUN

STEP=0; STEPS=19; CUR_STAGE="init"; UPD_STARTED="$(date +%s)"
step() { STEP=$((STEP + 1)); CUR_STAGE="$1"; [ "$DRY_RUN" = "1" ] || upd_state_set stage "$1" 2>/dev/null; log; log "[$STEP/$STEPS] $1"; }
DEPLOY_STARTED=0
stop_update() { # stop_update сообщение — остановка с понятным указанием, что делать дальше
  fail "$*"
  [ "$DRY_RUN" = "1" ] || { upd_state_set result "failed_at_${CUR_STAGE}" 2>/dev/null; upd_state_set update_status failed 2>/dev/null; upd_history_append failed "$CUR_STAGE"; }
  if [ "$PHASE" -eq 2 ] && [ "$DRY_RUN" != "1" ]; then upd_autorecover; fi
  warn "Обновление остановлено на этапе «${CUR_STAGE}». Данные, .env и модели не затронуты. Устраните причину и повторите ./scripts/update.sh — он продолжит (сборка и миграции идемпотентны)."
  [ "$DRY_RUN" = "1" ] || { upd_report_write "остановлено" "$*" "$(upd_advice "$*")"; info "Отчёт об обновлении: ${DATA_ROOT}/updater/report.txt (в веб-интерфейсе — «Обновления» → «Отчёт»)"; }
  exit 1
}

# Рекомендация к отчёту по причине остановки (что сделать, если автоматически не исправилось)
upd_advice() {
  case "$*" in
    *"Источники сборки"*|*"registry-network"*|*"источник зависимостей"*) netcheck_advice | head -3 | tr '\n' ' '; echo "После устранения повторите обновление: уже собранные компоненты повторно не собираются." ;;
    *"git fetch"*) echo "Нет доступа к репозиторию проекта: проверьте сеть/прокси сервера до GitHub и повторите обновление." ;;
    *"Сборка образов"*) echo "См. журнал сборки компонента в отчёте; если это ошибка проекта — обновитесь до исправленной версии." ;;
    *"восстановление Docker"*|*"Места для сборки"*) echo "Откройте «Docker и свободное место» или проверьте docker system df и df -h на сервере. Сверьте состояние Docker, контейнеров и свободное место перед повторным запуском." ;;
    *"Preflight"*) echo "Посмотрите пункты FAIL в журнале. Если мало места, проверьте разделы данных, Docker и containerd. Диагностика доступна в «Обновления и версии → Docker и свободное место»." ;;
    *"Резервная копия БД"*) echo "Проверьте место на диске в каталоге резервных копий и состояние PostgreSQL (scripts/logs.sh postgres), затем повторите." ;;
    *"healthy"*|*"не стали"*) echo "Посмотрите журнал сервиса из отчёта (scripts/logs.sh <сервис>); прежняя версия восстановлена автоматически, если это было возможно (см. «Автоматические действия»)." ;;
    *) echo "Повторите обновление; если остановка повторится — передайте этот отчёт в поддержку." ;;
  esac
}

# Сбой во второй фазе — сервер не остаётся в промежуточном состоянии:
#  * до перезапуска сервисов (preflight, модели, копия БД, сборка, миграция — PostgreSQL откатывает неудачную миграцию сам): работающие контейнеры
#    прежней версии не трогались — возвращаем КОД на прежний commit, и сервер целиком на прежней версии; повтор обновления начнётся с начала;
#  * после перезапуска (сервисы не стали здоровыми): автоматический откат кода и образов (rollback.sh: только если схема БД совместима с прежним кодом).
upd_autorecover() {
  local prev; prev="$(upd_state_get previous_git_commit)"
  [ -n "$prev" ] || return 0
  # 0) продолжение прерванного обновления остановилось раньше шага миграции, а схему сменил ещё прошлый запуск: спрашиваем саму базу
  if [ "${SCHEMA_CHANGED:-0}" = 0 ]; then
    local before cur; before="$(upd_state_get alembic_before)"; cur="$(_db_count "$POSTGRES_DB" "SELECT version_num FROM alembic_version" 2>/dev/null)"
    [ -n "$cur" ] && [ -n "$before" ] && [ "$before" != unknown ] && [ "$cur" != "$before" ] && SCHEMA_CHANGED=1
  fi
  # 1) схема БД уже изменена — вернуть базу ТОЧНО к копии, снятой при остановленном приложении (данные после неё не писались).
  #    Не поднялась только вспомогательная служба (asr), а web и backend работают — новой версией уже пользуются, и возврат базы стёр бы их записи
  if [ "${SCHEMA_CHANGED:-0}" = 1 ]; then
    if [[ "$(upd_svc_state web)/$(upd_svc_state backend)" =~ ^(healthy|starting)/healthy$ ]]; then
      warn "Автовосстановление: новая версия уже принимает пользователей — база к копии не возвращается, чтобы не потерять их данные"
      upd_action "база не возвращалась к копии: новая версия уже принимала пользователей"
    elif [ "$(upd_state_get backup_after_stop)" = 1 ] && upd_db_restore_exact "$(upd_state_get db_backup)"; then
      SCHEMA_CHANGED=0; alembic_verify run >/dev/null 2>&1; upd_state_set alembic_after "${ALEMBIC_CUR:-}"   # ревизия восстановленной базы — в отчёт
    else warn "Автовосстановление: схема БД изменена, а точной копии до миграции нет — прежний код поверх новой схемы не запускается (см. отчёт)"; fi
  fi
  if [ "$prev" = "$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null)" ]; then       # код не менялся (починка незавершённого обновления): остаётся только вернуть приложение
    if [ "$(upd_state_get app_stopped)" = 1 ]; then
      if [ "${SCHEMA_CHANGED:-0}" = 1 ]; then upd_app_start_any; else upd_app_start_old; fi
    fi
    return 0
  fi
  if [ "$DEPLOY_STARTED" -eq 0 ] && [ "${SCHEMA_CHANGED:-0}" = 0 ]; then
    # 2) контейнеры прежней версии не пересоздавались: вернуть код и, если приложение останавливалось, запустить прежние контейнеры
    upd_git_unlock
    if git -C "$REPO_ROOT" checkout --detach "$prev" >/dev/null 2>&1; then
      rm -f "$(upd_marker_file)"; upd_state_set result "failed_at_${CUR_STAGE}_restored_previous"
      upd_action "код возвращён на прежнюю версию ${prev:0:12}"
      # фаза 2 могла поправить .env под новую версию (тег LiveKit, параметры сети): прежнему коду — прежний .env, иначе следующий перезапуск собрал бы смесь версий
      local eb; eb="$(upd_state_get env_backup)"
      if [ -n "$eb" ] && [ -f "$eb" ] && ! cmp -s "$eb" "$ENV_FILE"; then
        cat "$eb" > "$ENV_FILE" && upd_action ".env возвращён из копии перед обновлением ($eb)"
      fi
      warn "Автовосстановление: код возвращён на прежнюю версию ${prev:0:12}; работающие сервисы не перезапускались — сервер работает как до обновления."
    else warn "Автовосстановление: вернуть код на ${prev:0:12} не удалось — работающие сервисы прежней версии не тронуты"; fi
    [ "$(upd_state_get app_stopped)" = 1 ] && upd_app_start_old
  elif [ "${SCHEMA_CHANGED:-0}" = 0 ]; then
    # 3) контейнеры уже новые: откат кода и образов (rollback.sh проверит совместимость схемы)
    warn "Автовосстановление: сервисы новой версии не заработали — откатываю код и образы на ${prev:0:12} (rollback.sh)"
    if "$REPO_ROOT/scripts/rollback.sh" --yes --env "$ENV_FILE" --to "$prev"; then
      rm -f "$(upd_marker_file)"; upd_state_set result "failed_at_${CUR_STAGE}_rolled_back"
      upd_action "выполнен откат кода и образов на ${prev:0:12}"
      ok "Автовосстановление: прежняя версия ${prev:0:12} снова работает."
    elif [ "$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null)" = "$prev" ]; then
      upd_action "выполнен откат кода и образов на ${prev:0:12}, но сервисы прежней версии не стали работоспособными (см. журнал)"
      warn "Автовосстановление: код и образы возвращены на ${prev:0:12}, но сервисы не стали работоспособными — см. отчёт и scripts/logs.sh <сервис>"
    else
      upd_action "откат на ${prev:0:12} не выполнен (см. журнал)"
      warn "Автовосстановление: откат невозможен (нет образов прежней версии или сервисы не запустились) — см. отчёт и docs/INSTALL_AND_UPDATE.md (Rollback)"
    fi
  elif [ "$(upd_state_get app_stopped)" = 1 ] || [ "$DEPLOY_STARTED" -ne 0 ]; then
    # 4) схема новая, вернуть её нельзя: прежний код не запускаем, но и сервер выключенным не оставляем
    warn "Автовосстановление: схема БД новая, поднимаю приложение на текущем коде"
    upd_app_start_any || warn "На текущем коде поднялись не все службы: ${UPD_UNHEALTHY[*]:-?} — см. отчёт и scripts/logs.sh <сервис>"
  fi
}

# --------------------------------------------------------------------------------------------- фаза 1
phase1() {
  sanitize_project_env; load_env "$ENV_FILE"; validate_project_name; require_vars DATA_ROOT
  if ! pmsg="$(validate_env_paths)"; then printf '%s\n' "$pmsg" >&2; die "Некорректный путь в .env — обновление не начато, ничего не изменено."; fi
  [ "$DRY_RUN" = "1" ] || op_lock "обновление" || exit 1
  [ "$DRY_RUN" = "1" ] || [ -f "$(upd_marker_file)" ] || { mkdir -p "$DATA_ROOT/state" 2>/dev/null; upd_actions_reset; rm -f "$DATA_ROOT/state/netcheck.txt" 2>/dev/null
    for k in app_stopped backup_after_stop alembic_before build_livekit build_backend build_asr build_web alembic_after db_backup local_changes_saved; do upd_state_set "$k" "" 2>/dev/null; done; }
  step "Определение проекта и текущей версии"
  command -v git >/dev/null || die "git не найден"
  git -C "$REPO_ROOT" rev-parse --git-dir >/dev/null 2>&1 || die "$REPO_ROOT не является git-репозиторием"
  [ "$DRY_RUN" = "1" ] || command -v docker >/dev/null || die "docker не найден"
  OLD="$(git -C "$REPO_ROOT" rev-parse HEAD)"
  log "Проект: ${COMPOSE_PROJECT_NAME} · каталог: $REPO_ROOT · текущий commit: ${OLD:0:12}"
  [ "$DRY_RUN" = "1" ] || mkdir -p "$DATA_ROOT/state" 2>/dev/null || true

  # Прерванное ранее обновление: код уже обновлён — продолжаем с фазы 2 (все этапы идемпотентны).
  if [ -f "$(upd_marker_file)" ] && [ "$(upd_state_get target_git_commit)" = "$OLD" ] && [ "$DRY_RUN" != "1" ]; then
    warn "Найдено прерванное обновление (этап «$(upd_state_get stage)»): код уже на ${OLD:0:12}. Продолжаю с сборки/проверок."
    exec bash "$REPO_ROOT/scripts/update.sh" "${ARGV[@]}" --phase2
  fi

  step "Проверка origin и новых commit'ов"
  upd_git_env; upd_git_unlock
  upd_git_fetch_repair || stop_update "git fetch не удался и после автопочинки (повторы, принудительное обновление тегов, догрузка истории): нет доступа к репозиторию — проверьте сеть/прокси сервера. Ничего не изменено, работает прежняя версия."
  if [ -n "$REF" ]; then
    CHANNEL=ref
    TARGET="$(git -C "$REPO_ROOT" rev-parse --verify "${REF}^{commit}" 2>/dev/null)" || stop_update "Не найден ref: $REF"
  else
    BRANCH="$(git -C "$REPO_ROOT" symbolic-ref --short -q HEAD || true)"
    if [ -n "$BRANCH" ] && git -C "$REPO_ROOT" rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
      CHANNEL=branch; TARGET="$(git -C "$REPO_ROOT" rev-parse '@{u}')"
    elif [ -n "$BRANCH" ] && git -C "$REPO_ROOT" rev-parse --verify --quiet "refs/remotes/origin/${BRANCH}^{commit}" >/dev/null; then
      CHANNEL=branch; TARGET="$(git -C "$REPO_ROOT" rev-parse "refs/remotes/origin/${BRANCH}")"
      warn "Автопочинка: у ветки $BRANCH не был задан upstream — использую origin/$BRANCH"
      git -C "$REPO_ROOT" branch --set-upstream-to="origin/$BRANCH" "$BRANCH" >/dev/null 2>&1 || true
    else
      HEAD_TAG="$(upd_head_release_tag)"
      CHANNEL=release
      TARGET="$(upd_default_target)"
      [ -n "$TARGET" ] || stop_update "В origin нет ни релизных тегов vX.Y.Z, ни ветки по умолчанию — обновляться не на что. Ничего не изменено."
      if [ -n "$HEAD_TAG" ]; then info "Установка на релизном теге $HEAD_TAG (HEAD отсоединён — так ставит установщик). Канал обновления: релизные теги, самый новый — $(upd_release_tag)."
      else warn "Автопочинка: установка не на релизном теге (после отката, установки по SHA или с ветки без upstream) — обновляю по каналу релизов до $(upd_release_tag || echo origin)"; fi
    fi
    if git -C "$REPO_ROOT" merge-base --is-ancestor "$TARGET" "$OLD" 2>/dev/null && [ "$OLD" != "$TARGET" ]; then
      ok "Установленная версия ${OLD:0:12} новее целевой ${TARGET:0:12} (в ней уже есть всё из неё) — откат назад обновлением не выполняется"
      TARGET="$OLD"
    elif ! git -C "$REPO_ROOT" merge-base --is-ancestor "$OLD" "$TARGET" 2>/dev/null; then
      SAVED_COMMITS="$(upd_save_local_commits "$OLD" "$TARGET")"; upd_action "история разошлась: локальные коммиты сохранены${SAVED_COMMITS:+ в $SAVED_COMMITS}"
      warn "Автопочинка: история на сервере разошлась с origin (локальные коммиты). Они сохранены${SAVED_COMMITS:+ в $SAVED_COMMITS} и в git; обновление переходит на целевую версию."
      FORCE_SWITCH=1
    fi
  fi
  log "Текущий:  ${OLD:0:12}"; log "Целевой:  ${TARGET:0:12}"
  if [ "$OLD" = "$TARGET" ]; then
    ok "Новых commit'ов нет — установка на актуальной версии."
    if [ "$FORCE" -eq 0 ] && [ "$PULL" -eq 0 ]; then
      if [ "$DRY_RUN" != "1" ] && deploy_mismatch; then
        warn "Развёртывание этой версии не завершено: ${DEPLOY_DIFF} — довожу установку до кода на сервере (сборка, копия БД и миграции, перезапуск, проверка)"
        upd_action "развёртывание не было завершено (${DEPLOY_DIFF}) — выполняется заново"
      else
        info "Выполняю только проверку состояния (verify). Пересобрать образы на том же commit: ./scripts/update.sh --force-build"
        exec "$REPO_ROOT/scripts/verify.sh" --env "$ENV_FILE"
      fi
    fi
  else
    log "Новые commit'ы ($(git -C "$REPO_ROOT" rev-list --count "$OLD..$TARGET")):"
    git -C "$REPO_ROOT" log --oneline --no-decorate -n 30 "$OLD..$TARGET" | sed 's/^/  /'
    [ "$(git -C "$REPO_ROOT" rev-list --count "$OLD..$TARGET")" -gt 30 ] && log "  … (показаны последние 30)"
    if ! git -C "$REPO_ROOT" diff --quiet "$OLD" "$TARGET" -- backend/migrations/versions 2>/dev/null; then
      MIG=1; warn "Между версиями есть МИГРАЦИИ БАЗЫ ДАННЫХ — перед ними будет сделан backup БД."
    fi
  fi

  step "Источники сборки: загрузка из среды сборки (npm, PyPI, apt, GitHub, реестр Docker)"
  if [ "$OLD" = "$TARGET" ] && [ "$FORCE" -eq 0 ] && [ "$PULL" -eq 0 ]; then info "Сборки не будет — проверка не нужна"
  elif [ "$SKIP_NETCHECK" -eq 1 ]; then warn "Проверка источников пропущена (--skip-netcheck)"
  else
    netcheck_build_sources "$TARGET"; NCRC=$?
    printf '%s\n' "${NETCHECK_LINES[@]}" | sed 's/^/  /'
    [ "$DRY_RUN" = "1" ] || printf '%s\n' "${NETCHECK_LINES[@]}" | sed '/^[[:space:]]*$/d' > "$DATA_ROOT/state/netcheck.txt" 2>/dev/null
    [ "${BUILD_NETWORK:-default}" = host ] && { upd_action "источники доступны только из сети хоста — сборка пойдёт в сети хоста (BUILD_NETWORK=host)"; export BUILD_NETWORK; }
    case "$NETCHECK_STATUS" in
      ok) ok "Все источники сборки доступны и отдают данные" ;;
      degraded) warn "Источники доступны с оговорками (см. выше) — сборка продолжится" ;;
      *) [ "$NCRC" -eq 0 ] || stop_update "Источники сборки недоступны из среды сборки (${NETCHECK_BLOCKING[*]}): $(printf '%s\n' "${NETCHECK_LINES[@]}" | grep '^FAIL' | head -2 | tr '\n' ' ') Код и работающая версия не изменены." ;;
    esac
  fi

  step "Проверка локальных изменений"
  if [ -n "$(git -C "$REPO_ROOT" status --porcelain --untracked-files=normal)" ]; then
    git -C "$REPO_ROOT" status --short >&2
    if [ "$DRY_RUN" = "1" ]; then
      info "[dry-run] локальные изменения будут сохранены (патч, архив новых файлов, git stash) в ${BACKUP_DIR:-$DATA_ROOT/backups}/local-changes-<время>/, обновление продолжится"
    else
      SAVED_CHANGES="$(upd_save_local_changes)" || stop_update "Локальные изменения сохранены в ${SAVED_CHANGES:-каталог резервных копий}, но рабочую копию не удалось очистить (права на файлы проекта?). Ничего не удалено."
      upd_state_set local_changes_saved "$SAVED_CHANGES"; upd_action "локальные изменения файлов проекта сохранены в $SAVED_CHANGES (и в git stash), рабочая копия очищена"
      warn "Автопочинка: найдены локальные изменения файлов проекта. Они СОХРАНЕНЫ в $SAVED_CHANGES (патч, новые файлы, инструкция возврата; копия и в git stash) — рабочая копия очищена, обновление продолжается."
      info "Настройки установки (.env, данные, модели) — не файлы проекта: они не менялись."
    fi
  else ok "Рабочее дерево чистое"; fi

  step "Сравнение .env с новым .env.example (только имена переменных)"
  EXNEW="$(mktemp)"; trap 'rm -f "$EXNEW"' EXIT
  git -C "$REPO_ROOT" show "$TARGET:.env.example" > "$EXNEW" 2>/dev/null || cp "$REPO_ROOT/.env.example" "$EXNEW"
  upd_env_classify "$ENV_FILE" "$EXNEW"
  if [ $((${#UPD_NEW_SAFE[@]} + ${#UPD_NEW_DECIDE[@]} + ${#UPD_NEW_EMPTY[@]})) -eq 0 ]; then ok "Новых параметров нет"; fi
  if [ "${#UPD_NEW_SAFE[@]}" -gt 0 ]; then
    log "Новые параметры (будут ДОБАВЛЕНЫ со значениями по умолчанию, существующие значения не меняются):"
    for n in "${UPD_NEW_SAFE[@]}"; do log "  + $n=$(upd_env_value "$EXNEW" "$n")"; done
  fi
  if [ "${#UPD_NEW_DECIDE[@]}" -gt 0 ]; then
    warn "Новые параметры, требующие РЕШЕНИЯ администратора (не добавляются автоматически; см. .env.example):"
    for n in "${UPD_NEW_DECIDE[@]}"; do log "  ? $n"; done
  fi
  if [ "${#UPD_NEW_EMPTY[@]}" -gt 0 ]; then
    log "Необязательные новые параметры (пустые по умолчанию):"; for n in "${UPD_NEW_EMPTY[@]}"; do log "  · $n"; done
  fi
  log "LiveKit: проверенная версия $(grep -E '^TESTED_LIVEKIT_SERVER=' "$REPO_ROOT/deployment/compat.env" 2>/dev/null | cut -d= -f2) (новая — из deployment/compat.env целевого commit)"

  if [ "$DRY_RUN" = "1" ]; then
    log; info "[dry-run] дальше было бы: резервная копия .env → переход на ${TARGET:0:12} (ветка: merge --ff-only, тег: checkout --detach) → перезапуск скрипта новой версией →"
    info "[dry-run] место на диске (обслуживание кэша сборки, если мало места или кэш больше ${UPD_BUILD_CACHE_MAX_GB:-20} ГБ) → preflight → проверка моделей → backup БД → сборка образов → Alembic upgrade head → up -d + ожидание healthcheck → nginx-site → verify → smoke-test"
    exit 0
  fi

  if [ "$YES" -ne 1 ]; then
    if [ -t 0 ]; then read -r -p "Продолжить обновление ${OLD:0:12} → ${TARGET:0:12}? [y/N] " ans; [ "$ans" = y ] || [ "$ans" = Y ] || die "Отменено."
    else die "Нет терминала для подтверждения: добавьте --yes для автоматического запуска."; fi
  fi

  step "Резервная копия .env и фиксация состояния для отката"
  ENVBK="${ENV_FILE}.backup-$(date +%Y%m%d-%H%M%S)"
  cp -p "$ENV_FILE" "$ENVBK" && chmod 600 "$ENVBK" || stop_update "Не удалось сделать резервную копию .env"
  ok "Резервная копия: $ENVBK (содержит секреты — права 600)"
  : > "$(upd_marker_file)"
  upd_state_set started_at "$(date -Is)"; upd_state_set previous_git_commit "$OLD"; upd_state_set target_git_commit "$TARGET"
  upd_state_set env_backup "$ENVBK"; upd_state_set migrations_changed "${MIG:-0}"; upd_state_set result "in_progress"; upd_state_set update_status in_progress; upd_state_set deploy_status ""; upd_state_set health_status ""; upd_state_set integration_status ""; upd_state_set integration_issues ""
  host_version_info; OLD12="${OLD:0:12}"
  if [ "$(upd_svc_state backend)" != missing ]; then
    upd_save_prev_images "$OLD12"; ok "Образы работающей версии сохранены (теги prev-${OLD12}) — для отката без пересборки"
    if alembic_verify exec; then upd_state_set alembic_before "$ALEMBIC_CUR"; else upd_state_set alembic_before "${ALEMBIC_CUR:-unknown}"; fi
  fi

  step "Обновление кода (git merge --ff-only)"
  upd_git_unlock
  if [ "$CHANNEL" = branch ] && [ "${FORCE_SWITCH:-0}" = 1 ]; then
    git -C "$REPO_ROOT" checkout -B "$BRANCH" "$TARGET" >/dev/null 2>&1 || stop_update "git checkout -B $BRANCH ${TARGET:0:12} не удался"
  elif [ "$CHANNEL" = branch ]; then
    [ "$OLD" = "$TARGET" ] || git -C "$REPO_ROOT" merge --ff-only "$TARGET" >/dev/null 2>&1 || stop_update "git merge --ff-only не удался"
  else
    [ "$OLD" = "$TARGET" ] || git -C "$REPO_ROOT" checkout --detach "$TARGET" >/dev/null 2>&1 || stop_update "git checkout --detach ${TARGET:0:12} не удался"
  fi
  ok "Код: ${OLD:0:12} → ${TARGET:0:12}"
  info "Продолжает уже НОВАЯ версия скрипта (чтобы использовать актуальные проверки)…"
  rm -f "$EXNEW"
  exec bash "$REPO_ROOT/scripts/update.sh" "${ARGV[@]}" --phase2
}

# --------------------------------------------------------------------------------------------- фаза 2
phase2() {
  sanitize_project_env; load_env "$ENV_FILE"; validate_project_name; require_vars DATA_ROOT
  op_lock "обновление" || exit 1        # первая фаза прежней версии блокировку не брала
  upd_git_env
  OLD="$(upd_state_get previous_git_commit)"; TARGET="$(git -C "$REPO_ROOT" rev-parse HEAD)"; OLD12="${OLD:0:12}"
  STEP=7
  upd_state_set target_git_commit "$TARGET"
  host_version_info
  export IMAGE_TAG="${APP_GIT_COMMIT}"
  [ "$IMAGE_TAG" != unknown ] || stop_update "Не удалось определить commit для тегов и версии образов"
  [ "$FORCE" -eq 1 ] && export FORCE_BUILD=1
  [ "$PULL" -eq 1 ] && export FORCE_BUILD=1

  step "Параметры .env: безопасные новые значения, адреса медиасоединений и закрепление LiveKit"
  # адреса ICE: адрес интерфейса, публичный адрес (STUN), режим; явные настройки администратора сохраняются (scripts/medianet.py)
  python3 -I "$REPO_ROOT/scripts/medianet.py" configure --env "$ENV_FILE" --write || warn "Адреса медиасоединений не пересчитаны — проверьте: scripts/medianet.sh check"
  load_env "$ENV_FILE"
  upd_env_classify "$ENV_FILE" "$REPO_ROOT/.env.example"
  if [ "${#UPD_NEW_SAFE[@]}" -gt 0 ]; then upd_env_append_safe "$ENV_FILE" "$REPO_ROOT/.env.example"; ok "Добавлено новых параметров: ${#UPD_NEW_SAFE[@]} (${UPD_NEW_SAFE[*]})"; load_env "$ENV_FILE"
  else ok "Новых безопасных параметров нет"; fi
  [ "${#UPD_NEW_DECIDE[@]}" -gt 0 ] && warn "Требуют решения администратора: ${UPD_NEW_DECIDE[*]}"
  upd_livekit_pin "$ENV_FILE" || stop_update "Не удалось закрепить версию LiveKit"
  upd_local_compose || stop_update "Дополнительные файлы compose работающих служб не учтены (см. выше): службы не перезапускались"
  host_version_info

  step "Место на диске: обслуживание кэша сборки Docker"
  if [ "$SKIP_PREFLIGHT" -eq 1 ]; then
    upd_disk_maintenance || true
  else
    upd_prepare_disk "$ALLOW_DOCKER_RECOVERY" update ||
      stop_update "Разовое восстановление Docker не выполнено или свободного места пока недостаточно. См. результат проверки служб и диска выше."
  fi

  step "Preflight новой версии"
  if [ "$SKIP_PREFLIGHT" -eq 1 ]; then warn "Preflight пропущен (--skip-preflight)"
  else "$REPO_ROOT/scripts/preflight.sh" --env "$ENV_FILE" --skip-network || stop_update "Preflight не пройден (код уже обновлён до ${TARGET:0:12})"; fi

  step "Модели (ничего не скачивается повторно)"
  upd_models_check
  if [ "$UPD_FULL_OK" -eq 0 ] && [ "$SKIP_MODELS" -eq 0 ]; then
    warn "Модель Full отсутствует — запускаю scripts/models.sh (уже существующие файлы он не качает)"
    "$REPO_ROOT/scripts/models.sh" --env "$ENV_FILE" || stop_update "Модель не подготовлена (scripts/models.sh); при закрытой сети: --from-dir"
    upd_models_check
  fi
  # SIP-телефония (если включена на сервере): образ livekit-sip скачивается заранее, без интернета — предупреждение
  sip_prepare soft
  # видеозапись (если включена на сервере): образ livekit-egress скачивается заранее, без интернета или места — предупреждение, остальное обновляется
  video_prepare soft

  upd_ensure_updater_dir
  upd_ensure_data_dirs

  step "Сборка образов (retry сети, fallback BuildKit → legacy, commit ${APP_GIT_COMMIT} в образах)"
  # Модели и образы видеозаписи могли занять место после Preflight.
  upd_disk_maintenance || true
  info "Сборка ASR (torch, pip install gigaam с GitHub) может занимать 15+ минут — это не зависание; каждую минуту печатается прогресс."
  pull_base_images || stop_update "Образы PostgreSQL/Redis не загружены ни с Docker Hub, ни с зеркал (причина выше) — контейнеры не тронуты, прежняя версия продолжает работать"
  build_images || stop_update "Сборка образов не удалась (код и контейнеры не тронуты; лог: $DATA_ROOT/state/build-*.log). Уже собранные сервисы повторно не собираются."
  require_images || stop_update "Не хватает образов проекта"
  if ! check_built_images_consistent; then
    warn "Есть образы не из этого кода — пересобираю их один раз"; upd_action "образы не из целевого кода — принудительная пересборка"
    FORCE_BUILD=1 build_images backend asr web || stop_update "Сборка образов не удалась при пересборке несогласованных образов"
    check_built_images_consistent || stop_update "Образы компонентов не согласованы с целевой версией и после пересборки — переключение не выполняется"
  fi
  check_web_image_config || stop_update "Конфигурация nginx в новом образе web некорректна — прежняя версия продолжает работать (исправьте frontend/nginx.conf и повторите)"

  step "Резервная копия БД (при миграциях — с остановленным приложением)"
  dc up -d --no-build postgres redis >/dev/null || stop_update "Не удалось запустить PostgreSQL/Redis"
  local sv=("${UPD_SERVICES[@]}"); UPD_SERVICES=(postgres redis)
  upd_wait_healthy 120 || { UPD_SERVICES=("${sv[@]}"); stop_update "PostgreSQL/Redis не стали healthy"; }
  UPD_SERVICES=("${sv[@]}")
  alembic_verify run >/dev/null 2>&1; log "Ревизия БД: текущая ${ALEMBIC_CUR:-—} · целевая (head) ${ALEMBIC_HEAD:-—}"
  NEED_MIG=1; [ -n "${ALEMBIC_CUR:-}" ] && [ "${ALEMBIC_CUR:-}" = "${ALEMBIC_HEAD:-x}" ] && NEED_MIG=0
  if [ "$NO_BACKUP" -eq 1 ]; then
    # без копии неудачную миграцию не отменить — останавливаемся ДО необратимого шага (код вернётся, прежние контейнеры не тронуты)
    [ "$NEED_MIG" -eq 1 ] && stop_update "Нужны миграции схемы БД, а резервная копия отключена (--no-backup): при сбое базу не вернуть — обновление остановлено до изменения схемы. Повторите без --no-backup"
    warn "Backup БД отключён (--no-backup) — миграций нет, схема не меняется"
  else
    # Миграция: приложение останавливается ДО копии — после неё в базу никто не пишет, и при неудаче база возвращается к копии без потерь
    [ "$NEED_MIG" -eq 1 ] && { upd_app_stop || stop_update "Не удалось остановить приложение перед резервной копией"; }
    BK="$("$REPO_ROOT/scripts/backup.sh" --env "$ENV_FILE" --label "pre-${OLD12:-update}" --print-path)" && [ -s "$BK" ] || stop_update "Резервная копия БД не создана — без неё миграции не выполняются"
    # продолжение прерванного обновления: схему могли уже мигрировать, и свежая копия — с новой схемой; ссылка на копию до миграции остаётся единственной для отката
    if [ "$NEED_MIG" -eq 1 ] || [ -z "$(upd_state_get db_backup)" ]; then
      upd_state_set db_backup "$BK" && upd_state_set backup_after_stop "$NEED_MIG" || stop_update "Резервная копия БД создана, но путь для отката не удалось сохранить. Проверьте место и права на каталог state."
    else
      log "Продолжение обновления: для отката сохранена прежняя копия $(upd_state_get db_backup)"
    fi
  fi

  step "Миграции базы данных (Alembic)"
  if [ "$NEED_MIG" -eq 0 ]; then ok "Схема БД уже на ревизии ${ALEMBIC_CUR} — миграций нет"
  else
    dc run --rm --no-deps -T backend alembic upgrade head </dev/null || stop_update "alembic upgrade head не выполнен: PostgreSQL откатил миграцию целиком (одна транзакция), схема прежняя"
    SCHEMA_CHANGED=1; upd_action "схема БД обновлена: ${ALEMBIC_CUR:-?} → head"
  fi
  alembic_verify run >/dev/null 2>&1 || stop_update "После миграции current (${ALEMBIC_CUR:-?}) != head (${ALEMBIC_HEAD:-?})"
  # продолжение прерванного обновления: схему могли мигрировать в прошлый запуск — это тоже «схема изменена этим обновлением»
  [ -n "$(upd_state_get alembic_before)" ] && [ "$(upd_state_get alembic_before)" != unknown ] && [ "$(upd_state_get alembic_before)" != "${ALEMBIC_CUR:-}" ] && SCHEMA_CHANGED=1
  ok "Alembic: ${ALEMBIC_CUR} = head"; upd_state_set alembic_after "$ALEMBIC_CUR"

  step "Запуск сервисов и ожидание healthcheck (до ${WAIT} с)"
  DEPLOY_STARTED=1
  dc up -d --no-build || stop_update "docker compose up не выполнен"
  upd_wait_healthy "$WAIT" || stop_update "Сервисы не стали healthy: ${UPD_UNHEALTHY[*]:-?} (scripts/logs.sh <сервис>; откат кода: scripts/rollback.sh)"
  printf '%s old=%s new=%s migrations=%s image_tag=%s\n' "$(date -Is)" "$OLD" "$TARGET" "$(upd_state_get migrations_changed)" "$IMAGE_TAG" >> "$DATA_ROOT/state/deploy-history.log"

  step "Host nginx (собственный site)"
  if [ "$NO_NGINX" -eq 1 ]; then info "Пропущено (--no-nginx)"; else upd_nginx_migrate; fi

  upd_state_set update_status ok; upd_state_set deploy_status ok
  step "Проверка (verify)"
  VF=0; WARN_N=0
  log "== Проверка экземпляра ${COMPOSE_PROJECT_NAME} =="
  verify_deployment; VF=$?
  WARN_N=${#VERIFY_WARNINGS[@]}; VSTAGES="$(print_verify_stages)"
  [ "$VF" -eq 0 ] && ok "Verify: PASS" || fail "Verify: FAIL (ошибок: $VF)"

  step "Сверка работающих компонентов с релизом (версии и digest образов)"
  deps_postcheck; CMPRC=$?
  case "$CMPRC" in
    0) ok "Работающие компоненты соответствуют релизу"; upd_state_set components_status ok ;;
    1) warn "Есть расхождения работающих версий с релизом (не критичные) — см. вывод выше и «Администрирование → Обзор → Версии компонентов»"; WARN_N=$((WARN_N + 1)); upd_state_set components_status warn ;;
    2) fail "КРИТИЧЕСКОЕ расхождение: работает не тот комплект компонентов, что проверен в релизе (см. выше). Это ошибка обновления: пересоберите образы (./scripts/update.sh --force-build) или откатите код (./scripts/rollback.sh)"
       VF=$((VF + 1)); upd_state_set components_status fail ;;
    *) warn "Сверка компонентов не выполнена — обновление не остановлено, но состояние комплекта не подтверждено"; WARN_N=$((WARN_N + 1)); upd_state_set components_status skipped ;;
  esac

  WARN_C=$((WARN_N - ${#VERIFY_WARNINGS[@]})); CMP_FAIL=0; [ "$CMPRC" -eq 2 ] && CMP_FAIL=1
  SM="skipped"; SMRC=0; SMISS=""; SMCRIT=""; SW=0
  step "Smoke-test"
  if [ "$SKIP_SMOKE" -eq 1 ]; then info "Пропущено (--skip-smoke)"; else upd_smoke_run; WARN_N=$((WARN_N + SW)); fi

  # Первая проверка нашла ошибки собственной системы: безопасно исправимое (права, не запущенные сервисы) исправляется автоматически, временные состояния
  # (прогрев ASR) получают время, затем проверка повторяется. Итог — по последней проверке; первая и действия остаются в журнале и отчёте.
  INITIAL_NOTE=""
  if [ "$VF" -ne 0 ] || [ "$SMRC" -eq 1 ]; then
    INITIAL_NOTE="первая проверка после запуска: verify — ошибок ${VF}, smoke — ${SM}${SMCRIT:+ ($SMCRIT)}"
    STEPS=$((STEPS + 1))                 # необязательный шаг: только когда первая проверка не прошла
    step "Автоматическое исправление безопасных причин и повторная проверка"
    upd_action "$INITIAL_NOTE"
    upd_self_heal
    verify_deployment; VF=$?; VF=$((VF + CMP_FAIL)); WARN_N=$((${#VERIFY_WARNINGS[@]} + WARN_C)); VSTAGES="$(print_verify_stages)"
    [ "$VF" -eq 0 ] && ok "Verify (повторно): PASS" || fail "Verify (повторно): FAIL (ошибок: $VF)"
    SM="skipped"; SMRC=0; SMISS=""; SMCRIT=""; SW=0
    if [ "$SKIP_SMOKE" -ne 1 ]; then upd_smoke_run; WARN_N=$((WARN_N + SW)); fi
    if [ "$VF" -eq 0 ] && [ "$SMRC" -ne 1 ]; then upd_action "повторная проверка пройдена — обновление считается успешным"; ok "Повторная проверка пройдена: первая ошибка была временной или исправлена автоматически"
    else upd_action "повторная проверка тоже нашла ошибки${SMCRIT:+: $SMCRIT}"; fi
  fi

  # Четыре независимых итога. Сбой проверки интеграций (например, каталога LDAP) НЕ делает обновление «неудачным»:
  # код, образы, миграции и запуск выполнены, сервисы здоровы — это отдельное предупреждение с кнопкой в диагностику.
  upd_classify_outcome "$VF" "$SMRC" "$SM"
  upd_state_set health_status "$H_ST"; upd_state_set integration_status "$I_ST"; upd_state_set integration_issues "$SMISS"; upd_state_set health_reason "$SMCRIT"
  repair_verify_record "$([ "$H_ST" = ok ] && { [ "$I_ST" = fail ] && echo integration || echo pass; } || echo fail)"
  summary "$VF" "$SM" "$WARN_N" "$H_ST" "$I_ST" "$SMISS"
  rm -f "$(upd_marker_file)"
  upd_ensure_helper
  if [ "$H_ST" = ok ]; then
    # встроенная модель удалена в 0.56.0: её контейнер и файлы убираются только после проверенного запуска новой версии (откат к прежней их не лишится)
    legacy_llm_cleanup
    upd_prune_old
    upd_state_set result "ok"; upd_state_set completed_at "$(date -Is)"; upd_history_append ok "${INITIAL_NOTE:+после автоматического исправления; $INITIAL_NOTE}"
    upd_report_write "успешно" "" "$([ "$I_ST" = fail ] && echo "Версия установлена и работает. Требует внимания администратора (проблема окружения, не ошибка обновления): ${SMISS:-см. проверку}")"
    [ "$I_ST" = fail ] && exit 3
    exit 0
  fi
  upd_state_set result "health_failed"; upd_history_append failed "проверка работоспособности после обновления"
  upd_report_write "установлено, но проверка работоспособности нашла ошибки" "${SMCRIT:-проверка verify нашла ошибки (${VF}); подробности в журнале}${INITIAL_NOTE:+ · $INITIAL_NOTE}" "Устраните названную причину и нажмите «Проверить заново» (Администрирование → Обзор → «Найденные проблемы»): при успехе статус обновления исправится сам. Журнал проверок — в журнале обновления; откат кода: ./scripts/rollback.sh"
  exit 1
}

# Один прогон smoke-test: SM (PASS|INTEGRATION|FAIL), SMRC, SMISS (внешние проблемы с причинами), SMCRIT (ошибки самой системы с причинами), SW (предупреждения).
upd_smoke_run() {
  local log; log="$(mktemp)"; "$REPO_ROOT/scripts/smoke-test.sh" --env "$ENV_FILE" 2>&1 | tee "$log"; SMRC=${PIPESTATUS[0]}
  case "$SMRC" in 0) SM="PASS" ;; 3) SM="INTEGRATION" ;; *) SM="FAIL" ;; esac
  SMISS="$(sed -n 's/^Integration issues: //p' "$log" | tail -1 | tr -d '\r' | cut -c1-600)"
  SMCRIT="$(sed -n 's/^Critical issues: //p' "$log" | tail -1 | tr -d '\r' | cut -c1-600)"
  SW="$(grep -o 'Предупреждений: [0-9]*' "$log" | grep -o '[0-9]*$' | tail -1)"; SW="${SW:-0}"; rm -f "$log"
  # медиасоединения: адреса ICE, проброс, порты Docker, что LiveKit объявил клиентам — не останавливает обновление, ошибки считаются предупреждениями
  log; log "Медиасоединения (scripts/medianet.sh check):"
  if ! python3 -I "$REPO_ROOT/scripts/medianet.py" check --env "$ENV_FILE" 2>&1 | sed 's/^/  /'; then SW=$((SW + 1)); fi
  log; log "Трансляции (секрет подписи HLS в nginx):"
  live_secret_report 30 || { [ "$?" = 2 ] || SW=$((SW + 1)); }
}

# Итоговый вывод: коротко и по делу.
summary() { # vf smoke warnings health integration integration_issues
  local s st lk asrline add="" up_s="SUCCESS" dep_s="SUCCESS" h_s i_s
  [ "$4" = ok ] && h_s=SUCCESS || h_s=FAIL
  case "$5" in ok) i_s=SUCCESS ;; skipped) i_s=SKIPPED ;; *) i_s="WARNING${6:+ ($6)}" ;; esac
  log; log "===================================================="
  if [ "$4" = ok ]; then ok "Peregovorka update completed"; else fail "Peregovorka update: версия установлена, но проверка работоспособности нашла ошибки"; fi
  log
  printf 'Update:       %s\nDeployment:   %s\nHealth:       %s\nIntegrations: %s\n' "$up_s" "$dep_s" "$h_s" "$i_s"
  if [ "$5" = fail ]; then
    warn "Внешнее окружение требует внимания (${6:-см. журнал выше}). Обновление и сервисы в порядке; это не ошибка обновления. Когда причина устранена — Администрирование → Обзор → «Проверить заново» либо scripts/smoke-test.sh."
  fi
  log
  local oldv newv
  oldv="$(git -C "$REPO_ROOT" show "${OLD:-HEAD}:VERSION" 2>/dev/null | tr -d '[:space:]')"; newv="$(version_file_read "$REPO_ROOT/VERSION")"
  if [ -n "$oldv" ] && [ "$oldv" != "$newv" ]; then printf 'Version:         %s → %s\n' "$oldv" "$newv"; else printf 'Version:         %s\n' "${newv:-?}"; fi
  printf 'Previous commit: %s\nCurrent commit:  %s\n\n' "${OLD12:-?}" "${TARGET:0:12}"
  alembic_verify exec >/dev/null 2>&1
  [ "${ALEMBIC_CUR:-}" = "${ALEMBIC_HEAD:-x}" ] && printf 'Database:   %s (head)\n' "$ALEMBIC_CUR" || printf 'Database:   %s (head: %s) — НЕСООТВЕТСТВИЕ\n' "${ALEMBIC_CUR:-?}" "${ALEMBIC_HEAD:-?}"
  lk="$(dc exec -T livekit livekit-server --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
  for s in postgres redis backend asr livekit web; do
    st="$(upd_svc_state "$s")"
    case "$s" in
      postgres) printf 'PostgreSQL: %s\n' "$st" ;; redis) printf 'Redis:      %s\n' "$st" ;; backend) printf 'Backend:    %s\n' "$st" ;; asr) printf 'ASR:        %s\n' "$st" ;;
      livekit) printf 'LiveKit:    %s %s\n' "${lk:+v$lk}" "$st" ;; web) printf 'Web:        %s\n' "$st" ;;
    esac
  done
  asrline="$(dc exec -T asr python -c "
import json,urllib.request
d=json.load(urllib.request.urlopen('http://127.0.0.1:8090/models',timeout=6))
for m in d['models']:
    print('%s|%s|%s|%s|%s' % (m['id'],m['title'],m['runtime'],m['status'],'1' if m['active'] else '0'))" 2>/dev/null || true)"
  if [ -n "$asrline" ]; then
    printf '\nASR:\n'
    while IFS='|' read -r id title rt stt act; do [ "$act" = 1 ] && printf '%s\nruntime: %s\n' "$title" "$rt"; done <<<"$asrline"
    printf '\nAdditional models:\n'
    while IFS='|' read -r id title rt stt act; do
      [ "$act" = 1 ] && continue
      case "$stt" in available) stt=available ;; missing) stt="not installed" ;; esac
      printf '%s: %s\n' "$(printf '%s' "$title" | sed 's/.*— //')" "$stt"
    done <<<"$asrline"
  fi
  [ -n "${VSTAGES:-}" ] && printf '%s\n' "$VSTAGES"
  printf '\nVerify: %s\nSmoke:  %s\n\nWarnings: %s\n' "$([ "$1" -eq 0 ] && echo PASS || echo FAIL)" "$2" "$3"
  [ "$3" -gt 0 ] && echo "Run ./scripts/diag.sh for details."
  [ "$4" != ok ] && echo "Откат кода: ./scripts/rollback.sh  (откат кода ≠ откат БД: docs/INSTALL_AND_UPDATE.md, раздел «Rollback»)"
  log "===================================================="
}

main() {
  if [ "$PHASE" -eq 2 ]; then phase2; else phase1; fi
}
main
exit $?
