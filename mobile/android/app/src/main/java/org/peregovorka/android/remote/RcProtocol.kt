package org.peregovorka.android.remote

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/**
 * Управление чужим экраном — тот же протокол, что у страницы встречи (frontend/src/remoteControl.ts): сообщения JSON по каналу данных LiveKit,
 * тема [TOPIC], только адресату. Отправителя подставляет сервер звонков — подделать его нельзя. Всё, что не по протоколу, отбрасывается.
 */
object RcProtocol {
    const val TOPIC = "pg-rc"
    private val TEXT = Regex("^[^\\u0000-\\u001f\\u007f]{1,200}$")
    private val CODE = Regex("^[A-Za-z0-9]{1,24}$")

    fun parse(raw: ByteArray): RcMsg? {
        if (raw.size > 512) return null
        val m = runCatching { Json.parseToJsonElement(raw.decodeToString()).jsonObject }.getOrNull() ?: return null
        fun s(k: String) = (m[k] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
        fun b(k: String) = (m[k] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull
        fun unit(k: String) = (m[k] as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull?.takeIf { it in 0.0..1.0 }
        fun whole(k: String) = (m[k] as? JsonPrimitive)?.takeIf { !it.isString && !it.content.contains('.') }?.intOrNull?.takeIf { kotlin.math.abs(it) <= 2400 }
        return when (s("t")) {
            "req" -> RcMsg.Req
            "cancel" -> RcMsg.Cancel
            "stop" -> RcMsg.Stop
            "cap?" -> RcMsg.CapAsk
            "cap" -> b("ok")?.let { RcMsg.Cap(it) }
            "ans" -> b("ok")?.let { ok -> RcMsg.Ans(ok, s("why")?.takeIf { it in setOf("denied", "busy", "unsupported", "timeout") }) }
            "m" -> { val x = unit("x"); val y = unit("y"); if (x != null && y != null) RcInput.Move(x.toFloat(), y.toFloat()) else null }
            "b" -> {
                val btn = (m["b"] as? JsonPrimitive)?.takeIf { !it.isString }?.intOrNull?.takeIf { it in 0..2 }
                val d = b("d"); val x = unit("x"); val y = unit("y")
                if (btn != null && d != null && x != null && y != null) RcInput.Button(btn, d, x.toFloat(), y.toFloat()) else null
            }
            "w" -> { val dx = whole("dx"); val dy = whole("dy"); if (dx != null && dy != null) RcInput.Wheel(dx, dy) else null }
            "k" -> { val c = s("c"); val d = b("d"); if (c != null && CODE.matches(c) && d != null) RcInput.Key(c, d) else null }
            "t" -> s("s")?.takeIf { TEXT.matches(it) }?.let { RcInput.Text(it) }
            else -> null
        }
    }

    fun encode(m: RcMsg): ByteArray = json(m).toString().encodeToByteArray()

    fun json(m: RcMsg): JsonObject = buildJsonObject {
        when (m) {
            RcMsg.Req -> put("t", "req")
            RcMsg.Cancel -> put("t", "cancel")
            RcMsg.Stop -> put("t", "stop")
            RcMsg.CapAsk -> put("t", "cap?")
            is RcMsg.Cap -> { put("t", "cap"); put("ok", m.ok) }
            is RcMsg.Ans -> { put("t", "ans"); put("ok", m.ok); m.why?.let { put("why", it) } }
            is RcInput.Move -> { put("t", "m"); put("x", r4(m.x)); put("y", r4(m.y)) }
            is RcInput.Button -> { put("t", "b"); put("b", m.b); put("d", m.down); put("x", r4(m.x)); put("y", r4(m.y)) }
            is RcInput.Wheel -> { put("t", "w"); put("dx", m.dx); put("dy", m.dy) }
            is RcInput.Key -> { put("t", "k"); put("c", m.code); put("d", m.down) }
            is RcInput.Text -> { put("t", "t"); put("s", m.s) }
        }
    }

    private fun r4(v: Float): Double = Math.round(v.coerceIn(0f, 1f) * 10000.0) / 10000.0
}

sealed interface RcMsg {
    data object Req : RcMsg
    data object Cancel : RcMsg
    data object Stop : RcMsg
    data object CapAsk : RcMsg
    data class Cap(val ok: Boolean) : RcMsg
    data class Ans(val ok: Boolean, val why: String? = null) : RcMsg
}

/** Ввод: указатель и кнопки в долях кадра (0…1), колесо в единицах Windows (120 — щелчок; dy > 0 — от себя), клавиша по KeyboardEvent.code, готовый текст. */
sealed interface RcInput : RcMsg {
    data class Move(val x: Float, val y: Float) : RcInput
    data class Button(val b: Int, val down: Boolean, val x: Float, val y: Float) : RcInput
    data class Wheel(val dx: Int, val dy: Int) : RcInput
    data class Key(val code: String, val down: Boolean) : RcInput
    data class Text(val s: String) : RcInput
}
