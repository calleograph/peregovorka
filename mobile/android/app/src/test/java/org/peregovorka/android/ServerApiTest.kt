package org.peregovorka.android

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlin.coroutines.CoroutineContext
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import okhttp3.Call
import okhttp3.EventListener
import okhttp3.OkHttpClient
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.RecordedRequest
import java.util.concurrent.atomic.AtomicInteger
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.peregovorka.android.data.Server
import org.peregovorka.android.data.Sessions
import org.peregovorka.android.net.ApiError
import org.peregovorka.android.net.ServerApi
import org.peregovorka.android.net.SessionExpired
import kotlin.test.*

private class MemSessions : Sessions {
    val m = mutableMapOf<String, String>()
    override fun cookie(id: String) = m["c$id"]
    override fun setCookie(id: String, v: String?) { if (v == null) m.remove("c$id") else m["c$id"] = v }
    override fun trust(id: String) = m["t$id"]
    override fun setTrust(id: String, v: String?) { if (v == null) m.remove("t$id") else m["t$id"] = v }
    override fun csrf(id: String) = m["s$id"]
    override fun setCsrf(id: String, v: String?) { if (v == null) m.remove("s$id") else m["s$id"] = v }
    override fun cookieName(id: String) = m["n$id"] ?: "vm_session"
    override fun setCookieName(id: String, v: String) { m["n$id"] = v }
    override fun clearSession(id: String) { setCookie(id, null); setTrust(id, null); setCsrf(id, null) }
    var cid = ""
    override fun clientId() = cid
}

class ServerApiTest {
    private lateinit var web: MockWebServer
    private lateinit var st: MemSessions
    private lateinit var api: ServerApi

    @BeforeTest fun up() {
        web = MockWebServer().apply { start() }
        st = MemSessions()
        api = ServerApi(Server("s1", web.url("/").toString().trimEnd('/'), "Тест"), st, "Test/1")
    }
    @AfterTest fun down() = web.shutdown()

    private fun json(body: String, code: Int = 200) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    @Test fun `info принимает совместимый сервер и запоминает имя cookie`() = runTest {
        web.enqueue(json("""{"product":"peregovorka","api":1,"server_version":"0.49.3","name":"Орг","cookie":"vm_x","trust_days":30,"features":["trust"]}"""))
        val i = api.info()
        assertEquals("Орг", i.name); assertEquals("vm_x", st.cookieName("s1"))
        assertEquals("/api/v1/desktop/info", web.takeRequest().path)
    }

    @Test fun `каждый запрос несёт идентификатор установки — сервер отличает телефон от вкладки браузера под той же учётной записью`() = runTest {
        st.cid = "app-0123456789abcdef"
        web.enqueue(json("""{"product":"peregovorka","api":1,"server_version":"0.49.3","name":"Орг","cookie":"vm_x","trust_days":30,"features":[]}"""))
        api.info()
        assertEquals("app-0123456789abcdef", web.takeRequest().getHeader("X-Client-Id"))
        st.cid = ""
        web.enqueue(json("""{"product":"peregovorka","api":1,"server_version":"0.49.3","name":"Орг","cookie":"vm_x","trust_days":30,"features":[]}"""))
        api.info()
        assertEquals(null, web.takeRequest().getHeader("X-Client-Id"))
    }

    @Test fun `info отклоняет чужой сервер и несовместимые уровни протокола`() = runTest {
        web.enqueue(json("""{"detail":"nope"}""", 404))
        assertEquals("not_peregovorka", assertFailsWith<ApiError> { api.info() }.code)
        web.enqueue(json("""{"product":"other","api":1}"""))
        assertEquals("not_peregovorka", assertFailsWith<ApiError> { api.info() }.code)
        web.enqueue(json("""{"product":"peregovorka","api":2}"""))
        assertEquals("server_too_new", assertFailsWith<ApiError> { api.info() }.code)
        web.enqueue(json("""{"product":"peregovorka","api":0}"""))
        assertEquals("server_too_old", assertFailsWith<ApiError> { api.info() }.code)
    }

    @Test fun `ошибка сервера превращается в понятный текст и Retry-After`() = runTest {
        st.setCookie("s1", "ck")
        web.enqueue(json("""{"detail":{"code":"wrong_password","message":"Неверный пароль комнаты."}}""", 403).setHeader("Retry-After", "7"))
        val e = assertFailsWith<ApiError> { api.join("r1", "x") }
        assertEquals("wrong_password", e.code); assertEquals("Неверный пароль комнаты.", e.message); assertEquals(7, e.retryAfter)
    }

