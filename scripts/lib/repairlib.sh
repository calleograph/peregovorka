#!/usr/bin/env bash
# repairlib.sh — «Исправить автоматически»: обнаружение известных проблем установки и их исправление СТРОГО из белого списка.
#
# Исполнитель обновлений (scripts/updater.sh, служба systemd от root) вызывает repair_scan → пишет $DATA_ROOT/updater/repairs.json
# (его показывает веб-интерфейс), а по запросу «Исправить» — repair_apply ID. ID проверяется по REPAIR_IDS: произвольная команда из
# веб-интерфейса выполниться не может; каждое исправление — фиксированная последовательность действий над объектами ЭТОГО проекта.
#
# Каждая проблема описывается тремя фразами для администратора: что случилось · что это значит · что будет сделано. Команд Linux в них нет.
# Только функции, сами ничего не выполняют. Зависит от common.sh (load_env выполнен), prereqlib.sh.

if [ -n "${_VM_REPAIRLIB_LOADED:-}" ]; then return 0; fi
_VM_REPAIRLIB_LOADED=1

REPAIR_IDS=(data_dirs nginx_site sysctl prereq_missing deploy_incomplete image_commit migrations reverify sip_enable sip_disable media_address)
# Исправляются помощником сами, без нажатия: безопасны, а без них не работают звонки (см. updater.sh, auto_repair)
REPAIR_AUTO=(media_address)
BACKEND_UID=10001

repair_id_valid() { local i; for i in "${REPAIR_IDS[@]}"; do [ "$i" = "$1" ] && return 0; done; return 1; }

# ---- паспорт проблемы: repair_text ID → TITLE|MEANING|FIX (значение подставляется при обнаружении, см. REPAIR_DETAIL)
REPAIR_DETAIL=""
repair_text() {
  case "$1" in
    data_dirs) echo "Неверные права на каталоги данных|Сервису не хватает прав на запись в каталоги данных (сертификаты, вложения чата, записи, обмен с помощником обновлений)${REPAIR_DETAIL:+: $REPAIR_DETAIL}. Из-за этого могут не сохраняться сертификаты и вложения.|Создать недостающие каталоги и выдать сервису нужного владельца" ;;
    nginx_site) echo "Настройка веб-сервера устарела|${REPAIR_DETAIL:-Конфигурация веб-сервера, созданная Peregovorka, отличается от актуальной.} Возможны обрывы связи в комнатах или недоступность сайта.|Обновить конфигурацию Peregovorka на веб-сервере (с проверкой и автоматическим откатом при ошибке)" ;;
    sysctl) echo "Параметры сети сервера ниже рекомендованных|${REPAIR_DETAIL:-Системные параметры для звука и видео ниже рекомендованных.} Возможны потери звука в комнатах при нагрузке.|Применить рекомендованные параметры (отдельный файл настроек Peregovorka, без чужих файлов)" ;;
    prereq_missing) echo "На сервере не хватает нужных программ|${REPAIR_DETAIL:-Не установлены программы, нужные Peregovorka.} Без них обновление и сборка могут не работать.|Установить недостающее из официальных репозиториев" ;;
    deploy_incomplete) echo "Обновление установлено не полностью|${REPAIR_DETAIL:-Код на сервере новее работающих компонентов или схемы базы данных.} Так бывает после прерванного обновления: страница обновлений не должна считать такую установку актуальной.|Завершить развёртывание той же версии: собрать недостающие образы, сделать резервную копию и миграции, перезапустить сервисы и проверить" ;;
    image_commit) echo "Версия работающих компонентов не определена|${REPAIR_DETAIL:-Компоненты собраны без сведений о версии.} Непонятно, какой именно код работает.|Пересобрать компоненты и перезапустить" ;;
    migrations) echo "База данных не обновлена до текущей версии|${REPAIR_DETAIL:-Структура базы данных отстаёт от программы.} Часть функций может не работать.|Применить обновление структуры базы (с резервной копией)" ;;
    sip_enable) echo "SIP-телефония включена, но служба не работает|${REPAIR_DETAIL:-Телефония включена в настройках сервера, но контейнер livekit-sip не запущен.} Звонки из комнат и входящие звонки не работают.|Запустить службу телефонии (с подключением LiveKit к общей шине Redis)" ;;
    sip_disable) echo "Выключить SIP-телефонию|Контейнер livekit-sip будет остановлен, порты SIP и RTP перестанут публиковаться. Профили в базе сохранятся.|Остановить службу телефонии" ;;
    media_address) echo "Сервер сменил адрес в своей сети|${REPAIR_DETAIL:-Адреса, которые получают участники звонков, устарели.} Звук и видео в звонках не проходят, пока адреса не обновлены.|Пересчитать адреса для звонков и перезапустить сервер звонков (идущие звонки переподключатся сами). Помощник делает это и сам через 5–10 минут после смены адреса" ;;
    reverify) echo "Нужна повторная проверка работоспособности|${REPAIR_DETAIL:-После последнего изменения полная проверка не выполнялась.} Состояние системы неизвестно.|Запустить полную проверку" ;;
  esac
}

