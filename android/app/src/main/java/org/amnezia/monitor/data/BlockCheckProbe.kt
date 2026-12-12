package org.amnezia.monitor.data

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit

/**
 * Разовая проверка порта через публичный check-host.net. Сама не запускается.
 * На сервер ничего не отправляется.
 */
object BlockCheckProbe {
    private val json = Json { ignoreUnknownKeys = true }
    private val http = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .callTimeout(25, TimeUnit.SECONDS)
        .build()
    private val hostRe = Regex("^[A-Za-z0-9.][A-Za-z0-9.:-]{0,252}$")

    fun check(host: String, port: Int): String {
        if (!hostRe.matches(host) || port !in 1..65535) return "unknown"
        val nodes = nodes() ?: return "unknown"
        val ru = nodes.filter { it.second == "ru" }.take(4).map { it.first }
        val world = nodes.filter { it.second !in setOf("ru", "by", "ir", "cn", "tm", "kp") }.take(4).map { it.first }
        if (ru.isEmpty() && world.isEmpty()) return "unknown"
        val picked = (ru + world).distinct()
        val id = start(host, port, picked) ?: return "unknown"
        val result = wait(id) ?: return "unknown"
        val ruOk = ru.map { Advice.parseTcp(result[it]) }
        val worldOk = world.map { Advice.parseTcp(result[it]) }
        return Advice.blockVerdict(ruOk, worldOk)
    }

    private fun nodes(): List<Pair<String, String>>? {
        val body = get("https://check-host.net/nodes/hosts") ?: return null
        val root = try {
            json.parseToJsonElement(body).jsonObject
        } catch (_: Exception) {
            return null
        }
        val nodes = root["nodes"] as? JsonObject ?: return null
        return nodes.mapNotNull { (name, value) ->
            val loc = (value as? JsonObject)?.get("location") as? kotlinx.serialization.json.JsonArray ?: return@mapNotNull null
            val cc = loc.firstOrNull()?.jsonPrimitive?.content?.lowercase().orEmpty()
            if (cc.isEmpty()) null else name to cc
        }
    }

    private fun start(host: String, port: Int, nodes: List<String>): String? {
        val q = buildString {
            append("https://check-host.net/check-tcp?host=")
            append(java.net.URLEncoder.encode("$host:$port", "UTF-8"))
            for (n in nodes) {
                append("&node=")
                append(java.net.URLEncoder.encode(n, "UTF-8"))
            }
        }
        val body = get(q) ?: return null
        return try {
            json.parseToJsonElement(body).jsonObject["request_id"]?.jsonPrimitive?.content
        } catch (_: Exception) {
            null
        }
    }

    private fun wait(id: String): JsonObject? {
        if (!id.matches(Regex("^[A-Za-z0-9]{6,32}$"))) return null
        repeat(6) {
            Thread.sleep(2000)
            val body = get("https://check-host.net/check-result/$id") ?: return@repeat
            val obj = try {
                json.parseToJsonElement(body).jsonObject
            } catch (_: Exception) {
                return@repeat
            }
            if (obj.isNotEmpty()) return obj
        }
        return null
    }

    private fun get(url: String): String? = try {
        val req = Request.Builder().url(url).header("Accept", "application/json").build()
        http.newCall(req).execute().use { resp -> if (resp.isSuccessful) resp.body?.string() else null }
    } catch (_: Exception) {
        null
    }
}
