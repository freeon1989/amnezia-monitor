package org.amnezia.monitor.data

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import java.util.Locale
import kotlin.math.abs

/**
 * Состояние VPN на самом телефоне и список приложений для раздельного туннеля.
 * Считается на устройстве. Список приложений никуда не отправляется.
 */
object PhoneVpn {
    const val LATENCY_CAP = 60
    const val BADGE = "Кандидат в исключения VPN (РФ)"

    private val json = Json { ignoreUnknownKeys = true }

    data class TunnelSnap(
        val active: Boolean = false,
        val iface: String? = null,
        val addresses: List<String> = emptyList(),
        val dns: List<String> = emptyList(),
        /** null — ещё не мерили; false — туннель есть, а пробный адрес не ответил. */
        val reachable: Boolean? = null,
    )

    data class ExitInfo(
        val ip: String,
        val countryCode: String,
        val country: String,
        val city: String?,
        val isp: String?,
        val asn: String?,
        val atMs: Long,
    )

    data class ExitSwitch(val from: String, val to: String, val atMs: Long)

    data class TrafficPoint(val rxBytes: Long, val txBytes: Long, val atMs: Long)

    data class TrafficStep(
        val rxBps: Double?,
        val txBps: Double?,
        val sessionRx: Long,
        val sessionTx: Long,
    )

    data class InstalledRef(val packageName: String, val label: String, val uid: Int)

    data class RuMatch(val category: String)

    data class AppRow(
        val packageName: String,
        val label: String,
        val uid: Int,
        /** null — доступа к статистике нет. 0 — доступа есть, за окно трафика не было. */
        val rx: Long?,
        val tx: Long?,
        val ru: RuMatch?,
    )

    enum class AppFilter(val label: String) {
        ACTIVE("Активные"),
        RU("РФ-приложения"),
        ALL("Все"),
    }

    enum class UsageWindow(val label: String, val ms: Long) {
        M15("15 мин", 15L * 60_000),
        H1("1 час", 60L * 60_000),
        H24("24 часа", 24L * 60 * 60_000),
    }

    data class PhoneUi(
        val tunnel: TunnelSnap = TunnelSnap(),
        val sampling: Boolean = false,
        val sampledAt: Long? = null,
        val exit: ExitInfo? = null,
        val exitError: String? = null,
        /** Ключ туннеля, к которому относится [exit]. Пусто — это не страна активного VPN. */
        val exitBoundKey: String = "",
        val switches: List<String> = emptyList(),
        val latency: List<Double?> = emptyList(),
        val jitterMs: Double? = null,
        val rxBps: Double? = null,
        val txBps: Double? = null,
        val sessionRx: Long = 0,
        val sessionTx: Long = 0,
        val speedTesting: Boolean = false,
        val speedMbps: Double? = null,
        val speedError: String? = null,
        val usageGranted: Boolean = false,
        val usageError: String? = null,
        val apps: List<AppRow> = emptyList(),
        val filter: AppFilter = AppFilter.RU,
        val window: UsageWindow = UsageWindow.H1,
        val query: String = "",
    )

    /** Пользовательские и обновлённые системные оставляем. Предустановленные — только если их можно запустить. */
    fun keepApp(isSystem: Boolean, isUpdatedSystem: Boolean, launchable: Boolean): Boolean {
        if (!isSystem || isUpdatedSystem) return true
        return launchable
    }

    fun pushLatency(buf: List<Double?>, sample: Double?, cap: Int = LATENCY_CAP): List<Double?> =
        (buf + listOf(sample)).takeLast(cap.coerceAtLeast(1))

    /** Средний модуль разницы соседних успешных замеров. Дырка в ряду пару не образует. */
    fun jitterMs(samples: List<Double?>): Double? {
        var sum = 0.0
        var n = 0
        for (i in 1 until samples.size) {
            val a = samples[i - 1] ?: continue
            val b = samples[i] ?: continue
            sum += abs(b - a)
            n++
        }
        return if (n == 0) null else sum / n
    }

