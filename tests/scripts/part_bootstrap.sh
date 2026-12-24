# shellcheck shell=bash
# Подключается из run.sh: установка одной командой (install.sh, setup.sh --auto), первичный вход (bootstrap-admin.sh) и восстановление доступа
# (admin-reset.sh). Docker подставной; пароли и адреса — вымышленные. Реальный Docker/nginx/сеть не используются.
BB="$TMP/bootstrap"; mkdir -p "$BB/bin"
cat > "$BB/bin/docker" <<'DOCK'
#!/usr/bin/env bash
args="$*"
case "$args" in
  *"app.cli bootstrap-admin"*)
    if [ "${FAKE_EXISTS:-0}" = 1 ]; then printf 'EXISTS=1\nUSERNAME=admin\n'; else printf 'USERNAME=admin\nPASSWORD=Fk3-test-PASS-xyz\n'; fi ;;
  *"app.cli admin-reset"*)
    printf '%s\n' "$args" > "${FAKE_LOG:-/dev/null}"
    printf 'USERNAME=admin\nPASSWORD=Nw9-reset-PASS-abc\nSESSIONS_CLOSED=2\n' ;;
  *"import app"*) exit 0 ;;
  info) exit 0 ;;
  *) exit 0 ;;
esac
DOCK
chmod +x "$BB/bin/docker"
cat > "$BB/test.env" <<'ENV'
COMPOSE_PROJECT_NAME=peregovorka-test
APP_PUBLIC_URL=https://192.0.2.10
DATA_ROOT=/srv/peregovorka-test-data
ENV
bb() { # bb СКРИПТ [арг…] — запуск скрипта проекта с подставным docker и тестовым .env
  local sc="$1"; shift
  env -i PATH="$BB/bin:$PATH" HOME="$TMP" ENV_FILE="$BB/test.env" FAKE_LOG="$BB/log" FAKE_EXISTS="${FAKE_EXISTS:-0}" bash "$ROOT/scripts/$sc" "$@" 2>&1
}

OUT1="$(bb bootstrap-admin.sh)"
t "bootstrap-admin: блок «ПЕРВИЧНЫЙ ВХОД В PEREGOVORKA»" bash -c 'grep -q "ПЕРВИЧНЫЙ ВХОД В PEREGOVORKA" <<<"$1"' _ "$OUT1"
t "bootstrap-admin: показаны URL, логин и первичный пароль" bash -c 'grep -q "https://192.0.2.10" <<<"$1" && grep -q "admin" <<<"$1" && grep -q "Fk3-test-PASS-xyz" <<<"$1"' _ "$OUT1"
t "bootstrap-admin: «ПАРОЛЬ ПОКАЗЫВАЕТСЯ ТОЛЬКО СЕЙЧАС» и инструкция восстановления" bash -c 'grep -q "ПАРОЛЬ ПОКАЗЫВАЕТСЯ ТОЛЬКО СЕЙЧАС" <<<"$1" && grep -q "admin-reset.sh" <<<"$1"' _ "$OUT1"
t "bootstrap-admin: подсказка про мастер настройки и обновление" bash -c 'grep -q "LDAP" <<<"$1" && grep -q "update.sh" <<<"$1"' _ "$OUT1"
t "bootstrap-admin: пароль нигде не записан в файлы" bash -c '! grep -Il "Fk3-test-PASS-xyz" "$1" "$2" "$3" 2>/dev/null | grep -q .' _ "$BB/test.env" "$ROOT/.env.example" "$BB/log"
OUT2="$(FAKE_EXISTS=1 bb bootstrap-admin.sh)"
t "bootstrap-admin: если администратор уже есть — пароль не показывается" bash -c '! grep -q "PASSWORD\|Fk3-" <<<"$1" && grep -q "уже создан" <<<"$1"' _ "$OUT2"

OUT3="$(bb admin-reset.sh --yes --create --username admin)"
t "admin-reset: новый пароль показан в заметном блоке" bash -c 'grep -q "Nw9-reset-PASS-abc" <<<"$1" && grep -q "ВОССТАНОВЛЕН" <<<"$1" && grep -q "ПАРОЛЬ ПОКАЗЫВАЕТСЯ ТОЛЬКО СЕЙЧАС" <<<"$1"' _ "$OUT3"
t "admin-reset: в команду передан исполнитель (для аудита) и --create" bash -c 'grep -q -- "--actor" "$1" && grep -q -- "--create" "$1" && grep -q -- "--username admin" "$1"' _ "$BB/log"
t "admin-reset: без --yes и без согласия ничего не делает" bash -c 'out="$(env -i PATH="$1/bin:$PATH" HOME="$2" ENV_FILE="$1/test.env" bash "$3/scripts/admin-reset.sh" <<<"n" 2>&1)"; ! grep -q "Nw9-reset" <<<"$out" && grep -q "Отменено" <<<"$out"' _ "$BB" "$TMP" "$ROOT"
t "admin-reset: --help печатает справку" bash -c 'bash "$1/scripts/admin-reset.sh" --help | grep -q "ОФИЦИАЛЬНОЕ восстановление"' _ "$ROOT"
t "admin-reset и bootstrap-admin: синтаксис" bash -c 'bash -n "$1/scripts/admin-reset.sh" && bash -n "$1/scripts/bootstrap-admin.sh" && bash -n "$1/scripts/lib/adminlib.sh"' _ "$ROOT"

