#!/usr/bin/env bash
# updatelib.sh — функции штатного обновления (scripts/update.sh) и отката (scripts/rollback.sh). Только функции, ничего не выполняет.
# Принципы: никакого git reset --hard, удаления DATA_ROOT/моделей/томов PostgreSQL, перезаписи .env; значения секретов никогда не печатаются.

if [ -n "${_VM_UPDLIB_LOADED:-}" ]; then return 0; fi
_VM_UPDLIB_LOADED=1

UPD_SERVICES=(postgres redis livekit backend asr web)
UPD_NEW_SAFE=(); UPD_NEW_DECIDE=(); UPD_NEW_EMPTY=()
UPD_FULL_OK=0; UPD_UNHEALTHY=()

fsize() { stat -c '%s' "$1" 2>/dev/null || wc -c < "$1"; }
upd_as_root() { if [ "$(id -u)" -eq 0 ] || [ -n "${UPDATER_NO_SUDO:-}" ]; then "$@"; else sudo "$@"; fi; }   # UPDATER_NO_SUDO — только для тестов (без root и без sudo)

# ------------------------------------------------------------------------------------------------ .env
# Имена переменных файла (комментарии и пустые строки игнорируются).
upd_env_names() { grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$1" 2>/dev/null | cut -d= -f1 | awk '!seen[$0]++'; }

# Значение переменной как в файле (кавычки сняты). Для секретов вызывать только внутри кода, не для печати.
upd_env_value() {
  local line v; line="$(grep -E "^$2=" "$1" 2>/dev/null | tail -1)"; v="${line#*=}"
  if [[ "$v" == \"*\" && ${#v} -ge 2 ]]; then v="${v:1:${#v}-2}"; elif [[ "$v" == \'*\' && ${#v} -ge 2 ]]; then v="${v:1:${#v}-2}"; fi
  printf '%s' "$v"
}

upd_is_secret_name() { [[ "$1" =~ (PASSWORD|PASSWD|SECRET|TOKEN|KEY|CREDENTIAL|BIND_PW) ]]; }

# Параметры, зависящие от конкретного сервера/установки: автоматически не добавляются, решение за администратором.
upd_needs_decision() {
  case "$1" in
    COMPOSE_PROJECT_NAME|INSTALL_PROFILE|DATA_ROOT|APP_ROOT|BACKUP_DIR|TRUSTED_PROXY_HOPS|*_PORT|*_ADDR|*_IP|*_DN|*_URI|*_URIS|*_FILE|*PUBLIC_URL*|NGINX_*|LDAP_*) return 0 ;;
  esac
  return 1
}

# upd_env_classify ENV EXAMPLE → UPD_NEW_SAFE (добавим сами), UPD_NEW_DECIDE (нужно решение), UPD_NEW_EMPTY (необязательные, пустые по умолчанию).
upd_env_classify() {
  local env="$1" ex="$2" n v
  UPD_NEW_SAFE=(); UPD_NEW_DECIDE=(); UPD_NEW_EMPTY=()
  while IFS= read -r n; do
    [ -n "$n" ] || continue
    grep -qE "^$n=" "$env" 2>/dev/null && continue
    v="$(upd_env_value "$ex" "$n")"
    if upd_is_secret_name "$n" || upd_needs_decision "$n" || [[ "$v" == *CHANGE_ME* ]]; then UPD_NEW_DECIDE+=("$n")
    elif [ -z "$v" ]; then UPD_NEW_EMPTY+=("$n")
    else UPD_NEW_SAFE+=("$n"); fi
  done < <(upd_env_names "$ex")
}

# Задать ОДНУ переменную (существующую строку заменить, иначе дописать); остальное содержимое файла не меняется.
upd_env_set_key() { # ENV NAME VALUE
  local env="$1" name="$2" val="$3" q tmp
  q="$(dotenv_quote "$val")" || { fail "Значение $name не может быть записано в .env безопасно"; return 1; }
  # Временный файл рядом с оригиналом и замена через mv: при нехватке места или любом сбое прежний .env остаётся целым (там APP_MASTER_KEY и пароли)
  tmp="$(mktemp "$env.XXXXXX")" || { fail "Не удалось создать временный файл рядом с $env"; return 1; }
  if grep -qE "^$name=" "$env"; then
    NEWVAL="$q" awk -v n="$name" 'BEGIN{FS=OFS="="} $1==n && !d {print n "=" ENVIRON["NEWVAL"]; d=1; next} {print}' "$env" > "$tmp"
  else
    { cat "$env" && printf '%s=%s\n' "$name" "$q"; } > "$tmp"
  fi || { rm -f "$tmp"; fail "Не удалось записать $name: $env не изменён"; return 1; }
  [ "$(wc -l < "$tmp")" -ge "$(wc -l < "$env")" ] && grep -q "^$name=" "$tmp" || { rm -f "$tmp"; fail "Проверка новой копии $env не пройдена: файл не изменён"; return 1; }
  chmod --reference="$env" "$tmp" 2>/dev/null; chown --reference="$env" "$tmp" 2>/dev/null
  mv -f "$tmp" "$env" || { rm -f "$tmp"; fail "Не удалось заменить $env: файл не изменён"; return 1; }
}

# Дописать безопасные новые параметры (значения по умолчанию из .env.example) блоком в конец .env.
upd_env_append_safe() { # ENV EXAMPLE
  local env="$1" ex="$2" n q
  [ "${#UPD_NEW_SAFE[@]}" -gt 0 ] || return 0
  printf '\n# --- добавлено scripts/update.sh %s (значения по умолчанию из .env.example; при необходимости измените) ---\n' "$(date +%F)" >> "$env"
  for n in "${UPD_NEW_SAFE[@]}"; do
    q="$(dotenv_quote "$(upd_env_value "$ex" "$n")")" || continue
    printf '%s=%s\n' "$n" "$q" >> "$env"
  done
}

# Закрепить LiveKit на проверенной версии (deployment/compat.env). `latest`, пустое значение и УСТАРЕВШИЙ тег заменяются;
# более новый конкретный тег оставляется (решение администратора). Печатает результат; экспортирует LIVEKIT_IMAGE_TAG для сборки.
upd_livekit_pin() { # ENV
  local env="$1" want cur
  want="$(grep -E '^TESTED_LIVEKIT_SERVER=' "$REPO_ROOT/deployment/compat.env" 2>/dev/null | cut -d= -f2)"
  [ -n "$want" ] || { warn "deployment/compat.env: не найден TESTED_LIVEKIT_SERVER — LiveKit не закреплён"; return 0; }
  cur="$(upd_env_value "$env" LIVEKIT_IMAGE_TAG)"
  if [ -z "$cur" ] || [ "$cur" = latest ] || { [[ "$cur" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] && semver_lt "$cur" "$want"; }; then
    upd_env_set_key "$env" LIVEKIT_IMAGE_TAG "$want" || return 1
    export LIVEKIT_IMAGE_TAG="$want"
    ok "LIVEKIT_IMAGE_TAG: ${cur:-не задан} → $want (проверенная версия)"
  elif [ "$cur" = "$want" ]; then ok "LIVEKIT_IMAGE_TAG=$want (проверенная версия)"
  else warn "LIVEKIT_IMAGE_TAG=$cur новее проверенной $want — оставлен как есть (не проверялось; решает администратор)"; fi
}

# ---------------------------------------------------------------------------------------------- модели
# Проверка наличия моделей (НЕ скачивает и не удаляет). Размер — минимальная проверка целостности; контрольные суммы не сверяются
# (решение владельца: upstream-файлы могут меняться). Заполняет UPD_FULL_OK.
upd_models_check() {
  local dir="${DATA_ROOT}/models/gigaam" name="${ASR_MODEL_NAME:-v3_e2e_rnnt}" f
  UPD_FULL_OK=0
  f="$dir/$name.ckpt"
  if [ -f "$f" ] && [ "$(fsize "$f")" -ge $((1024 * 1024)) ] && [ -s "$dir/${name}_tokenizer.model" ]; then
    UPD_FULL_OK=1; ok "Модель Full: $name.ckpt ($(fsize "$f") байт) + токенайзер — на месте, повторная загрузка не нужна"
  else warn "Модель Full ($name.ckpt / ${name}_tokenizer.model) не найдена или неполная в $dir"; fi
}

# ------------------------------------------------------------------------------------- ожидание сервисов
# Состояние одного сервиса: healthy | starting | unhealthy | exited | restarting | missing
upd_svc_state() {
  local cid st h
  cid="$(dc ps -q "$1" 2>/dev/null | head -1)"
  [ -n "$cid" ] || { echo missing; return; }
  st="$(docker inspect -f '{{.State.Status}}' "$cid" 2>/dev/null)"
  h="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null)"
  case "$st" in
    running) case "$h" in healthy|none) echo healthy ;; unhealthy) echo unhealthy ;; *) echo starting ;; esac ;;
    restarting) echo restarting ;;
    *) echo "${st:-exited}" ;;
  esac
}