    fun mbps(bytes: Long, elapsedMs: Long): Double? {
        if (bytes <= 0 || elapsedMs <= 0) return null
        return bytes * 8.0 / (elapsedMs / 1000.0) / 1_000_000.0
    }

    fun fmtMbps(value: Double?): String {
        if (value == null) return "—"
        return String.format(Locale.US, "%.1f Мбит/с", value)
    }

    /** Счётчик трафика сбросился или время не идёт — скорость не показываем и сессию не портим. */
    fun stepTraffic(prev: TrafficPoint?, now: TrafficPoint, sessionRx: Long, sessionTx: Long): TrafficStep {
        if (prev == null || now.rxBytes < 0 || now.txBytes < 0) {
            return TrafficStep(null, null, sessionRx, sessionTx)
        }
        val dt = (now.atMs - prev.atMs) / 1000.0
        if (dt <= 0.05) return TrafficStep(null, null, sessionRx, sessionTx)
        val dr = now.rxBytes - prev.rxBytes
        val dtb = now.txBytes - prev.txBytes
        if (dr < 0 || dtb < 0) return TrafficStep(null, null, sessionRx, sessionTx)
        return TrafficStep(dr / dt, dtb / dt, sessionRx + dr, sessionTx + dtb)
    }

    fun exitSwitch(prevCountry: String?, nextCountry: String, atMs: Long): ExitSwitch? {
        val from = prevCountry?.trim().orEmpty()
        val to = nextCountry.trim()
        if (from.isEmpty() || to.isEmpty() || from == to) return null
        return ExitSwitch(from, to, atMs)
    }

    fun exitSwitchLine(from: String, to: String, hhmm: String): String =
        "Смена выхода: $from → $to в $hhmm"

    fun domesticExit(countryCode: String): Boolean = countryCode.equals("RU", ignoreCase = true)

    fun countryFlag(code: String): String {
        val cc = code.trim().uppercase(Locale.US)
        if (cc.length != 2 || cc.any { it !in 'A'..'Z' }) return ""
        val base = 0x1F1E6
        return String(intArrayOf(base + cc[0].code - 'A'.code, base + cc[1].code - 'A'.code), 0, 2)
    }

    /** HTTPS GeoIP без ключа. Первый успешный ответ, остальные — запас. */
    val EXIT_URLS = listOf(
        "https://ipwho.is/",
        "https://ipapi.co/json/",
        "https://get.geojs.io/v1/ip/geo.json",
    )
    const val EXIT_TTL_MS = 90_000L

    /** Пустая строка, если туннель выключен. Иначе интерфейс и адреса — смена любого из них сбрасывает кэш. */
    fun vpnIdentity(active: Boolean, iface: String?, addresses: List<String>): String {
        if (!active) return ""
        return (iface ?: "") + "|" + addresses.joinToString(",")
    }

    /**
     * true — пора снова спрашивать страну.
     * Ручное обновление ([force]) не ждёт TTL. Смена туннеля тоже.
     */
    fun needsExitLookup(
        vpnKey: String,
        cacheKey: String,
        cachedAt: Long,
        now: Long,
        force: Boolean,
        ttlMs: Long = EXIT_TTL_MS,
    ): Boolean {
        if (force) return true
        if (cacheKey != vpnKey || cachedAt <= 0L) return true
        return now - cachedAt >= ttlMs
    }

    /** Страна на бейдже только если она снята с текущего туннеля, а не с прошлого выхода. */
    fun shownVpnExit(
        active: Boolean,
        exit: ExitInfo?,
        boundKey: String,
        iface: String?,
        addresses: List<String>,
    ): ExitInfo? {
        if (!active || exit == null || boundKey.isEmpty()) return null
        return if (boundKey == vpnIdentity(true, iface, addresses)) exit else null
    }