# ---- корневой install.sh («wget → chmod → sudo ./install.sh»)
t "install.sh: синтаксис и справка" bash -c 'bash -n "$1/install.sh" && bash "$1/install.sh" --help | grep -q "sudo ./install.sh"' _ "$ROOT"
t "install.sh: неизвестный параметр отвергается" bash -c '! bash "$1/install.sh" --no-such-flag >/dev/null 2>&1' _ "$ROOT"
t "install.sh: не содержит паролей и заранее заданных учётных данных" bash -c '! grep -Eiq "password *= *['"'"'\"][^$]|passwd" "$1/install.sh"' _ "$ROOT"

# прерванная установка: первый запуск остановился до .env (нет доступа к репозиторию Docker) — второй продолжает, а не клонирует в непустой каталог
IR="$TMP/inst"; rm -rf "$IR"; mkdir -p "$IR/bin" "$IR/src/scripts/lib"; export IR
printf '#!/usr/bin/env bash\n[ "$1" = -u ] && { echo 0; exit; }; exec /usr/bin/id "$@"\n' > "$IR/bin/id"; chmod +x "$IR/bin/id"
for f in prereq setup; do printf '#!/usr/bin/env bash\n[ -e "%s/net" ] || exit 1\necho "%s-готово"\n' "$IR" "$f" > "$IR/src/scripts/$f.sh"; done; touch "$IR/src/scripts/lib/x.sh"
( cd "$IR/src" && git init -q . && git add -A && git -c user.email=t@example.org -c user.name=t commit -qm x && git tag v0.0.1 ) 2>/dev/null
irun() { env PATH="$IR/bin:$PATH" PEREGOVORKA_REPO="$IR/src" bash "$ROOT/install.sh" --yes --dir "$IR/app" --data "$IR/data" </dev/null 2>&1; }; export -f irun
O1="$(irun)"; R1=$?; touch "$IR/net"; O2="$(irun)"; R2=$?
t "install.sh: повтор после сбоя системных программ (.env ещё нет) продолжает установку" bash -c '[ "$1" -ne 0 ] && grep -q "Повторный запуск безопасен" <<<"$2" && [ "$3" -eq 0 ] && grep -q "Найдена прерванная установка" <<<"$4" && grep -q "setup-готово" <<<"$4"' _ "$R1" "$O1" "$R2" "$O2"
mkdir -p "$IR/data/postgres"; O3="$(irun)"; R3=$?
t "install.sh: база есть, а .env потерян — остановка с советом вернуть .env, а не новые пароли" bash -c '[ "$1" -ne 0 ] && grep -q "Верните .env из резервной копии" <<<"$2" && ! grep -q "setup-готово" <<<"$2"' _ "$R3" "$O3"
rm -rf "$IR/data" "$IR/app/scripts"; O4="$(irun)"; R4=$?
t "install.sh: недокачанный каталог — «не пуст», а не «проверьте доступ к github.com»" bash -c '[ "$1" -ne 0 ] && grep -q "уже существует и не пуст" <<<"$2"' _ "$R4" "$O4"

