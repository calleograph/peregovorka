# shellcheck shell=bash
# Обслуживание только локального Docker. Учёт mount'ов и объёма хранилищ ничего на хосте не меняет.

_dr_local_socket() { [[ "$1" == "/run/$2" || "$1" == "/var/run/$2" ]]; }
docker_recovery_docker() {
  local seconds="$1"; shift
  timeout -k 3 "$seconds" env -u DOCKER_HOST -u DOCKER_CONTEXT -u BUILDX_BUILDER -u BUILDKIT_HOST \
    docker --host unix:///var/run/docker.sock "$@"
}
_dr_docker() { docker_recovery_docker "$@"; }
_dr_unit() { timeout -k 3 "$@"; }
_dr_ctr() { timeout -k 3 6 ctr --address /run/containerd/containerd.sock "$@"; }
_dr_root() { [ "$EUID" -eq 0 ]; }

_dr_local_context() {
  local context endpoint
  if [ -z "${DOCKER_CONTEXT:-}" ] && [ -n "${DOCKER_HOST:-}" ]; then
    endpoint="$DOCKER_HOST"
  else
    context="${DOCKER_CONTEXT:-$(timeout 5 docker context show 2>/dev/null)}"
    [ -n "$context" ] || return 1
    endpoint="$(timeout 5 docker context inspect --format '{{.Endpoints.docker.Host}}' "$context" 2>/dev/null)" || return 1
  fi
  [[ "$endpoint" == unix://* ]] && _dr_local_socket "${endpoint#unix://}" docker.sock
}

# Динамически ограниченные переменные dr_* принадлежат вызывающему запросу.
_dr_docker_info() {
  dr_docker_root=""; dr_swarm=""
  _dr_local_context || return 1
  # Подключение к одному работающему сокету может запустить остановленный Docker.
  if [ "$(_dr_service_state docker.service)" != active ] && [ "$(_dr_service_state docker.socket)" = active ]; then
    return 1
  fi
  local result security
  result="$(_dr_docker 10 info --format '{{.DockerRootDir}}|{{json .SecurityOptions}}|{{.Swarm.LocalNodeState}}' 2>/dev/null)" || return 1
  IFS='|' read -r dr_docker_root security dr_swarm <<<"$result"
  if [[ "$dr_docker_root" != /* || -z "$security" || "$security" == *rootless* ]]; then
    dr_docker_root=""; dr_swarm=""; return 1
  fi
}

docker_recovery_local() (
  local dr_docker_root dr_swarm
  _dr_docker_info
)

_dr_service_state() {
  local state
  state="$(_dr_unit 5 systemctl is-active "$1" 2>/dev/null)" || true
  case "$state" in active|inactive|failed|activating|deactivating|reloading|maintenance) printf '%s\n' "$state";; *) echo unknown;; esac
}

_dr_unit_args() { # Читаем аргументы процесса именно локальной systemd-службы.
  local pid uid exe
  pid="$(_dr_unit 5 systemctl show -p MainPID --value "$1.service" 2>/dev/null)" || return 1
  [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
  uid="$(awk '/^Uid:/ {print $2}' "/proc/$pid/status" 2>/dev/null)"
  exe="$(readlink "/proc/$pid/exe" 2>/dev/null)"
  [ "$uid" = 0 ] && [ "${exe##*/}" = "$2" ] || return 1
  tr '\0' '\n' < "/proc/$pid/cmdline"
}

_dr_containerd_info() {
  dr_containerd_root=""; dr_containerd_addr=""; dr_containerd_managed=false
  local args option root="" address="" config="" parsed
  local -a config_arg=()
  if args="$(_dr_unit_args containerd containerd)"; then
    dr_containerd_managed=true
    while IFS= read -r option; do
      case "$option" in
        --root) IFS= read -r root || return 1 ;;
        --root=*) root="${option#*=}" ;;
        --address|-a) IFS= read -r address || return 1 ;;
        --address=*|-a=*) address="${option#*=}" ;;
        --config|-c) IFS= read -r config || return 1 ;;
        --config=*|-c=*) config="${option#*=}" ;;
      esac
    done <<< "$args"
  fi
  [ -z "$config" ] || config_arg=(--config "$config")
  parsed="$(timeout 8 containerd "${config_arg[@]}" config dump 2>/dev/null)" || return 1
  [ -n "$root" ] || root="$(awk -F '[\047"]' '/^root[[:space:]]*=/ {print $2; exit}' <<< "$parsed")"
  [ -n "$address" ] || address="$(awk -F '[\047"]' '/^[[:space:]]*\[grpc\][[:space:]]*$/ {in_grpc=1; next} /^[[:space:]]*\[/ {in_grpc=0} in_grpc && /^[[:space:]]*address[[:space:]]*=/ {print $2; exit}' <<< "$parsed")"
  [[ "$root" == /* ]] && dr_containerd_root="$root"
  [[ "$address" == /* ]] && dr_containerd_addr="$address"
  [ -n "$dr_containerd_root" ] && [ -n "$dr_containerd_addr" ]
}

_dr_filesystem() {
  dr_available=""; dr_mount=""; dr_device=""
  local path="$1"
  [[ "$path" == /* ]] || return 0
  while [ ! -e "$path" ] && [ "$path" != / ]; do path="$(dirname -- "$path")"; done
  local row
  row="$(LC_ALL=C timeout 6 df -B1 --output=avail,target -- "$path" 2>/dev/null | sed -n '2p')" || return 0
  [[ "$row" =~ ^[[:space:]]*([0-9]+)[[:space:]]+(.+)$ ]] || return 0
  dr_available="${BASH_REMATCH[1]}"; dr_mount="${BASH_REMATCH[2]}"
  dr_device="$(timeout 6 stat -Lc %d -- "$path" 2>/dev/null)" || dr_device=""
}

_dr_threshold() {
  [[ "$1" =~ ^[0-9]{1,6}$ ]] || return 1
  printf '%s\n' "$((10#$1 * 1073741824))"
}

_dr_size_bytes() { # Docker показывает десятичные единицы; пороги df заданы в GiB.
  LC_ALL=C awk 'match($1,/^[0-9]+([.,][0-9]+)?/) {
    n=substr($1,1,RLENGTH); gsub(/,/,".",n); u=tolower(substr($1,RLENGTH+1))
    if (!u) u=tolower($2)
    if (u=="b") s=1; else if (u=="kb") s=1000; else if (u=="mb") s=1000000
    else if (u=="gb") s=1000000000; else if (u=="tb") s=1000000000000; else next
    v=n*s; if (v<=9007199254740991) printf "%.0f\n",v
  }' <<<"$1"
}

_dr_cache() {
  dr_cache_total=""; dr_cache_reclaimable=""; dr_buildx_total=""; dr_buildx_reclaimable=""
  local report row total reclaimable builder
  if report="$(_dr_docker 20 system df --format '{{.Type}}|{{.Size}}|{{.Reclaimable}}' 2>/dev/null)"; then
    row="$(awk -F'|' '$1=="Build Cache" {print; exit}' <<< "$report")"
    IFS='|' read -r _ total reclaimable <<<"$row"
    dr_cache_total="$(_dr_size_bytes "$total")"
    dr_cache_reclaimable="$(_dr_size_bytes "$reclaimable")"
  fi
  # Кэши разных builder'ов несопоставимы; remote/docker-container не опрашиваем.
  builder="$(_dr_docker 8 buildx inspect default 2>/dev/null)" || return 0
  [ "$(awk '$1=="Driver:" {print $2; exit}' <<<"$builder")" = docker ] || return 0
  report="$(_dr_docker 15 buildx du --builder default 2>/dev/null)" || return 0
  total="$(sed -n 's/^Total:[[:space:]]*//p' <<<"$report")"
  reclaimable="$(sed -n 's/^Reclaimable:[[:space:]]*//p' <<<"$report")"
  dr_buildx_total="$(_dr_size_bytes "$total")"
  dr_buildx_reclaimable="$(_dr_size_bytes "$reclaimable")"
}

_dr_mount_count() {
  local mounts
  mounts="$(timeout 6 findmnt -krno TARGET 2>/dev/null)" || return 1
  awk -v prefix="${dr_containerd_root%/}/tmpmounts/" '
    /\/(containerd-mount[^\/]*|containerd\/tmpmounts\/[^\/]+)(\/|$)/ || index($0,prefix)==1 {n++}
    END {print n+0}' <<<"$mounts"
}

_dr_inventory() {
  local project="$1" ids report id owner state policy health oneoff seen=0 count=0 template
  local -a inspect_ids=()
  dr_other=""; dr_service_issue=""; dr_running=(); dr_healthy=(); dr_owned=()
  [[ "$project" =~ ^[a-z][a-z0-9_-]{2,40}$ ]] || return 1
  ids="$(_dr_docker 12 ps -aq --no-trunc 2>/dev/null)" || return 1
  if [ -z "$ids" ]; then dr_other=0; return 0; fi
  mapfile -t inspect_ids <<<"$ids"
  for id in "${inspect_ids[@]}"; do [[ "$id" =~ ^[a-f0-9]{64}$ ]] || return 1; done
  template='{{.Id}}|{{with index .Config "Labels"}}{{if eq (index . "com.docker.compose.project") "'"$project"'"}}own{{else}}foreign{{end}}{{else}}foreign{{end}}|{{.State.Status}}|{{.HostConfig.RestartPolicy.Name}}|{{with index .State "Health"}}{{.Status}}{{end}}|{{with index .Config "Labels"}}{{if eq (index . "com.docker.compose.oneoff") "True" "true"}}true{{end}}{{end}}'
  report="$(_dr_docker 18 inspect --type container --format "$template" "${inspect_ids[@]}" 2>/dev/null)" || return 1
  while IFS='|' read -r id owner state policy health oneoff; do
    [[ "$id" =~ ^[a-f0-9]{64}$ && -n "$state" ]] || return 1
    seen=$((seen + 1))
    if [ "$owner" != own ]; then
      count=$((count + 1))
      continue
    fi
    dr_owned+=("$id")
    case "$state" in
      running)
        if [ "$oneoff" = true ]; then dr_service_issue="В проекте выполняется отдельная задача Compose."; fi
        dr_running+=("$id")
        [ "$health" != healthy ] || dr_healthy+=("$id")
        ;;
      created|exited) [ "$policy" != always ] || dr_service_issue="Остановленный контейнер проекта настроен на автоматический запуск при перезапуске Docker." ;;
      *) dr_service_issue="Один из контейнеров проекта в переходном состоянии (пауза, перезапуск или остановка)." ;;
    esac
  done <<<"$report"
  [ "$seen" -eq "${#inspect_ids[@]}" ] || return 1
  dr_other="$count"
}