    /**
     * Русское название: Locale("ru"), затем словарь оформления, затем английское имя из GeoIP.
     */
    fun russianCountryName(code: String, englishFallback: String = ""): String {
        val raw = code.trim()
        if (raw.length != 2 || raw.any { it !in 'A'..'Z' && it !in 'a'..'z' }) return englishFallback.trim()
        val upper = raw.uppercase(Locale.US)
        val ru = Locale("ru")
        val localized = try {
            Locale("", upper).getDisplayCountry(ru).trim()
        } catch (_: Exception) {
            ""
        }
        val unknown = try {
            Locale("", "ZZ").getDisplayCountry(ru).trim()
        } catch (_: Exception) {
            ""
        }
        val placeholder = localized.equals(unknown, ignoreCase = true) ||
            localized.contains("неизвест", ignoreCase = true) ||
            localized.contains("unknown", ignoreCase = true)
        if (localized.any { it in '\u0400'..'\u04FF' } && !placeholder) return localized
        val known = CountryDetect.countryName(upper.lowercase(Locale.US))
        if (known.isNotEmpty() && !known.equals(upper, ignoreCase = true)) return known
        val en = englishFallback.trim()
        return if (en.isNotEmpty() && en.length != 2) en else upper
    }

    /**
     * Подпись виджета и шапки. Пустая строка — VPN выключен, страну не показываем.
     * Без кода страны — «VPN активен», без выдуманной страны.
     */
    fun widgetVpnText(active: Boolean, countryCode: String, english: String, includeFlagEmoji: Boolean = true): String {
        if (!active) return ""
        val cc = countryCode.trim()
        if (cc.length != 2 || cc.any { it !in 'A'..'Z' && it !in 'a'..'z' }) return "VPN активен"
        val name = russianCountryName(cc, english)
        val flag = if (includeFlagEmoji) countryFlag(cc) else ""
        return listOf("VPN:", flag, name).filter { it.isNotBlank() }.joinToString(" ")
    }

    /** ipwho.is, ipapi.co и geojs.io. Чужой формат — null, без исключения. */
    fun parseExitJson(text: String, atMs: Long): ExitInfo? {
        val root = try {
            json.parseToJsonElement(text).jsonObject
        } catch (_: Exception) {
            return null
        }
        val success = (root["success"] as? JsonPrimitive)?.booleanOrNull
        if (success == false) return null
        val failed = (root["error"] as? JsonPrimitive)?.booleanOrNull
        if (failed == true) return null
        val ip = prim(root, "ip") ?: return null
        val code = prim(root, "country_code")
            ?: prim(root, "country")?.takeIf { it.length == 2 }
            ?: return null
        if (code.length != 2 || code.any { it !in 'A'..'Z' && it !in 'a'..'z' }) return null
        val country = prim(root, "country_name")
            ?: prim(root, "country")?.takeIf { it.length != 2 }
            ?: code.uppercase(Locale.US)
        val city = prim(root, "city")?.takeIf { it.isNotBlank() }
        val conn = root["connection"] as? JsonObject
        val isp = conn?.let { prim(it, "isp") } ?: prim(root, "org") ?: prim(root, "organization")
        val asnNum = longOf(conn, "asn") ?: longOf(root, "asn")
        return ExitInfo(
            ip = ip,
            countryCode = code.uppercase(Locale.US),
            country = country,
            city = city,
            isp = isp?.takeIf { it.isNotBlank() },
            asn = asnNum?.let { "AS$it" },
            atMs = atMs,
        )
    }

    fun matchRu(packageName: String): RuMatch? {
        val p = packageName.trim().lowercase(Locale.US)
        if (p.isEmpty()) return null
        for (rule in RULES) {
            val hit = if (rule.prefix) p.startsWith(rule.id) else p == rule.id
            if (hit) return RuMatch(rule.category)
        }
        if (p.startsWith("ru.") && p.length > 3) return RuMatch("пакет ru.*")
        return null
    }

