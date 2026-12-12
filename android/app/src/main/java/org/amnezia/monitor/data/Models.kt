package org.amnezia.monitor.data

import kotlinx.serialization.Serializable

/** Одна сохранённая панель. Токен — секрет чтения, не пароль SSH. */
@Serializable
data class Endpoint(
    val id: String,
    val label: String = "",
    val baseUrl: String,
    val token: String = "",
)

/**
 * Сервер из резервной копии или vpn:// AmneziaVPN.
 * Пароль SSH и ключ лежат только в зашифрованных настройках. Ключи VPN сюда не копируются.
 */
@Serializable
data class ImportedServer(
    val id: String,
    val name: String,
    val host: String,
    val port: Int = 22,
    val user: String = "root",
    val password: String = "",
    val privateKey: String = "",
    /** Страна для оформления (код ISO, "" — автоматически по названию). */
    val country: String = "",
) {
    val hasSshAuth: Boolean get() = password.isNotBlank() || privateKey.isNotBlank()
}

@Serializable
data class AppSettings(
    val endpoints: List<Endpoint> = emptyList(),
    val activeId: String? = null,
    val intervalSec: Int = 60,
    val imported: List<ImportedServer> = emptyList(),
    /** Анимации оформления (фон, лепестки, «дыхание» героини). */
    val animations: Boolean = true,
    /** Страна сервера по IP через ip-api.com — выключено по умолчанию. */
    val geoip: Boolean = false,
    /** Снимки conntrack на прямых SSH-серверах. Выключено, пока пользователь не включит. */
    val ruWatch: Boolean = false,
    /** Фоновый опрос, пока приложение закрыто. Выключено по умолчанию. */
    val backgroundPoll: Boolean = false,
    val backgroundMinutes: Int = 30,
    /** Локальное уведомление, если сервер упал или сменился вердикт блокировки. */
    val notifyChanges: Boolean = false,
    /** Код страны закреплённой героини. Пусто — авто по серверу или VPN. */
    val themeOverride: String = "",
    /** Доля российского трафика на зарубежном сервере, после которой пишем предупреждение. */
    val ruRiskPct: Int = 20,
) {
    val active: Endpoint?
        get() = endpoints.firstOrNull { it.id == activeId } ?: endpoints.firstOrNull()

    fun normalized(): AppSettings {
        val list = endpoints.take(20)
        val activeOk = list.firstOrNull { it.id == activeId }?.id ?: list.firstOrNull()?.id
        return copy(
            endpoints = list,
            activeId = activeOk,
            intervalSec = intervalSec.coerceIn(15, 300),
            imported = imported.take(32),
            ruRiskPct = ruRiskPct.coerceIn(1, 100),
        )
    }
}

@Serializable
data class ServerSummary(
    val name: String,
    val host: String?,
    val status: String,
    val ageSec: Double?,
    val tcpMs: Double?,
    val cpu: Double?,
    val mem: Double?,
    val peersOnline: Int?,
    val peersTotal: Int?,
    val rxBps: Double?,
    val txBps: Double?,
    val error: String?,
    val localId: String? = null,
    val hostKey: HostKeyMismatch? = null,
    /** Последняя проверка блокировок на ПК (только чтение): ok, blocked_ru, down, partial, unknown. */
    val blockVerdict: String? = null,
    val blockTs: Double? = null,
    /** Страна из панели ПК (поле theme.country) — null, если панель старая и не прислала. */
    val panelCountry: String? = null,
    val panelCountrySource: String? = null,
    /** Итоговое оформление (заполняет MonitorViewModel). */
    val theme: ThemeInfo? = null,
    /** plain / headers / awg / unknown — оценка интерфейса, не отдельного клиента. */
    val exposure: String? = null,
    val exposureNote: String? = null,
    /** Прошлый удачный снимок оставлен: свежий опрос не ответил. */
    val staleNote: String? = null,
)

