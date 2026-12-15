package org.peregovorka.android

import android.app.UiAutomation
import android.graphics.Rect
import android.os.SystemClock
import android.view.View
import android.widget.EditText
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.peregovorka.android.remote.GesturePlan
import org.peregovorka.android.remote.RcInput
import org.peregovorka.android.remote.RemoteInputService

/**
 * Управление экраном телефона на настоящем Android: служба специальных возможностей включается командой (как это сделал бы человек в настройках),
 * события мыши просящего проходят тот же путь, что во встрече (GesturePlan → RemoteInputService), — кнопка нажимается системным жестом, текст попадает в поле.
 */
class RemoteInputTest {
    @get:Rule val rule = createComposeRule()
    private val comp = "org.peregovorka.android/org.peregovorka.android.remote.RemoteInputService"

    // UiAutomation с флагами по умолчанию глушит чужие службы специальных возможностей, пока подключена, — служба не подключилась бы никогда.
    private fun shell(cmd: String) { InstrumentationRegistry.getInstrumentation().getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).executeShellCommand(cmd).use { java.io.FileInputStream(it.fileDescriptor).readBytes() } }

    @Before fun enable() {
        shell("settings put secure enabled_accessibility_services $comp")
        shell("settings put secure accessibility_enabled 1")
        val t0 = SystemClock.uptimeMillis()
        while (RemoteInputService.instance == null && SystemClock.uptimeMillis() - t0 < 20_000) SystemClock.sleep(200)
        assertNotNull("служба управления не подключилась", RemoteInputService.instance)
    }

    @After fun disable() { shell("settings delete secure enabled_accessibility_services") }

    @Test fun mouseClickAndTextReachTheScreen() {
        var clicks = 0
        var edit: EditText? = null
        var root: View? = null
        rule.setContent {
            root = LocalView.current
            // Android 15+ рисует окно под системными панелями: без отступа кнопка оказалась бы под строкой состояния, и касание забрала бы она.
            Column(Modifier.fillMaxSize().safeDrawingPadding()) {
                Button(onClick = { clicks++ }, modifier = Modifier.testTag("btn").size(220.dp, 88.dp)) { Text("Нажми") }
                AndroidView(factory = { EditText(it).also { e -> edit = e } }, modifier = Modifier.testTag("edit").fillMaxWidth().height(88.dp))
            }
        }
        // Окно должно получить фокус ввода: раньше касание может уйти мимо (на Android 14+ окно встаёт в список ввода не сразу после отрисовки).
        rule.waitUntil(10_000) { root?.hasWindowFocus() == true }
        val svc = RemoteInputService.instance!!
        val (w, h) = svc.screen()
        val plan = GesturePlan(w, h) { SystemClock.uptimeMillis() }
        fun until(ms: Long, ok: () -> Boolean) = runCatching { rule.waitUntil(ms) { ok() } }.isSuccess
        fun click(tag: String, done: () -> Boolean) {
            val n = rule.onNodeWithTag(tag).fetchSemanticsNode()
            val cx = n.positionOnScreen.x + n.size.width / 2f; val cy = n.positionOnScreen.y + n.size.height / 2f
            repeat(3) {
                (plan.feed(RcInput.Button(0, true, cx / w, cy / h)) + plan.feed(RcInput.Button(0, false, cx / w, cy / h))).forEach(svc::perform)
                if (until(3_000, done)) return
            }
            val a11y = svc.rootInActiveWindow?.findAccessibilityNodeInfosByText("Нажми")?.firstOrNull()?.let { Rect().also(it::getBoundsInScreen) }
            fail("касание «$tag» не дошло: точка ($cx, $cy), экран ${w}x$h, кнопка для службы $a11y, фокус окна ${root?.hasWindowFocus()}")
        }

        click("btn") { clicks >= 1 }
        click("edit") { edit?.hasFocus() == true }
        plan.feed(RcInput.Text("Привет, мир")).forEach(svc::perform)
        rule.waitUntil(5_000) { edit?.text?.toString() == "Привет, мир" }
        plan.feed(RcInput.Key("Backspace", true)).forEach(svc::perform)
        rule.waitUntil(5_000) { edit?.text?.toString() == "Привет, ми" }
        assertEquals(1, clicks)
    }
}
