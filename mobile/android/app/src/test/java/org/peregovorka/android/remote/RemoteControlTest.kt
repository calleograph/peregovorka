package org.peregovorka.android.remote

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class RcProtocolTest {
    private fun p(json: String) = RcProtocol.parse(json.encodeToByteArray())

    @Test fun `принимает только сообщения по протоколу — как страница встречи`() {
        assertEquals(RcInput.Move(0.5f, 1f), p("""{"t":"m","x":0.5,"y":1}"""))
        assertEquals(RcInput.Key("KeyA", true), p("""{"t":"k","c":"KeyA","d":true,"extra":1}"""))
        assertEquals(RcMsg.Ans(false, null), p("""{"t":"ans","ok":false,"why":"hack"}"""))
        assertEquals(RcMsg.Cap(true), p("""{"t":"cap","ok":true}"""))
        assertEquals(RcMsg.CapAsk, p("""{"t":"cap?"}"""))
        assertEquals(RcInput.Text("Привет"), p("""{"t":"t","s":"Привет"}"""))
        assertEquals(RcInput.Wheel(0, -120), p("""{"t":"w","dx":0,"dy":-120}"""))
        for (bad in listOf("""{"t":"m","x":1.5,"y":0}""", """{"t":"b","b":3,"d":true,"x":0,"y":0}""", """{"t":"k","c":"Key A","d":true}""",
                "{\"t\":\"w\",\"dx\":0.5,\"dy\":0}", """{"t":"w","dx":0,"dy":99999}""", """{"t":"eval"}""", """{"t":"cap","ok":1}""", """{"t":"t","s":""}""",
                """{"t":"t","s":"a\nb"}""", """{"t":"m","x":"0.5","y":0}""", "{", "null"))
            assertNull(p(bad), bad)
        assertNull(RcProtocol.parse(ByteArray(600)))
    }

    @Test fun `кодирование читается обратно`() {
        val all = listOf(RcMsg.Req, RcMsg.Cancel, RcMsg.Stop, RcMsg.CapAsk, RcMsg.Cap(false), RcMsg.Ans(false, "denied"), RcMsg.Ans(true),
            RcInput.Move(0.25f, 0.75f), RcInput.Button(2, true, 0.1f, 0.9f), RcInput.Wheel(40, -120), RcInput.Key("Enter", false), RcInput.Text("Да"))
        for (m in all) assertEquals(m, RcProtocol.parse(RcProtocol.encode(m)))
    }
}

class RemoteControlTest {
    private class Host(var share: Boolean = true) : RcHostSide {
        var answer: ((RcAnswer) -> Unit)? = null
        val asked = mutableListOf<String>(); val inputs = mutableListOf<RcInput>(); var stops = 0
        override fun sharing() = share
        override fun ask(name: String, answer: (RcAnswer) -> Unit) { asked += name; this.answer = answer }
        override fun stop() { stops++ }
        override fun input(e: RcInput) { inputs += e }
    }
    private val sent = mutableListOf<Pair<String, RcMsg>>()
    private val said = mutableListOf<String>()
    private var timer: (() -> Unit)? = null
    private fun rc(host: RcHostSide?) = RemoteControl({ to, m -> sent += to to m }, {}, { said += it }, host, { _, f -> timer = f; { timer = null } })
    private fun RemoteControl.from(id: String, m: RcMsg) = receive(id, "Имя $id", RcProtocol.encode(m))

    @Test fun `показывающий — разрешил, ввод только от того, кому разрешено`() {
        val h = Host(); val rc = rc(h)
        rc.from("u-1", RcMsg.CapAsk)
        assertEquals("u-1" to RcMsg.Cap(true), sent.last())
        rc.from("u-1", RcMsg.Req)
        assertEquals(listOf("Имя u-1"), h.asked)
        rc.from("u-2", RcMsg.Req)
        assertEquals("u-2" to RcMsg.Ans(false, "busy"), sent.last())
        h.answer!!(RcAnswer.Granted)
        assertEquals("u-1" to RcMsg.Ans(true), sent.last())
        assertEquals(RcPeer("u-1", "Имя u-1"), rc.state.host)
        rc.from("u-2", RcInput.Move(0.1f, 0.1f))
        rc.from("u-1", RcInput.Move(0.2f, 0.3f))
        assertEquals(listOf<RcInput>(RcInput.Move(0.2f, 0.3f)), h.inputs)
        rc.stopHost()
        assertEquals("u-1" to RcMsg.Stop, sent.last())
        rc.from("u-1", RcInput.Move(0.5f, 0.5f))
        assertEquals(1, h.inputs.size)
    }

    @Test fun `показывающий — без показа «нельзя» и «недоступно», отменённый запрос не даёт управления`() {
        val h = Host(share = false); val rc = rc(h)
        rc.from("u-1", RcMsg.CapAsk); assertEquals("u-1" to RcMsg.Cap(false), sent.last())
        rc.from("u-1", RcMsg.Req); assertEquals("u-1" to RcMsg.Ans(false, "unsupported"), sent.last())
        h.share = true
        rc.from("u-1", RcMsg.Req)
        rc.from("u-1", RcMsg.Cancel)
        val stops = h.stops
        h.answer!!(RcAnswer.Granted)                      // человек нажал «Да» уже после отмены
        assertNull(rc.state.host)
        assertTrue(h.stops > stops)
        rc.from("u-1", RcMsg.Req); h.answer!!(RcAnswer.Granted)
        rc.gone("u-1")
        assertNull(rc.state.host)
    }