# Ждёт, пока ВСЕ сервисы проекта станут healthy; печатает прогресс «Waiting for web... 12/180 sec».
# Контейнер в состоянии exited/missing (после запуска) — немедленный отказ. Возврат 0/1; UPD_UNHEALTHY — проблемные сервисы.
upd_wait_healthy() { # [timeout_sec]
  local timeout="${1:-180}" poll="${UPD_POLL:-5}" start now s st pending last_print=-1000
  start=$(date +%s)
  while :; do
    now=$(( $(date +%s) - start )); pending=(); UPD_UNHEALTHY=()
    for s in "${UPD_SERVICES[@]}"; do
      st="$(upd_svc_state "$s")"
      case "$st" in
        healthy) ;;
        exited|dead|missing|created) UPD_UNHEALTHY+=("$s:$st") ;;
        *) pending+=("$s:$st") ;;
      esac
    done
    if [ "${#UPD_UNHEALTHY[@]}" -gt 0 ]; then fail "Сервис(ы) не работают: ${UPD_UNHEALTHY[*]} — scripts/logs.sh <сервис>"; return 1; fi
    if [ "${#pending[@]}" -eq 0 ]; then ok "Все сервисы healthy (за ${now} с)"; return 0; fi
    if [ $((now - last_print)) -ge "${UPD_REPORT_EVERY:-10}" ]; then
      for s in "${pending[@]}"; do printf 'Waiting for %s... %d/%d sec (%s)\n' "${s%%:*}" "$now" "$timeout" "${s#*:}"; done
      last_print=$now
    fi
    if [ "$now" -ge "$timeout" ]; then UPD_UNHEALTHY=("${pending[@]}"); fail "За ${timeout} с не стали healthy: ${pending[*]}"; return 1; fi
    sleep "$poll"
  done
}

# ------------------------------------------------------------------------------------------ состояние
upd_state_file() { echo "${DATA_ROOT}/state/last-update.state"; }
upd_state_set() { # KEY VALUE (значение — одна строка без секретов)
  local f; f="$(upd_state_file)"; mkdir -p "$(dirname "$f")"
  { grep -v "^$1=" "$f" 2>/dev/null || true; printf '%s=%s\n' "$1" "$2"; } > "$f.tmp" && mv "$f.tmp" "$f"
}
upd_state_get() { grep -E "^$1=" "$(upd_state_file)" 2>/dev/null | tail -1 | cut -d= -f2-; }
upd_marker_file() { echo "${DATA_ROOT}/state/update-in-progress"; }