# Адрес сервера в его сети сменился (переезд в другую сеть, DMZ, новый DHCP): LIVEKIT_NODE_IP больше нет на интерфейсах
repair_detect_media_address() {
  [ -r "${ENV_FILE:-}" ] || return 1
  local r; r="$(python3 -I "$REPO_ROOT/scripts/medianet.py" stale --env "$ENV_FILE" 2>/dev/null)" || return 1
  REPAIR_DETAIL="В настройках адрес ${r%% *}, а у сервера теперь ${r#* }."
  return 0
}

_repair_dir_owner() { stat -c '%u' "$1" 2>/dev/null || echo x; }
_repair_dir_mode() { stat -c '%a' "$1" 2>/dev/null || echo x; }

# repair_detect_ID → код 0, если проблема есть (и заполняет REPAIR_DETAIL)
repair_detect_data_dirs() {
  local d bad=() base="${DATA_ROOT:-}"
  [ -n "$base" ] || return 1
  for d in recordings live exports ca chat-files avatars branding; do
    if [ ! -d "$base/$d" ]; then bad+=("$d: нет каталога")
    elif [ "$(_repair_dir_owner "$base/$d")" != "$BACKEND_UID" ]; then bad+=("$d: чужой владелец"); fi
  done
  for d in updater state; do [ -d "$base/$d" ] || bad+=("$d: нет каталога"); done
  local lp; lp="$(live_dirs_problems "$base")"; [ -n "$lp" ] && bad+=("$lp")
  # nginx (web) должен читать секрет подписи HLS: проверяется самим процессом контейнера
  if repair_docker_up && _ld_st %a "$base/live/nginx/secret.conf" >/dev/null && [ -n "$(dc ps -q web 2>/dev/null | head -1)" ] \
     && ! dc exec -T web test -r /etc/nginx/live/secret.conf >/dev/null 2>&1; then bad+=("web не может прочитать секрет HLS"); fi
  [ -d "$base/updater" ] && [ "$(_repair_dir_mode "$base/updater")" != 1777 ] && bad+=("updater: неверный режим")
  # главный признак — может ли ПРОЦЕСС сервиса (uid 10001) записать в каталог; владелец на хосте этого не гарантирует (ACL, режим, read-only mount)
  local w=""
  if repair_docker_up; then w="$( { writable_probe backend "${WRITABLE_BACKEND_DIRS[@]}"; writable_probe asr "${WRITABLE_ASR_DIRS[@]}"; } 2>/dev/null | tr '
' ' ')"; fi
  [ -n "${w// /}" ] && bad+=("запись невозможна: ${w% }")
  [ "${#bad[@]}" -eq 0 ] && return 1
  REPAIR_DETAIL="$(IFS=,; echo "${bad[*]}")"
  return 0
}

repair_detect_nginx_site() {
  [ "${NGINX_MANAGE:-no}" = yes ] || return 1
  command -v nginx >/dev/null 2>&1 || return 1
  local site="${NGINX_SITES_AVAILABLE:-}/${NGINX_SITE_NAME:-}"
  [ -n "${NGINX_SITE_NAME:-}" ] || return 1
  if [ ! -e "$site" ]; then REPAIR_DETAIL="Конфигурация сайта Peregovorka отсутствует на веб-сервере."; return 0; fi
  grep -qx "# managed-by: peregovorka:${COMPOSE_PROJECT_NAME}" "$site" 2>/dev/null || return 1     # чужой файл не наш и не трогаем
  [ "$(cat "$site" 2>/dev/null)" = "$(render_nginx_site)" ] && return 1
  REPAIR_DETAIL="Конфигурация сайта Peregovorka на веб-сервере создана более старой версией."
  return 0
}

