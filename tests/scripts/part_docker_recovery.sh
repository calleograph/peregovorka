#!/usr/bin/env bash
# Все команды Docker, containerd и systemd здесь подставные.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$root/scripts/lib/dockerrecovery.sh"
temp="$(mktemp -d)"
trap 'rm -rf -- "$temp"' EXIT

export DOCKER_HOST=unix:///var/run/docker.sock
unset DOCKER_CONTEXT
project=pg-local
running="$(printf 'a%.0s' {1..64})"
fake_stopped_id="$(printf 'b%.0s' {1..64})"
foreign="$(printf 'c%.0s' {1..64})"
mkdir "$temp/data" "$temp/docker" "$temp/containerd"

_dr_root() { :; }
_dr_lock() { [ "$scenario" != locked ]; }
_dr_unit_args() {
  case "$1" in
    docker) printf '%s\n' /usr/bin/dockerd -H fd:// --containerd=/run/containerd/containerd.sock ;;
    containerd) printf '%s\n' /usr/bin/containerd --config /a/containerd.toml ;;
    *) return 1 ;;
  esac
}

timeout() {
  shift
  case "$1" in
    containerd) printf "root = '%s'\n[grpc]\n  address = '/run/containerd/containerd.sock'\n" "$temp/containerd" ;;
    du) printf '42000000000\t%s\n' "$temp/containerd" ;;
    findmnt)
      echo /
      [ "$scenario" = no_mounts ] || printf '%s\n' "$temp/containerd/tmpmounts/leftover"
      ;;
    df)
      local path="${!#}" free=27 mount=/
      case "$scenario:$path" in
        fresh:*|after_prune:*) free=39 ;;
        data_only:"$temp/data"|bind_alias:"$temp/data") mount=/data ;;
        data_only:*) free=60 ;;
      esac
      [ ! -f "$temp/cleaned" ] || free=39
      [ "$scenario" != unknown_disk ] || return 1
      printf 'Avail Mounted on\n  %s %s\n' "$((free*1073741824))" "$mount"
      ;;
    stat)
      if [ "$scenario" = data_only ] && [ "${!#}" = "$temp/data" ]; then echo 2; else echo 1; fi
      ;;
    *) return 97 ;;
  esac
}

_dr_docker() {
  shift
  case "$1 $2" in
    'info --format')
      [ "$scenario" != socket_only ] || { echo unexpected-info >> "$temp/commands"; return 1; }
      [ "$scenario" != offline ] && [ "$(cat "$temp/docker_state")" = active ] || return 1
      if [[ "$3" == *ServerVersion* ]]; then echo 28.0.0
      else printf '%s|["name=seccomp"]|inactive\n' "$temp/docker"; fi ;;
    'system df') echo 'Build Cache|31.12GB|0B (0%)' ;;
    'buildx inspect') printf 'Driver: %s\n' "$([ "$scenario" = remote_builder ] && echo remote || echo docker)" ;;
    'buildx du') printf 'Reclaimable: 31.12GB\nTotal: 31.12GB\n' ;;
    'ps -aq')
      if [ "$scenario" != empty ]; then
        printf '%s\n' "$running" "$fake_stopped_id"
        [ "$scenario" != foreign ] || printf '%s\n' "$foreign"
      fi ;;
    'inspect --type')
      case "$5" in
        *RestartPolicy*)
          printf '%s|own|running|unless-stopped|healthy|\n' "$running"
          printf '%s|own|exited|%s||\n' "$fake_stopped_id" "$([ "$scenario" = own_always ] && echo always || echo unless-stopped)"
          [ "$scenario" != foreign ] || printf '%s|foreign|exited|always||\n' "$foreign"
          ;;
        *Health*)
          [ "$6" = "$running" ] || return 98
          printf '%s|%s|healthy\n' "$running" "$(cat "$temp/container_state")" ;;
        *) return 98 ;;
      esac ;;
    'start '*)
      [ "$2" = "$running" ] && [ "$#" -eq 2 ] || return 99
      printf 'docker start %s\n' "$2" >> "$temp/commands"
      echo running > "$temp/container_state" ;;
    'builder prune')
      [ "$*" = 'builder prune -a -f' ] || return 99
      echo "docker $*" >> "$temp/commands"
      touch "$temp/cleaned" ;;
    *) return 96 ;;
  esac
}

_dr_unit() {
  shift
  [ "$1" = systemctl ] || return 99; shift
  case "$1 $2" in
    'is-active docker.service')
      if [ "$scenario" = socket_only ]; then echo inactive; else cat "$temp/docker_state"; fi ;;
    'is-active docker.socket') cat "$temp/docker_state" ;;
    'is-active containerd.service') echo active ;;
    'show -p') echo '/run/docker.sock (Stream)' ;;
    'stop docker.socket')
      [ "$*" = 'stop docker.socket docker.service' ] || return 99
      echo "systemctl $*" >> "$temp/commands"
      echo inactive > "$temp/docker_state"
      echo exited > "$temp/container_state"
      [ "$scenario" != bad_stop ] ;;
    'restart containerd.service')
      [ "$(cat "$temp/docker_state")" = inactive ] || return 99
      echo "systemctl $*" >> "$temp/commands"
      [ "$scenario" != bad_restart ] ;;
    'start containerd.service')
      [ "$*" = 'start containerd.service docker.socket docker.service' ] || return 99
      echo "systemctl $*" >> "$temp/commands"
      echo active > "$temp/docker_state" ;;
    *) return 95 ;;
  esac
}