# Обновление, откат, восстановление, пересборка и исправления меняют одни и те же код, базу и контейнеры: одновременно идёт только одна операция.
# Блокировку держит отдельный процесс, пока жив вызвавший: PID не меняется при exec во вторую фазу обновления, гибель вызвавшего снимает её сама,
# а git, docker и прочие дочерние процессы описатель не наследуют. Вложенные вызовы (обновление → откат) узнают свою операцию по PEREGOVORKA_OP_LOCKED.
op_lock_file() { echo "${DATA_ROOT}/state/operation.lock"; }
op_busy() { [ -e "$(op_lock_file)" ] && ! flock -n "$(op_lock_file)" true 2>/dev/null; }
op_lock() { # op_lock "ЧТО ВЫПОЛНЯЕТСЯ" → 1 и сообщение, если идёт другая операция
  [ -z "${PEREGOVORKA_OP_LOCKED:-}" ] || return 0
  local f pid="$BASHPID" fd
  f="$(op_lock_file)"; mkdir -p "${f%/*}" 2>/dev/null
  { exec {fd}>>"$f"; } 2>/dev/null || { fail "Нет доступа к $f — запустите команду через sudo."; return 1; }
  if ! flock -w 3 "$fd"; then      # 3 с: держатель только что закончившейся операции снимает блокировку в течение секунды
    exec {fd}>&-
    fail "Сейчас выполняется другая операция: $(cat "$f" 2>/dev/null). Дождитесь её окончания и повторите команду."
    return 1
  fi
  printf '%s, процесс %s, начато %s\n' "$1" "$pid" "$(date '+%d.%m %H:%M')" > "$f"
  ( ( trap '' HUP INT TERM; while kill -0 "$pid" 2>/dev/null; do sleep 1; done ) </dev/null >/dev/null 2>&1 9>&- & )     # 9 — блокировка помощника
  exec {fd}>&-
  export PEREGOVORKA_OP_LOCKED=1
}

# Сохранить ссылки на работающие образы (тегом prev-<commit>): откат возможен даже если старый тег перезаписан сборкой.
upd_save_prev_images() { # OLD12
  local s cid id tag
  for s in backend asr web; do
    cid="$(dc ps -q "$s" 2>/dev/null | head -1)"; [ -n "$cid" ] || continue
    id="$(docker inspect -f '{{.Image}}' "$cid" 2>/dev/null)"; [ -n "$id" ] || continue
    tag="${COMPOSE_PROJECT_NAME}-${s}:prev-$1"
    docker tag "$id" "$tag" 2>/dev/null && upd_state_set "prev_image_$s" "$tag"
  done
}

# Уборка после успешного обновления: остаются образы работающей и предыдущей версии (для отката) и 5 последних копий .env. Удаляются только образы этого проекта:
# собранные — по точному имени и тегу commit, сторонние (Egress, SIP, MediaMTX) — по дайджестам, закреплённым в прежних версиях проекта. Без --force: образ, занятый контейнером, Docker не отдаст.
UPD_ENV_BACKUPS_KEEP=5
_upd_media_pins() { # COMMIT… → дайджесты образов службы видео и телефонии, закреплённые в этих версиях
  local c
  for c in "$@"; do git -C "$REPO_ROOT" show "$c:deployment/compose.yml" 2>/dev/null; done |
    grep -E 'image:.*(livekit/egress|livekit/sip|bluenviron/mediamtx)' | grep -oE 'sha256:[0-9a-f]{64}' | sort -u
}
upd_prune_old() {
  local hist="$DATA_ROOT/state/deploy-history.log" cur="${TARGET:-}" prev lk ref repo tag id dg keep pins n=0 f i=0
  [ "${DRY_RUN:-0}" != 1 ] && [ "${UPD_DISK_MAINTENANCE:-1}" != 0 ] && [ -n "$cur" ] && [ -n "${COMPOSE_PROJECT_NAME:-}" ] || return 0
  # повторное обновление на ту же версию (old = new) не делает её же «предыдущей»
  prev="$(sed -n 's/.* old=\([0-9a-f]\{40\}\) new=\([0-9a-f]\{40\}\) .*/\1 \2/p' "$hist" 2>/dev/null | awk '$1 != $2 {p = $1} END {print p}')"
  [ -n "$prev" ] || return 0                       # предыдущая версия неизвестна — удалять нечего и не по чему
  lk="$(sed -n 's/^LIVEKIT_IMAGE_TAG=//p' "$(upd_state_get env_backup)" 2>/dev/null | tail -1 | tr -d "\"'[:space:]")"
  while IFS=' ' read -r repo tag; do
    ref="$repo:$tag"
    case "$repo" in
      "$COMPOSE_PROJECT_NAME"-backend|"$COMPOSE_PROJECT_NAME"-asr|"$COMPOSE_PROJECT_NAME"-web)
        [[ "$tag" =~ ^(prev-)?[0-9a-f]{12}$ ]] || continue
        case "${tag#prev-}" in "${cur:0:12}"|"${prev:0:12}"|"${OLD12:-}") continue ;; esac ;;
      "$COMPOSE_PROJECT_NAME"-livekit)
        [ -n "$lk" ] && [[ "$tag" =~ ^v[0-9.]+$ ]] || continue
        case "$tag" in "${LIVEKIT_IMAGE_TAG:-}"|"$lk") continue ;; esac ;;
      *) continue ;;
    esac
    docker image rm "$ref" >/dev/null 2>&1 && n=$((n + 1))
  done < <(docker image ls --format '{{.Repository}} {{.Tag}}' 2>/dev/null)
  keep="$(_upd_media_pins "$cur" "$prev" "${OLD12:-$prev}")"
  # shellcheck disable=SC2046
  pins="$(_upd_media_pins $(grep -oE '(old|new)=[0-9a-f]{40}' "$hist" 2>/dev/null | cut -d= -f2 | sort -u))"
  while IFS=' ' read -r repo dg; do
    case "$repo" in *livekit/egress|*livekit/sip|*bluenviron/mediamtx) ;; *) continue ;; esac
    grep -qxF "$dg" <<< "$pins" && ! grep -qxF "$dg" <<< "$keep" || continue
    [[ "$(video_image) $(sip_image) $(mediamtx_image)" != *"$dg"* ]] || continue
    docker image rm "$repo@$dg" >/dev/null 2>&1 && n=$((n + 1))
  done < <(docker image ls --digests --format '{{.Repository}} {{.Digest}}' 2>/dev/null | sort -u)
  while IFS= read -r id; do                        # образы проекта, оставшиеся без имени после пересборки той же версии
    [ -n "$id" ] && docker image rm "$id" >/dev/null 2>&1 && n=$((n + 1))
  done < <(docker image ls -q --filter dangling=true --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" 2>/dev/null | sort -u)
  [ "$n" -eq 0 ] || { ok "Образы прежних версий удалены: $n. Для отката оставлена версия ${prev:0:12}"; upd_action "удалены образы прежних версий: $n (для отката оставлена ${prev:0:12})"; }
  while IFS= read -r f; do                         # в копиях .env лежат секреты: копить их незачем
    [[ "${f#"$ENV_FILE.backup-"}" =~ ^[0-9]{8}-[0-9]{6}$ ]] || continue
    i=$((i + 1)); [ "$i" -le "$UPD_ENV_BACKUPS_KEEP" ] || [ "$f" = "$(upd_state_get env_backup)" ] || rm -f -- "$f"
  done < <(ls -1 "$ENV_FILE".backup-* 2>/dev/null | sort -r)
  return 0
}