repair_detect_sysctl() {
  [ "${INSTALL_PROFILE:-}" = standalone ] || return 1      # на общем сервере параметры ядра меняет только человек
  [ "$(uname -s)" = Linux ] || return 1
  local kv=""; _rk() { kv="$kv $1"; }
  kernel_tuning_check : _rk 2>/dev/null
  [ -n "$kv" ] || return 1
  REPAIR_DETAIL="Размеры сетевых буферов или режим памяти ниже рекомендаций."
  return 0
}

repair_detect_prereq_missing() {
  [ "${INSTALL_PROFILE:-}" = standalone ] || return 1
  declare -F prereq_verify >/dev/null 2>&1 || return 1
  local out; out="$(prereq_verify standalone 2>/dev/null)" && return 1
  local names=() l
  while IFS= read -r l; do
    case "$l" in
      "Docker: не хватает buildx") names+=("Docker Buildx") ;;
      "Docker: не хватает compose") names+=("Docker Compose") ;;
      "Docker: не хватает engine") names+=("Docker") ;;
      "нет команды: "*) names+=("${l#нет команды: }") ;;
    esac
  done <<<"$out"
  REPAIR_DETAIL="Не хватает: $(IFS=,; echo "${names[*]}" | sed 's/,/, /g')."
  return 0
}

# Запущены ли контейнеры проекта: один быстрый запрос вместо десятков `docker compose …` (на сервере без контейнеров — мгновенный выход из проверок).
repair_docker_up() {
  command -v docker >/dev/null 2>&1 || return 1
  [ -n "$(timeout 8 docker ps -q --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-}" 2>/dev/null | head -1)" ]
}

repair_detect_image_commit() {
  repair_docker_up || return 1
  local s cid raw
  for s in backend asr web; do
    cid="$(dc ps -q "$s" 2>/dev/null | head -1)"; [ -n "$cid" ] || continue
    raw="$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$cid" 2>/dev/null | sed -n 's/^APP_GIT_COMMIT=//p' | head -1)"
    if [ "$raw" = unknown ]; then REPAIR_DETAIL="Компонент «$s» собран без сведений о версии."; return 0; fi
  done
  return 1
}

repair_detect_deploy_incomplete() {
  repair_docker_up || return 1
  deploy_mismatch && [ "$DEPLOY_STALE_SVCS" -gt 0 ] || return 1     # только схема отстаёт — это проблема «migrations»
  REPAIR_DETAIL="Расхождение: ${DEPLOY_DIFF}."
}

repair_detect_migrations() {
  repair_docker_up || return 1
  [ -n "$(dc ps -q backend 2>/dev/null | head -1)" ] || return 1
  alembic_verify exec >/dev/null 2>&1 && return 1
  [ -n "${ALEMBIC_CUR:-}" ] || [ -n "${ALEMBIC_HEAD:-}" ] || return 1       # не удалось определить — это не «нужна миграция»
  REPAIR_DETAIL="База данных на версии «${ALEMBIC_CUR:-?}», программа ожидает «${ALEMBIC_HEAD:-?}»."
  return 0
}

repair_detect_sip_enable() {
  sip_enabled || return 1
  command -v docker >/dev/null 2>&1 || return 1
  if ! docker image inspect "$(sip_image)" >/dev/null 2>&1; then REPAIR_DETAIL="Образ службы телефонии не скачан."; return 0; fi
  if repair_docker_up && [ -z "$(dc ps -q livekit-sip 2>/dev/null | head -1)" ]; then REPAIR_DETAIL="Контейнер livekit-sip не запущен."; return 0; fi
  return 1
}

