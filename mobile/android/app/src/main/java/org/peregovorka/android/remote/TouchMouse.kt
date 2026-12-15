package org.peregovorka.android.remote

import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt

/**
 * Касания телефона → мышь чужого экрана. Координаты — доли кадра (0…1), время — мс.
 * Касание — щелчок левой; удержание без движения (≥ [LONG_MS]) — щелчок правой; ведение пальцем — нажатая левая кнопка (выделение, перетаскивание);
 * два пальца вверх-вниз или вбок — колесо (полный кадр ≈ 10 щелчков). Движения отправляются не чаще раза в [MOVE_MS].
 */
class TouchMouse(private val emit: (RcInput) -> Unit, private val aspect: Float = 1f) {
    companion object {
        const val LONG_MS = 550L
        const val MOVE_MS = 30L
        /** Сдвиг, после которого касание считается ведением (доля кадра). */
        const val SLOP = 0.02f
        const val WHEEL_PER_FRAME = 1200f
    }
    private enum class Mode { None, Drag, Scroll, Done }
    private var mode = Mode.Done
    private var x0 = 0f; private var y0 = 0f; private var t0 = 0L
    private var lastX = 0f; private var lastY = 0f; private var lastSent = 0L
    private var sx = 0f; private var sy = 0f; private var accX = 0f; private var accY = 0f

    fun down(x: Float, y: Float, t: Long) { mode = Mode.None; x0 = x; y0 = y; t0 = t; lastX = x; lastY = y; lastSent = 0L }

    /** [pointers] — сколько пальцев на экране; [x], [y] — первый палец (или середина между двумя). */
    fun move(x: Float, y: Float, pointers: Int, t: Long) {
        when (mode) {
            Mode.Done -> return
            Mode.None -> when {
                pointers >= 2 -> { mode = Mode.Scroll; sx = x; sy = y; accX = 0f; accY = 0f }
                hypot((x - x0) * aspect, y - y0) > SLOP -> { mode = Mode.Drag; emit(RcInput.Button(0, true, c(x0), c(y0))); send(x, y, t, force = true) }
            }
            Mode.Drag -> send(x, y, t, force = false)
            Mode.Scroll -> {
                accY += (y - sy) * WHEEL_PER_FRAME; accX += -(x - sx) * WHEEL_PER_FRAME; sx = x; sy = y
                val dy = (accY / 40).toInt() * 40; val dx = (accX / 40).toInt() * 40
                if (dy != 0 || dx != 0) { accY -= dy; accX -= dx; emit(RcInput.Wheel(dx.coerceIn(-2400, 2400), dy.coerceIn(-2400, 2400))) }
            }
            else -> {}
        }
        lastX = x; lastY = y
    }

    fun up(t: Long) {
        when (mode) {
            Mode.None -> {
                val b = if (t - t0 >= LONG_MS) 2 else 0
                emit(RcInput.Move(c(x0), c(y0))); emit(RcInput.Button(b, true, c(x0), c(y0))); emit(RcInput.Button(b, false, c(x0), c(y0)))
            }
            Mode.Drag -> { send(lastX, lastY, t, force = true); emit(RcInput.Button(0, false, c(lastX), c(lastY))) }
            else -> {}
        }
        mode = Mode.Done
    }

    /** Жест прерван (например, система забрала касание): нажатую кнопку отпускаем. */
    fun cancel() { if (mode == Mode.Drag) emit(RcInput.Button(0, false, c(lastX), c(lastY))); mode = Mode.Done }

    private fun send(x: Float, y: Float, t: Long, force: Boolean) {
        if (!force && t - lastSent < MOVE_MS) return
        lastSent = t; emit(RcInput.Move(c(x), c(y)))
    }
    private fun c(v: Float) = (v.coerceIn(0f, 1f) * 10000).roundToInt() / 10000f
}

