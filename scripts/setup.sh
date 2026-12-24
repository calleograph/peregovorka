#!/usr/bin/env bash
# setup.sh — «мастер» первой установки на сервере одной командой. Ничего не делает молча.
#
#   scripts/setup.sh [--profile shared-host|standalone] [--env-only] [--allow-docker-recovery]
#   scripts/setup.sh --auto [--host ИМЯ_ИЛИ_IP] [--https-port 443] [--name peregovorka] [--data КАТАЛОГ] [--skip-models]
#   --public-ip auto|off|IPv4 — публичный адрес для звонков из интернета (по умолчанию auto: адрес на интерфейсе или STUN; см. scripts/medianet.sh)
#       «Установка без вопросов» (её вызывает корневой install.sh): standalone, самоподписанный сертификат HTTPS, без LDAP в .env — каталог,
#       сертификаты CA, группы администраторов, SMB и почта настраиваются в веб-интерфейсе; в конце — локальный администратор и блок «ПЕРВИЧНЫЙ ВХОД».
#
# Шаги: (1) вопросы → .env (все значения безопасно квотируются, секреты генерируются, порты подбираются
# и ПРОВЕРЯЮТСЯ на занятость); (2) выбор загрузки модели ASR; (3) preflight (read-only); (4) план install --dry-run;
# (5) только после вашего «y» — install и smoke-test.
# --env-only — только создать и проверить .env (для тестов и ручной настройки), дальше не идти.
# Гарантии install.sh сохраняются: только объекты этого проекта, без upgrade/prune/reboot, чужие контейнеры,
# nginx-сайты, Apache/PHP/Moodle и файрвол не затрагиваются.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

PROFILE="shared-host"; ENV_ONLY=0; AUTO=0; A_HOST=""; A_PORT="443"; A_NAME="peregovorka"; A_DATA=""; SKIP_MODELS=0; A_PUBLIC=""; ALLOW_DOCKER_RECOVERY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --profile) PROFILE="$2"; shift 2 ;;
    --env-only) ENV_ONLY=1; shift ;;
    --auto) AUTO=1; PROFILE="standalone"; shift ;;
    --host) A_HOST="$2"; shift 2 ;;
    --https-port) A_PORT="$2"; shift 2 ;;
    --name) A_NAME="$2"; shift 2 ;;
    --data) A_DATA="$2"; shift 2 ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    --allow-docker-recovery) ALLOW_DOCKER_RECOVERY=1; shift ;;
    --public-ip) A_PUBLIC="$2"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) die "Неизвестный аргумент: $1" ;;
  esac