repair_verify_file() { echo "${DATA_ROOT}/state/last-verify.state"; }
# Запись итога проверки (вызывается из update.sh, verify и исправления «reverify»): ВЕРСИЯ_КОДА результат время
repair_verify_record() { # RESULT
  local f; f="$(repair_verify_file)"; mkdir -p "$(dirname "$f")" 2>/dev/null || return 0
  printf '%s %s %s\n' "$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)" "$1" "$(date +%s)" > "$f" 2>/dev/null || true
}
repair_detect_reverify() {
  local f head last res; f="$(repair_verify_file)"
  head="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
  if [ ! -s "$f" ]; then REPAIR_DETAIL="Полная проверка ещё ни разу не выполнялась."; return 0; fi
  last="$(cut -d' ' -f1 "$f")"; res="$(cut -d' ' -f2 "$f")"
  # последняя проверка нашла ошибки: пункт остаётся, пока повторная проверка не пройдёт (после этого он исчезает, а отчёт и история обновляются)
  if [ "$res" = fail ]; then local why; why="$(upd_state_get health_reason 2>/dev/null)"; REPAIR_DETAIL="Последняя проверка нашла ошибки${why:+: $why}. Если причина была временной или уже устранена, повторная проверка это подтвердит."; return 0; fi
  [ "$last" = "$head" ] && return 1
  REPAIR_DETAIL="Последняя проверка была для другой версии программы."
  return 0
}

# ---- сканирование: заполняет REPAIR_FOUND (список ID); repair_write_json ФАЙЛ пишет repairs.json
REPAIR_FOUND=()
repair_scan() {
  local id; REPAIR_FOUND=(); REPAIR_DETAILS=()
  for id in "${REPAIR_IDS[@]}"; do
    REPAIR_DETAIL=""
    if "repair_detect_$id" 2>/dev/null; then REPAIR_FOUND+=("$id"); REPAIR_DETAILS+=("$(repair_text "$id")"); fi
  done
}