_dr_containerd_only_own() {
  local namespaces ns tasks containers id known own moby_tasks=""
  namespaces="$(_dr_ctr namespaces ls -q 2>/dev/null)" || return 1
  [ -n "$namespaces" ] || { [ "${#dr_running[@]}" -eq 0 ]; return; }
  while IFS= read -r ns; do
    case "$ns" in moby|default|plugins.moby) ;; *) return 1 ;; esac
    tasks="$(_dr_ctr --namespace "$ns" tasks ls -q 2>/dev/null)" || return 1
    containers="$(_dr_ctr --namespace "$ns" containers ls -q 2>/dev/null)" || return 1
    if [ "$ns" != moby ]; then
      [ -z "$tasks" ] && [ -z "$containers" ] || return 1
      continue
    fi
    moby_tasks="$tasks"
    while IFS= read -r id; do
      [ -n "$id" ] || continue
      known=false
      for own in "${dr_owned[@]}"; do [ "$id" != "$own" ] || known=true; done
      [ "$known" = true ] || return 1
    done <<<"$tasks"$'\n'"$containers"
  done <<<"$namespaces"
  for own in "${dr_running[@]}"; do grep -qxF "$own" <<<"$moby_tasks" || return 1; done
}

_dr_restart_reason() {
  local project="$1" args listen
  if ! _dr_root; then echo "Помощнику нужны права root для управления системными службами."; return; fi
  if [ -z "$dr_docker_root" ]; then echo "Не удалось подтвердить, что Docker отвечает через локальный системный сокет."; return; fi
  if [ "$dr_swarm" != inactive ]; then echo "Docker Swarm активен или его состояние неизвестно."; return; fi
  if [ -z "$dr_other" ]; then echo "Не удалось проверить принадлежность контейнеров."; return; fi
  if [ "$dr_other" -gt 0 ]; then echo "На сервере обнаружены контейнеры вне проекта $project."; return; fi
  if [ -n "$dr_service_issue" ]; then echo "$dr_service_issue"; return; fi
  if [ "$(_dr_service_state docker.service)" != active ] || [ "$(_dr_service_state docker.socket)" != active ] ||
     [ "$(_dr_service_state containerd.service)" != active ] || [ "$dr_containerd_managed" != true ] ||
     ! _dr_local_socket "$dr_containerd_addr" containerd/containerd.sock; then
    echo "Не удалось подтвердить стандартные локальные службы Docker и containerd."; return
  fi
  listen="$(_dr_unit 5 systemctl show -p Listen --value docker.socket 2>/dev/null)" || listen=""
  case "$listen" in '/run/docker.sock (Stream)'|'/var/run/docker.sock (Stream)') ;; *)
    echo "Не удалось подтвердить, что системный docker.socket обслуживает локальный Docker."; return ;;
  esac
  args="$(_dr_unit_args docker dockerd)" || { echo "Не удалось определить процесс системной службы Docker."; return; }
  if ! awk '
    $0=="-H" || $0=="--host" {getline; if ($0=="fd://") fd=1}
    $0=="-H=fd://" || $0=="--host=fd://" || $0=="-Hfd://" {fd=1}
    $0=="--containerd" {getline; if ($0 ~ /^\/(var\/)?run\/containerd\/containerd.sock$/) cd=1}
    $0 ~ /^--containerd=\/(var\/)?run\/containerd\/containerd.sock$/ {cd=1}
    END {exit !(fd && cd)}' <<<"$args"; then
    echo "Системная служба Docker не использует штатный сокет и службу containerd."; return
  fi
  if ! _dr_containerd_only_own; then echo "В containerd обнаружены чужие задачи, внешние пространства имён или не удалось проверить их состояние."; fi
}

