#!/usr/bin/env bash
# readdress.sh — сделать основным новый адрес сервера (смена домена): .env, веб-сервер этого экземпляра, backend.
#   sudo scripts/readdress.sh https://новое-имя[:порт] [--env FILE] [--yes]
# Вход и звонки по новому имени работают и без этого: сервер принимает по HTTPS любое имя, которое ведёт на него. Команда нужна, чтобы
# ссылки в письмах, приглашениях и настройках приложения вели на новый адрес, а веб-сервер установщика отвечал на новое имя.
# Меняет APP_PUBLIC_URL, LIVEKIT_PUBLIC_URL (если LiveKit был на том же адресе) и NGINX_SERVER_NAME; прежний адрес остаётся в ALLOWED_ORIGINS.
# Копия .env — рядом (.env.before-readdress-ДАТА). Сертификат для нового имени задаёт администратор (NGINX_TLS_CERT/KEY): команда проверяет,
# подходит ли он, и предупреждает. Смена IP-адреса этой команды не требует: адреса для звонков помощник обновлений пересчитывает сам.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
source "$REPO_ROOT/scripts/lib/updatelib.sh"

URL=""; YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --env) ENV_FILE="$2"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "Неизвестный аргумент: $1" ;;
    *) URL="$1"; shift ;;
  esac
done
[[ "$URL" =~ ^https://([A-Za-z0-9.-]+)(:([0-9]{1,5}))?/?$ ]] || die "Укажите новый адрес вида https://имя или https://имя:порт (только HTTPS, без пути)"
HOST="${BASH_REMATCH[1],,}"; PORT="${BASH_REMATCH[3]}"
[ "$PORT" = 443 ] && PORT=""
NEW="https://$HOST${PORT:+:$PORT}"
[ -r "$ENV_FILE" ] || die "Не найден файл настроек: $ENV_FILE (укажите --env)"
[ "$(id -u)" -eq 0 ] || [ -w "$ENV_FILE" ] || die "Нужны права на запись в $ENV_FILE: sudo scripts/readdress.sh $URL"
sanitize_project_env; load_env "$ENV_FILE"; validate_project_name

OLD="${APP_PUBLIC_URL%/}"
[ "$OLD" != "$NEW" ] || { ok "Основной адрес уже $NEW — ничего не изменено"; exit 0; }
netloc() { local r="${1#*://}"; echo "${r%%/*}"; }
LK="${LIVEKIT_PUBLIC_URL:-}"; NEW_LK="$LK"
if [ -n "$LK" ] && [ "$(netloc "$LK")" = "$(netloc "$OLD")" ]; then
  rest="${LK#*://}"; path=""; [[ "$rest" == */* ]] && path="/${rest#*/}"
  NEW_LK="wss://${NEW#https://}$path"
fi
AO="${ALLOWED_ORIGINS:-}"
case ",${AO// /}," in *",$OLD,"*) ;; *) AO="${AO:+$AO,}$OLD" ;; esac

info "Основной адрес: $OLD → $NEW"
[ "$NEW_LK" = "$LK" ] || info "Адрес сервера звонков: $LK → $NEW_LK"
[ -n "${NGINX_SERVER_NAME:-}" ] && info "Имя веб-сервера: ${NGINX_SERVER_NAME} → $HOST"
info "Прежний адрес остаётся разрешённым (ALLOWED_ORIGINS): старые ссылки и закладки работают, пока его имя ведёт на этот сервер"
if [ -n "${NGINX_TLS_CERT:-}" ] && [ -r "$NGINX_TLS_CERT" ] && command -v openssl >/dev/null 2>&1; then
  if openssl x509 -in "$NGINX_TLS_CERT" -noout -checkhost "$HOST" 2>/dev/null | grep -q "does match"; then ok "Сертификат $NGINX_TLS_CERT подходит для $HOST"
  else warn "Сертификат $NGINX_TLS_CERT не выдан на $HOST: браузеры не откроют новый адрес. Получите сертификат на новое имя и укажите его в NGINX_TLS_CERT/NGINX_TLS_KEY"; fi
fi
if [ "$YES" -ne 1 ]; then
  read -r -p "Применить? Backend перезапустится, идущие звонки переподключатся сами [y/N] " a || die "Ввод завершён"
  [[ "$a" =~ ^[Yy]$ ]] || { info "Отменено, ничего не изменено"; exit 0; }
fi

backup="$ENV_FILE.before-readdress-$(date +%Y%m%d-%H%M%S)"
cp -p "$ENV_FILE" "$backup" || die "Не удалось сделать копию $ENV_FILE"
upd_env_set_key "$ENV_FILE" APP_PUBLIC_URL "$NEW" && upd_env_set_key "$ENV_FILE" ALLOWED_ORIGINS "$AO" \
  && { [ "$NEW_LK" = "$LK" ] || upd_env_set_key "$ENV_FILE" LIVEKIT_PUBLIC_URL "$NEW_LK"; } \
  && { [ -z "${NGINX_SERVER_NAME:-}" ] || upd_env_set_key "$ENV_FILE" NGINX_SERVER_NAME "$HOST"; } \
  || { cp -p "$backup" "$ENV_FILE"; die "Не удалось записать $ENV_FILE — возвращён прежний"; }
ok "Записано в $ENV_FILE (копия прежнего: $backup)"

unset APP_PUBLIC_URL LIVEKIT_PUBLIC_URL ALLOWED_ORIGINS NGINX_SERVER_NAME
sanitize_project_env; load_env "$ENV_FILE"
upd_nginx_migrate
resolve_image_tag 2>/dev/null || true
dc up -d --no-build backend || die "Backend не перезапущен (журнал: scripts/logs.sh backend); прежние настройки — в $backup"
ok "Готово: основной адрес $NEW. Проверка: scripts/smoke-test.sh --env $ENV_FILE"