_rjesc() { printf '%s' "$1" | tr -d '\000-\010\013\014\016-\037' | tr '\t\r\n' '   ' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
repair_json() { # печатает JSON последнего repair_scan
  local i first=1 id title meaning fix
  printf '{"checked_at":%s,"uid":%s,"profile":"%s","items":[' "$(date +%s)" "$(id -u)" "$(_rjesc "${INSTALL_PROFILE:-}")"
  for i in "${!REPAIR_FOUND[@]}"; do
    IFS='|' read -r title meaning fix <<<"${REPAIR_DETAILS[$i]}"
    [ "$first" = 1 ] || printf ','
    first=0
    printf '{"id":"%s","title":"%s","meaning":"%s","fix":"%s"}' "${REPAIR_FOUND[$i]}" "$(_rjesc "$title")" "$(_rjesc "$meaning")" "$(_rjesc "$fix")"
  done
  printf ']}\n'
}

# ---- исправления. Каждое идемпотентно, меняет только объекты проекта, печатает ход работы (попадает в журнал окна). Код 0 — исправлено.
repair_apply_data_dirs() {
  local base="$DATA_ROOT" d rc=0
  for d in postgres redis models/gigaam recordings live exports backups state updater ca chat-files avatars branding; do
    [ -d "$base/$d" ] || mkdir -p "$base/$d" || { fail "Не удалось создать $base/$d"; rc=1; }
  done
  for d in recordings exports ca chat-files avatars branding; do
    chown "$BACKEND_UID:$BACKEND_UID" "$base/$d" || { fail "Не удалось назначить владельца $base/$d"; rc=1; }
  done
  live_dirs_prepare "$base" || { fail "Каталоги трансляций (live, live/nginx) не исправлены"; rc=1; }
  chmod 1777 "$base/updater" || rc=1
  # содержимое тоже должно принадлежать сервису: каталог мог быть создан от root вместе с файлами внутри
  for d in ca chat-files avatars branding; do chown -R "$BACKEND_UID:$BACKEND_UID" "$base/$d" 2>/dev/null || true; done
  [ "$rc" -eq 0 ] && ok "Каталоги данных приведены в порядок" || return 1
  # Перезапускаем ТОЛЬКО затронутые сервисы (не весь стек): backend перечитывает сертификаты и каталог; asr — только если ему нужна запись в recordings.
  if command -v docker >/dev/null 2>&1 && [ -n "$(dc ps -q backend 2>/dev/null | head -1)" ]; then
    dc restart backend >/dev/null 2>&1 && ok "Backend перезапущен, чтобы подхватить сертификаты и вложения"
    local UPD_SERVICES=(backend); upd_wait_healthy 120 || { fail "Backend не стал healthy после перезапуска"; return 1; }
    # повторная проверка: сертификаты и вход по домену (то, что ломалось)
    "$REPO_ROOT/scripts/smoke-test.sh" --env "$ENV_FILE" --no-public || info "Проверка после исправления: см. таблицу выше (интеграции настраиваются в браузере)"
    # backend при запуске записал секрет HLS; web применяет его сам (nginx -t, перечитывание) — успех только по факту применения
    if [ -n "$(dc ps -q web 2>/dev/null | head -1)" ]; then live_secret_report 30 || [ "$?" = 2 ] || rc=1; fi
  fi
  if repair_detect_data_dirs; then fail "Права всё ещё неверны: $REPAIR_DETAIL"; return 1; fi
  return "$rc"
}

repair_apply_nginx_site() {
  if [ -e "$NGINX_SITES_AVAILABLE/$NGINX_SITE_NAME" ]; then upd_nginx_migrate
    repair_detect_nginx_site && { fail "Конфигурация веб-сервера не обновилась (проверка nginx отклонила её; прежняя оставлена)"; return 1; }
    return 0
  fi
  "$REPO_ROOT/scripts/install.sh" --profile "${INSTALL_PROFILE:-standalone}" --env "$ENV_FILE" --from nginx || return 1
}

repair_apply_media_address() {
  local rc=0 old; old="$(upd_env_value "$ENV_FILE" LIVEKIT_NODE_IP)"
  "$REPO_ROOT/scripts/medianet.sh" apply --env "$ENV_FILE" || rc=$?     # код 1 даёт и проверка после перезапуска (проброс портов) — итог по факту ниже
  # Код 3: LiveKit не перезапущен и объявляет прежний адрес, а в .env уже новый — проблема исчезла бы из списка. Прежний адрес в .env оставляет её видимой
  [ "$rc" -ne 3 ] || { upd_env_set_key "$ENV_FILE" LIVEKIT_NODE_IP "$old"; return 1; }
  if sip_enabled; then ( sanitize_project_env; load_env "$ENV_FILE"; dc up -d --no-build livekit-sip ) || warn "Служба телефонии не перезапущена: адрес для SIP обновится при её перезапуске"; fi
  ! repair_detect_media_address
}

repair_apply_sysctl() { "$REPO_ROOT/scripts/tune-kernel.sh" --env "$ENV_FILE" --apply --yes && ! repair_detect_sysctl; }

repair_apply_prereq_missing() { prereq_install_all standalone && prereq_verify standalone >/dev/null; }

repair_apply_image_commit() {
  export FORCE_BUILD=1
  host_version_info
  export IMAGE_TAG="$APP_GIT_COMMIT"
  [ "$IMAGE_TAG" != unknown ] || { fail "Не удалось определить версию кода (нет сведений git)"; return 1; }
  build_images || return 1
  dc up -d --no-build || return 1
  upd_wait_healthy "${WAIT:-180}" || return 1
  repair_detect_image_commit && return 1
  return 0
}

# штатное обновление на ТУ ЖЕ версию (commit закреплён): update.sh сам видит расхождение и доводит развёртывание; при сбое — его автовосстановление
repair_apply_deploy_incomplete() { "$REPO_ROOT/scripts/update.sh" --yes --env "$ENV_FILE" --ref "$(git -C "$REPO_ROOT" rev-parse HEAD)"; }

repair_apply_migrations() {
  [ -x "$REPO_ROOT/scripts/backup.sh" ] && { "$REPO_ROOT/scripts/backup.sh" --env "$ENV_FILE" --label pre-repair || { fail "Резервная копия БД не создана — миграции не выполняются"; return 1; }; }
  dc run --rm --no-deps backend alembic upgrade head || return 1
  alembic_verify run >/dev/null 2>&1 || { fail "После миграции ревизия БД не совпала с ожидаемой"; return 1; }
  dc up -d --no-build backend >/dev/null 2>&1 || true
  ok "База данных обновлена до версии ${ALEMBIC_CUR}"
}

repair_apply_sip_enable() { "$REPO_ROOT/scripts/sip.sh" enable --env "$ENV_FILE" --yes; }
repair_apply_sip_disable() { "$REPO_ROOT/scripts/sip.sh" disable --env "$ENV_FILE" --yes; }

repair_apply_reverify() {
  local vf=0 sm=0 prev log label iss
  prev="$(cut -d' ' -f2 "$(repair_verify_file)" 2>/dev/null)"
  verify_deployment; vf=$?
  log="$(mktemp)"; "$REPO_ROOT/scripts/smoke-test.sh" --env "$ENV_FILE" 2>&1 | tee "$log"; sm=${PIPESTATUS[0]}
  case "$sm" in 0) label=PASS ;; 3) label=INTEGRATION ;; *) label=FAIL ;; esac
  iss="$(sed -n 's/^Integration issues: //p' "$log" | tail -1 | tr -d '\r' | cut -c1-600)"
  upd_state_set health_reason "$(sed -n 's/^Critical issues: //p' "$log" | tail -1 | tr -d '\r' | cut -c1-600)"; rm -f "$log"
  upd_classify_outcome "$vf" "$sm" "$label"
  if [ "$H_ST" = ok ]; then
    repair_verify_record "$([ "$I_ST" = fail ] && echo integration || echo pass)"
    [ "$prev" = fail ] && upd_recovered "повторная проверка работоспособности пройдена (первая проверка после обновления нашла ошибки)" "$I_ST" "$iss"
    return 0
  fi
  repair_verify_record fail; return 1
}

