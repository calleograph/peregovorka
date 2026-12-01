# shellcheck shell=bash
# Управление диском до Preflight. Вся инфраструктура заменена функциями без доступа к Docker/системным службам.
DK="$TMP/disk"
mkdir -p "$DK"

disk_case() {
  mkdir -p "$DK/$1/data/state"
  printf '%s\n' "$2 $3 $4 $5 $6" > "$DK/$1/fixture"
  : > "$DK/$1/log"
  printf '%s\n' 0 > "$DK/$1/meetings"
}

disk_run() {
  local name="$1" allow="$2" mode="${3:-update}" settings="${4:-1}" dir="$DK/$1"
  (
    DATA_ROOT="$dir/data" COMPOSE_PROJECT_NAME=pgtest POSTGRES_USER=pg POSTGRES_DB=pg UPD_DISK_MAINTENANCE="$settings"
    source "$ROOT/scripts/lib/common.sh"
    local disk_free disk_cache disk_old disk_stuck disk_restart_gb
    load_disk() { read -r disk_free disk_cache disk_old disk_stuck disk_restart_gb < "$dir/fixture"; }
    save_disk() { printf '%s\n' "$disk_free $disk_cache $disk_old $disk_stuck $disk_restart_gb" > "$dir/fixture"; }
    _dr_lock() { return 0; }
    docker_recovery_local() { return 0; }
    docker_recovery_disk_lines() { load_disk; printf 'data|%s|%s|%s\n' "$DATA_ROOT" "$((disk_free * 1073741824))" "$((30 * 1073741824))"; }
    docker_recovery_pressure() { load_disk; [ "$disk_free" -lt 30 ]; }
    docker_recovery_can_help() { load_disk; [ "$disk_stuck" = 1 ] && [ "$disk_free" -lt 30 ]; }
    docker_recovery_docker() {
      shift
      case "$1 $2" in
        'system df') load_disk; echo "Build Cache|${disk_cache}GB" ;;
        'builder prune')
          shift 2
          load_disk
          case "$*" in
            --help) echo --keep-storage ;;
            *until=*) echo 'prune expired' >> "$dir/log"; [ "$disk_stuck" = 0 ] || return 0; disk_free=$((disk_free+disk_old)); disk_cache=$((disk_cache-disk_old)); disk_old=0; save_disk ;;
            *--keep-storage*) echo 'prune keep' >> "$dir/log"; [ "$disk_stuck" = 0 ] || return 0; if [ "$disk_cache" -gt 8 ]; then disk_free=$((disk_free+disk_cache-8)); disk_cache=8; save_disk; fi ;;
            '-f -a') echo 'prune all' >> "$dir/log"; [ "$disk_stuck" = 0 ] || return 0; disk_free=$((disk_free+disk_cache)); disk_cache=0; save_disk ;;
            *) return 1 ;;
          esac ;;
        'ps -q') printf '%064d\n' 1 ;;
        'ps -aq') if [ "$mode" != install ]; then printf '%064d\n' 1; fi ;;
        exec\ *) printf 'psql\n' >> "$dir/log"; cat "$dir/meetings" ;;
        *) echo "unexpected: $*" >> "$dir/log"; return 1 ;;
      esac
    }
    docker_recovery_restart() {
      [ "$6" = 1 ] && docker_recovery_can_help && "$5" || return 1
      echo 'restart once then prune' >> "$dir/log"
      disk_free=$((disk_free+disk_restart_gb))
      save_disk
    }
    upd_prepare_disk "$allow" "$mode"
  ) > "$dir/out" 2>&1
}
export -f disk_case disk_run
export DK ROOT

disk_case enough 40 5 0 0 0
t "диск: места хватает и кэш небольшой — очистка не нужна" bash -c 'disk_run enough 0 && test ! -s "$DK/enough/log"'

disk_case ordinary 12 28 12 0 0
t "диск: штатная очистка достигает порога и ограничена кэшем" bash -c '
  disk_run ordinary 1 && [ "$(cat "$DK/ordinary/log")" = $'"'"'prune expired\nprune keep'"'"' ] && grep -q "32.00" "$DK/ordinary/out"'

disk_case no_consent 27 31 0 1 17
t "диск: без разрешения только три ступени очистки кэша" bash -c '
  disk_run no_consent 0 && [ "$(wc -l < "$DK/no_consent/log")" = 3 ] && ! grep -q restart "$DK/no_consent/log" && grep -q "разового разрешения" "$DK/no_consent/out"'

disk_case recover 27 31 0 1 17
t "диск: после пустой очистки проверяются встречи, исполняется одна попытка и сверяется порог" bash -c '
  disk_run recover 1 && [ "$(grep -c "restart once" "$DK/recover/log")" = 1 ] && grep -q "^psql$" "$DK/recover/log"'

disk_case short 27 31 0 1 1
t "диск: после одной попытки недостаточно места — установка останавливается" bash -c '
  ! disk_run short 1 && [ "$(grep -c "restart once" "$DK/short/log")" = 1 ] && grep -q "не подтверждён" "$DK/short/out"'

disk_case calls 27 31 0 1 17
printf '%s\n' 2 > "$DK/calls/meetings"
t "диск: активная встреча отменяет перезапуск, даже если обход разрешён" bash -c '
  ! disk_run calls 1 && grep -q "^psql$" "$DK/calls/log" && ! grep -q restart "$DK/calls/log"'

disk_case fresh 27 31 0 1 17
t "диск: при чистой установке без контейнеров проекта возможна попытка до появления базы" bash -c '
  disk_run fresh 1 install && grep -q "restart once" "$DK/fresh/log" && ! grep -q psql "$DK/fresh/log"'

disk_case off 27 31 0 1 17
t "диск: UPD_DISK_MAINTENANCE=0 отключает автоматическую очистку и перезапуск" bash -c '
  disk_run off 1 update 0 && test ! -s "$DK/off/log" && grep -q "выключено" "$DK/off/out"'

disk_case dry 27 31 0 1 17
t "диск: просмотр плана пропускает даже разрешённое восстановление" bash -c '
  DRY_RUN=1 disk_run dry 1 && test ! -s "$DK/dry/log"'

t "установка и обновление проверяют возможность восстановления до Preflight" bash -c '
  for file in "$1/scripts/update.sh" "$1/scripts/install.sh"; do
    start=$(grep -n "upd_prepare_disk " "$file" | cut -d: -f1)
    preflight=$(grep -nF "scripts/preflight.sh\" --env" "$file" | cut -d: -f1)
    [ "$start" -lt "$preflight" ] || exit 1
  done' _ "$ROOT"
t "обслуживание диска не удаляет образы, тома или каталоги" bash -c '
  ! grep -nE "system prune|image prune|volume (rm|prune)|(^| )rmi |rm -rf" "$1/scripts/lib/autorepair.sh" "$1/scripts/lib/dockerrecovery.sh" | grep -vE ":[0-9]+:[[:space:]]*#"' _ "$ROOT"