# ---- setup.sh --auto: .env без вопросов, без LDAP, с самоподписанным сертификатом
AE="$TMP/auto.env"; rm -f "$AE"
t "setup --auto создаёт .env без вопросов" env PATH="$BB/bin:$PATH" bash -c 'cd "$1" && PEREGOVORKA_TEST_NO_ROOT_CHECK=1 ENV_FILE="$2" bash scripts/setup.sh --auto --env-only --host 192.0.2.10 --https-port 8443 --data "$3/auto-data" --skip-models </dev/null' _ "$ROOT" "$AE" "$TMP"
t "auto .env: адрес, профиль и имя" bash -c 'grep -q "^APP_PUBLIC_URL=https://192.0.2.10:8443" "$1" && grep -q "^INSTALL_PROFILE=standalone" "$1" && grep -q "^COMPOSE_PROJECT_NAME=peregovorka" "$1" && grep -q "^NGINX_LISTEN_PORT=8443" "$1"' _ "$AE"
t "auto .env: LDAP не требуется (пусто), заглушек CHANGE_ME нет" bash -c 'source "$1/scripts/lib/envlib.sh"; ! grep -Eq "^LDAP_(URIS|BIND_PASSWORD|BASE_DN)=.+" "$2" && [ -z "$(env_placeholders "$2")" ]' _ "$ROOT" "$AE"
t "auto .env: секреты сгенерированы, права 600" bash -c 'grep -Eq "^POSTGRES_PASSWORD=[0-9a-f]{48}$" "$1" && [ "$(stat -c %a "$1")" = 600 ]' _ "$AE"
t "auto: самоподписанный сертификат HTTPS создан (ключ 600) и прописан в .env" bash -c 'crt="$(sed -n "s/^NGINX_TLS_CERT=//p" "$1")"; key="$(sed -n "s/^NGINX_TLS_KEY=//p" "$1")"; [ -s "$crt" ] && [ -s "$key" ] && [ "$(stat -c %a "$key")" = 600 ] && openssl x509 -in "$crt" -noout -text | grep -q "IP Address:192.0.2.10"' _ "$AE"
t "auto: первичного пароля в .env нет" bash -c '! grep -Eiq "bootstrap|admin_pass|first_pass" "$1"' _ "$AE"
# занятый порт: setup.sh останавливается, не оставляя .env из шаблона — иначе второй запуск принял бы CHANGE_ME и адрес-образец за настройки
BP="$TMP/busyport"; mkdir -p "$BP"
python3 -c 'import socket,sys,time; s=socket.socket(); s.bind(("127.0.0.1",0)); s.listen(); open(sys.argv[1],"w").write(str(s.getsockname()[1])); time.sleep(60)' "$BP/port" & BPID=$!
for _ in $(seq 50); do [ -s "$BP/port" ] && break; sleep 0.1; done
bprun() { env PATH="$BB/bin:$PATH" PEREGOVORKA_TEST_NO_ROOT_CHECK=1 ENV_FILE="$BP/.env" bash "$ROOT/scripts/setup.sh" --auto --env-only --host 192.0.2.10 --https-port "$1" --data "$BP/data" --skip-models </dev/null 2>&1; }
O1="$(bprun "$(cat "$BP/port")")"; R1=$?
t "setup --auto, порт занят: остановка, ни .env, ни черновика не остаётся" bash -c '[ "$1" -ne 0 ] && grep -q "занят другим процессом" <<<"$2" && ! ls "$3"/.env* 2>/dev/null' _ "$R1" "$O1" "$BP"
bprun 28444 >/dev/null
t "setup --auto, второй запуск с другим портом: применены его параметры, заглушек нет" bash -c 'source "$1/scripts/lib/envlib.sh"; grep -q "^APP_PUBLIC_URL=https://192.0.2.10:28444" "$2/.env" && grep -q "^DATA_ROOT=$2/data" "$2/.env" && [ -z "$(env_placeholders "$2/.env")" ] && [ "$(stat -c %a "$2/.env")" = 600 ]' _ "$ROOT" "$BP"
kill "$BPID" 2>/dev/null; wait "$BPID" 2>/dev/null

t "compose: LDAP_* не обязательны (пустые значения допустимы)" bash -c 'grep -q "LDAP_URIS: \${LDAP_URIS:-}" "$1/deployment/compose.yml" && grep -q "LDAP_CA_FILE:-/dev/null" "$1/deployment/compose.yml" && ! grep -q "LDAP_URIS:?" "$1/deployment/compose.yml"' _ "$ROOT"
t "compose: каталоги CA и вложений чата вынесены в постоянные тома" bash -c 'grep -q "/data/ca" "$1/deployment/compose.yml" && grep -q "/data/chat-files" "$1/deployment/compose.yml"' _ "$ROOT"
t "update: новые каталоги данных (CA, вложения чата) создаются до запуска контейнеров" bash -c 'source "$1/scripts/lib/common.sh" 2>/dev/null; DATA_ROOT="$2/updata"; mkdir -p "$DATA_ROOT"; upd_ensure_data_dirs >/dev/null 2>&1; [ -d "$DATA_ROOT/ca" ] && [ -d "$DATA_ROOT/chat-files" ]' _ "$ROOT" "$TMP"
t "compose: фото профилей и оформление сайта (avatars, branding) вынесены в постоянные тома — иначе пропадают при пересоздании контейнера" bash -c 'grep -q "/data/avatars" "$1/deployment/compose.yml" && grep -q "/data/branding" "$1/deployment/compose.yml"' _ "$ROOT"
t "update: каталоги avatars и branding создаются до запуска контейнеров" bash -c 'source "$1/scripts/lib/common.sh" 2>/dev/null; DATA_ROOT="$2/updata2"; mkdir -p "$DATA_ROOT"; upd_ensure_data_dirs >/dev/null 2>&1; [ -d "$DATA_ROOT/avatars" ] && [ -d "$DATA_ROOT/branding" ]' _ "$ROOT" "$TMP"
t "install/repair: каталоги avatars и branding входят в список данных и назначаются сервису" bash -c 'grep -q "ca chat-files avatars branding" "$1/scripts/install.sh" && grep -q "chat-files avatars branding" "$1/scripts/lib/repairlib.sh" && grep -q "/data/avatars /data/branding" "$1/scripts/lib/verifylib.sh"' _ "$ROOT"