@Serializable
data class Current(
    val status: String,
    val error: String?,
    val ageSec: Double? = null,
    val tcpMs: Double? = null,
    val pingMs: Double? = null,
    val availability: Double? = null,
    val latencyAvg: Double? = null,
    val uptimeSec: Double? = null,
    val load1: Double? = null,
    val nproc: Int? = null,
    val cpu: Double? = null,
    val mem: Double? = null,
    val memUsed: Double? = null,
    val memTotal: Double? = null,
    val rxBps: Double? = null,
    val txBps: Double? = null,
    val stale: Boolean = false,
)

@Serializable
data class Series(
    val cpu: List<Double?>,
    val mem: List<Double?>,
    val online: List<Double?>,
    val downBytes: List<Double?>,
    val upBytes: List<Double?>,
)

@Serializable
data class ContainerRow(
    val name: String,
    val type: String?,
    val up: Boolean,
    val status: String?,
)

@Serializable
data class UserRow(
    val client: String,
    val pubkey: String?,
    val container: String?,
    val online: Boolean,
    val handshakeAge: Double?,
    val endpoint: String?,
    val rateDown: Double?,
    val rateUp: Double?,
    val spark: List<Double>,
    val down24h: Double,
    val up24h: Double,
    val downTotal: Double?,
    val upTotal: Double?,
    val exposure: String? = null,
    val exposureNote: String? = null,
)

@Serializable
data class DnsSite(val site: String, val count: Int)

@Serializable
data class DnsUser(val client: String, val total: Int, val top: List<DnsSite>)

/** Один домен клиента: сколько раз резолвили и когда был последний запрос. */
@Serializable
data class DnsDomain(
    val domain: String,
    val site: String,
    val count: Int,
    val lastTs: Double?,
)

/** Кто спрашивал домен — для обратного вида. */
@Serializable
data class DnsWho(
    val client: String,
    val count: Int,
    val lastTs: Double?,
    val mapped: Boolean,
)

@Serializable
data class DnsClientActivity(
    val client: String,
    val total: Int,
    val lastTs: Double?,
    val mapped: Boolean,
    val ips: List<String>,
    val domains: List<DnsDomain>,
    val domainsTotal: Int,
    val truncated: Boolean,
)

@Serializable
data class DnsDomainActivity(
    val domain: String,
    val site: String,
    val count: Int,
    val lastTs: Double?,
    val clients: List<DnsWho>,
    val clientsTotal: Int,
)

@Serializable
data class DnsInfo(
    val status: String,
    val note: String?,
    val queries: Int?,
    val top: List<DnsSite>,
    val perUser: List<DnsUser>,
    val clients: List<DnsClientActivity> = emptyList(),
    val domains: List<DnsDomainActivity> = emptyList(),
    val unmappedQueries: Int = 0,
    val domainsTotal: Int = 0,
    val domainsTruncated: Boolean = false,
)

@Serializable
data class EventRow(val ts: Double, val kind: String?, val message: String)

@Serializable
data class CorrMark(val ts: Double, val kind: String)

@Serializable
data class CorrClient(val client: String, val exposure: String?, val marks: List<CorrMark>)

@Serializable
data class CorrBlock(val ts: Double, val verdict: String, val worsened: Boolean)

@Serializable
data class CorrHit(
    val client: String,
    val kind: String,
    val ts: Double,
    val lagSec: Double,
    val soon: Boolean,
)

@Serializable
data class CorrMatch(val ts: Double, val verdict: String, val prev: String?, val hits: List<CorrHit>)

@Serializable
data class Correlation(
    val since: Double,
    val now: Double,
    val blocks: List<CorrBlock>,
    val clients: List<CorrClient>,
    val matches: List<CorrMatch>,
    val note: String?,
)

@Serializable
data class RuClient(val client: String, val flows: Int, val top: List<String> = emptyList())

@Serializable
data class ServerDetail(
    val name: String,
    val host: String?,
    val current: Current,
    val containers: List<ContainerRow>,
    val series: Series?,
    val users: List<UserRow>,
    val down24h: Double?,
    val up24h: Double?,
    val dns: DnsInfo,
    val events: List<EventRow>,
    val correlation: Correlation? = null,
    val ruClients: List<RuClient> = emptyList(),
)

data class Health(val ok: Boolean, val app: String?)

class ApiException(val code: Int, message: String) : Exception(message)