_dr_quote() { printf '"%s"' "$(printf '%s' "$1" | LC_ALL=C tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"; }
_dr_path_json() { if [ -n "$1" ]; then _dr_quote "$1"; else printf null; fi; }

_dr_fs_json() {
  local dr_available dr_mount dr_device
  _dr_filesystem "$2"
  printf '{"id":"%s","path":%s,"available_bytes":%s,"required_bytes":%s,"mount":%s}' \
    "$1" "$(_dr_path_json "$2")" "${dr_available:-null}" "$3" "$(_dr_path_json "$dr_mount")"
}

docker_recovery_json() (
  local project="$1" root="$2" data_need docker_need dr_docker_root dr_swarm dr_containerd_root dr_containerd_addr dr_containerd_managed
  local dr_cache_total="" dr_cache_reclaimable="" dr_buildx_total="" dr_buildx_reclaimable="" dr_other="" dr_service_issue
  local mounts used reason available=false cleanup=false
  local -a dr_running=() dr_healthy=() dr_owned=()
  data_need="$(_dr_threshold "$3")" || return 1
  docker_need="$(_dr_threshold "${4:-${UPD_MIN_FREE_GB:-15}}")" || return 1
  if _dr_docker_info; then
    available=true
    if _dr_root; then cleanup=true; fi
    _dr_cache; _dr_inventory "$project" || true
  fi
  _dr_containerd_info || true
  used=""
  if [ -n "$dr_containerd_root" ] && [ -d "$dr_containerd_root" ]; then
    used="$(timeout 10 du -sx -B1 -- "$dr_containerd_root" 2>/dev/null)" || used=""
    used="${used%%[[:space:]]*}"
    [[ "$used" =~ ^[0-9]+$ ]] || used=""
  fi
  mounts="$(_dr_mount_count)" || mounts=""
  reason="$(_dr_restart_reason "$project")"
  printf '{"checked_at":%s,"docker_state":"%s","containerd_state":"%s","docker_available":%s,"filesystems":[%s,%s,%s],"containerd_bytes":%s,"build_cache":{"docker_total_bytes":%s,"docker_reclaimable_bytes":%s,"buildx_total_bytes":%s,"buildx_reclaimable_bytes":%s},"mount_candidates":%s,"other_containers_count":%s,"restart_blocked_reason":%s,"cache_cleanup_available":%s}\n' \
    "$(date +%s)" "$(_dr_service_state docker.service)" "$(_dr_service_state containerd.service)" "$available" \
    "$(_dr_fs_json data "$root" "$data_need")" "$(_dr_fs_json docker "$dr_docker_root" "$docker_need")" \
    "$(_dr_fs_json containerd "$dr_containerd_root" "$docker_need")" "${used:-null}" \
    "${dr_cache_total:-null}" "${dr_cache_reclaimable:-null}" "${dr_buildx_total:-null}" "${dr_buildx_reclaimable:-null}" \
    "${mounts:-null}" "${dr_other:-null}" "$(_dr_quote "$reason")" "$cleanup"
)