_dr_ctr() {
  case "$*" in
    'namespaces ls -q')
      printf 'default\nmoby\n'
      [ "$scenario" != external_space ] || echo foreign-workload ;;
    '--namespace default tasks ls -q')
      [ "$scenario" != uncertain_ctr ] || return 1
      [ "$scenario" != external_tasks ] || printf '%s\n' "$foreign" ;;
    '--namespace moby tasks ls -q')
      [ "$scenario" = empty ] || [ "$scenario" = missing_task ] || printf '%s\n' "$running" ;;
    '--namespace moby containers ls -q')
      [ "$scenario" = empty ] || printf '%s\n' "$running" "$fake_stopped_id" ;;
    '--namespace default containers ls -q') : ;;
    *) return 99 ;;
  esac
}

no_meetings() {
  echo guard >> "$temp/commands"
  [ "$scenario" != meeting ]
}

reset() {
  scenario="$1"
  : > "$temp/commands"
  echo active > "$temp/docker_state"
  echo running > "$temp/container_state"
  rm -f -- "$temp/cleaned"
}

reset normal
docker_recovery_json "$project" "$temp/data" 30 15 > "$temp/report.json"
python3 - "$temp/report.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as f:
    report = json.load(f)
assert report["docker_available"] and report["cache_cleanup_available"]
assert report["containerd_bytes"] == 42_000_000_000
assert report["mount_candidates"] == 1
assert report["build_cache"]["docker_reclaimable_bytes"] == 0
assert report["build_cache"]["buildx_reclaimable_bytes"] == 31_120_000_000
assert [item["id"] for item in report["filesystems"]] == ["data", "docker", "containerd"]
assert report["filesystems"][0]["available_bytes"] == 27 * 2**30
assert report["filesystems"][0]["required_bytes"] == 30 * 2**30
assert report["other_containers_count"] == 0 and not report["restart_blocked_reason"]
PY
[ ! -s "$temp/commands" ]
docker_recovery_can_help "$temp/data" 30 15
docker_recovery_disk_lines "$temp/data" 30 15 | grep -q '^containerd|'

reset offline
docker_recovery_json "$project" "$temp/data" 30 15 | python3 -c 'import json,sys; d=json.load(sys.stdin); assert not d["docker_available"] and d["build_cache"]["docker_total_bytes"] is None and d["filesystems"][1]["available_bytes"] is None; assert d["filesystems"][0]["available_bytes"] > 0'

reset socket_only
docker_recovery_json "$project" "$temp/data" 30 15 | python3 -c 'import json,sys; d=json.load(sys.stdin); assert not d["docker_available"] and d["docker_state"] == "inactive"'
[ ! -s "$temp/commands" ]

reset remote_builder
docker_recovery_json "$project" "$temp/data" 30 15 | python3 -c 'import json,sys; assert json.load(sys.stdin)["build_cache"]["buildx_total_bytes"] is None'

reset data_only
docker_recovery_pressure "$temp/data" 30 15
if docker_recovery_can_help "$temp/data" 30 15; then exit 1; fi

reset bind_alias
docker_recovery_can_help "$temp/data" 30 15

reset unknown_disk
rc=0
docker_recovery_pressure "$temp/data" 30 15 || rc=$?
[ "$rc" -eq 2 ]

reset fresh
rc=0
docker_recovery_restart "$project" "$temp/data" 30 15 no_meetings 1 >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 3 ] && [ ! -s "$temp/commands" ]

for blocked in foreign own_always external_tasks external_space missing_task uncertain_ctr locked; do
  reset "$blocked"
  if docker_recovery_restart "$project" "$temp/data" 30 15 no_meetings >/dev/null 2>&1; then exit 1; fi
  [ ! -s "$temp/commands" ]
done

reset meeting
if docker_recovery_restart "$project" "$temp/data" 30 15 no_meetings >/dev/null 2>&1; then exit 1; fi
[ "$(cat "$temp/commands")" = guard ]

reset normal
if docker_recovery_restart "$project" "$temp/data" 30 15 >/dev/null 2>&1; then exit 1; fi
if DOCKER_HOST=tcp://127.0.0.1:2376 docker_recovery_prune "$project" "$temp/data" 30 15 >/dev/null 2>&1; then exit 1; fi
[ ! -s "$temp/commands" ]

docker_recovery_restart "$project" "$temp/data" 30 15 no_meetings 1 >/dev/null
printf '%s\n' guard 'systemctl stop docker.socket docker.service' 'systemctl restart containerd.service' 'systemctl start containerd.service docker.socket docker.service' "docker start $running" 'docker builder prune -a -f' > "$temp/expected"
cmp "$temp/expected" "$temp/commands"

for failed in bad_stop bad_restart; do
  reset "$failed"
  if docker_recovery_restart "$project" "$temp/data" 30 15 no_meetings >/dev/null 2>&1; then exit 1; fi
  grep -qx 'systemctl start containerd.service docker.socket docker.service' "$temp/commands"
  grep -qxF "docker start $running" "$temp/commands"
  if grep -Fq 'docker builder prune' "$temp/commands"; then exit 1; fi
done

reset foreign
docker_recovery_prune "$project" "$temp/data" 30 15 >/dev/null
[ "$(cat "$temp/commands")" = 'docker builder prune -a -f' ]
printf '%s\n' 'Диагностика, область действия и аварийное восстановление Docker проверены на подставных командах.'