    @Test fun `запрос несёт cookie и CSRF, а пароль комнаты идёт только в теле`() = runTest {
        st.setCookie("s1", "ck"); st.setCsrf("s1", "tok")
        web.enqueue(json("""{"meeting_id":"m","room":{"id":"r","name":"R"},"livekit_url":"wss://lk.example.org","token":"jwt","identity":"i"}"""))
        val j = api.join("r1", "secret")
        assertEquals("m", j.meetingId)
        val r = web.takeRequest()
        assertEquals("vm_session=ck", r.getHeader("Cookie")); assertEquals("tok", r.getHeader("X-CSRF-Token"))
        assertTrue(r.body.readUtf8().contains("secret")); assertFalse(r.path!!.contains("secret"))
    }

    @Test fun `при 401 сессия обновляется по токену доверенного устройства и запрос повторяется`() = runTest {
        st.setCookie("s1", "old"); st.setTrust("s1", "trust-1")
        web.enqueue(json("""{"detail":"Требуется вход"}""", 401))
        // ответ сервера как есть: следующий одноразовый токен, CSRF в нём нет
        web.enqueue(json("""{"token":"trust-2","expires_at":1893456000,"user":{"id":"u","display_name":"Иван"},"must_enroll_totp":false}""").addHeader("Set-Cookie", "vm_session=fresh; Path=/; HttpOnly"))
        web.enqueue(json("""{"user":{"id":"u","display_name":"Иван"},"csrf_token":"new-csrf"}"""))
        web.enqueue(json("""[{"id":"r1","name":"Комната"}]"""))
        val rooms = api.rooms()
        assertEquals(1, rooms.size)
        assertEquals("fresh", st.cookie("s1")); assertEquals("new-csrf", st.csrf("s1"))
        assertEquals("trust-2", st.trust("s1"), "следующий вход идёт по новому токену")
        web.takeRequest()
        val resume = web.takeRequest()
        assertEquals("/api/v1/desktop/resume", resume.path); assertEquals("1", resume.getHeader("X-Peregovorka-Desktop"))
        assertEquals("/api/v1/auth/me", web.takeRequest().path)
        assertEquals("vm_session=fresh", web.takeRequest().getHeader("Cookie"))
    }

    @Test fun `срок доверенного устройства кончился - токен забывается`() = runTest {
        st.setCookie("s1", "old"); st.setTrust("s1", "trust-1")
        web.enqueue(json("""{"detail":"Требуется вход"}""", 401))
        web.enqueue(json("""{"token":null,"expires_at":null,"user":{"id":"u","display_name":"Иван"},"must_enroll_totp":false}""").addHeader("Set-Cookie", "vm_session=fresh; Path=/; HttpOnly"))
        web.enqueue(json("""{"user":{"id":"u","display_name":"Иван"},"csrf_token":"c"}"""))
        web.enqueue(json("""[]"""))
        api.rooms()
        assertEquals(null, st.trust("s1"))
    }

    @Test fun `отозванный токен стирается и приводит к повторному входу`() = runTest {
        st.setCookie("s1", "old"); st.setTrust("s1", "revoked")
        web.enqueue(json("""{"detail":"x"}""", 401))
        web.enqueue(json("""{"detail":{"code":"trust_invalid","message":"x"}}""", 401))
        assertFailsWith<SessionExpired> { api.rooms() }
        assertNull(st.trust("s1"))
    }

    @Test fun `без токена 401 сразу означает повторный вход`() = runTest {
        st.setCookie("s1", "old")
        web.enqueue(json("""{"detail":"x"}""", 401))
        assertFailsWith<SessionExpired> { api.rooms() }
        assertEquals(1, web.requestCount)
    }

    @Test fun `недоступный сервер даёт понятную сетевую ошибку`() = runTest {
        web.shutdown()
        val e = assertFailsWith<ApiError> { api.info() }
        assertEquals("network", e.code)
    }

    @Test fun `adoptCookie сохраняет сессию только если сервер её принял`() = runTest {
        web.enqueue(json("""{"detail":"x"}""", 401))
        assertFalse(api.adoptCookie("bad")); assertNull(st.cookie("s1"))
        web.enqueue(json("""{"user":{"id":"u","display_name":"Иван"},"csrf_token":"c1"}"""))
        assertTrue(api.adoptCookie("good")); assertEquals("good", st.cookie("s1")); assertEquals("c1", st.csrf("s1"))
    }

    @Test fun `выход отзывает токен на сервере и стирает локальные секреты`() = runTest {
        st.setCookie("s1", "ck"); st.setTrust("s1", "tr"); st.setCsrf("s1", "c")
        web.enqueue(MockResponse().setResponseCode(204)); web.enqueue(MockResponse().setResponseCode(204))
        api.logout()
        assertNull(st.cookie("s1")); assertNull(st.trust("s1"))
        assertEquals("/api/v1/auth/logout", web.takeRequest().path)
        assertEquals("/api/v1/desktop/forget", web.takeRequest().path)
    }

