package org.peregovorka.android.net

import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Headers
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.peregovorka.android.BuildConfig
import org.peregovorka.android.data.*
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Ошибка запроса к серверу. `code` — машинный код из ответа (например, `wrong_password`), `message` — готовый текст для человека. */
class ApiError(val status: Int, val code: String?, override val message: String, val retryAfter: Int? = null) : Exception(message)

/** Сессия истекла и обновить её без пароля нельзя: показать вход. */
class SessionExpired : Exception("Сессия истекла. Войдите снова.")

private val client: OkHttpClient by lazy {
    OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS).readTimeout(20, TimeUnit.SECONDS).writeTimeout(20, TimeUnit.SECONDS)
        .followRedirects(false)       // сессионные cookie не должны уходить на чужой адрес по редиректу
        .build()
}

// Даже close() у непрочитанного ответа может дочитать сокет. Ответ целиком принадлежит потоку
// OkHttp, поэтому при отмене между resume и возвратом в интерфейс там уже нечего закрывать.
private class Reply(val code: Int, val headers: Headers, val sentCookie: String?, val text: String) {
    val isSuccessful get() = code in 200..299
}

private suspend fun Call.await(readBody: Boolean): Reply = suspendCancellableCoroutine { c ->
    c.invokeOnCancellation { cancel() }
    enqueue(object : Callback {
        override fun onFailure(call: Call, e: IOException) { if (!c.isCancelled) c.resumeWithException(e) }
        override fun onResponse(call: Call, response: Response) {
            val reply = try {
                response.use {
                    val text = if (c.isActive && readBody && it.code != 401) it.body.string() else ""
                    Reply(it.code, it.headers, it.request.header("Cookie"), text)
                }
            } catch (_: IOException) {
                if (!c.isCancelled) c.resumeWithException(ApiError(0, "network", "Связь с сервером прервалась. Проверьте подключение и повторите попытку."))
                return
            }
            c.resume(reply)
        }
    })
}

private val JSON_MT = "application/json".toMediaType()

/** Клиент API одного сервера. Cookie сессии и CSRF-токен берёт из [Store]; при 401 один раз пробует войти по токену доверенного устройства. */
class ServerApi(val server: Server, private val store: Sessions, private val userAgent: String, private val transport: Call.Factory = client) {
    private val sessionLock = Mutex()
    private val base get() = server.url + "/api/v1"
    private val cookieName: String get() = store.cookieName(server.id)

    private fun builder(path: String, auth: Boolean): Request.Builder {
        val b = Request.Builder().url(base + path).header("User-Agent", userAgent).header("Accept", "application/json")
        store.clientId().takeIf { it.isNotEmpty() }?.let { b.header("X-Client-Id", it) }
        if (auth) {
            store.cookie(server.id)?.let { b.header("Cookie", "$cookieName=$it") }
            store.csrf(server.id)?.let { b.header("X-CSRF-Token", it) }
        }
        return b
    }

    private fun <T> decode(type: DeserializationStrategy<T>, text: String): T = try {
        AppJson.decodeFromString(type, text)
    } catch (_: IllegalArgumentException) {
        throw ApiError(200, "invalid_response", "Не удалось прочитать ответ сервера. Повторите попытку.")
    }

    private fun error(r: Reply): ApiError {
        val text = r.text
        var code: String? = null
        var msg = ""
        runCatching {
            when (val d = AppJson.parseToJsonElement(text).jsonObject["detail"]) {
                is JsonPrimitive -> msg = d.contentOrNull.orEmpty()
                is JsonObject -> { code = d["code"]?.jsonPrimitive?.contentOrNull; msg = d["message"]?.jsonPrimitive?.contentOrNull.orEmpty() }
                else -> {}
            }
        }
        if (msg.isBlank()) msg = when (r.code) {
            403 -> "Доступ запрещён."; 404 -> "Не найдено."; 429 -> "Слишком много попыток. Повторите позже."
            in 500..599 -> "Сервер временно недоступен."; else -> "Ошибка ${r.code}."
        }
        return ApiError(r.code, code, msg, r.headers["Retry-After"]?.toIntOrNull())
    }