# deploy_mismatch → код 0, если установка НЕ согласована: работающие backend/asr/web запущены не из образов кода на сервере (git HEAD)
# или схема БД отстаёт от кода (так бывает после прерванного обновления: код новый, контейнеры старые). DEPLOY_DIFF — что именно.
# DEPLOY_STALE_SVCS — сколько сервисов работают не из образов этого кода. Не запущенный сервис и неизвестные сведения расхождением не считаются.
deploy_mismatch() {
  local head s cid img tag diffs=()
  DEPLOY_DIFF=""; DEPLOY_STALE_SVCS=0
  head="$(git_head_commit "$REPO_ROOT")"; [ -n "$head" ] || return 1
  for s in backend asr web; do
    cid="$(dc ps -q "$s" 2>/dev/null | head -1)"; [ -n "$cid" ] || continue
    img="$(docker inspect -f '{{.Config.Image}}' "$cid" 2>/dev/null)"; tag="${img##*:}"; tag="${tag#prev-}"
    [ "$tag" != "$img" ] && [[ "$tag" =~ ^[0-9a-f]{7,40}$ ]] || continue
    [ "${tag:0:12}" = "${head:0:12}" ] || { diffs+=("$s работает из образа версии ${tag:0:12}"); DEPLOY_STALE_SVCS=$((DEPLOY_STALE_SVCS + 1)); }
  done
  if [ -n "$(dc ps -q backend 2>/dev/null | head -1)" ] && ! alembic_verify exec >/dev/null 2>&1 && [ -n "${ALEMBIC_CUR:-}" ] && [ -n "${ALEMBIC_HEAD:-}" ]; then
    diffs+=("схема БД на ревизии ${ALEMBIC_CUR}, код ожидает ${ALEMBIC_HEAD}"); fi
  [ "${#diffs[@]}" -gt 0 ] || return 1
  DEPLOY_DIFF="код на сервере ${head:0:12}, $(printf '%s, ' "${diffs[@]}")"; DEPLOY_DIFF="${DEPLOY_DIFF%, }"
  return 0
}

# ---------------------------------------------------------------------------------- миграции и откат
# Известна ли ревизия БД коду указанного commit (есть ли файл миграции с такой ревизией в backend/migrations/versions)
upd_rev_in_commit() { # REV COMMIT
  local f
  [ -n "$1" ] || return 0
  while IFS= read -r f; do
    git -C "$REPO_ROOT" show "$2:$f" 2>/dev/null | grep -Eq "^revision[^=]*=[[:space:]]*['\"]$1['\"]" && return 0
  done < <(git -C "$REPO_ROOT" ls-tree -r --name-only "$2" -- backend/migrations/versions 2>/dev/null | grep '\.py$')
  return 1
}

# ------------------------------------------------------------------------------------- nginx (свой site)
# Мигрировать СОБСТВЕННЫЙ site (marker этого проекта) на актуальный шаблон: резервная копия, nginx -t, reload; при ошибке — откат.
# Чужие файлы не трогаются никогда. Возврат 0 всегда (ошибка миграции — предупреждение, приложение продолжает работать).
upd_nginx_migrate() {
  [ "${NGINX_MANAGE:-no}" = "yes" ] || { info "NGINX_MANAGE!=yes — host nginx не управляется этим проектом (директивы realtime: DEPLOYMENT.md §3.1)"; return 0; }
  local site="$NGINX_SITES_AVAILABLE/$NGINX_SITE_NAME" rendered ts nb="nginx" tlog
  [ -e "$site" ] || { info "nginx-site $site не установлен — пропуск (первичная настройка: scripts/install.sh --from nginx)"; return 0; }
  if ! grep -qx "# managed-by: peregovorka:${COMPOSE_PROJECT_NAME}" "$site" 2>/dev/null; then
    warn "$site принадлежит не этому проекту (нет marker) — НЕ изменяю. Нужные директивы для /api/v1/ws и /livekit/: proxy_buffering off; proxy_request_buffering off; tcp_nodelay on; и X-Forwarded-Proto без подмены на http"
    return 0
  fi
  rendered="$(render_nginx_site)"
  if [ "$(cat "$site")" = "$rendered" ]; then ok "nginx-site актуален — без изменений"; return 0; fi
  [ "$(id -u)" -eq 0 ] || nb="sudo nginx"
  if [ "${DRY_RUN:-0}" = "1" ]; then info "[dry-run] nginx-site будет обновлён по шаблону (резервная копия, nginx -t, reload)"; return 0; fi
  ts="$(date +%Y%m%d-%H%M%S)"; tlog="$(mktemp)"
  info "nginx-site устарел (создан до realtime-настроек или иного шаблона): обновляю собственный site, копия: $site.bak-$ts"
  upd_as_root cp -p "$site" "$site.bak-$ts" || { warn "Не удалось сделать копию site — пропуск"; rm -f "$tlog"; return 0; }
  printf '%s\n' "$rendered" | upd_as_root tee "$site" >/dev/null
  if $nb -t 2>"$tlog"; then
    if command -v systemctl >/dev/null 2>&1; then upd_as_root systemctl reload nginx; else upd_as_root nginx -s reload; fi
    ok "nginx-site обновлён, nginx перезагружен"
  else
    warn "nginx -t не прошёл ($(tail -3 "$tlog" | tr '\n' ' ')) — возвращаю прежний site, reload не выполнялся"
    upd_as_root cp -p "$site.bak-$ts" "$site"
  fi
  rm -f "$tlog"; return 0
}