    @Test fun `просящий — кнопка после «можно», запрос, ввод, отказ, нет ответа`() {
        val rc = rc(null)
        rc.sharers(listOf("a", "b")); rc.sharers(listOf("a", "b"))
        assertEquals(listOf<Pair<String, RcMsg>>("a" to RcMsg.CapAsk, "b" to RcMsg.CapAsk), sent)
        rc.from("a", RcMsg.Cap(true)); rc.from("c", RcMsg.Cap(true))
        assertEquals(mapOf("a" to true), rc.state.caps)
        rc.input(RcInput.Move(0f, 0f))
        rc.request("a")
        assertEquals(RcPhase.Asking, rc.state.phase)
        rc.from("b", RcMsg.Ans(true)); assertEquals(RcPhase.Asking, rc.state.phase)
        rc.from("a", RcMsg.Ans(true)); assertEquals(RcPhase.Active, rc.state.phase)
        rc.input(RcInput.Text("Да"))
        rc.release()
        assertEquals(listOf<Pair<String, RcMsg>>("a" to RcMsg.Req, "a" to RcInput.Text("Да"), "a" to RcMsg.Stop), sent.drop(2))
        rc.request("a"); rc.from("a", RcMsg.Ans(false, "denied"))
        assertTrue(said.last().contains("не разрешил"))
        rc.request("a"); timer!!()
        assertNull(rc.state.target); assertTrue(said.last().contains("Нет ответа"))
        rc.sharers(listOf("b"))
        assertEquals(emptyMap<String, Boolean>(), rc.state.caps)
    }
}

class TouchMouseTest {
    private val out = mutableListOf<RcInput>()
    private val tm = TouchMouse({ out += it })

    @Test fun `касание — щелчок левой, удержание — правой`() {
        tm.down(0.5f, 0.5f, 0); tm.up(100)
        assertEquals(listOf(RcInput.Move(0.5f, 0.5f), RcInput.Button(0, true, 0.5f, 0.5f), RcInput.Button(0, false, 0.5f, 0.5f)), out)
        out.clear(); tm.down(0.2f, 0.2f, 1000); tm.move(0.201f, 0.2f, 1, 1300); tm.up(1700)
        assertEquals(RcInput.Button(2, true, 0.2f, 0.2f), out[1])
    }

    @Test fun `ведение пальцем — нажатая левая кнопка и движения`() {
        tm.down(0.1f, 0.1f, 0); tm.move(0.3f, 0.1f, 1, 50); tm.move(0.31f, 0.1f, 1, 60); tm.move(0.5f, 0.1f, 1, 200); tm.up(220)
        assertEquals(RcInput.Button(0, true, 0.1f, 0.1f), out.first())
        assertEquals(RcInput.Button(0, false, 0.5f, 0.1f), out.last())
        assertTrue(out.none { it == RcInput.Move(0.31f, 0.1f) })      // чаще раза в 30 мс не отправляем
    }

    @Test fun `два пальца — колесо, палец вниз — от себя (плюс)`() {
        tm.down(0.5f, 0.5f, 0); tm.move(0.5f, 0.5f, 2, 10); tm.move(0.5f, 0.6f, 2, 30); tm.up(40)
        assertEquals(listOf<RcInput>(RcInput.Wheel(0, 120)), out)
    }
}

class GesturePlanTest {
    private var t = 0L
    private val plan = GesturePlan(1000, 2000) { t }

    @Test fun `щелчок — касание, ведение — проведение, правая — долгое нажатие`() {
        assertEquals(emptyList<GestureAct>(), plan.feed(RcInput.Button(0, true, 0.5f, 0.5f)))
        t = 80
        assertEquals(listOf<GestureAct>(GestureAct.Stroke(listOf(500f to 1000f), 60)), plan.feed(RcInput.Button(0, false, 0.5f, 0.5f)))
        plan.feed(RcInput.Button(0, true, 0.1f, 0.1f)); plan.feed(RcInput.Move(0.1f, 0.5f)); t = 500
        val drag = plan.feed(RcInput.Button(0, false, 0.1f, 0.9f)).single() as GestureAct.Stroke
        assertEquals(listOf(100f to 200f, 100f to 1000f, 100f to 1800f), drag.points); assertEquals(420L, drag.ms)
        assertEquals(listOf<GestureAct>(GestureAct.Stroke(listOf(300f to 300f), 650)), plan.feed(RcInput.Button(2, false, 0.3f, 0.15f)))
    }

    @Test fun `колесо — пролистывание, Esc — «Назад», текст — в поле`() {
        plan.feed(RcInput.Move(0.5f, 0.5f))
        assertEquals(listOf<GestureAct>(GestureAct.Stroke(listOf(500f to 1000f, 500f to 1300f), 180)), plan.feed(RcInput.Wheel(0, 120)))
        assertEquals(listOf<GestureAct>(GestureAct.Global(1)), plan.feed(RcInput.Key("Escape", true)))
        assertEquals(emptyList<GestureAct>(), plan.feed(RcInput.Key("Escape", false)))
        assertEquals(emptyList<GestureAct>(), plan.feed(RcInput.Key("KeyA", true)))
        assertEquals(listOf<GestureAct>(GestureAct.Type("Да")), plan.feed(RcInput.Text("Да")))
    }
}
