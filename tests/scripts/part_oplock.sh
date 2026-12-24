# shellcheck shell=bash
# Подключается из run.sh после part_update.sh: одна операция над установкой за раз (op_lock), продолжение прерванного обновления помощником,
# возврат базы только пока новой версией никто не пользовался. Docker подставной. Используются: ROOT, TMP, UBIN, t, mkorigin, pushnew
OL="$TMP/oplock"; mkdir -p "$OL/state"; export OL UBIN
ol() { env DATA_ROOT="$OL" bash -c 'source "$1/scripts/lib/common.sh"; '"$1" _ "$ROOT" 2>&1; }; export -f ol     # ol 'КОМАНДЫ' — в отдельном процессе
olbusy() { ol 'op_busy'; }; export -f olbusy
until_free() { for _ in $(seq 40); do olbusy || return 0; sleep 0.1; done; return 1; }; export -f until_free

ol 'op_lock "обновление"; sleep 30' & disown; sleep 1
OUT="$(ol 'op_lock "откат" && echo ВЗЯТА')"
t "блокировка: вторая операция не начинается и названо, что идёт (что, процесс, время) и что делать" bash -c '! grep -q ВЗЯТА <<<"$1" && grep -Eq "Сейчас выполняется другая операция: обновление, процесс [0-9]+, начато .*Дождитесь" <<<"$1"' _ "$OUT"
t "блокировка: вложенный вызов (обновление → откат) проходит" bash -c '[ "$(PEREGOVORKA_OP_LOCKED=1 ol "op_lock откат && echo ВЗЯТА")" = ВЗЯТА ]'
kill -9 "$(sed -n 's/.*процесс \([0-9]*\),.*/\1/p' "$OL/state/operation.lock")"
t "блокировка: снимается сама, если процесс убит (kill -9)" until_free
ol 'op_lock "обновление"; exec bash -c "sleep 4"' & sleep 2
t "блокировка: exec во вторую фазу её сохраняет" olbusy
wait "$!"
ol 'op_lock "обновление"; setsid sleep 20 >/dev/null 2>&1 & echo $! > "$OL/bg"'
t "блокировка: долгоживущий дочерний процесс (фоновый git gc) её не удерживает, следующая команда ждёт не дольше 3 с" bash -c '[ "$(ol "op_lock откат && echo ВЗЯТА")" = ВЗЯТА ]'
kill "$(cat "$OL/bg")" 2>/dev/null
t "блокировка: берётся в update (обе фазы), rollback, restore, rebuild, repair и в действиях помощника" bash -c 'cd "$1/scripts"; [ "$(grep -c "op_lock \"" update.sh)" = 2 ] && [ "$(grep -c "op_lock \"" updater.sh)" = 2 ] && for f in rollback restore rebuild repair; do grep -q "op_lock \"" "$f.sh" || exit 1; done' _ "$ROOT"