# ------------------------------------------------------------------------------------------------- git
# git fetch с повтором при временных сетевых сбоях (GitHub/DNS/прокси).
# Каталог обмена с веб-интерфейсом обновлений: создаётся до запуска контейнеров (иначе Docker создаст его от root и backend не сможет писать).
upd_ensure_updater_dir() {
  local d="$DATA_ROOT/updater"
  mkdir -p "$d" 2>/dev/null || { warn "Не удалось создать $d — обновление из веб-интерфейса будет недоступно"; return 0; }
  chmod 1777 "$d" 2>/dev/null || true
}

# Каталоги видеоподсистемы — ЕДИНАЯ подготовка для установки (install.sh), обновления (upd_ensure_data_dirs) и «Исправить права каталогов» (repairlib.sh).
#   live, live/b (HLS эфиров), live/acc (ссылки доступа) — владелец 10001:10001 (backend и Egress работают от uid 10001);
#   live/nginx — 10001:10001, режим 2750: пишет backend, читает только группа 10001 (её получает web через group_add), setgid — новые файлы в этой группе;
#   live/nginx/secret.conf — 10001:10001, 0640 (содержимое не трогаем: секрет выводится из главного ключа и при обновлении остаётся прежним).
# Создаётся ДО запуска контейнеров: иначе Docker создаёт отсутствующий live/nginx (точку монтирования web) от root:root 755 — backend не может записать секрет.
# Только эти пути, без рекурсии по всему хранилищу (в live/b — файлы эфиров Egress, их владелец и так 10001). От root — молча; иначе sudo -n.
LIVE_UID=10001; LIVE_GID=10001
_ld_run() { "$@" 2>/dev/null || sudo -n "$@" 2>/dev/null; }
_ld_st() { _ld_run stat -c "$1" "$2"; }             # live/nginx (2750) закрыт для посторонних: не от root — смотреть через sudo -n
# Все пути здесь принадлежат приложению, поэтому владелец и режим меняются только через safefs.py: chown и chmod следуют за ссылкой, которую мог подложить взломанный backend.
_LD_SAFEFS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/safefs.py"
_ld_fix() { _ld_run python3 -I "$_LD_SAFEFS" fix "$1" "$2" "$LIVE_UID" "$LIVE_GID" "$3" "$4"; }   # база, путь, режим или «-», тип объекта
live_dirs_prepare() {
  local base="$1" r d rc=0
  for r in live live/b live/acc live/nginx; do
    d="$base/$r"
    [ -L "$d" ] && { warn "$d — символьная ссылка, а должен быть каталог: не трогаю, удалите её вручную"; rc=1; continue; }
    [ -d "$d" ] || _ld_run mkdir -p "$d" || { warn "Не удалось создать $d"; rc=1; continue; }
    _ld_fix "$base" "$r" - dir || { warn "Не удалось назначить владельца $d ($LIVE_UID:$LIVE_GID)"; rc=1; }
  done
  _ld_fix "$base" live/nginx 2750 dir || { warn "Не удалось задать права $base/live/nginx (2750)"; rc=1; }
  if _ld_st %a "$base/live/nginx/secret.conf" >/dev/null; then
    _ld_fix "$base" live/nginx/secret.conf 640 file || { warn "Не удалось исправить права секрета $base/live/nginx/secret.conf"; rc=1; }
  fi
  return "$rc"
}
# Что не так с каталогами видеоподсистемы (пусто — в порядке): для «Исправить автоматически» и проверки после исправления.
live_dirs_problems() {
  local b="$1/live" d out=()
  for d in "$b" "$b/b" "$b/acc" "$b/nginx"; do
    if [ -L "$d" ]; then out+=("${d#"$1/"}: символьная ссылка вместо каталога")
    elif [ ! -d "$d" ]; then out+=("${d#"$1/"}: нет каталога")
    elif [ "$(stat -c '%u:%g' "$d" 2>/dev/null)" != "$LIVE_UID:$LIVE_GID" ]; then out+=("${d#"$1/"}: владелец $(stat -c '%u:%g' "$d" 2>/dev/null), нужен $LIVE_UID:$LIVE_GID"); fi
  done
  [ -d "$b/nginx" ] && [ ! -L "$b/nginx" ] && [ "$(stat -c '%a' "$b/nginx" 2>/dev/null)" != 2750 ] && out+=("live/nginx: режим $(stat -c '%a' "$b/nginx" 2>/dev/null), нужен 2750")
  local sm; sm="$(_ld_st '%u:%g %a' "$b/nginx/secret.conf")"
  [ -n "$sm" ] && [ "$sm" != "$LIVE_UID:$LIVE_GID 640" ] && out+=("секрет HLS: $sm, нужно $LIVE_UID:$LIVE_GID 640")
  [ "${#out[@]}" -gt 0 ] && (IFS=,; printf '%s' "${out[*]}")
  return 0
}

