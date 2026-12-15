package org.peregovorka.android.remote

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Path
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.Log
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.peregovorka.android.App

/**
 * Служба специальных возможностей «Peregovorka — управление экраном»: выполняет жесты и ввод текста от участника, которому человек разрешил управление
 * в уведомлении. Сама по себе ничего не делает: шаги ей передаёт CallManager, и только пока идёт показ экрана и действует разрешение.
 * Включается один раз в настройках Android (Специальные возможности); на Android 13+ для приложения не из магазина сначала нужно «Разрешить ограниченные настройки».
 */
class RemoteInputService : AccessibilityService() {
    override fun onServiceConnected() { instance = this; App.instance.calls.rcServiceChanged(true) }
    override fun onUnbind(intent: Intent?): Boolean { if (instance === this) instance = null; App.instance.calls.rcServiceChanged(false); return super.onUnbind(intent) }
    override fun onDestroy() { if (instance === this) instance = null; super.onDestroy() }
    override fun onAccessibilityEvent(event: AccessibilityEvent?) {}
    override fun onInterrupt() {}

    /** Размер экрана в пикселях (кадр показа экрана — весь экран в текущем положении). */
    fun screen(): Pair<Int, Int> {
        val wm = getSystemService(WindowManager::class.java)
        if (Build.VERSION.SDK_INT >= 30) { val b = wm.maximumWindowMetrics.bounds; return b.width() to b.height() }
        val p = android.graphics.Point(); @Suppress("DEPRECATION") wm.defaultDisplay.getRealSize(p); return p.x to p.y
    }

    fun perform(a: GestureAct) {
        when (a) {
            is GestureAct.Stroke -> {
                val path = Path().apply { val (x, y) = a.points.first(); moveTo(x, y); a.points.drop(1).forEach { (px, py) -> lineTo(px, py) } }
                val g = GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, a.ms.coerceAtLeast(1))).build()
                val ok = runCatching { dispatchGesture(g, object : GestureResultCallback() {
                    override fun onCancelled(d: GestureDescription?) { Log.w(TAG, "gesture cancelled at ${a.points.first()}") }
                }, null) }.getOrDefault(false)
                if (!ok) Log.w(TAG, "gesture rejected at ${a.points.first()}")
            }
            is GestureAct.Global -> performGlobalAction(a.action)
            is GestureAct.Type -> edit { cur, s, e -> Triple(cur.substring(0, s) + a.s + cur.substring(e), s + a.s.length, true) }
            GestureAct.Backspace -> edit { cur, s, e -> if (s != e) Triple(cur.substring(0, s) + cur.substring(e), s, true) else if (s > 0) Triple(cur.substring(0, s - 1) + cur.substring(e), s - 1, true) else Triple(cur, s, false) }
            GestureAct.Enter -> focused()?.let { n ->
                if (Build.VERSION.SDK_INT >= 30) n.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
                else if (n.isMultiLine) edit { cur, s, e -> Triple(cur.substring(0, s) + "\n" + cur.substring(e), s + 1, true) }
            }
        }
    }

    private fun focused(): AccessibilityNodeInfo? = rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)?.takeIf { it.isEditable }

    /** Правка текста в поле с фокусом: вставка на место курсора (или вместо выделения); [f] — (текст, начало, конец) → (новый текст, курсор, менять ли). */
    private fun edit(f: (String, Int, Int) -> Triple<String, Int, Boolean>) {
        val n = focused() ?: return
        val cur = if (n.isShowingHintText) "" else n.text?.toString().orEmpty()
        val s = n.textSelectionStart.takeIf { it in 0..cur.length } ?: cur.length
        val e = n.textSelectionEnd.takeIf { it in s..cur.length } ?: s
        val (text, caret, change) = f(cur, s, e)
        if (!change) return
        n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text) })
        n.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, Bundle().apply {
            putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, caret); putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, caret)
        })
    }

    companion object {
        private const val TAG = "PgRc"
        @Volatile var instance: RemoteInputService? = null
            private set

        fun component(ctx: Context) = ComponentName(ctx, RemoteInputService::class.java)

        /** Включена ли служба в настройках (подключение может прийти чуть позже). */
        fun enabled(ctx: Context): Boolean {
            val list = Settings.Secure.getString(ctx.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES).orEmpty()
            val me = component(ctx)
            return list.split(':').any { ComponentName.unflattenFromString(it) == me }
        }

        /** Настройки специальных возможностей с подсветкой нашей службы (где система это поддерживает). */
        fun settingsIntent(ctx: Context): Intent {
            val key = component(ctx).flattenToString()
            return Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(":settings:fragment_args_key", key).putExtra(":settings:show_fragment_args", Bundle().apply { putString(":settings:fragment_args_key", key) })
        }
    }
}
