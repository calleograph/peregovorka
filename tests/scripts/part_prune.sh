# shellcheck shell=bash
# Уборка образов прежних версий после обновления: остаются текущая и предыдущая, чужое и занятое не трогается.
PR="$TMP/prune"; mkdir -p "$PR/bin" "$PR/repo/deployment" "$PR/data/state"
git -C "$PR/repo" init -q 2>/dev/null; git -C "$PR/repo" config user.email t@t; git -C "$PR/repo" config user.name t
PR_D() { printf "$1%.0s" {1..64}; }          # дайджест из одного повторённого знака
PR_SHA=()
for PR_i in 1 2 3; do
  printf '    image: ${VIDEO_IMAGE:-livekit/egress:v1.%s@sha256:%s}\n    image: ${POSTGRES_IMAGE:-postgres:16@sha256:%s}\n' "$PR_i" "$(PR_D "$PR_i")" "$(PR_D 9)" > "$PR/repo/deployment/compose.yml"
  git -C "$PR/repo" add -A; git -C "$PR/repo" commit -qm "v$PR_i"; PR_SHA+=("$(git -C "$PR/repo" rev-parse HEAD)")
done
cat > "$PR/bin/docker" <<'DOCK'
#!/usr/bin/env bash
case "$*" in
  "image ls --format"*) cat "$PR/tags" ;;
  "image ls --digests"*) cat "$PR/digests" ;;
  "image ls -q --filter dangling=true --filter label=com.docker.compose.project=pg-p") echo deadbeef ;;
  "image rm "*) [ "$3" != "$(cat "$PR/busy" 2>/dev/null)" ] || exit 1; [ $# = 3 ] || exit 9; echo "$3" >> "$PR/removed" ;;
  *) echo "unexpected $*" >> "$PR/removed" ;;
esac
DOCK
chmod +x "$PR/bin/docker"
{ for PR_c in "${PR_SHA[@]}"; do for PR_s in backend asr web; do echo "pg-p-$PR_s ${PR_c:0:12}"; done; done
  echo "pg-p-web prev-${PR_SHA[0]:0:12}"; echo "pg-p-web prev-${PR_SHA[1]:0:12}"
  echo "pg-p-web dev"; echo "pg-p2-web ${PR_SHA[0]:0:12}"; echo "other-web ${PR_SHA[0]:0:12}"
  echo "pg-p-livekit v1.12.0"; echo "pg-p-livekit v1.13.10"; echo "pg-p-livekit v1.14.1"; echo "postgres 16"; } > "$PR/tags"
{ for PR_i in 1 2 3 7; do echo "mirror.gcr.io/livekit/egress sha256:$(PR_D "$PR_i")"; done; echo "postgres sha256:$(PR_D 9)"; } > "$PR/digests"
{ echo "t old=${PR_SHA[0]} new=${PR_SHA[1]} migrations=0 image_tag=x"; echo "t old=${PR_SHA[1]} new=${PR_SHA[2]} migrations=0 image_tag=x"
  echo "t old=${PR_SHA[2]} new=${PR_SHA[2]} migrations=0 image_tag=x"; } > "$PR/data/state/deploy-history.log"
for PR_i in 1 2 3 4 5 6 7 8; do echo "LIVEKIT_IMAGE_TAG=v1.13.10" > "$PR/repo/.env.backup-2026010$PR_i-000000"; done; echo x > "$PR/repo/.env.backup-мой"
echo "env_backup=$PR/repo/.env.backup-20260108-000000" > "$PR/data/state/last-update.state"
export PR UL
prune_run() { # [ИМЯ=ЗНАЧЕНИЕ…]
  : > "$PR/removed"
  env PATH="$PR/bin:$PATH" "$@" bash -c 'source "$UL"
    REPO_ROOT="$PR/repo"; ENV_FILE="$PR/repo/.env"; DATA_ROOT="$PR/data"; COMPOSE_PROJECT_NAME=pg-p; LIVEKIT_IMAGE_TAG=v1.14.1
    TARGET="$1"; OLD12="${1:0:12}"; VIDEO_IMAGE="livekit/egress@sha256:'"$(PR_D 3)"'"; upd_prune_old' _ "${PR_SHA[2]}" > "$PR/out" 2>&1
}
prune_run DRY_RUN=1; t "уборка образов: пробный прогон ничего не удаляет" test ! -s "$PR/removed"
prune_run UPD_DISK_MAINTENANCE=0; t "уборка образов: UPD_DISK_MAINTENANCE=0 её отключает" bash -c '[ ! -s "$PR/removed" ] && [ "$(ls "$PR"/repo/.env.backup-* | wc -l)" = 9 ]'
prune_run
PR_WANT="$(printf '%s\n' "pg-p-backend:${PR_SHA[0]:0:12}" "pg-p-asr:${PR_SHA[0]:0:12}" "pg-p-web:${PR_SHA[0]:0:12}" "pg-p-web:prev-${PR_SHA[0]:0:12}" pg-p-livekit:v1.12.0 "mirror.gcr.io/livekit/egress@sha256:$(PR_D 1)" deadbeef | sort)"
t "уборка образов: удалена только позапрошлая версия, повторное обновление не сбивает предыдущую, чужие образы целы" eq "$(sort "$PR/removed")" "$PR_WANT"
t "уборка образов: в журнале число и версия для отката" grep -q "удалены\?: 7.*${PR_SHA[1]:0:12}" "$PR/out"
t "копии .env: остались 5 последних, посторонний файл цел" eq "$(ls "$PR"/repo/.env.backup-* | sed 's/.*backup-//' | tr '\n' ' ')" "20260104-000000 20260105-000000 20260106-000000 20260107-000000 20260108-000000 мой "
echo "pg-p-web:${PR_SHA[0]:0:12}" > "$PR/busy"; prune_run
t "уборка образов: занятый контейнером образ остаётся, обновление не падает" bash -c 'grep -q "удалены: 6" "$PR/out"'
rm "$PR/data/state/deploy-history.log"; prune_run
t "уборка образов: предыдущая версия неизвестна — ничего не удаляется" test ! -s "$PR/removed"