    /**
     * @param trafficByUid null, если доступ к статистике не выдан. Иначе байты uid за окно;
     * отсутствующий uid — ноль, не «неизвестно».
     */
    fun mergeApps(
        installed: List<InstalledRef>,
        trafficByUid: Map<Int, Pair<Long, Long>>?,
        filter: AppFilter,
        query: String,
    ): List<AppRow> {
        if (filter == AppFilter.ACTIVE && trafficByUid == null) return emptyList()
        val q = query.trim().lowercase(Locale.US)
        val rows = ArrayList<AppRow>(installed.size)
        val seen = HashSet<String>(installed.size)
        for (app in installed) {
            if (!seen.add(app.packageName)) continue
            val ru = matchRu(app.packageName)
            val traffic = trafficByUid?.get(app.uid)
            val rx = if (trafficByUid == null) null else traffic?.first ?: 0L
            val tx = if (trafficByUid == null) null else traffic?.second ?: 0L
            val row = AppRow(app.packageName, app.label.ifBlank { app.packageName }, app.uid, rx, tx, ru)
            if (filter == AppFilter.RU && ru == null) continue
            if (filter == AppFilter.ACTIVE && (rx ?: 0L) + (tx ?: 0L) <= 0L) continue
            if (q.isNotEmpty() && q !in row.label.lowercase(Locale.US) && q !in row.packageName.lowercase(Locale.US)) continue
            rows.add(row)
        }
        rows.sortWith(compareByDescending<AppRow> { (it.rx ?: 0L) + (it.tx ?: 0L) }.thenBy { it.label.lowercase(Locale.US) })
        return rows
    }

    private fun prim(o: JsonObject?, key: String): String? {
        if (o == null) return null
        return (o[key] as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() && it != "null" }
    }

    private fun longOf(o: JsonObject?, key: String): Long? {
        val p = (o?.get(key) as? JsonPrimitive) ?: return null
        p.longOrNull?.let { return it }
        val text = p.contentOrNull?.trim().orEmpty().removePrefix("AS").removePrefix("as").trim()
        return text.toLongOrNull()
    }

    private data class Rule(val prefix: Boolean, val id: String, val category: String)

    /** Публичные id и префиксы. Эвристика ru.* добирает остальное. */
    private val RULES = listOf(
        Rule(false, "ru.sberbankmobile", "банк"),
        Rule(true, "ru.sberbank.", "банк"),
        Rule(true, "com.idamob.tinkoff.", "банк"),
        Rule(false, "ru.vtb24.mobilebanking.android", "банк"),
        Rule(true, "ru.vtb.", "банк"),
        Rule(true, "ru.alfabank.", "банк"),
        Rule(true, "ru.gazprombank.", "банк"),
        Rule(true, "ru.raiffeisen.", "банк"),
        Rule(false, "ru.oneme.app", "мессенджер"),
        Rule(true, "com.vkontakte.", "соцсеть"),
        Rule(true, "ru.ok.", "соцсеть"),
        Rule(false, "ru.rostel", "госуслуги"),
        Rule(true, "ru.rostel.", "госуслуги"),
        Rule(true, "ru.fns.", "госуслуги"),
        Rule(true, "ru.yandex.", "яндекс"),
        Rule(true, "com.yandex.", "яндекс"),
        Rule(true, "ru.mts.", "оператор"),
        Rule(true, "ru.megafon.", "оператор"),
        Rule(true, "ru.beeline.", "оператор"),
        Rule(true, "ru.tele2.", "оператор"),
        Rule(true, "ru.ozon.", "маркетплейс"),
        Rule(true, "com.wildberries.", "маркетплейс"),
        Rule(true, "com.avito.", "маркетплейс"),
        Rule(false, "ru.kinopoisk", "сервис"),
        Rule(true, "ru.kinopoisk.", "сервис"),
        Rule(true, "ru.dublgis.", "сервис"),
        Rule(false, "ru.vk.store", "магазин"),
        Rule(true, "ru.vk.store.", "магазин"),
    )
}