# 0 — измерен дефицит, 1 — достаточно, 2 — хотя бы один обязательный замер недоступен.
# При флаге related учитываем только диск, на котором находится Docker/containerd.
_dr_pressure() {
  local root="$1" data_need="$2" docker_need="$3" related="${4:-false}"
  local dr_available dr_mount dr_device docker_fs containerd_fs unknown=false
  _dr_filesystem "$dr_docker_root"; docker_fs="${dr_device:-$dr_mount}"
  if [ -z "$dr_available" ]; then unknown=true; elif [ "$dr_available" -lt "$docker_need" ]; then return 0; fi
  _dr_filesystem "$dr_containerd_root"; containerd_fs="${dr_device:-$dr_mount}"
  if [ -z "$dr_available" ]; then unknown=true; elif [ "$dr_available" -lt "$docker_need" ]; then return 0; fi
  _dr_filesystem "$root"
  if [ -z "$dr_available" ]; then
    unknown=true
  elif [ "$dr_available" -lt "$data_need" ] &&
       { [ "$related" = false ] || [ "${dr_device:-$dr_mount}" = "$docker_fs" ] || [ "${dr_device:-$dr_mount}" = "$containerd_fs" ]; }; then
    return 0
  fi
  if [ "$unknown" = true ]; then return 2; else return 1; fi
}