    private suspend fun exec(req: Request, readBody: Boolean = true): Reply = try {
        transport.newCall(req).await(readBody)
    } catch (e: IOException) {
        throw ApiError(0, "network", "Нет связи с сервером. Проверьте интернет и адрес.")
    }

    /** Запрос с сессией. 401 → вход по токену доверенного устройства → повтор; не вышло → [SessionExpired]. */
    private suspend fun authed(method: String, path: String, body: String? = null, desktop: Boolean = false): String {
        suspend fun once(): Reply {
            val b = builder(path, true)
            if (desktop) b.header("X-Peregovorka-Desktop", "1")
            b.method(method, body?.toRequestBody(JSON_MT) ?: if (method == "GET") null else "".toRequestBody(JSON_MT))
            return exec(b.build())
        }
        var r = once()
        if (r.code == 401) {
            // У чата и списка участников сессия истекает одновременно. Одноразовый токен обменивает
            // первый запрос, остальные повторяют своё действие с уже обновлённой сессией.
            sessionLock.withLock {
                val current = store.cookie(server.id)
                val refreshed = current != null && r.sentCookie != "$cookieName=$current"
                if (!refreshed && !resume()) throw SessionExpired()
            }
            r = once()
            if (r.code == 401) throw SessionExpired()
        }
        if (!r.isSuccessful) throw error(r)
        return r.text
    }

    // ── без входа ────────────────────────────────────────────────────────────────────────
    suspend fun info(): ServerInfo {
        val r = exec(builder("/desktop/info", false).get().build())
        if (!r.isSuccessful) throw ApiError(r.code, "not_peregovorka", "По этому адресу нет сервера Peregovorka.")
        val text = r.text
        val i = runCatching { AppJson.decodeFromString(ServerInfo.serializer(), text) }.getOrNull()
        if (i == null || i.product != "peregovorka") throw ApiError(200, "not_peregovorka", "По этому адресу нет сервера Peregovorka.")
        if (i.api > SUPPORTED_API) throw ApiError(200, "server_too_new", "Сервер использует более новую версию протокола. Обновите приложение.")
        if (i.api < SUPPORTED_API) throw ApiError(200, "server_too_old", "Версия сервера слишком старая для мобильного приложения. Обратитесь к администратору.")
        if (i.cookie.isNotBlank()) store.setCookieName(server.id, i.cookie)
        return i
    }

    // ── сессия ───────────────────────────────────────────────────────────────────────────
    fun cookieName(): String = cookieName

    /** Проверка cookie, полученной страницей входа. true — вход состоялся; CSRF и cookie сохранены. */
    suspend fun adoptCookie(cookie: String): Boolean {
        val r = exec(builder("/auth/me", false).header("Cookie", "$cookieName=$cookie").get().build())
        if (r.code == 401 || r.code == 403) return false
        if (!r.isSuccessful) throw error(r)
        val me = decode(MeDto.serializer(), r.text)
        store.setCookie(server.id, cookie); store.setCsrf(server.id, me.csrf)
        return true
    }

    suspend fun me(): MeDto {
        val me = decode(MeDto.serializer(), authed("GET", "/auth/me"))
        store.setCsrf(server.id, me.csrf)
        return me
    }

    /** Доверенное устройство: токен для входа без пароля после истечения сессии (срок задаёт администратор). Отказ сервера — не ошибка: просто придётся входить заново. */
    suspend fun enableTrust() {
        runCatching {
            val t = AppJson.parseToJsonElement(authed("POST", "/desktop/trust", desktop = true)).jsonObject["token"]?.jsonPrimitive?.contentOrNull
            if (t != null) store.setTrust(server.id, t)
        }
    }