# Применил ли РАБОТАЮЩИЙ nginx (web) актуальный секрет HLS: состояние от 40-live-secret.sh в контейнере («ok <поколение>») против sha256 файла.
# Код 0 — применён; 1 — нет (LIVE_SECRET_STATE — что сообщил web); 2 — проверить нечем (нет файла или web не запущен). Ждёт до $1 секунд (по умолчанию 20).
live_secret_applied() {
  local f="$DATA_ROOT/live/nginx/secret.conf" want i n="${1:-20}"
  LIVE_SECRET_STATE=""
  want="$( { cat "$f" 2>/dev/null || sudo -n cat "$f" 2>/dev/null; } | sha256sum | cut -c1-12)"
  [ "$want" != "$(printf '' | sha256sum | cut -c1-12)" ] || return 2            # нет файла (или не прочитать даже через sudo -n)
  [ -n "$(dc ps -q web 2>/dev/null | head -1)" ] || return 2
  for i in $(seq "$n"); do
    LIVE_SECRET_STATE="$(dc exec -T web cat /tmp/hls-live-state 2>/dev/null)"
    [ "$LIVE_SECRET_STATE" = "ok $want" ] && return 0
    sleep 1
  done
  return 1
}
live_secret_report() {   # печатает итог для журнала обновления/исправления; код как у live_secret_applied
  local rc=0
  live_secret_applied "${1:-20}" || rc=$?
  case "$rc" in
    0) ok "Секрет подписи трансляций применён в nginx (web)" ;;
    1) warn "Секрет подписи трансляций не применён в nginx: web сообщает «${LIVE_SECRET_STATE:-нет ответа}». Подробности: docker logs web; кнопка «Перезапустить web» в браузере" ;;
    *) info "Секрет подписи трансляций: проверить применение нечем (web не запущен или секрет ещё не создан)" ;;
  esac
  return "$rc"
}

# Каталоги данных, в которые пишут контейнеры (backend и asr работают от uid 10001): создаются/приводятся к нужному владельцу и режиму ДО запуска
# контейнеров. Иначе Docker создаёт отсутствующий каталог от root, а каталог, оставшийся за прежним пользователем, не принимает запись — в 0.3.0 из-за
# этого не собирался набор сертификатов CA и вход по домену «пропадал». Проверяются и вложенные файлы (каталог мог быть создан от root вместе с содержимым).
# От root исправляется молча; не от root — через `sudo -n`, а если нельзя — понятное предупреждение (помощник обновлений, работающий от root, исправит сам).
upd_ensure_data_dirs() {
  local d p rc=0
  for d in recordings exports ca chat-files avatars branding; do
    p="$DATA_ROOT/$d"
    [ -d "$p" ] || mkdir -p "$p" 2>/dev/null || sudo -n mkdir -p "$p" 2>/dev/null || { warn "Не удалось создать $p"; rc=1; continue; }
    if [ "$(stat -c '%u' "$p" 2>/dev/null || echo x)" != "10001" ] || [ -n "$(find "$p" -not -uid 10001 -print -quit 2>/dev/null)" ]; then
      chown -R 10001:10001 "$p" 2>/dev/null || sudo -n chown -R 10001:10001 "$p" 2>/dev/null         || { warn "Не удалось назначить владельца $p (uid 10001): запустите обновление от root (sudo ./scripts/update.sh) либо нажмите «Исправить автоматически» в браузере"; rc=1; }
    fi
  done
  for d in models/gigaam models/llm state backups; do [ -d "$DATA_ROOT/$d" ] || mkdir -p "$DATA_ROOT/$d" 2>/dev/null || sudo -n mkdir -p "$DATA_ROOT/$d" 2>/dev/null || true; done
  live_dirs_prepare "$DATA_ROOT" || { warn "Каталоги трансляций (live) не приведены в порядок: запустите обновление от root либо нажмите «Исправить автоматически» в браузере"; rc=1; }
  models_fix_perms || warn "Права на каталог моделей не исправлены: sudo scripts/models.sh"
  upd_ensure_updater_dir
  return "$rc"
}

upd_git_fetch() {
  local i=1 n="${GIT_RETRIES:-4}"
  while :; do
    git -C "$REPO_ROOT" fetch --tags --prune origin 2>&1 && return 0
    [ "$i" -ge "$n" ] && return 1
    warn "git fetch: сбой (попытка $i/$n) — повтор через $((i * 5)) с"; sleep $((i * 5)); i=$((i + 1))
  done
}

# Установщик ставит проект клоном релизного тега (git clone --branch vX.Y.Z): HEAD отсоединён, это штатный режим.
# Такая установка обновляется по самому новому тегу vX.Y.Z, ветку не переключает.
upd_release_tag() {
  git -C "$REPO_ROOT" tag -l 'v*' --sort=-v:refname 2>/dev/null | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1
}
upd_release_target() {
  local tag; tag="$(upd_release_tag)"
  [ -n "$tag" ] && git -C "$REPO_ROOT" rev-parse --verify --quiet "${tag}^{commit}" 2>/dev/null
}
# Релизный тег vX.Y.Z, на котором стоит HEAD (пусто — HEAD на произвольном коммите, например после отката или установки по SHA:
# канал такой установки неизвестен, и молча переводить её на тег нельзя).
upd_head_release_tag() {
  git -C "$REPO_ROOT" tag --points-at HEAD 2>/dev/null | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1
}
# Куда сравнивать установку: upstream ветки (или origin/<ветка>); иначе — канал релизов (самый новый тег vX.Y.Z), как и update.sh:
# установка после отката или по SHA тоже получает обновления, а не «канал неизвестен».
upd_check_commit() {
  local up br
  if up="$(git -C "$REPO_ROOT" rev-parse --abbrev-ref '@{u}' 2>/dev/null)"; then
    git -C "$REPO_ROOT" rev-parse --verify --quiet "${up}^{commit}" 2>/dev/null
  elif br="$(git -C "$REPO_ROOT" symbolic-ref --short -q HEAD 2>/dev/null)" && git -C "$REPO_ROOT" rev-parse --verify --quiet "refs/remotes/origin/${br}^{commit}" >/dev/null 2>&1; then
    git -C "$REPO_ROOT" rev-parse --verify --quiet "refs/remotes/origin/${br}^{commit}"
  else
    upd_default_target
  fi
}