docker_recovery_pressure() (
  local dr_docker_root dr_swarm dr_containerd_root dr_containerd_addr dr_containerd_managed data_need docker_need
  data_need="$(_dr_threshold "$2")" && docker_need="$(_dr_threshold "${3:-${UPD_MIN_FREE_GB:-15}}")" || return 2
  _dr_docker_info || true
  _dr_containerd_info || true
  _dr_pressure "$1" "$data_need" "$docker_need" "${4:-false}"
)

docker_recovery_disk_lines() (
  local root="$1" dr_docker_root dr_swarm dr_containerd_root dr_containerd_addr dr_containerd_managed
  local kind path need data_need docker_need dr_available dr_mount dr_device
  data_need="$(_dr_threshold "$2")" && docker_need="$(_dr_threshold "${3:-${UPD_MIN_FREE_GB:-15}}")" || return 1
  _dr_docker_info || true
  _dr_containerd_info || true
  for kind in data docker containerd; do
    case "$kind" in
      data) path="$root"; need="$data_need" ;;
      docker) path="$dr_docker_root"; need="$docker_need" ;;
      containerd) path="$dr_containerd_root"; need="$docker_need" ;;
    esac
    _dr_filesystem "$path"
    printf '%s|%s|%s|%s\n' "$kind" "$path" "$dr_available" "$need"
  done
)