    private suspend fun resume(): Boolean {
        val token = store.trust(server.id) ?: return false
        val body = AppJson.encodeToString(JsonObject.serializer(), JsonObject(mapOf("token" to JsonPrimitive(token))))
        val req = builder("/desktop/resume", false).header("X-Peregovorka-Desktop", "1").post(body.toRequestBody(JSON_MT)).build()
        val r = exec(req)
        if (r.code == 401) { store.setTrust(server.id, null); return false }
        if (r.code == 429 || r.code >= 500) throw error(r)
        if (!r.isSuccessful) return false
        val cookie = setCookieValue(r.headers, cookieName) ?: return false
        // Токен одноразовый: сервер уже забрал его и прислал следующий (null — срок кончился, дальше только вход паролем). Не сохранить его значит потерять вход.
        val next = decode(JsonObject.serializer(), r.text)
        if ("token" in next) store.setTrust(server.id, (next["token"] as? JsonPrimitive)?.contentOrNull)
        // CSRF новой сессии в этом ответе нет, он приходит только из /auth/me; без него следующий POST получил бы 403
        return adoptCookie(cookie)
    }

    /** Есть ли что-то для входа без пароля (cookie или токен доверенного устройства). */
    fun hasCredentials(): Boolean = store.cookie(server.id) != null || store.trust(server.id) != null

    suspend fun logout() = sessionLock.withLock {
        val token = store.trust(server.id)
        // При выходе не создаём новую сессию взамен истёкшей и отзываем действующий токен.
        runCatching { exec(builder("/auth/logout", true).post("".toRequestBody(JSON_MT)).build(), readBody = false) }
        if (token != null) runCatching {
            val body = AppJson.encodeToString(JsonObject.serializer(), JsonObject(mapOf("token" to JsonPrimitive(token))))
            exec(builder("/desktop/forget", false).header("X-Peregovorka-Desktop", "1").post(body.toRequestBody(JSON_MT)).build(), readBody = false)
        }
        store.clearSession(server.id)
    }

    // ── данные ───────────────────────────────────────────────────────────────────────────
    suspend fun rooms(): List<RoomDto> = decode(kotlinx.serialization.builtins.ListSerializer(RoomDto.serializer()), authed("GET", "/rooms"))
    suspend fun upcoming(): List<UpcomingItem> = decode(UpcomingDto.serializer(), authed("GET", "/rooms/upcoming")).items

    suspend fun join(roomId: String, password: String?): JoinDto {
        val body = AppJson.encodeToString(JsonObject.serializer(), JsonObject(if (password.isNullOrEmpty()) emptyMap() else mapOf("password" to JsonPrimitive(password))))
        return decode(JoinDto.serializer(), authed("POST", "/rooms/$roomId/join", body))
    }

    suspend fun leave(meetingId: String) { runCatching { authed("POST", "/meetings/$meetingId/leave") } }

    suspend fun hands(meetingId: String): List<HandDto> = decode(HandsDto.serializer(), authed("GET", "/meetings/$meetingId/hands")).hands
    suspend fun setHand(meetingId: String, raised: Boolean) {
        authed("POST", "/meetings/$meetingId/hand", """{"raised":$raised}""")
    }

    suspend fun chat(meetingId: String, afterId: Long = 0): ChatPage =
        decode(ChatPage.serializer(), authed("GET", "/meetings/$meetingId/chat" + if (afterId > 0) "?after_id=$afterId" else ""))
    suspend fun sendChat(meetingId: String, text: String) {
        val body = AppJson.encodeToString(JsonObject.serializer(), JsonObject(mapOf("text" to JsonPrimitive(text))))
        authed("POST", "/meetings/$meetingId/chat", body)
    }

    suspend fun reportEvent(event: String, meetingId: String?, reason: String? = null) {
        val m = mutableMapOf<String, kotlinx.serialization.json.JsonElement>("event" to JsonPrimitive(event))
        meetingId?.let { m["meeting_id"] = JsonPrimitive(it) }
        reason?.let { m["reason"] = JsonPrimitive(it.take(80)) }
        runCatching { authed("POST", "/client/events", AppJson.encodeToString(JsonObject.serializer(), JsonObject(m))) }
    }

    companion object {
        const val SUPPORTED_API = 1
        private fun setCookieValue(headers: Headers, name: String): String? =
            headers.values("Set-Cookie").firstNotNullOfOrNull { h -> h.substringBefore(';').takeIf { it.startsWith("$name=") }?.substringAfter('=') }
        val debug get() = BuildConfig.DEBUG
    }
}