# repair_manual ID — что делать администратору, если автоматически исправить не удалось
repair_manual() {
  case "$1" in
    data_dirs) echo "Проверьте, что каталог данных (DATA_ROOT в .env) находится на локальном диске, доступном для записи, и повторите исправление." ;;
    nginx_site) echo "Веб-сервер отклонил новую конфигурацию — прежняя оставлена. Если файл сайта Peregovorka правили вручную, перенесите правки в настройки установки и повторите." ;;
    sysctl) echo "Параметры ядра на этом сервере менять нельзя (контейнер или хостинг) — их применяет администратор хоста; значения покажет scripts/tune-kernel.sh." ;;
    prereq_missing) echo "Нет доступа к репозиториям пакетов — установите программы из списка выше вручную и повторите." ;;
    deploy_incomplete|image_commit) echo "Причина и этап — в отчёте обновления (раздел «Обновления»); устраните её и запустите исправление или обновление снова (повтор безопасен)." ;;
    migrations) echo "Миграция не применилась; резервная копия базы — в каталоге резервных копий. Причина — в журнале выше; после её устранения повторите." ;;
    media_address) echo "Адрес задаётся в .env (LIVEKIT_NODE_IP); пересчёт вручную — scripts/medianet.sh apply." ;;
    sip_enable|sip_disable) echo "Причина — в журнале службы livekit-sip (scripts/logs.sh livekit-sip)." ;;
    *) echo "Строки с ошибками в журнале выше называют компонент и причину." ;;
  esac
}

# repair_apply ID — диагностика → подтверждённая причина → безопасное исправление → повторная проверка. Если проблема уже не подтверждается,
# ничего не меняется; если исправить не удалось или проблема осталась — объяснение и что делать вручную.
repair_apply() {
  local id="$1" t check=0
  repair_id_valid "$id" || { fail "Неизвестное исправление"; return 2; }
  t="$(REPAIR_DETAIL=""; repair_text "$id")"
  case "$id" in reverify|sip_disable) ;; *) declare -F "repair_detect_$id" >/dev/null && check=1 ;; esac   # это действия, а не поиск неисправности
  if [ "$check" = 1 ]; then
    info "1) Диагностика: ${t%%|*}"
    REPAIR_DETAIL=""
    if ! "repair_detect_$id" 2>/dev/null; then ok "Проблема сейчас не подтверждается — ничего не изменено"; return 0; fi
    info "2) Причина подтверждена: ${REPAIR_DETAIL:-$(cut -d'|' -f2 <<<"$t")}"
  fi
  info "$([ "$check" = 1 ] && echo "3) ")Исправление: ${t##*|}"
  if ! "repair_apply_$id"; then fail "Исправить автоматически не удалось. $(repair_manual "$id")"; return 1; fi
  if [ "$check" = 1 ]; then
    info "4) Повторная проверка"
    REPAIR_DETAIL=""
    if "repair_detect_$id" 2>/dev/null; then fail "Проблема осталась после исправления${REPAIR_DETAIL:+: $REPAIR_DETAIL}. $(repair_manual "$id")"; return 1; fi
    ok "Повторная проверка: проблема устранена"
  fi
  return 0
}