/** Шаг ввода на управляемом телефоне. */
sealed interface GestureAct {
    /** Касание пальцем по точкам (пиксели экрана) за [ms]; одна точка — нажатие (короткое или долгое). */
    data class Stroke(val points: List<Pair<Float, Float>>, val ms: Long) : GestureAct
    /** Системное действие: 1 — «Назад», 2 — «Домой» (AccessibilityService.GLOBAL_ACTION_*). */
    data class Global(val action: Int) : GestureAct
    data class Type(val s: String) : GestureAct
    data object Backspace : GestureAct
    data object Enter : GestureAct
}

/**
 * Мышь и клавиатура просящего → жесты на экране телефона ([w]×[h] пикселей). Щелчок — касание, удержание — долгое нажатие, ведение с нажатой
 * кнопкой — проведение пальцем, правая кнопка — долгое нажатие, колесо — пролистывание. Esc — «Назад», клавиша Windows — «Домой».
 */
class GesturePlan(private var w: Int, private var h: Int, private val now: () -> Long) {
    private var x = w / 2f; private var y = h / 2f
    private var pressed = false
    private var t0 = 0L
    private val points = ArrayList<Pair<Float, Float>>()

    fun resize(nw: Int, nh: Int) { if (nw > 0 && nh > 0) { w = nw; h = nh } }

    fun feed(e: RcInput): List<GestureAct> = when (e) {
        is RcInput.Move -> { at(e.x, e.y); if (pressed) add(); emptyList() }
        is RcInput.Button -> button(e)
        is RcInput.Wheel -> wheel(e)
        is RcInput.Key -> if (!e.down) emptyList() else when (e.code) {
            "Escape" -> listOf(GestureAct.Global(1))
            "MetaLeft", "MetaRight" -> listOf(GestureAct.Global(2))
            "Backspace" -> listOf(GestureAct.Backspace)
            "Enter", "NumpadEnter" -> listOf(GestureAct.Enter)
            else -> emptyList()
        }
        is RcInput.Text -> listOf(GestureAct.Type(e.s))
    }

    private fun button(e: RcInput.Button): List<GestureAct> {
        at(e.x, e.y)
        if (e.b == 2) return if (e.down) emptyList() else listOf(GestureAct.Stroke(listOf(x to y), 650))
        if (e.b != 0) return emptyList()
        if (e.down) { pressed = true; t0 = now(); points.clear(); add(); return emptyList() }
        if (!pressed) return emptyList()
        pressed = false; add()
        val dur = now() - t0
        val first = points.first()
        val moved = points.any { hypot(it.first - first.first, it.second - first.second) > 0.015f * minOf(w, h) }
        return listOf(when {
            !moved && dur < 450 -> GestureAct.Stroke(listOf(first), 60)
            !moved -> GestureAct.Stroke(listOf(first), dur.coerceAtMost(3000))
            else -> GestureAct.Stroke(points.toList(), dur.coerceIn(80, 4000))
        })
    }

    /** Колесо от себя (dy > 0) — содержимое вниз, палец ведётся вниз; щелчок ≈ 15 % высоты экрана. */
    private fun wheel(e: RcInput.Wheel): List<GestureAct> {
        val dy = e.dy / 120f * 0.15f * h; val dx = -e.dx / 120f * 0.15f * w
        if (abs(dy) < 1 && abs(dx) < 1) return emptyList()
        val ex = (x + dx).coerceIn(1f, w - 1f); val ey = (y + dy).coerceIn(1f, h - 1f)
        return listOf(GestureAct.Stroke(listOf(x to y, ex to ey), 180))
    }

    private fun at(fx: Float, fy: Float) { x = (fx * w).coerceIn(0f, w - 1f); y = (fy * h).coerceIn(0f, h - 1f) }
    private fun add() {
        val p = x to y
        if (points.lastOrNull() == p) return
        if (points.size >= 300) { val keep = points.filterIndexed { i, _ -> i % 2 == 0 }; points.clear(); points.addAll(keep) }
        points.add(p)
    }
}