docker_recovery_can_help() (
  local dr_docker_root dr_swarm dr_containerd_root dr_containerd_addr dr_containerd_managed data_need docker_need mounts
  local dr_cache_total dr_cache_reclaimable dr_buildx_total dr_buildx_reclaimable
  data_need="$(_dr_threshold "$2")" && docker_need="$(_dr_threshold "${3:-${UPD_MIN_FREE_GB:-15}}")" || return 1
  _dr_docker_info && _dr_containerd_info && _dr_pressure "$1" "$data_need" "$docker_need" true || return 1
  _dr_cache
  mounts="$(_dr_mount_count)" || mounts=""
  { [ "$dr_cache_reclaimable" = 0 ] && [ "${dr_buildx_reclaimable:-0}" -gt 0 ]; } ||
    { [ "${mounts:-0}" -gt 0 ] && { [ "${dr_cache_total:-0}" -gt 0 ] || [ "${dr_buildx_total:-0}" -gt 0 ]; }; }
)

_dr_lock() {
  local dir=/run/peregovorka-docker-maintenance
  if [ ! -d "$dir" ]; then mkdir -m 700 -- "$dir" 2>/dev/null || true; fi
  [ ! -L "$dir" ] && [ "$(stat -c '%u:%a' -- "$dir" 2>/dev/null)" = 0:700 ] &&
    [ ! -L "$dir/lock" ] && exec {dr_lock_fd}>>"$dir/lock" && flock -n "$dr_lock_fd"
}

_dr_report_space() {
  local data="$1" label path dr_available dr_mount dr_device
  for label in "Данные проекта" Docker containerd; do
    case "$label" in Docker) path="$dr_docker_root";; containerd) path="$dr_containerd_root";; *) path="$data";; esac
    _dr_filesystem "$path"
    if [ -n "$dr_available" ]; then printf '%s (%s): свободно %s ГиБ\n' "$label" "$dr_mount" "$(LC_ALL=C awk -v b="$dr_available" 'BEGIN {printf "%.2f", b/1073741824}')"
    else printf '%s: свободное место не определено.\n' "$label"; fi
  done
}

# Открытый запрос использует собственную shell-блокировку. Вызывающий код выдаёт разрешение.
docker_recovery_prune() (
  local dr_lock_fd dr_docker_root dr_swarm dr_containerd_root dr_containerd_addr dr_containerd_managed rc=0
  _dr_root && [ "${DRY_RUN:-0}" != 1 ] && _dr_local_context || { echo "Очистка доступна только для локального системного Docker через помощник." >&2; return 1; }
  _dr_lock || { echo "Обслуживание Docker уже выполняется или недоступна блокировка." >&2; return 1; }
  _dr_docker_info || { echo "Локальный Docker не отвечает." >&2; return 1; }
  _dr_containerd_info || true
  _dr_report_space "$2"
  _dr_docker 1800 builder prune -a -f || rc=$?
  _dr_report_space "$2"
  return "$rc"
)

_dr_container_states() {
  _dr_docker 15 inspect --type container --format '{{.Id}}|{{.State.Status}}|{{with index .State "Health"}}{{.Status}}{{end}}' "${dr_running[@]}" 2>/dev/null
}

