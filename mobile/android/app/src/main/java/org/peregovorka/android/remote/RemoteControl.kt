package org.peregovorka.android.remote

enum class RcPhase { Asking, Active }

data class RcPeer(val identity: String, val name: String)

/** Для интерфейса: управляю ли я чужим экраном ([target], [phase]), управляет ли кто-то моим ([host]), чьими показами можно управлять ([caps]). */
data class RcState(val target: String? = null, val phase: RcPhase? = null, val host: RcPeer? = null, val caps: Map<String, Boolean> = emptyMap())

enum class RcAnswer { Granted, Denied, Busy, Unavailable, Timeout }

/** Сторона показывающего на этом телефоне: спросить человека, ввести события, прекратить. */
interface RcHostSide {
    /** Идёт показ экрана телефона (весь экран). */
    fun sharing(): Boolean
    /** Спросить человека (уведомление «Разрешить управление?»); ответ — один раз через [answer]. */
    fun ask(name: String, answer: (RcAnswer) -> Unit)
    /** Отменить вопрос или прекратить управление (просящий передумал, ушёл, показ закончился). */
    fun stop()
    fun input(e: RcInput)
}

/**
 * Управление экраном — та же логика, что у страницы встречи (frontend/src/remoteControl.ts): просящий спрашивает «можно ли» (cap?), просит (req),
 * ждёт ответа до [ASK_WAIT_MS]; показывающий спрашивает человека и принимает ввод только от того, кому разрешено.
 * [later] — отложенный вызов (возвращает отмену): в тестах — ручные часы.
 */
class RemoteControl(
    private val send: (String, RcMsg) -> Unit,
    private val onChange: (RcState) -> Unit,
    private val say: (String) -> Unit,
    private val hostSide: RcHostSide?,
    private val later: (Long, () -> Unit) -> () -> Unit,
) {
    companion object { const val ASK_WAIT_MS = 75_000L }

    var state = RcState(); private set
    private var asking: String? = null
    private var askSeq = 0
    private var cancelWait: (() -> Unit)? = null
    private val probed = HashSet<String>()

    /** Вход в новую комнату (или повторный после обрыва): прежние разрешения не переносятся. */
    fun reset() {
        clearWait()
        if (state.host != null || asking != null) hostSide?.stop()
        asking = null; probed.clear()
        set(RcState())
    }

    // ── просящий ───────────────────────────────────────────────────────────
    fun sharers(ids: Collection<String>) {
        val now = ids.toSet()
        val gone = probed.filter { it !in now }
        if (gone.isNotEmpty()) { probed.removeAll(gone.toSet()); set(state.copy(caps = state.caps - gone.toSet())) }
        for (id in now) if (probed.add(id)) send(id, RcMsg.CapAsk)
    }

    fun request(identity: String) {
        if (state.target != null) return
        set(state.copy(target = identity, phase = RcPhase.Asking))
        send(identity, RcMsg.Req)
        cancelWait = later(ASK_WAIT_MS) { if (state.phase == RcPhase.Asking) { endTarget(); say("Нет ответа на запрос управления экраном.") } }
    }

    fun release() {
        val t = state.target ?: return
        send(t, if (state.phase == RcPhase.Asking) RcMsg.Cancel else RcMsg.Stop)
        endTarget()
    }

    fun input(e: RcInput) { val t = state.target; if (state.phase == RcPhase.Active && t != null) send(t, e) }

    fun screenGone(identity: String) { if (state.target == identity) { endTarget(); say("Показ экрана закончился — управление завершено.") } }

    // ── показывающий ───────────────────────────────────────────────────────
    /** Мой показ закончился или я сам забираю управление. */
    fun stopHost() {
        if (asking != null) { asking = null; hostSide?.stop() }
        val h = state.host ?: return
        hostSide?.stop()
        send(h.identity, RcMsg.Stop)
        set(state.copy(host = null))
    }

    fun receive(from: String, name: String, raw: ByteArray) {
        val m = RcProtocol.parse(raw) ?: return
        when {
            m is RcMsg.Ans || (m == RcMsg.Stop && state.target == from) -> fromHost(from, m)
            m is RcMsg.Cap -> if (from in probed) set(state.copy(caps = state.caps + (from to m.ok)))
            m == RcMsg.CapAsk -> send(from, RcMsg.Cap(hostSide?.sharing() == true))
            m == RcMsg.Req -> ask(from, name.ifBlank { from })
            m == RcMsg.Cancel -> if (asking == from) { asking = null; hostSide?.stop() }
            m == RcMsg.Stop -> if (state.host?.identity == from) { hostSide?.stop(); set(state.copy(host = null)) }
            m is RcInput -> if (state.host?.identity == from) hostSide?.input(m)
        }
    }

    fun gone(identity: String) {
        if (state.target == identity) endTarget()
        if (asking == identity) { asking = null; hostSide?.stop() }
        if (state.host?.identity == identity) { hostSide?.stop(); set(state.copy(host = null)) }
    }

    private fun ask(id: String, name: String) {
        val h = hostSide
        if (h == null || !h.sharing()) return send(id, RcMsg.Ans(false, "unsupported"))
        if (asking != null || state.host != null) return send(id, RcMsg.Ans(false, "busy"))
        asking = id
        val seq = ++askSeq
        h.ask(name) { r ->
            if (asking != id || seq != askSeq) { if (r == RcAnswer.Granted) h.stop(); return@ask }   // просящий отменил или ушёл
            asking = null
            if (r == RcAnswer.Granted) { set(state.copy(host = RcPeer(id, name))); send(id, RcMsg.Ans(true)) }
            else send(id, RcMsg.Ans(false, when (r) { RcAnswer.Denied -> "denied"; RcAnswer.Timeout -> "timeout"; RcAnswer.Busy -> "busy"; else -> "unsupported" }))
        }
    }

    private fun fromHost(id: String, m: RcMsg) {
        if (state.target != id) return
        if (m == RcMsg.Stop) { endTarget(); say("Показывающий забрал управление экраном."); return }
        if (m !is RcMsg.Ans || state.phase != RcPhase.Asking) return
        if (m.ok) { clearWait(); set(state.copy(phase = RcPhase.Active)); return }
        endTarget()
        if (m.why == "unsupported") set(state.copy(caps = state.caps + (id to false)))
        say(when (m.why) {
            "denied" -> "Показывающий не разрешил управление экраном."
            "busy" -> "Экраном уже управляет другой участник или ждёт ответа."
            "timeout" -> "Показывающий не ответил на запрос управления."
            else -> "Управление этим экраном недоступно: показывающему нужно приложение Peregovorka (Windows, Linux X11 или Android) и показ всего экрана."
        })
    }

    private fun endTarget() { clearWait(); set(state.copy(target = null, phase = null)) }
    private fun clearWait() { cancelWait?.invoke(); cancelWait = null }
    private fun set(s: RcState) { state = s; onChange(s) }
}