    @Test fun `два одновременных 401 возобновляют сеанс один раз и оба запроса завершаются`() = runTest {
        st.setCookie("s1", "old"); st.setTrust("s1", "trust-1")
        val attempts = AtomicInteger()
        web.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when {
                request.path == "/api/v1/desktop/resume" -> if (attempts.incrementAndGet() == 1)
                    json("""{"token":"trust-2"}""").addHeader("Set-Cookie", "vm_session=fresh; Path=/")
                    else json("{}", 401)
                request.getHeader("Cookie") != "vm_session=fresh" -> json("{}", 401)
                request.path == "/api/v1/auth/me" -> json("""{"user":{"id":"u"},"csrf_token":"new-csrf"}""")
                request.path == "/api/v1/rooms" -> json("""[{"id":"r","name":"Тест"}]""")
                else -> json("""{"items":[]}""")
            }
        }
        val rooms = async { api.rooms() }
        val upcoming = async { api.upcoming() }
        assertEquals("r", rooms.await().single().id)
        assertTrue(upcoming.await().isEmpty())
        assertEquals(1, attempts.get())
        assertEquals("trust-2", st.trust("s1"))
        assertEquals("new-csrf", st.csrf("s1"))
        assertEquals(6, web.requestCount)
    }

    @Test fun `временная недоступность каталога не означает выход из аккаунта`() = runTest {
        st.setCookie("s1", "old"); st.setTrust("s1", "trust-1")
        web.enqueue(json("{}", 401))
        web.enqueue(json("""{"detail":{"message":"Каталог недоступен"}}""", 503).setHeader("Retry-After", "30"))
        val err = assertFailsWith<ApiError> { api.rooms() }
        assertEquals(503, err.status); assertEquals(30, err.retryAfter)
        assertEquals("trust-1", st.trust("s1"))
    }

    @Test fun `некорректный ответ и обрыв при передаче данных не завершают приложение`() = runTest {
        web.enqueue(json("<html>Заглушка</html>"))
        assertEquals("invalid_response", assertFailsWith<ApiError> { api.rooms() }.code)
        web.enqueue(json("{}").setHeader("Content-Length", "50").setHeader("Connection", "close"))
        assertEquals("network", assertFailsWith<ApiError> { api.join("r", null) }.code)
    }

    @Test fun `выход с истёкшей сессией отзывает токен без создания новой сессии`() = runTest {
        st.setCookie("s1", "old"); st.setTrust("s1", "trust-1")
        web.enqueue(json("{}", 401)); web.enqueue(MockResponse().setResponseCode(204)); web.enqueue(MockResponse().setResponseCode(204))
        api.logout()
        assertEquals("/api/v1/auth/logout", web.takeRequest().path)
        assertEquals("/api/v1/desktop/forget", web.takeRequest().path)
        assertEquals(2, web.requestCount)
        assertNull(st.trust("s1"))
    }

    @Test fun `отмена после ответа до возврата в интерфейс не закрывает соединение на потоке интерфейса`() = runBlocking {
        // Ответ готов, но экран успевает закрыться раньше, чем обработает его очередь событий.
        val queue = LinkedBlockingQueue<Runnable>()
        val ui = object : CoroutineDispatcher() {
            override fun dispatch(context: CoroutineContext, block: Runnable) { queue.add(block) }
        }
        val finished = AtomicReference<Thread>()
        val client = OkHttpClient.Builder().eventListener(object : EventListener() {
            override fun responseBodyEnd(call: Call, byteCount: Long) { finished.set(Thread.currentThread()) }
        }).build()
        web.enqueue(json("""{"product":"peregovorka","api":1}"""))
        val job = CoroutineScope(ui).launch(start = CoroutineStart.UNDISPATCHED) {
            ServerApi(api.server, st, "Test/1", client).info()
        }
        val callback = queue.poll(5, TimeUnit.SECONDS)
        job.cancel()
        assertNotNull(callback).run()
        job.join()
        assertTrue(job.isCancelled)
        assertNotSame(Thread.currentThread(), assertNotNull(finished.get()))
    }

    @Test fun `ответ с отказом в доступе закрывается в фоне даже когда приложение не читает текст`() = runBlocking {
        val finished = AtomicReference<Thread>()
        val client = OkHttpClient.Builder().eventListener(object : EventListener() {
            override fun responseBodyEnd(call: Call, byteCount: Long) { finished.set(Thread.currentThread()) }
        }).build()
        web.enqueue(json("""{"detail":"Требуется вход"}""", 401))
        assertFailsWith<SessionExpired> { ServerApi(api.server, st, "Test/1", client).rooms() }
        assertNotSame(Thread.currentThread(), assertNotNull(finished.get()))
    }
}