_dr_restore() {
  local rc=0 id state health deadline report ready seen
  local -a stopped=()
  _dr_unit 85 systemctl start containerd.service docker.socket docker.service || rc=1
  deadline=$((SECONDS + 60))
  until _dr_docker 5 info --format '{{.ServerVersion}}' >/dev/null 2>&1; do
    [ "$SECONDS" -lt "$deadline" ] || { echo "Docker не вышел на связь после запуска." >&2; return 1; }
    sleep 2
  done
  [ "${#dr_running[@]}" -ne 0 ] || return "$rc"
  report="$(_dr_container_states)" || rc=1
  while IFS='|' read -r id state _; do
    [[ "$id" =~ ^[a-f0-9]{64}$ ]] || { rc=1; continue; }
    case "$state" in exited|created) stopped+=("$id");; running|restarting) ;; *) rc=1;; esac
  done <<<"$report"
  if [ "${#stopped[@]}" -gt 0 ]; then
    _dr_docker 90 start "${stopped[@]}" || rc=1
  fi
  deadline=$((SECONDS + 120))
  while :; do
    ready=true; seen=0
    report="$(_dr_container_states)" || ready=false
    while IFS='|' read -r id state health; do
      seen=$((seen + 1))
      [ "$state" = running ] || ready=false
      case " ${dr_healthy[*]} " in *" $id "*) [ "$health" = healthy ] || ready=false;; esac
    done <<<"$report"
    [ "$ready" != true ] || [ "$seen" -ne "${#dr_running[@]}" ] || return "$rc"
    [ "$SECONDS" -lt "$deadline" ] || { echo "Не все ранее работающие контейнеры восстановились; проверьте docker ps и журнал служб." >&2; return 1; }
    sleep 3
  done
}

docker_recovery_restart() (
  local project="$1" root="$2" guard="${5:-}" reason snapshot
  local dr_lock_fd dr_docker_root dr_swarm dr_containerd_root dr_containerd_addr dr_containerd_managed dr_other dr_service_issue
  local -a dr_running=() dr_healthy=() dr_owned=()
  _dr_root && [ "${DRY_RUN:-0}" != 1 ] && [ -n "$guard" ] && declare -F "$guard" >/dev/null ||
    { echo "Для перезапуска нужны системные права и проверка активных встреч." >&2; return 1; }
  _dr_lock || { echo "Обслуживание Docker уже выполняется или недоступна блокировка." >&2; return 1; }
  if [ "${6:-0}" = 1 ] && ! docker_recovery_can_help "$root" "$3" "${4:-${UPD_MIN_FREE_GB:-15}}"; then
    echo "При повторной проверке под блокировкой признаки сбоя учёта кэша и нехватка места не подтвердились одновременно." >&2
    return 3
  fi
  _dr_docker_info || true
  _dr_containerd_info || true
  _dr_report_space "$root"
  _dr_inventory "$project" || true
  reason="$(_dr_restart_reason "$project")"
  [ -z "$reason" ] || { echo "$reason" >&2; return 1; }
  snapshot="${dr_owned[*]}|${dr_running[*]}"
  if ! _dr_inventory "$project" || [ "$dr_other" -ne 0 ] || [ -n "$dr_service_issue" ] ||
     [ "${dr_owned[*]}|${dr_running[*]}" != "$snapshot" ]; then
    echo "Состав контейнеров изменился во время проверки. Перезапуск отменён." >&2
    return 1
  fi
  "$guard" || { echo "Есть активные встречи или их состояние неизвестно. Перезапуск отменён." >&2; return 1; }
  trap 'rc=$?; _dr_restore || rc=1; exit "$rc"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  echo "Останавливаю Docker и сокет перед перезапуском containerd."
  _dr_unit 95 systemctl stop docker.socket docker.service || return 1
  [ "$(_dr_service_state docker.service)" = inactive ] && [ "$(_dr_service_state docker.socket)" = inactive ] ||
    { echo "Docker или его сокет не остановились; containerd оставлен работающим." >&2; return 1; }
  _dr_unit 95 systemctl restart containerd.service || return 1
  if ! _dr_restore; then trap - EXIT INT TERM; return 1; fi
  trap - EXIT INT TERM
  local rc=0
  _dr_docker 1800 builder prune -a -f || rc=$?
  _dr_report_space "$root"
  return "$rc"
)
