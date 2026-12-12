package org.amnezia.monitor.data

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull

/**
 * Риск бана, список исключений, лучший сервер и разбор ответа check-host.
 * Сеть и уведомления сюда не входят.
 */
object Advice {
    const val COOLDOWN_MS = 6L * 3600L * 1000L
    private val highRisk = listOf(
        "sberbank.ru", "sber.ru", "tbank.ru", "tinkoff.ru", "vtb.ru", "alfabank.ru",
        "oneme.ru", "max.ru", "gosuslugi.ru", "nalog.gov.ru", "nalog.ru", "mts.ru",
    )
    private val names = mapOf(
        "sberbank" to "Сбер", "sber" to "Сбер", "tbank" to "Т-Банк", "tinkoff" to "Т-Банк",
        "vtb" to "ВТБ", "alfabank" to "Альфа", "oneme" to "MAX", "max" to "MAX",
        "gosuslugi" to "Госуслуги", "nalog" to "Налоги", "mts" to "МТС",
    )

    data class Risk(val client: String, val reason: String, val message: String)

    fun rootDomain(domain: String): String {
        val parts = domain.trim().lowercase().trimEnd('.').split('.').filter { it.isNotEmpty() }
        return if (parts.size >= 2) parts.takeLast(2).joinToString(".") else parts.joinToString(".")
    }

    fun highRiskNames(domains: List<String>): List<String> {
        val found = linkedSetOf<String>()
        for (raw in domains) {
            val d = raw.trim().lowercase().trimEnd('.')
            val root = rootDomain(d)
            for (label in highRisk) {
                if (d == label || d.endsWith(".$label") || root == label) {
                    found.add(names[label.substringBefore('.')] ?: label)
                    break
                }
            }
        }
        return found.toList()
    }

    fun ruDomains(domains: List<String>): List<String> {
        val out = linkedSetOf<String>()
        for (raw in domains) {
            val d = rootDomain(raw)
            if ('.' !in d) continue
            val ru = d.endsWith(".ru") || d.endsWith(".su") || d.endsWith(".рф") || d.endsWith(".xn--p1ai")
            val known = highRisk.any { d == it || d.endsWith(".$it") }
            if (ru || known) out.add(d)
        }
        return out.toList()
    }

    fun assess(client: String, country: String?, ruCount: Int, total: Int, domains: List<String>, threshold: Int): Risk? {
        if (country.equals("ru", ignoreCase = true)) return null
        val name = client.trim()
        if (name.isEmpty() || name == "127.0.0.1" || name == "::1") return null
        val hits = highRiskNames(domains)
        val share = if (total > 0 && ruCount > 0) 100.0 * ruCount / total else null
        val over = share != null && share + 1e-9 >= threshold
        if (!over && hits.isEmpty()) return null
        val bits = mutableListOf<String>()
        if (over) bits.add("${share!!.toInt()}% РФ-трафика")
        if (hits.isNotEmpty()) bits.add("(" + hits.joinToString(", ") + ")")
        val reason = bits.joinToString(" ")
        return Risk(name, reason, "Клиент $name: $reason")
    }

    fun allowEvent(lastMs: Long?, nowMs: Long, cooldownMs: Long = COOLDOWN_MS): Boolean {
        if (lastMs == null) return true
        return nowMs - lastMs >= cooldownMs
    }

    fun formatApps(rows: List<PhoneVpn.AppRow>): String =
        rows.filter { it.ru != null }.joinToString("\n") { "${it.label} — ${it.packageName}" }

    fun formatPackagesJson(rows: List<PhoneVpn.AppRow>): String {
        val ru = rows.filter { it.ru != null }
        val packages = ru.joinToString(",") { "\"${it.packageName}\"" }
        val names = ru.joinToString(",") { "\"${it.label.replace("\"", "")}\"" }
        return """{"packages":[$packages],"names":[$names]}"""
    }

    data class Ranked(val name: String, val text: String)

    fun bestServer(
        rows: List<ServerSummary>,
        verdictOf: (ServerSummary) -> String? = { it.blockVerdict },
    ): Ranked? {
        data class Key(val noLat: Boolean, val lat: Double, val load: Double, val blockRank: Int, val name: String, val row: ServerSummary)
        val ranked = rows.mapNotNull { row ->
            if (row.status != "up") return@mapNotNull null
            val verdict = verdictOf(row)
            if (verdict == "blocked_ru" || verdict == "down") return@mapNotNull null
            val lat = row.tcpMs
            val loadVals = listOfNotNull(row.cpu, row.mem)
            val load = loadVals.maxOrNull()
            Key(lat == null, lat ?: 1e12, load ?: 101.0, if (verdict == "ok") 0 else 1, row.name, row)
        }.sortedWith(compareBy({ it.noLat }, { it.lat }, { it.load }, { it.blockRank }, { it.name }))
        val best = ranked.firstOrNull() ?: return null
        val load = listOfNotNull(best.row.cpu, best.row.mem).maxOrNull()
        val ms = if (best.row.tcpMs == null) "—" else "${best.row.tcpMs.toInt()} мс"
        val loadS = if (load == null) "—" else "${load.toInt()}%"
        val verdict = verdictOf(best.row)
        val block = if (verdict == null || verdict == "ok" || verdict == "unknown" || verdict == "unverifiable") {
            "без блокировок"
        } else {
            "блокировка неясна"
        }
        return Ranked(best.row.name, "Лучший сейчас: ${best.row.name} · $ms · нагрузка $loadS · $block")
    }

    /** Разбор одного узла check-tcp. null — узел ещё не ответил. */
    fun parseTcp(value: JsonElement?): Boolean? {
        if (value == null || value is JsonNull) return null
        val item = when (value) {
            is JsonArray -> value.firstOrNull()
            else -> value
        } as? JsonObject ?: return false
        val time = item["time"]
        if (time is JsonPrimitive && time.doubleOrNull != null) return true
        return false
    }

    /**
     * Итог по узлам check-host, без локальной проверки с телефона.
     * ok — доступен из РФ и из мира, blocked_ru — из мира да, из РФ нет, down — нигде.
     */
    fun blockVerdict(ruOk: List<Boolean?>, worldOk: List<Boolean?>): String {
        val ru = ruOk.filterNotNull()
        val world = worldOk.filterNotNull()
        val ruUp = ru.isNotEmpty() && ru.count { it } * 2 >= ru.size
        val ruDown = ru.isNotEmpty() && ru.none { it }
        val worldUp = world.isNotEmpty() && world.count { it } * 2 >= world.size
        val worldDown = world.isNotEmpty() && world.none { it }
        return when {
            worldUp && ruUp -> "ok"
            worldUp && ruDown -> "blocked_ru"
            worldDown && ruDown -> "down"
            world.isEmpty() && ru.isEmpty() -> "unknown"
            else -> "partial"
        }
    }

    fun blockTitle(verdict: String): String = when (verdict) {
        "ok" -> "Доступен из РФ и из мира"
        "blocked_ru" -> "Вероятно заблокирован ТСПУ: недоступен из РФ, но доступен из мира"
        "down" -> "Сервер недоступен везде"
        "partial" -> "Частично доступен"
        else -> "Недостаточно данных"
    }
}