# upd_history_append РЕЗУЛЬТАТ [ЭТАП] — строка в $DATA_ROOT/updater/history.ndjson для «Обновления и версии» (веб-интерфейс).
# Пишется при ЛЮБОМ запуске update.sh (из терминала или из веб-интерфейса), поэтому интерфейс видит и успешные обновления из командной строки
# и не принимает старую неудачную попытку за текущую. Секретов в записи нет. Хранятся последние 100 попыток.
upd_history_append() {
  [ "${DRY_RUN:-0}" = "1" ] && return 0
  local d="${DATA_ROOT:-}/updater" f res="$1" stage="${2:-}" oldv newv by src now
  [ -n "${DATA_ROOT:-}" ] && [ -d "$d" ] || return 0
  f="$d/history.ndjson"
  oldv="$(git -c "safe.directory=$REPO_ROOT" -C "$REPO_ROOT" show "${OLD:-HEAD}:VERSION" 2>/dev/null | tr -d '[:space:]')"
  newv=""; [ -z "${TARGET:-}" ] || newv="$(git -c "safe.directory=$REPO_ROOT" -C "$REPO_ROOT" show "${TARGET}:VERSION" 2>/dev/null | tr -d '[:space:]')"
  by="$(printf '%s' "${UPDATE_BY:-}" | tr -cd 'A-Za-z0-9._-' | cut -c1-60)"
  case "${UPDATE_SOURCE:-cli}" in web) src=web ;; *) src=cli ;; esac
  stage="$(printf '%s' "$stage" | tr -d '"\\' | tr '\n\r\t' '   ' | cut -c1-90)"
  now="$(date +%s)"
  # каталог открыт на запись backend (1777): root не пишет по пути, который мог оказаться ссылкой, а собирает новый файл (mktemp, O_EXCL) и заменяет им прежний (mv заменяет саму ссылку)
  local tmp; tmp="$(mktemp "$d/.history.XXXXXX" 2>/dev/null)" || return 0
  { if [ -f "$f" ] && [ ! -L "$f" ]; then tail -n 99 "$f"; fi
    printf '{"at":%s,"started":%s,"result":"%s","stage":"%s","from_version":"%s","to_version":"%s","from_commit":"%s","to_commit":"%s","source":"%s","by":"%s"}\n' \
      "$now" "${UPD_STARTED:-$now}" "$res" "$stage" "$oldv" "$newv" "$(printf '%.12s' "${OLD:-}")" "$(printf '%.12s' "${TARGET:-}")" "$src" "$by"; } > "$tmp" 2>/dev/null \
    && chmod 644 "$tmp" 2>/dev/null && mv -f "$tmp" "$f" 2>/dev/null || rm -f "$tmp"
  return 0
}

# ------------------------------------------------------------------------------- служба-помощник обновлений
# Помощник обновлений (scripts/updater.sh) должен работать от root службой systemd: без пароля sudo он иначе не может выдать права на каталоги данных,
# обновить собственный nginx-site и применить параметры ядра (реальный сбой 0.3.0: «sudo: a terminal is required to read the password»).
# upd_ensure_helper вызывают install.sh (чистая установка) и update.sh (после каждого обновления из терминала): команда `updater.sh install --yes` ИДЕМПОТЕНТНА —
# уже работающий помощник не трогается, отсутствующий ставится, устаревший/упавший/запущенный не тем пользователем восстанавливается, а результат ПРОВЕРЯЕТСЯ по факту
# (служба включена и активна, процесс существует и принадлежит root, пульс идёт, на запрос связи он отвечает). Из веб-интерфейса службу приводит в порядок сам помощник
# (`updater.sh sync-unit` после обновления), поэтому здесь для UPDATE_SOURCE=web ничего не делается: перезапуск службы изнутри убил бы само обновление.
# Сбой установки обновление НЕ ломает — выводится диагностика с точной командой.
upd_ensure_helper() {
  [ "${DRY_RUN:-0}" = "1" ] && return 0
  [ "${UPDATE_SOURCE:-}" = web ] && return 0
  if ! command -v systemctl >/dev/null 2>&1; then
    info "systemd не найден: помощник обновлений запускайте вручную (nohup $REPO_ROOT/scripts/updater.sh run &) — кнопки в браузере работают только пока он запущен"; return 0
  fi
  local up="$REPO_ROOT/scripts/updater.sh" unit="${UPDATER_UNIT_DIR:-/etc/systemd/system}/peregovorka-updater-${COMPOSE_PROJECT_NAME}.service" out rc=0
  # общий сервер: ничего нового в системе без решения администратора (см. docs/INSTALL_AND_UPDATE.md); уже установленную службу при этом поддерживаем
  if [ "${INSTALL_PROFILE:-}" = shared-host ] && [ ! -f "$unit" ]; then
    info "Профиль shared-host: служба помощника обновлений не устанавливается автоматически. Если нужны кнопки «Обновить» в браузере: sudo ./scripts/updater.sh install --yes"; return 0
  fi
  if [ "$(id -u)" -eq 0 ] || [ -n "${UPDATER_NO_SUDO:-}" ]; then
    out="$("$up" install --env "$ENV_FILE" --yes --quiet 2>&1)" || rc=$?
  elif sudo -n true 2>/dev/null; then
    out="$(sudo -n "$up" install --env "$ENV_FILE" --yes --quiet 2>&1)" || rc=$?
  else
    "$up" verify --env "$ENV_FILE" --quiet >/dev/null 2>&1 && { ok "Помощник обновлений работает"; return 0; }
    warn "Помощник обновлений не в порядке, а прав root для его восстановления у этого запуска нет. Проверка: $("$up" verify --env "$ENV_FILE" 2>&1 | tail -1 | sed 's/\x1b\[[0-9;]*m//g')"
    warn "Выполните один раз: sudo ./scripts/updater.sh install --yes"; return 0
  fi
  if [ "$rc" -eq 0 ]; then ok "Помощник обновлений установлен и работает (служба systemd от root, связь проверена)"; return 0; fi
  warn "Помощник обновлений не удалось привести в рабочее состояние:"; printf '%s\n' "$out" | tail -8 | sed 's/^/    /' >&2
  warn "Повторите вручную: sudo ./scripts/updater.sh install --yes   (диагностика: ./scripts/updater.sh verify)"
  return 0
}
upd_self_heal_updater() { upd_ensure_helper "$@"; }     # прежнее имя (вызывается из update.sh)