done
case "$PROFILE" in shared-host|standalone) ;; *) die "--profile: shared-host|standalone" ;; esac
command -v openssl >/dev/null || die "Нужен openssl"
if [ "$AUTO" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || [ "${PEREGOVORKA_TEST_NO_ROOT_CHECK:-}" = 1 ] || die "Автоматическая установка выполняется от root: sudo scripts/setup.sh --auto"
  [[ "$A_PORT" =~ ^[0-9]{2,5}$ ]] || die "--https-port: номер порта"
fi

ENV="${ENV_FILE:-$REPO_ROOT/.env}"
ask_yn() { local a; if [ "$AUTO" -eq 1 ]; then return 0; fi; read -r -p "$1" a || die "Ввод завершён"; [[ "${a:-$2}" =~ ^[Yy]$ ]]; }
if [ -f "$ENV" ]; then
  ask_yn ".env уже существует. Использовать как есть и перейти к проверкам? [Y/n] " Y || die "Остановлено: удалите/переименуйте .env, чтобы создать заново."
fi

declare -A EXPECT=(); KEYS=()
set_var() { # set_var KEY VALUE — единая безопасная запись (квотирование по dotenv_quote), без eval
  local k="$1" v="$2" q tmp
  q="$(dotenv_quote "$v")" || die "Значение $k содержит символы, которые нельзя безопасно записать в .env (перевод строки или сочетание ' \" \$ \\ \`). Измените значение."
  tmp="$(mktemp "$ENV.XXXXXX")" || die "Не удалось создать временный файл рядом с $ENV"
  K="$k" Q="$q" awk 'BEGIN{k=ENVIRON["K"]; q=ENVIRON["Q"]; done=0}
    $0 ~ "^"k"=" && !done {print k"="q; done=1; next} {print} END{if(!done) print k"="q}' "$ENV" > "$tmp" || { rm -f "$tmp"; die "Не удалось записать $k: $ENV не изменён"; }
  chmod --reference="$ENV" "$tmp" 2>/dev/null; mv -f "$tmp" "$ENV" || { rm -f "$tmp"; die "Не удалось заменить $ENV: файл не изменён"; }
  EXPECT[$k]="$v"; KEYS+=("$k")
}
ask() { # ask "вопрос" "по умолчанию" -> REPLY
  local d="${2:-}"; if [ "$AUTO" -eq 1 ]; then REPLY="$d"; return 0; fi; read -r -p "$1${d:+ [$d]}: " REPLY || die "Ввод завершён"; REPLY="${REPLY:-$d}"
}
ask_valid() { # ask_valid "вопрос" "по умолчанию" функция-проверка(печатает причину, код 1)
  local why
  while :; do ask "$1" "$2"; if why="$("$3" "$REPLY")"; then return 0; fi; warn "$why"; done
}
v_name()  { [[ "$1" =~ ^[a-z][a-z0-9_-]{2,40}$ ]] || { echo "Только a-z, 0-9, «-», «_»; с буквы; 3–41 символ"; return 1; }
            if docker ps -a --format '{{.Names}}' 2>/dev/null | grep -q "^${1}[-_]"; then echo "Контейнеры «$1…» уже есть на сервере — выберите другое имя"; return 1; fi; }
v_host()  { [[ "$1" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || { echo "Нужно DNS-имя без схемы и слэшей (например meet.corp.local)"; return 1; }; }
v_ip()    { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { echo "Нужен IPv4-адрес (например 192.0.2.10)"; return 1; }; }
v_pub()   { [ "$1" = auto ] || [ "$1" = off ] || python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$1" 2>/dev/null || { echo "Нужно auto, off или IPv4-адрес"; return 1; }; }
v_data()  { validate_local_dir "$1" DATA_ROOT; }
v_hops()  { [[ "$1" =~ ^[1-9]$ ]] || { echo "Число от 1 до 9"; return 1; }; }
v_nonempty() { [ -n "$1" ] || { echo "Обязательное поле"; return 1; }; }
v_ldap()  { normalize_ldap_uris "$1" >/dev/null; }
v_abs()   { [[ "$1" == /* && "$1" != *'\'* ]] || { echo "Нужен абсолютный путь Linux (например /etc/peregovorka/ad-ca.pem)"; return 1; }; }
port_free() { ! port_busy "$1" "$2" && ! { command -v docker >/dev/null && docker ps --format '{{.Ports}}' 2>/dev/null | grep -Eq ":$2->"; }; }
find_port() { local p="$2"; while ! port_free "$1" "$p"; do p=$((p+1)); done; echo "$p"; }

if [ ! -f "$ENV" ]; then
  # .env появляется только готовым: остановка на полпути (занятый порт, Ctrl+C) не оставляет шаблон, который следующий запуск принял бы за настройки
  ENV_READY="$ENV"; ENV="$(mktemp "$ENV_READY.XXXXXX")" || die "Не удалось создать файл рядом с $ENV_READY"; ENV_DRAFT="$ENV"
  trap 'rm -f "$ENV_DRAFT"' EXIT
  cp "$REPO_ROOT/.env.example" "$ENV"; chmod 600 "$ENV"
  log "== Основные параметры =="
  existing="$(docker ps -a --format '{{.Names}}' 2>/dev/null | head -50 | tr '\n' ' ' || true)"
  [ -n "$existing" ] && info "На сервере уже есть контейнеры (не затрагиваются): $existing"
  defip="$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}' || true)"
  if [ "$AUTO" -eq 1 ]; then
    v_name "$A_NAME" >/dev/null || die "--name: $(v_name "$A_NAME")"
    NAME="$A_NAME"; HOSTN="${A_HOST:-$defip}"; NODEIP="$defip"
    [ -n "$HOSTN" ] || die "Не удалось определить адрес сервера. Укажите его: --host имя_или_IP"
    v_host "$HOSTN" >/dev/null || die "--host: $(v_host "$HOSTN")"
    [ -n "$NODEIP" ] || { v_ip "$HOSTN" >/dev/null && NODEIP="$HOSTN"; }
    [ -n "$NODEIP" ] || die "Не удалось определить IP сервера для звука. Укажите --host IP-адрес"
    port_free tcp "$A_PORT" || die "Порт $A_PORT занят другим процессом. Освободите его или укажите другой: --https-port 8443"
  else
    ask_valid "Имя экземпляра (уникальное на сервере)" "peregovorka-prod" v_name; NAME="$REPLY"
    ask_valid "DNS-имя сайта (HTTPS обеспечивает внешний прокси/nginx)" "meet.example.org" v_host; HOSTN="$REPLY"
    ask_valid "IP-адрес сервера в его сети (интерфейс; для звука в локальной сети)" "${defip:-}" v_ip; NODEIP="$REPLY"
    info "Публичный адрес для пользователей из интернета: auto — определить (адрес на интерфейсе или STUN за NAT), off — только локальная сеть, или IPv4."
    ask_valid "Публичный адрес для звонков из интернета" "${A_PUBLIC:-auto}" v_pub; A_PUBLIC="$REPLY"
  fi
  info "DATA_ROOT — ЛОКАЛЬНЫЙ каталог Linux для БД, моделей, записей и бэкапов (не сетевой путь)."
  info "Сетевое SMB-хранилище готовых протоколов настраивается ПОСЛЕ установки: админка → «Файловые хранилища»."
  ask_valid "Каталог постоянных данных (вне репозитория)" "${A_DATA:-/srv/${NAME}-data}" v_data; DATA="$REPLY"
  ask_valid "Сколько прокси стоит перед сервисом (nginx сервера = 1; внешний proxy + nginx = 2)" "$([ "$AUTO" -eq 1 ] && echo 1 || echo 2)" v_hops; HOPS="$REPLY"
  WEB="$(find_port tcp 18480)"; LKH="$(find_port tcp 17880)"; LKT="$(find_port tcp 17881)"; LKU="$(find_port udp 17882)"; NGP="$(find_port tcp 18400)"
  [ "$AUTO" -eq 1 ] && NGP="$A_PORT"
  info "Подобраны СВОБОДНЫЕ порты (проверено): host nginx=$NGP, web=$WEB, livekit-api(loopback)=$LKH, ICE/TCP=$LKT, ICE/UDP=$LKU"
  if ! ask_yn "Принять порты? [Y/n] " Y; then
    ask "host nginx TCP (сюда ведёт внешний прокси)" "$NGP"; NGP="$REPLY"; ask "web TCP (loopback)" "$WEB"; WEB="$REPLY"
    ask "livekit API TCP (loopback)" "$LKH"; LKH="$REPLY"; ask "livekit ICE TCP (для клиентов)" "$LKT"; LKT="$REPLY"; ask "livekit ICE UDP (для клиентов)" "$LKU"; LKU="$REPLY"
  fi
  if [ "$AUTO" -eq 1 ]; then
    LDAPU=""; BASEDN=""; BINDDN=""; BINDPW=""; CA=""; ADMING=""     # каталог, CA и группы администраторов — в веб-интерфейсе после установки
  else
    log; log "== Active Directory =="
    ask_valid "LDAPS-серверы через запятую (ldaps://dc1.corp.local:636)" "" v_ldap; LDAPU="$(normalize_ldap_uris "$REPLY")"
    ask_valid "Base DN (DC=corp,DC=local)" "" v_nonempty; BASEDN="$REPLY"
    ask_valid "DN сервисной учётки (только чтение)" "" v_nonempty; BINDDN="$REPLY"
    read -r -s -p "Пароль сервисной учётки: " BINDPW || die "Ввод завершён"; echo
    ask_valid "Путь к PEM с CA контроллеров домена" "/etc/${NAME}/ad-ca.pem" v_abs; CA="$REPLY"
    ask_valid "DN группы администраторов системы" "" v_nonempty; ADMING="$REPLY"
  fi

  set_var COMPOSE_PROJECT_NAME "$NAME"; set_var INSTALL_PROFILE "$PROFILE"
  SUFFIX=""; [ "$AUTO" -eq 1 ] && [ "$A_PORT" != "443" ] && SUFFIX=":$A_PORT"
  set_var APP_PUBLIC_URL "https://$HOSTN$SUFFIX"; set_var LIVEKIT_PUBLIC_URL "wss://$HOSTN$SUFFIX/livekit"
  set_var NGINX_SERVER_NAME "$HOSTN"; set_var NGINX_SITE_NAME "$NAME"; set_var NGINX_LISTEN_PORT "$NGP"
  set_var APP_ROOT "$REPO_ROOT"; set_var DATA_ROOT "$DATA"; set_var BACKUP_DIR "$DATA/backups"; set_var TRUSTED_PROXY_HOPS "$HOPS"
  set_var WEB_PORT "$WEB"; set_var LIVEKIT_HTTP_PORT "$LKH"; set_var LIVEKIT_TCP_PORT "$LKT"; set_var LIVEKIT_UDP_PORT "$LKU"
  set_var LIVEKIT_NODE_IP "$NODEIP"
  # Потоки ASR: на общем сервере распознавание не должно занимать все ядра хоста (по умолчанию torch берёт все).
  # Старт: половина vCPU (не меньше 1), inter-op 1 (до 4 vCPU) или 2; точное значение подбирается по задержке — scripts/asr-bench.sh.
  if [ "$PROFILE" = "shared-host" ]; then
    CPUS="$(nproc 2>/dev/null || echo 4)"; ASR_T=$(( CPUS / 2 )); [ "$ASR_T" -lt 1 ] && ASR_T=1; ASR_I=1; [ "$CPUS" -ge 8 ] && ASR_I=2
    set_var ASR_CPU_THREADS "$ASR_T"; set_var ASR_INTEROP_THREADS "$ASR_I"
    info "ASR на общем сервере: ASR_CPU_THREADS=$ASR_T, ASR_INTEROP_THREADS=$ASR_I (по $CPUS vCPU). Уточнить по задержке: scripts/asr-bench.sh"
  fi
  CPUS_N="$(nproc 2>/dev/null || echo 4)"; BW="$(backend_workers "$CPUS_N" "$PROFILE")"; PGMAX="$(pg_max_connections "$BW" "$CPUS_N")"
  set_var BACKEND_WORKERS "$BW"; set_var POSTGRES_MAX_CONNECTIONS "$PGMAX"
  info "Backend: BACKEND_WORKERS=$BW процесс(а), POSTGRES_MAX_CONNECTIONS=$PGMAX (по $CPUS_N vCPU; это отправная точка — нагрузочный замер: docs/DB_AND_SCALING.md)"
  set_var LDAP_URIS "$LDAPU"; set_var LDAP_BASE_DN "$BASEDN"; set_var LDAP_BIND_DN "$BINDDN"; set_var LDAP_BIND_PASSWORD "$BINDPW"
  set_var LDAP_CA_FILE "$CA"; set_var LDAP_ADMIN_GROUP_DN "$ADMING"
  set_var POSTGRES_DB "${NAME//-/_}"; set_var POSTGRES_USER "${NAME//-/_}"
  set_var POSTGRES_PASSWORD "$(openssl rand -hex 24)"; set_var REDIS_PASSWORD "$(openssl rand -hex 24)"
  set_var LIVEKIT_API_KEY "pg$(openssl rand -hex 6)"; set_var LIVEKIT_API_SECRET "$(openssl rand -hex 32)"
  set_var INTERNAL_API_TOKEN "$(openssl rand -hex 32)"; set_var APP_MASTER_KEY "$(openssl rand -base64 32)"
  chmod 600 "$ENV"

  # Самопроверка: файл читается и bash (source), и нашим load_env ТОЧНО теми значениями, что введены; ничего не исполняется.
  for k in "${KEYS[@]}"; do
    err="$(mktemp)"
    got="$(env -i PATH="$PATH" bash -c 'set -a; . "$1"; printf "%s" "${!2}"' _ "$ENV" "$k" 2>"$err")" || true
    [ ! -s "$err" ] && [ "$got" = "${EXPECT[$k]}" ] || { rm -f "$err"; die "Проверка .env: значение $k читается неверно (bash source). $ENV_READY не создан."; }
    got="$(env -i PATH="$PATH" bash -c 'source "$1"; load_env "$2"; printf "%s" "${!3}"' _ "$REPO_ROOT/scripts/lib/common.sh" "$ENV" "$k" 2>"$err")" || true
    [ ! -s "$err" ] && [ "$got" = "${EXPECT[$k]}" ] || { rm -f "$err"; die "Проверка .env: значение $k читается неверно (load_env). $ENV_READY не создан."; }
    rm -f "$err"
  done
  ok ".env создан и проверен (секреты сгенерированы, права 600)."
  if [ "$AUTO" -eq 1 ]; then
    warn "Сделайте копию файла $ENV_READY и храните её отдельно и надёжно: в нём ключ шифрования (APP_MASTER_KEY) — без него сохранённые пароли подключений не восстановить."
  else
    warn "СОХРАНИТЕ копию APP_MASTER_KEY отдельно (без него зашифрованные настройки не восстановить): $(grep '^APP_MASTER_KEY=' "$ENV")"
  fi
  if [ "$AUTO" -eq 1 ]; then
    # HTTPS нужен браузеру для микрофона. Самоподписанный сертификат создаётся сразу; его можно заменить своим (NGINX_TLS_CERT/NGINX_TLS_KEY в .env).
    mkdir -p "$DATA/tls"; chmod 700 "$DATA/tls"
    if [ ! -s "$DATA/tls/server.crt" ]; then
      san="DNS:$HOSTN"; v_ip "$HOSTN" >/dev/null 2>&1 && san="IP:$HOSTN"
      cnf="$(mktemp)"; printf '[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=%s\n[v3]\nsubjectAltName=%s\n' "$HOSTN" "$san" > "$cnf"
      if ! ssl_err="$(openssl req -x509 -newkey rsa:2048 -nodes -days 825 -keyout "$DATA/tls/server.key" -out "$DATA/tls/server.crt" -config "$cnf" 2>&1)"; then
        rm -f "$cnf"; die "Не удалось создать сертификат HTTPS (openssl): $(printf '%s' "$ssl_err" | grep -v '^[.+*]*$' | tail -2 | tr '\n' ' ')"
      fi
      rm -f "$cnf"
      chmod 600 "$DATA/tls/server.key"
    fi
    set_var NGINX_TLS_CERT "$DATA/tls/server.crt"; set_var NGINX_TLS_KEY "$DATA/tls/server.key"; set_var NGINX_MANAGE "yes"
    ok "Создан самоподписанный сертификат HTTPS (браузер покажет предупреждение — это ожидаемо; позже его можно заменить своим)."
    warn "Звонки (wss://$HOSTN$SUFFIX/livekit) работают только на устройствах, которые доверяют этому сертификату: добавьте $DATA/tls/server.crt в доверенные на каждом устройстве либо замените его сертификатом доверенного центра и задайте доменное имя (NGINX_TLS_CERT/KEY, APP_PUBLIC_URL, LIVEKIT_PUBLIC_URL). Иначе у пользователей, не принявших сертификат, звонки не подключатся."
  elif [ -r "$CA" ]; then :; else warn "Файл CA $CA пока не найден — положите туда PEM цепочки CA, иначе preflight откажет."; fi
  mv -fT "$ENV" "$ENV_READY" || die "Не удалось записать $ENV_READY"
  ENV="$ENV_READY"
fi

# адреса медиасоединений (ICE): и при первой установке, и при повторном запуске — явные настройки администратора сохраняются
python3 -I "$REPO_ROOT/scripts/medianet.py" configure --env "$ENV" --write ${A_PUBLIC:+--public-ip "$A_PUBLIC"}; MNRC=$?
[ "$MNRC" -ne 2 ] || die "--public-ip: нужно auto, off или IPv4-адрес"
[ "$MNRC" -eq 0 ] || warn "Адреса медиасоединений не определены (код $MNRC) — LiveKit объявит LIVEKIT_NODE_IP; позже: sudo scripts/medianet.sh apply"
load_env "$ENV"
print_network_summary
[ "$ENV_ONLY" -eq 0 ] || { ok "--env-only: .env готов, дальше — scripts/preflight.sh и scripts/install.sh."; exit 0; }

log; log "== Модель распознавания =="
if [ -f "$DATA_ROOT/models/gigaam/${ASR_MODEL_NAME:-v3_e2e_rnnt}.ckpt" ]; then ok "Модель уже на месте."
else
  if [ "$SKIP_MODELS" -eq 1 ]; then warn "Модель ASR не скачана (--skip-models): позже scripts/models.sh — без неё распознавание речи не заработает."
  elif ! ask_yn "Скачать модель при установке (нужен интернет, ~0.5–2 ГБ)? [Y/n] (n — позже: scripts/models.sh [--from-dir …]) " Y; then SKIP_MODELS=1; fi
fi

log; log "== Проверка (ничего не меняет) =="
"$REPO_ROOT/scripts/preflight.sh" --profile "$PROFILE" --defer-disk || die "Исправьте пункты FAIL и запустите scripts/setup.sh снова."

log; log "== План установки =="
"$REPO_ROOT/scripts/install.sh" --profile "$PROFILE" --dry-run --skip-preflight
if [ "$ALLOW_DOCKER_RECOVERY" -eq 1 ]; then
  warn "При нехватке места разрешена одна попытка перезапуска Docker и containerd. Работа контейнеров может временно прерваться."
fi
ask_yn "Применить установку по плану выше? [y/N] " N || { info "Отменено. Повторный запуск безопасен."; exit 0; }
# Признак незавершённой установки: корневой install.sh не считает её готовой, пока не пройдены ВСЕ проверки и не создан администратор.
if [ "$AUTO" -eq 1 ]; then mkdir -p "$DATA_ROOT/state"; : > "$DATA_ROOT/state/install-pending"; rm -f "$DATA_ROOT/state/install-complete"; fi
install_args=(--profile "$PROFILE" --env "$ENV" --skip-admin)
[ "$SKIP_MODELS" -ne 1 ] || install_args+=(--skip-models)
[ "$ALLOW_DOCKER_RECOVERY" -ne 1 ] || install_args+=(--allow-docker-recovery)
"$REPO_ROOT/scripts/install.sh" "${install_args[@]}"

SMOKE_LOG="$(mktemp)"; trap 'rm -f "$SMOKE_LOG"' EXIT
"$REPO_ROOT/scripts/smoke-test.sh" --env "$ENV" 2>&1 | tee "$SMOKE_LOG"; SMRC=${PIPESTATUS[0]}
if [ "$AUTO" -ne 1 ]; then
  [ "$SMRC" -eq 0 ] || warn "Smoke-test не пройден: scripts/status.sh, scripts/logs.sh"
  ok "Сервисы запущены."
  "$REPO_ROOT/scripts/bootstrap-admin.sh" --env "$ENV" || warn "Локальный администратор не создан автоматически. Выполните: ./scripts/bootstrap-admin.sh"
  exit 0
fi

# ---- полностью автоматическая установка: «готово» объявляется только после полной проверки
if [ "$SMRC" -ne 0 ] && [ "$SMRC" -ne 3 ]; then
  fail "УСТАНОВКА НЕ ЗАВЕРШЕНА: итоговая проверка нашла ошибки (таблица выше)."
  warn "Администратор не создан и пароль не показан. Устраните причину (scripts/status.sh, scripts/logs.sh <сервис>) и запустите ту же команду снова: sudo ./install.sh"
  exit 1
fi
repair_verify_record "$([ "$SMRC" -eq 0 ] && echo pass || echo integration)"
smoke_state() { # smoke_state "Имя проверки" … — итоговый статус по таблице smoke-test (OK / WARNING / FAIL / ?)
  local n st="" first=1
  for n in "$@"; do
    l="$(grep -E "^${n} \.+ " "$SMOKE_LOG" | tail -1 | awk '{print $NF}')"
    [ -n "$l" ] || continue
    case "$l" in FAIL) st=FAIL ;; WARNING) [ "$st" = FAIL ] || st=WARNING ;; OK|configured) [ -n "$st" ] || st=OK ;; SKIP) [ -n "$st" ] || st=SKIP ;; esac
  done
  printf '%s' "${st:-?}"
}
if "$REPO_ROOT/scripts/updater.sh" install --env "$ENV" --yes >/dev/null 2>&1; then UPD_NOTE="OK"; else UPD_NOTE="не установлен (ставится позже: sudo ./scripts/updater.sh install --yes)"; fi
BOOT_OK=1
log; log "================================================================"
log "                    УСТАНОВКА ЗАВЕРШЕНА"
log "================================================================"
printf '  %-34s %s\n' "Сервисы (Docker)" "$(smoke_state "Backend" "Frontend")" \
  "База данных" "$(smoke_state "PostgreSQL" "Redis" "Миграции (Alembic)")" \
  "Распознавание речи (ASR)" "$(smoke_state "ASR")" \
  "Звонки (LiveKit)" "$(smoke_state "LiveKit HTTP" "RTC TCP" "RTC UDP")" \
  "Веб-интерфейс" "$(smoke_state "Frontend" "Тестовая комната")" \
  "Помощник обновлений в браузере" "$UPD_NOTE"
[ "$SKIP_MODELS" -eq 1 ] && warn "Модель распознавания речи не скачана (--skip-models): звонки работают, расшифровки не будет, пока не выполнено scripts/models.sh."
log "================================================================"
"$REPO_ROOT/scripts/bootstrap-admin.sh" --env "$ENV" || { BOOT_OK=0; warn "Локальный администратор не создан автоматически. Выполните от root: ./scripts/bootstrap-admin.sh"; }
if [ "$BOOT_OK" -eq 1 ]; then
  rm -f "$DATA_ROOT/state/install-pending"; : > "$DATA_ROOT/state/install-complete"
  log "Дальше всё делается в браузере: LDAP, сертификаты, SMB, почта. На сервер заходить для обычной настройки и обновления больше не нужно."
fi
