# shellcheck shell=bash
# Подключается из run.sh: локальные дополнения compose (deployment/compose.local.yml) — подключаются всегда и переживают обновление.
LC="$TMP/localcompose"; mkdir -p "$LC/scripts/lib" "$LC/deployment" "$LC/bin" "$LC/data"
cp "$ROOT"/scripts/lib/*.sh "$LC/scripts/lib/"; : > "$LC/deployment/compose.yml"
printf 'COMPOSE_PROJECT_NAME=pg-local-test\nDATA_ROOT=%s\n' "$LC/data" > "$LC/env"
# подставной docker: «backend» запущен с файлами из LABEL
printf '#!/bin/sh\ncase "$*" in *" ps -aq backend"*) echo cid1 ;; inspect*) echo "$LABEL" ;; esac\n' > "$LC/bin/docker"; chmod +x "$LC/bin/docker"
lc() { env -i PATH="$LC/bin:$PATH" HOME="$TMP" ENV_FILE="$LC/env" LABEL="${LABEL:-}" bash -c "source \"$LC/scripts/lib/common.sh\"; source \"$LC/scripts/lib/updatelib.sh\"; load_env \"\$ENV_FILE\"; $1" 2>&1; }
export -f lc; export LC TMP

t "local compose: без файла compose_args его не подключает" bash -c '! grep -q compose.local.yml <<<"$1"' _ "$(lc 'compose_args; echo "${COMPOSE_ARGS[*]}"')"
: > "$LC/deployment/compose.local.yml"
t "local compose: файл есть — подключается последним -f" bash -c 'grep -q -- "-f $2/deployment/compose.local.yml" <<<"$1"' _ "$(lc 'compose_args; echo "${COMPOSE_ARGS[*]}"')" "$LC"
t "local compose: службы запущены с теми же файлами — обновление продолжается" bash -c '[ -z "$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.local.yml" lc "upd_local_compose || echo FAIL")" ]' _ "$LC"
rm "$LC/deployment/compose.local.yml"; printf 'services: {}\n' > "$LC/deployment/compose.dmz.yml"
t "local compose: службы запущены с compose.dmz.yml — он сохраняется как compose.local.yml" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml" lc "upd_local_compose && echo DONE")"; grep -q DONE <<<"$out" && cmp -s "$1/deployment/compose.dmz.yml" "$1/deployment/compose.local.yml"' _ "$LC"
rm "$LC/deployment/compose.local.yml"; printf 'services: {}\n' > "$LC/deployment/compose.b.yml"
t "local compose: два неизвестных файла — остановка без изменений" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml,$1/deployment/compose.b.yml" lc "upd_local_compose || echo STOP")"; grep -q STOP <<<"$out" && [ ! -e "$1/deployment/compose.local.yml" ]' _ "$LC"
rm "$LC/deployment/compose.b.yml"
# первая фаза обновления (и прежней версии) уже убрала новый файл в local-changes-*: архив untracked.tar.gz или каталог untracked/
SV="$LC/data/backups/local-changes-1"; mkdir -p "$SV" "$LC/data/state"; tar -C "$LC" -czf "$SV/untracked.tar.gz" deployment/compose.dmz.yml
printf 'local_changes_saved=%s\n' "$SV" > "$LC/data/state/last-update.state"; rm "$LC/deployment/compose.dmz.yml"
t "local compose: файл уже убран в архив сохранённых изменений — восстанавливается оттуда" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml" lc "upd_local_compose && echo DONE")"; grep -q DONE <<<"$out" && grep -q "services: {}" "$1/deployment/compose.local.yml"' _ "$LC"
rm "$LC/deployment/compose.local.yml" "$SV/untracked.tar.gz"; mkdir -p "$SV/untracked/deployment"; printf 'services: {x: 1}\n' > "$SV/untracked/deployment/compose.dmz.yml"
t "local compose: файл перенесён в untracked/ сохранённых изменений — восстанавливается оттуда" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml" lc "upd_local_compose && echo DONE")"; grep -q DONE <<<"$out" && grep -q "x: 1" "$1/deployment/compose.local.yml"' _ "$LC"
rm -r "$LC/deployment/compose.local.yml" "$SV/untracked"
t "local compose: файла нет нигде — остановка, пустой compose.local.yml не создаётся" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml" lc "upd_local_compose || echo STOP")"; grep -q STOP <<<"$out" && [ ! -e "$1/deployment/compose.local.yml" ] && [ ! -e "$1/deployment/compose.local.yml.tmp" ]' _ "$LC"
# прежняя первая фаза убрала и сам compose.local.yml (он ещё не был в .gitignore): возвращается, затем лишний файл — с предупреждением, без остановки
printf 'services: {y: 2}\n' > "$LC/deployment/compose.local.yml"; tar -C "$LC" -czf "$SV/untracked.tar.gz" deployment/compose.local.yml; rm "$LC/deployment/compose.local.yml"
t "local compose: compose.local.yml убран первой фазой — возвращается из сохранённых изменений" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.local.yml" lc "upd_local_compose && echo DONE")"; grep -q DONE <<<"$out" && grep -q "y: 2" "$1/deployment/compose.local.yml"' _ "$LC"
t "local compose: compose.local.yml есть, службы запущены ещё и с другим файлом — продолжение с предупреждением" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml" lc "upd_local_compose && echo DONE")"; grep -q DONE <<<"$out" && grep -q "compose.dmz.yml" <<<"$out" && grep -q "y: 2" "$1/deployment/compose.local.yml"' _ "$LC"
ln -sfn "$LC" "$TMP/lc-link"
t "local compose: те же файлы по пути через символическую ссылку — не лишние" bash -c '[ -z "$(LABEL="$2/deployment/compose.yml,$2/deployment/compose.local.yml" lc "upd_local_compose || echo FAIL")" ]' _ "$LC" "$TMP/lc-link"
rm -f "$LC/deployment/compose.local.yml" "$SV/untracked.tar.gz"
# повтор после остановки: фаза 1 новой копии не делала (local_changes_saved пуст), файл — только в прежней копии
OLDSV="$LC/data/backups/local-changes-0"; mkdir -p "$OLDSV/untracked/deployment"; printf 'services: {z: 3}\n' > "$OLDSV/untracked/deployment/compose.dmz.yml"
printf 'services: {old: 1}\n' > "$OLDSV/untracked/deployment/compose.local.yml"; printf 'local_changes_saved=\n' > "$LC/data/state/last-update.state"
t "local compose: повтор — лишний файл берётся из прежней сохранённой копии, удалённый compose.local.yml из неё не возвращается" bash -c 'out="$(LABEL="$1/deployment/compose.yml,$1/deployment/compose.dmz.yml" lc "upd_local_compose && echo DONE")"; grep -q DONE <<<"$out" && grep -q "z: 3" "$1/deployment/compose.local.yml"' _ "$LC"
rm -rf "$OLDSV"; rm -f "$LC/deployment/compose.local.yml"
t "local compose: файл вне deployment/ не копируется" bash -c 'out="$(LABEL="$1/deployment/compose.yml,/srv/other/compose.x.yml" lc "upd_local_compose || echo STOP")"; grep -q STOP <<<"$out" && [ ! -e "$1/deployment/compose.local.yml" ]' _ "$LC"
t "local compose: .gitignore не пускает compose.local.yml в git" bash -c 'grep -qx "/deployment/compose.local.yml" "$1/.gitignore"' _ "$ROOT"