# Четыре независимых итога после обновления. upd_classify_outcome VERIFY_FAILS SMOKE_RC SMOKE_LABEL → H_ST (ok|fail), I_ST (ok|fail|skipped|unknown).
# Работоспособность (health) — verify без ошибок и smoke без сбоя САМОЙ системы (код 1 = сервисы, БД, ASR, LiveKit, web).
# Интеграции — отдельно: код 3 smoke (например, нет связи с каталогом LDAP) — это НЕ провал обновления, а предупреждение с кнопкой диагностики.
upd_classify_outcome() {
  local vf="$1" rc="$2" label="$3"
  if [ "$vf" -eq 0 ] && { [ "$rc" -eq 0 ] || [ "$rc" -eq 3 ]; }; then H_ST=ok; else H_ST=fail; fi
  case "$label" in
    INTEGRATION) I_ST=fail ;;
    skipped) I_ST=skipped ;;
    FAIL) I_ST=unknown ;;
    *) I_ST=ok ;;
  esac
}

# Файл проекта REL на месте или, если первая фаза обновления (в т. ч. прежней версии) уже убрала его в local-changes-*, из сохранённой копии → DEST.
# С третьим аргументом «all» — и из прежних копий, новые первыми (повтор после остановки: файла уже нет, фаза 1 новой копии не делала).
upd_restore_saved() { # REL DEST [all]
  local d
  if [ -f "$REPO_ROOT/$1" ]; then cp -p "$REPO_ROOT/$1" "$2"; return; fi
  while IFS= read -r d; do
    [ -n "$d" ] || continue
    if [ -f "$d/untracked/$1" ]; then cp -p "$d/untracked/$1" "$2"; return; fi
    if [ -f "$d/untracked.tar.gz" ] && tar -xzOf "$d/untracked.tar.gz" "$1" > "$2.tmp" 2>/dev/null; then mv -f "$2.tmp" "$2"; return; fi
    rm -f "$2.tmp"
  done < <(upd_state_get local_changes_saved
           [ "${3:-}" = all ] && ls -1dt "${BACKUP_DIR:-$DATA_ROOT/backups}"/local-changes-* "$DATA_ROOT"/state/local-changes-* 2>/dev/null)
  return 1
}

# Службы запущены вручную с дополнительным файлом compose (например, привязкой имени к внешнему адресу в DMZ), а обычный запуск его не знает:
# пересоздание молча потеряло бы эти настройки. Единственный такой файл в deployment/ становится compose.local.yml (исходный остаётся), иначе — остановка.
upd_local_compose() {
  local cid files f a known=" " extra=()
  # прежняя версия скрипта не знала compose.local.yml и убирает его вместе с локальными изменениями: вернуть (только из копии этого обновления —
  # удалённый администратором файл не должен воскреснуть из старой копии)
  if [ ! -e "$COMPOSE_FILE_LOCAL" ] && upd_restore_saved deployment/compose.local.yml "$COMPOSE_FILE_LOCAL"; then
    ok "deployment/compose.local.yml возвращён из сохранённых локальных изменений"
  fi
  cid="$(dc ps -aq backend 2>/dev/null | head -1)"; [ -n "$cid" ] || return 0      # -a: при повторе после остановки приложения контейнер остановлен
  files="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$cid" 2>/dev/null)"
  compose_args
  for a in "${COMPOSE_ARGS[@]}"; do known+="$(readlink -m -- "$a") "; done      # пути сравниваются без символических ссылок
  IFS=',' read -r -a files <<<"$files"
  for f in "${files[@]}"; do
    [ -n "$f" ] || continue
    case "$known" in *" $(readlink -m -- "$f") "*) continue ;; esac
    extra+=("$f")
  done
  [ "${#extra[@]}" -gt 0 ] || return 0
  if [ -e "$COMPOSE_FILE_LOCAL" ]; then     # администратор уже ведёт compose.local.yml: остальные файлы он перенёс туда сам
    warn "Службы были запущены ещё и с ${extra[*]}: дальше они запускаются только с deployment/compose.local.yml"
    upd_action "службы были запущены ещё и с ${extra[*]##*/}: дальше учитывается только deployment/compose.local.yml"
    return 0
  fi
  if [ "${#extra[@]}" -eq 1 ] && [ "$(dirname "$(readlink -m -- "${extra[0]}")")" = "$(readlink -m -- "$REPO_ROOT/deployment")" ] \
     && upd_restore_saved "deployment/${extra[0]##*/}" "$COMPOSE_FILE_LOCAL" all; then
    ok "Службы были запущены с ${extra[0]##*/}: настройки сохранены как deployment/compose.local.yml и учитываются при каждом запуске"
    upd_action "настройки ${extra[0]##*/} сохранены как deployment/compose.local.yml"
    return 0
  fi
  fail "Службы запущены с дополнительными файлами compose, которые обновление не учтёт: ${extra[*]}"
  fail "Перенесите их настройки в deployment/compose.local.yml (он подключается всегда) и повторите обновление."
  return 1
}
