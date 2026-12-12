package org.amnezia.monitor

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import org.amnezia.monitor.data.ApiJson
import org.amnezia.monitor.data.AmneziaImport
import org.amnezia.monitor.data.AppUpdate
import org.amnezia.monitor.data.AppUpdater
import org.amnezia.monitor.data.AppSettings
import org.amnezia.monitor.data.CountryDetect
import org.amnezia.monitor.data.GeoIp
import org.amnezia.monitor.data.ThemeInfo
import org.amnezia.monitor.data.Endpoint
import org.amnezia.monitor.data.HostKeyBook
import org.amnezia.monitor.data.ImportedServer
import org.amnezia.monitor.data.MonitorApi
import org.amnezia.monitor.data.ProbePrev
import org.amnezia.monitor.data.ServerDetail
import org.amnezia.monitor.data.ServerSummary
import org.amnezia.monitor.data.SettingsStore
import org.amnezia.monitor.data.Advice
import org.amnezia.monitor.data.BlockCheckProbe
import org.amnezia.monitor.data.PhoneVpn
import org.amnezia.monitor.data.PhoneVpnProbe
import org.amnezia.monitor.data.VpnExitStore
import org.amnezia.monitor.data.PollMerge
import org.amnezia.monitor.data.SettingsBackup
import org.amnezia.monitor.data.RuTraffic
import org.amnezia.monitor.data.SnapshotCache
import org.amnezia.monitor.data.SshProbe
import org.amnezia.monitor.data.LocalHistory
import org.amnezia.monitor.widget.BackgroundPoll
import org.amnezia.monitor.widget.StatusWidget
import java.io.File
import org.amnezia.monitor.data.fmtClock
import org.amnezia.monitor.data.friendlyError
import java.io.ByteArrayOutputStream
import java.util.ArrayDeque
import java.util.UUID

data class HeroBannerUi(
    val theme: ThemeInfo,
    val title: String,
    val subtitle: String,
    val fanKeys: List<String> = emptyList(),
)

data class HomeUi(
    val servers: List<ServerSummary> = emptyList(),
    val loading: Boolean = false,
    val refreshing: Boolean = false,
    val error: String? = null,
    val updatedAt: Long? = null,
    val hasEndpoint: Boolean = false,
    val endpointLabel: String = "",
    val ruNote: String? = null,
    val cachedAt: Long? = null,
    val fromCache: Boolean = false,
    val quietRefresh: Boolean = false,
    val selectedTab: String = "__all__",
)

data class DetailUi(
    val detail: ServerDetail? = null,
    val loading: Boolean = false,
    val refreshing: Boolean = false,
    val error: String? = null,
    val hours: Int = 24,
)

/** Состояние обновления с GitHub. Установка — только после нажатия «Обновить». */
data class UpdateUi(
    val current: String = "",
    val autoCheck: Boolean = true,
    val checking: Boolean = false,
    val release: AppUpdate.Release? = null,
    val available: Boolean = false,
    val skipped: Boolean = false,
    val downloading: Boolean = false,
    val progress: Float? = null,
    val error: String? = null,
    val message: String? = null,
    val upToDate: Boolean = false,
    /** Показывать окно «Доступна новая версия» (при запуске, пока не закрыли). */
    val prompt: Boolean = false,
)

class MonitorViewModel(
    app: Application,
    private val store: SettingsStore,
    private val api: MonitorApi,
) : AndroidViewModel(app) {

    var settings by mutableStateOf(store.state.value)
        private set
    var home by mutableStateOf(HomeUi())
        private set
    var detail by mutableStateOf(DetailUi())
        private set

    var importMessage by mutableStateOf<String?>(null)
        private set

    private val updPrefs = app.getSharedPreferences("update_state", android.content.Context.MODE_PRIVATE)
    private val updater = AppUpdater(File(app.cacheDir, "updates"), userAgent = "AmneziaMonitor-Android/" + currentVersion(app))
    var update by mutableStateOf(
        UpdateUi(current = currentVersion(app), autoCheck = updPrefs.getBoolean("auto", true)),
    )
        private set
    /** Проверенный APK, готовый к передаче системному установщику. */
    var pendingInstall by mutableStateOf<File?>(null)
        private set
    private var readyApk: File? = null

    /** Итог «Доверять новому ключу» для баннера на главном экране. */
    var hostKeyMessage by mutableStateOf<String?>(null)
        private set

    /** VPN на этом телефоне. Список приложений живёт только здесь и на экране. */
    var phone by mutableStateOf(PhoneVpn.PhoneUi())
        private set

    /** Разовая проверка блокировки: id сервера → подпись. Пусто, пока кнопку не нажали. */
    var blockChecks by mutableStateOf(mapOf<String, String>())
        private set
    var blockBusy by mutableStateOf(setOf<String>())
        private set
    var riskNotes by mutableStateOf(mapOf<String, String>())
        private set

    private val gate = Mutex()
    private var loop: Job? = null
    private var refreshJob: Job? = null
    private var refreshAgain = false
    private var foreground = false
    private var openServer: String? = null
    private var openLocal: String? = null
    private var hours: Int = 24
    private val localSnaps = mutableMapOf<String, ServerDetail>()
    private val probePrev = mutableMapOf<String, ProbePrev>()
    private val geo = GeoIp(app)
    /** История прямых (импортированных) серверов — для графиков и доступности, как у панели ПК. */
    private val history = LocalHistory(File(app.filesDir, "local_history.v1"))
    private val snapshotFile = File(app.filesDir, SnapshotCache.FILE)
    private val uiPrefs = app.getSharedPreferences("ui_state", android.content.Context.MODE_PRIVATE)
    private val geoPending = mutableSetOf<String>()
    private var dropSessions: Job? = null
    private var phoneJob: Job? = null
    private var speedJob: Job? = null
    private val phoneGate = Mutex()
    private var latencyBuf = emptyList<Double?>()
    private var lastTraffic: PhoneVpn.TrafficPoint? = null
    private var sessionRx = 0L
    private var sessionTx = 0L
    private var installedCache = emptyList<PhoneVpn.InstalledRef>()
    private var trafficCache: Map<Int, Pair<Long, Long>>? = null
    private var trafficReady = false
    private var phoneTicks = 0
    private val switchLines = ArrayDeque<String>()
    private var vpnJob: Job? = null
    private var netKick: Job? = null
    private var idleExit: PhoneVpn.ExitInfo? = null
    private var idleAt = 0L
    private var lastWidgetLabel: String? = null
    private var vpnCallback: ConnectivityManager.NetworkCallback? = null
    private var defaultCallback: ConnectivityManager.NetworkCallback? = null
    private val riskSeen = mutableMapOf<String, Long>()

    init {
        val cached = SnapshotCache.load(snapshotFile)
        val tab = uiPrefs.getString("home_tab", ALL_TAB) ?: ALL_TAB
        if (cached != null) {
            cached.localSnaps.forEach { (id, snap) -> localSnaps[id] = snap }
            cached.probePrev.forEach { (id, prev) -> probePrev[id] = SnapshotCache.toPrev(prev) }
            val cfg = store.state.value
            home = HomeUi(
                servers = withThemes(cached.servers, cfg),
                ruNote = cached.ruNote,
                cachedAt = cached.cachedAt,
                updatedAt = cached.cachedAt,
                fromCache = true,
                quietRefresh = true,
                refreshing = false,
                loading = false,
                hasEndpoint = cached.servers.isNotEmpty() || cfg.active != null || cfg.imported.isNotEmpty(),
                endpointLabel = cfg.active?.let { it.label.ifBlank { it.baseUrl } }
                    ?: if (cfg.imported.isNotEmpty()) "AmneziaVPN" else "",
                selectedTab = tab,
            )
        } else {
            home = home.copy(selectedTab = tab)
        }
        viewModelScope.launch {
            store.state.collect { next ->
                val prev = settings
                settings = next
                BackgroundPoll.sync(getApplication(), next)
                // Оформление (анимации, GeoIP, страна) не требует нового опроса серверов
                if (appearanceOnly(prev, next) && prev !== next) {
                    home = home.copy(servers = withThemes(home.servers, next))
                    return@collect
                }
                val ep = next.active
                home = home.copy(
                    hasEndpoint = ep != null || next.imported.isNotEmpty(),
                    endpointLabel = when {
                        ep != null -> ep.label.ifBlank { ep.baseUrl }
                        next.imported.isNotEmpty() -> "AmneziaVPN"
                        else -> ""
                    },
                )
                if (foreground) restartLoop()
            }
        }
    }

    fun setForeground(on: Boolean) {
        foreground = on
        if (on) {
            dropSessions?.cancel()
            restartLoop()
        } else {
            loop?.cancel()
            phoneJob?.cancel()
            phoneJob = null
            speedJob?.cancel()
            viewModelScope.launch(Dispatchers.IO) { history.save(force = true) }
            dropSessions = viewModelScope.launch {
                refreshJob?.join()
                delay(20_000)
                if (!foreground) SshProbe.closeSessions()
            }
        }
        syncPhoneWatch()
        syncVpnWatch()
    }

    override fun onCleared() {
        unregisterNet()
        SshProbe.closeSessions()
        super.onCleared()
    }

    fun selectTab(id: String) {
        uiPrefs.edit().putString("home_tab", id).apply()
        home = home.copy(selectedTab = id)
        syncPhoneWatch()
    }

    fun refreshPhone() {
        viewModelScope.launch { samplePhone(full = true, forceExit = true) }
    }

    /** Обновить страну VPN, не трогая опрос серверов. */
    fun refreshVpnCountry() {
        viewModelScope.launch { sampleVpnCountry(force = true) }
    }

    fun setPhoneFilter(filter: PhoneVpn.AppFilter) {
        phone = phone.copy(filter = filter)
        publishPhoneApps()
    }

    fun setPhoneWindow(window: PhoneVpn.UsageWindow) {
        phone = phone.copy(window = window)
        trafficReady = false
        viewModelScope.launch { samplePhone(full = false, reloadUsage = true) }
    }

    fun setPhoneQuery(query: String) {
        phone = phone.copy(query = query.take(80))
        publishPhoneApps()
    }

    /** Кнопка «Тест скорости». Сама не запускается. */
    fun startSpeedTest() {
        if (speedJob?.isActive == true) return
        speedJob = viewModelScope.launch(Dispatchers.IO) {
            withContext(Dispatchers.Main) { phone = phone.copy(speedTesting = true, speedError = null) }
            val (mbps, err) = PhoneVpnProbe.speedTest()
            withContext(Dispatchers.Main) { phone = phone.copy(speedTesting = false, speedMbps = mbps, speedError = err) }
        }
    }

    private fun syncPhoneWatch() {
        val want = foreground && home.selectedTab == PHONE_TAB
        if (!want) {
            phoneJob?.cancel()
            phoneJob = null
            return
        }
        if (phoneJob?.isActive == true) return
        lastTraffic = null
        sessionRx = 0L
        sessionTx = 0L
        phoneTicks = 0
        phoneJob = viewModelScope.launch {
            phone = phone.copy(sampling = true, sessionRx = 0L, sessionTx = 0L, rxBps = null, txBps = null)
            samplePhone(full = true)
            while (isActive) {
                delay(4_000)
                samplePhone(full = false)
            }
        }
    }

    private fun publishPhoneApps() {
        val traffic = if (phone.usageGranted) trafficCache else null
        phone = phone.copy(apps = PhoneVpn.mergeApps(installedCache, traffic, phone.filter, phone.query))
    }

    private suspend fun samplePhone(full: Boolean, reloadUsage: Boolean = false, forceExit: Boolean = false) {
        phoneGate.withLock {
            val ctx = getApplication<Application>()
            val now = System.currentTimeMillis()
            val tunnel0 = PhoneVpnProbe.tunnel(ctx)
            val rtt = PhoneVpnProbe.rtt()
            val tunnel = tunnel0.copy(reachable = if (tunnel0.active) rtt != null else null)
            val totals = PhoneVpnProbe.totals(now)
            val step = PhoneVpn.stepTraffic(lastTraffic, totals, sessionRx, sessionTx)
            if (totals.rxBytes >= 0 && totals.txBytes >= 0) lastTraffic = totals
            sessionRx = step.sessionRx
            sessionTx = step.sessionTx
            latencyBuf = PhoneVpn.pushLatency(latencyBuf, rtt)
            phoneTicks++
            val paint = resolveExit(tunnel, now, force = forceExit, allowIdle = true)
            val granted = PhoneVpnProbe.usageGranted(ctx)
            if (full || installedCache.isEmpty()) {
                installedCache = try {
                    PhoneVpnProbe.installed(ctx)
                } catch (_: Exception) {
                    emptyList()
                }
            }
            var usageError = phone.usageError
            val windowMs = phone.window.ms
            if (granted && (full || reloadUsage || !trafficReady)) {
                val (map, err) = PhoneVpnProbe.usage(ctx, now - windowMs, now)
                trafficCache = map
                trafficReady = true
                usageError = err
            }
            if (!granted) {
                trafficCache = null
                trafficReady = false
                usageError = null
            }
            val lines = switchLines.toList()
            val latency = latencyBuf
            val jitter = PhoneVpn.jitterMs(latency)
            withContext(Dispatchers.Main) {
                val traffic = if (granted) trafficCache else null
                phone = phone.copy(
                    tunnel = tunnel,
                    sampling = false,
                    sampledAt = now,
                    exit = paint.exit,
                    exitError = paint.error,
                    exitBoundKey = paint.boundKey,
                    switches = lines,
                    latency = latency,
                    jitterMs = jitter,
                    rxBps = step.rxBps,
                    txBps = step.txBps,
                    sessionRx = sessionRx,
                    sessionTx = sessionTx,
                    usageGranted = granted,
                    usageError = usageError,
                    apps = PhoneVpn.mergeApps(installedCache, traffic, phone.filter, phone.query),
                )
                pushWidget()
            }
        }
    }

    /** Снимок прямого сервера с графиками и доступностью за выбранный период. */
    private fun localDetail(id: String): ServerDetail? {
        val snap = localSnaps[id] ?: return null
        val now = System.currentTimeMillis() / 1000
        val (avail, lat) = history.stats(id, hours, now)
        return snap.copy(
            series = history.series(id, hours, now),
            current = snap.current.copy(availability = avail, latencyAvg = lat),
        )
    }

    fun watchDetail(name: String?) {
        openLocal = null
        openServer = name
        if (name != null) {
            viewModelScope.launch { refreshDetail(manual = detail.detail?.name != name) }
        }
    }

    fun watchLocal(id: String?) {
        openServer = null
        openLocal = id
        if (id == null) return
        val snap = localDetail(id)
        if (snap != null) detail = DetailUi(detail = snap, hours = hours)
    }

    /** Уход с экрана сервера. При переключении A → B экран A закрывается позже — не сбрасываем B. */
    fun unwatch(name: String? = null, localId: String? = null) {
        if (name != null && openServer == name) openServer = null
        if (localId != null && openLocal == localId) openLocal = null
    }

    fun setHours(value: Int) {
        val h = value.coerceIn(1, 168)
        if (h == hours) return
        hours = h
        detail = detail.copy(hours = h)
        openLocal?.let { id ->
            localDetail(id)?.let { detail = detail.copy(detail = it) }
            return
        }
        viewModelScope.launch { refreshDetail(manual = true) }
    }

    fun importText(text: String) {
        viewModelScope.launch {
            try {
                applyImport(text)
            } catch (e: Exception) {
                importMessage = e.message ?: "Не удалось прочитать конфиг"
            }
        }
    }

    fun importUri(uri: Uri) {
        viewModelScope.launch {
            try {
                val text = withContext(Dispatchers.IO) { readUri(uri) }
                applyImport(text)
            } catch (e: Exception) {
                importMessage = e.message ?: "Не удалось открыть файл"
            }
        }
    }

    fun deleteImported(id: String) {
        SshProbe.closeSession(id)
        localSnaps.remove(id)
        probePrev.remove(id)
        history.forget(id)
        store.update { cur -> cur.copy(imported = cur.imported.filterNot { it.id == id }) }
        if (openLocal == id) openLocal = null
    }

    private fun applyImport(text: String) {
        val parsed = AmneziaImport.parse(text)
        var added = 0
        store.update { cur ->
            val before = cur.imported.map { it.host.lowercase() to it.port }.toSet()
            val merged = AmneziaImport.merge(cur.imported, parsed) { newId() }
            added = merged.count { (it.host.lowercase() to it.port) !in before }
            cur.copy(imported = merged)
        }
        val withSsh = parsed.count { it.hasSshAuth }
        importMessage = "Серверов в файле: ${parsed.size}. Новых адресов: $added. С паролем SSH: $withSsh."
    }

    private fun readUri(uri: Uri): String {
        val app = getApplication<Application>()
        app.contentResolver.openInputStream(uri)?.use { input ->
            val buf = ByteArrayOutputStream()
            val tmp = ByteArray(8192)
            var total = 0
            while (true) {
                val n = input.read(tmp)
                if (n < 0) break
                total += n
                if (total > 1_500_000) throw IllegalArgumentException("Файл слишком большой")
                buf.write(tmp, 0, n)
            }
            return buf.toString(Charsets.UTF_8.name())
        } ?: throw IllegalArgumentException("Не удалось открыть файл")
    }

    /** Изменились только поля оформления — опрос не перезапускаем. */
    private fun appearanceOnly(a: AppSettings, b: AppSettings): Boolean =
        a.copy(
            animations = b.animations,
            geoip = b.geoip,
            themeOverride = b.themeOverride,
            imported = a.imported.map { it.copy(country = "") },
        ) == b.copy(imported = b.imported.map { it.copy(country = "") })

    fun setAnimations(on: Boolean) = store.update { it.copy(animations = on) }

    fun setGeoip(on: Boolean) = store.update { it.copy(geoip = on) }

    fun setThemeOverride(code: String) = store.update { it.copy(themeOverride = CountryDetect.pinCode(code)) }

    fun setRuWatch(on: Boolean) = store.update { it.copy(ruWatch = on) }

    fun setRuRisk(pct: Int) = store.update { it.copy(ruRiskPct = pct.coerceIn(1, 100)) }

    fun checkBlock(server: ServerSummary) {
        val host = server.host?.trim().orEmpty()
        if (host.isEmpty()) return
        val id = server.localId ?: "dash:${server.name}"
        if (id in blockBusy) return
        viewModelScope.launch(Dispatchers.IO) {
            withContext(Dispatchers.Main) { blockBusy = blockBusy + id }
            val port = settings.imported.firstOrNull { it.id == server.localId }?.port ?: 22
            val verdict = BlockCheckProbe.check(host, port)
            val title = Advice.blockTitle(verdict)
            withContext(Dispatchers.Main) {
                blockBusy = blockBusy - id
                blockChecks = blockChecks + (id to title)
            }
        }
    }

    fun ruDomainsText(): String {
        val domains = mutableListOf<String>()
        for (snap in localSnaps.values) {
            for (c in snap.ruClients) domains.addAll(c.top)
            for (c in snap.dns.clients) domains.addAll(c.domains.map { it.domain })
        }
        return Advice.ruDomains(domains).joinToString("\n")
    }

    fun ruAppsText(): String = Advice.formatApps(phone.apps)

    fun ruAppsJson(): String = Advice.formatPackagesJson(phone.apps)

    fun exportSettings(passphrase: String): String {
        val payload = kotlinx.serialization.json.Json { encodeDefaults = true }
            .encodeToString(AppSettings.serializer(), settings)
        return SettingsBackup.seal(payload, passphrase)
    }

    fun importSettings(text: String, passphrase: String) {
        val plain = SettingsBackup.open(text, passphrase)
        val next = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }
            .decodeFromString(AppSettings.serializer(), plain)
        store.update { next.normalized() }
    }

    private fun noteLocalRisk(srv: ImportedServer, detail: ServerDetail) {
        val pct = curSettings().ruRiskPct
        val now = System.currentTimeMillis()
        var lastLine: String? = null
        for (c in detail.dns.clients) {
            val domains = c.domains.map { it.domain }
            val ru = c.domains.filter { RuTraffic.domainIsRu(it.domain) }.sumOf { it.count }
            val hit = Advice.assess(c.client, srv.country.ifBlank { null }, ru, c.total, domains, pct) ?: continue
            val key = srv.id + "\n" + hit.client
            if (!Advice.allowEvent(riskSeen[key], now)) continue
            riskSeen[key] = now
            val text = "Клиент ${hit.client} на ${srv.name}: ${hit.reason}"
            lastLine = text
            if (curSettings().notifyChanges) org.amnezia.monitor.widget.notifyText(getApplication(), text)
        }
        if (lastLine != null) {
            val line = lastLine
            viewModelScope.launch(Dispatchers.Main) { riskNotes = riskNotes + (srv.id to line) }
        }
    }

    private fun curSettings(): AppSettings = settings

    fun setBackgroundPoll(on: Boolean) = store.update { it.copy(backgroundPoll = on) }

    fun setBackgroundMinutes(minutes: Int) = store.update { it.copy(backgroundMinutes = minutes) }

    fun setNotify(on: Boolean) = store.update { it.copy(notifyChanges = on) }

    fun setImportedCountry(id: String, country: String) = store.update { cur ->
        cur.copy(imported = cur.imported.map { if (it.id == id) it.copy(country = CountryDetect.normalize(country)) else it })
    }

    /** Оформление сервера: панель ПК (её поле theme) > вручную > по названию > GeoIP (если включён). */
    private fun themeOf(s: ServerSummary, cfg: AppSettings): ThemeInfo {
        val panel = s.panelCountry
        if (!panel.isNullOrEmpty()) return CountryDetect.theme(panel, s.panelCountrySource ?: "panel")
        val manual = s.localId?.let { id -> cfg.imported.firstOrNull { it.id == id }?.country }
        var geoCc: String? = null
        val host = s.host
        if (cfg.geoip && host != null && CountryDetect.isPublicIpv4(host)) {
            geoCc = geo.cached(host)
            if (geoCc == null && CountryDetect.normalize(manual).isEmpty() && CountryDetect.byName(s.name) == null) {
                scheduleGeo(host)
            }
        }
        return CountryDetect.themeFor(s.name, manual, geoCc)
    }

    private fun withThemes(list: List<ServerSummary>, cfg: AppSettings): List<ServerSummary> =
        list.map { it.copy(theme = themeOf(it, cfg)) }

    private fun scheduleGeo(host: String) {
        if (!geoPending.add(host)) return
        viewModelScope.launch {
            withContext(Dispatchers.IO) { geo.lookup(host) }
            geoPending.remove(host)
            home = home.copy(servers = withThemes(home.servers, store.state.value))
        }
    }

    /** Закреплённая героиня или null, если оформление следует за сервером / VPN. */
    fun pinnedTheme(): ThemeInfo? {
        val pin = CountryDetect.pinCode(settings.themeOverride)
        return if (pin.isEmpty()) null else CountryDetect.theme(pin, "manual")
    }

    /** Тема экрана с учётом ручного выбора в галерее. */
    fun visualTheme(auto: ThemeInfo): ThemeInfo = pinnedTheme() ?: auto

    /** Тема главного экрана: баннер (сервер, VPN или закреплённая героиня). */
    fun homeTheme(): ThemeInfo = homeBanner().theme

    /** Баннер героини под вкладками. На «Все серверы» — веер стран, на «VPN на телефоне» — выход или default. */
    fun homeBanner(): HeroBannerUi {
        val pin = pinnedTheme()
        val auto = autoBanner()
        if (pin == null) return auto
        return auto.copy(theme = pin, fanKeys = emptyList(), title = pin.countryName.ifBlank { "Amnezia" },
            subtitle = "тема выбрана вручную")
    }

    private fun autoBanner(): HeroBannerUi {
        val tab = home.selectedTab
        if (tab == PHONE_TAB) {
            val exit = PhoneVpn.shownVpnExit(
                phone.tunnel.active, phone.exit, phone.exitBoundKey, phone.tunnel.iface, phone.tunnel.addresses,
            )
            if (exit != null) {
                val t = CountryDetect.themeFor(null, manual = exit.countryCode)
                val place = listOfNotNull(exit.city?.takeIf { it.isNotBlank() }, exit.ip.takeIf { it.isNotBlank() })
                    .joinToString(" · ")
                val title = t.countryName.ifBlank {
                    PhoneVpn.russianCountryName(exit.countryCode, exit.country)
                }.ifBlank { "Amnezia" }
                return HeroBannerUi(t, title, if (place.isBlank()) "VPN активен" else "VPN · $place")
            }
            val sub = if (phone.tunnel.active) "VPN активен" else "VPN не подключён"
            return HeroBannerUi(CountryDetect.DEFAULT, "Amnezia", sub)
        }
        if (tab == ALL_TAB) {
            val keys = home.servers.map { it.theme?.key ?: "default" }.distinct().filter { it != "default" }
                .ifEmpty { listOf("default") }.take(4)
            val names = keys.mapNotNull { key ->
                val name = if (key == "default") "" else CountryDetect.theme(key, "name").countryName
                name.ifBlank { null }
            }
            val first = keys.first()
            val theme = if (first == "default") CountryDetect.DEFAULT else CountryDetect.theme(first, "name")
            val fan = if (keys.size > 1 && first != "default") keys else emptyList()
            val sub = if (names.isEmpty()) "сводка серверов" else names.joinToString(" · ")
            return HeroBannerUi(theme, "Все серверы", sub, fan)
        }
        val s = home.servers.firstOrNull { (it.localId ?: "dash:${it.name}") == tab }
            ?: return HeroBannerUi(CountryDetect.DEFAULT, "Amnezia", "neon latex")
        val t = s.theme ?: CountryDetect.themeFor(s.name, settings.imported.firstOrNull { it.id == s.localId }?.country)
        val bits = mutableListOf(s.name)
        when (s.status) {
            "up" -> bits += "онлайн"
            "down" -> bits += "недоступен"
            "nodata" -> bits += "нет данных"
        }
        s.tcpMs?.let { bits += org.amnezia.monitor.data.fmtMs(it) }
        return HeroBannerUi(t, t.countryName.ifBlank { "Amnezia" }, bits.joinToString(" · "))
    }

    /** Тема для экрана сервера (по имени из панели или id импортированного). */
    fun themeFor(name: String?, localId: String?): ThemeInfo {
        val s = home.servers.firstOrNull { if (localId != null) it.localId == localId else it.localId == null && it.name == name }
        return s?.theme ?: CountryDetect.themeFor(name ?: settings.imported.firstOrNull { it.id == localId }?.name,
            settings.imported.firstOrNull { it.id == localId }?.country)
    }

    fun pull() {
        requestRefresh(manual = true)
    }

    /** Второй запуск не отменяет текущий опрос: ручной дождётся очереди, автопропуск если уже идёт или данные свежие. */
    private fun requestRefresh(manual: Boolean) {
        if (refreshJob?.isActive == true) {
            if (manual) refreshAgain = true
            return
        }
        if (PollMerge.skipAuto(home.updatedAt, System.currentTimeMillis(), manual) && !home.fromCache) return
        refreshJob = viewModelScope.launch {
            refresh(manual)
            while (refreshAgain) {
                refreshAgain = false
                refresh(manual = true)
            }
        }
    }

    /**
     * Заменить сохранённый ключ хоста. Вызывается только после подтверждения в диалоге.
     * Ключ берётся с сервера заново и записывается, только если его отпечаток совпадает с тем,
     * что пользователь видел и подтвердил.
     */
    fun trustHostKey(server: ServerSummary) {
        val mm = server.hostKey ?: return
        viewModelScope.launch {
            val blob = withContext(Dispatchers.IO) {
                runCatching { SshProbe.fetchMatchingKey(mm.host, mm.port, mm.new.fingerprint) }.getOrNull()
            }
            if (blob == null) {
                hostKeyMessage = "Ключ ${mm.host} не заменён: сервер сейчас показывает другой ключ или недоступен."
                return@launch
            }
            gate.withLock {
                val keys = store.readHostKeys().toMutableMap()
                HostKeyBook.replace(keys, HostKeyBook.entryName(mm.host, mm.port), blob)
                store.writeHostKeys(keys)
            }
            hostKeyMessage = "Новый ключ ${mm.host} сохранён: ${mm.new.type} ${mm.new.fingerprint}"
            refresh(manual = true)
        }
    }

    fun clearHostKeyMessage() {
        hostKeyMessage = null
    }

    fun updateSettings(block: (AppSettings) -> AppSettings) = store.update(block)

    fun upsertEndpoint(ep: Endpoint, makeActive: Boolean) {
        store.update { cur ->
            val exists = cur.endpoints.any { it.id == ep.id }
            val list = if (exists) cur.endpoints.map { if (it.id == ep.id) ep else it } else cur.endpoints + ep
            cur.copy(
                endpoints = list,
                activeId = if (makeActive || cur.activeId == null) ep.id else cur.activeId,
            )
        }
    }

    fun deleteEndpoint(id: String) {
        store.update { cur ->
            val list = cur.endpoints.filterNot { it.id == id }
            cur.copy(endpoints = list, activeId = if (cur.activeId == id) list.firstOrNull()?.id else cur.activeId)
        }
    }

    fun setActive(id: String) = store.update { it.copy(activeId = id) }

    fun setInterval(sec: Int) = store.update { it.copy(intervalSec = sec) }

    fun newId(): String = UUID.randomUUID().toString()

    fun testEndpoint(ep: Endpoint, onResult: (String) -> Unit) {
        viewModelScope.launch {
            val msg = try {
                withContext(Dispatchers.IO) {
                    val health = api.health(ep)
                    if (!health.app.isNullOrBlank() && health.app != "amnezia-monitor") {
                        "Ответ не от Amnezia Monitor (${health.app})."
                    } else {
                        val n = api.servers(ep).size
                        "Связь есть. Серверов в панели: $n."
                    }
                }
            } catch (e: Exception) {
                friendlyError(e)
            }
            onResult(msg)
        }
    }

    private fun restartLoop() {
        loop?.cancel()
        val sec = store.state.value.intervalSec.coerceIn(15, 300)
        loop = viewModelScope.launch {
            while (isActive) {
                requestRefresh(manual = false)
                delay(sec * 1000L)
            }
        }
    }

    private suspend fun refresh(manual: Boolean) {
        gate.withLock {
            val cur = store.state.value
            val ep = cur.active
            val imported = cur.imported
            if (ep == null && imported.isEmpty()) {
                home = HomeUi()
                return
            }
            home = home.copy(
                hasEndpoint = true,
                endpointLabel = ep?.label?.ifBlank { ep.baseUrl } ?: "AmneziaVPN",
                refreshing = manual && home.servers.isNotEmpty(),
                quietRefresh = !manual && home.servers.isNotEmpty(),
                loading = home.servers.isEmpty(),
            )
            val name = openServer
            if (name != null && manual) {
                detail = detail.copy(refreshing = detail.detail != null, loading = detail.detail == null)
            }
            var dash = emptyList<ServerSummary>()
            var dashError: String? = null
            if (ep != null) {
                try {
                    dash = withContext(Dispatchers.IO) { api.servers(ep) }
                } catch (e: Exception) {
                    dashError = friendlyError(e)
                }
            }
            val covered = if (dashError == null && ep != null) {
                dash.mapNotNull { it.host?.lowercase() }.toSet()
            } else {
                emptySet()
            }
            var localOrder = emptyList<String>()
            var localUpdates = emptyMap<String, ServerSummary>()
            val baseline = home.servers
            if (imported.isNotEmpty()) {
                val keys = store.readHostKeys().toMutableMap()
                val targets = imported.filter { it.host.lowercase() !in covered }
                val nets = withContext(Dispatchers.IO) {
                    if (!cur.ruWatch) emptyList() else {
                        val f = File(getApplication<Application>().filesDir, "ru-delegated.txt")
                        if (f.isFile) RuTraffic.parseRipe(runCatching { f.readText() }.getOrDefault("")) else emptyList()
                    }
                }
                val results = linkedMapOf<String, ServerSummary>()
                val gateIo = Semaphore(4)
                localOrder = targets.map { it.id }
                fun publish(partial: Map<String, ServerSummary>) {
                    home = home.copy(
                        servers = withThemes(
                            PollMerge.merge(baseline, dash, dashError != null, targets.map { it.id }, partial),
                            cur,
                        ),
                        loading = false,
                        refreshing = manual,
                        quietRefresh = !manual,
                        fromCache = false,
                    )
                }
                withContext(Dispatchers.IO) {
                    coroutineScope {
                        targets.forEach { srv ->
                            launch {
                                gateIo.withPermit {
                                    val prevTs = probePrev[srv.id]?.tsMs
                                    val localKeys = synchronized(keys) { keys.toMutableMap() }
                                    val pingJob = async { SshProbe.icmpPing(srv.host) }
                                    val raw = SshProbe.poll(
                                        srv, probePrev[srv.id], localKeys,
                                        ruWatch = cur.ruWatch, ruNets = nets,
                                    )
                                    val ping = pingJob.await()
                                    val polled = raw.copy(
                                        detail = raw.detail.copy(current = raw.detail.current.copy(pingMs = ping)),
                                    )
                                    val shown = PollMerge.applyUpdate(
                                        baseline.firstOrNull { it.localId == srv.id },
                                        polled.summary,
                                    )
                                    synchronized(keys) {
                                        for ((k, v) in localKeys) keys[k] = v
                                        if (polled.summary.status == "up") {
                                            probePrev[srv.id] = polled.prev
                                            localSnaps[srv.id] = polled.detail
                                        }
                                    }
                                    if (polled.summary.status == "up") {
                                        history.record(srv.id, historySample(polled, prevTs))
                                        noteLocalRisk(srv, polled.detail)
                                    }
                                    val snapshot = synchronized(results) {
                                        results[srv.id] = shown
                                        results.toMap()
                                    }
                                    withContext(Dispatchers.Main) { publish(snapshot) }
                                }
                            }
                        }
                    }
                    history.save()
                }
                store.writeHostKeys(keys)
                localUpdates = results
            }
            val ruNote = if (ep != null && dashError == null) {
                try {
                    withContext(Dispatchers.IO) { ApiJson.ruSummary(api.overview(ep)) }
                } catch (_: Exception) {
                    null
                }
            } else {
                null
            }
            home = home.copy(
                servers = withThemes(
                    PollMerge.merge(baseline, dash, dashError != null, localOrder, localUpdates),
                    cur,
                ),
                error = dashError,
                updatedAt = System.currentTimeMillis(),
                loading = false,
                refreshing = false,
                quietRefresh = false,
                hasEndpoint = true,
                ruNote = ruNote ?: home.ruNote,
                fromCache = false,
                cachedAt = home.cachedAt,
            )
            persistSnapshot()
            val localId = openLocal
            if (localId != null) {
                val snap = localDetail(localId)
                if (snap != null) detail = DetailUi(detail = snap, hours = hours)
            } else if (name != null && ep != null && dashError == null) {
                loadDetailLocked(ep, name, manual)
            } else if (name != null && dashError != null) {
                detail = detail.copy(error = dashError, loading = false, refreshing = false, hours = hours)
            }
        }
    }

    private fun persistSnapshot() {
        val body = SnapshotCache.FileBody(
            cachedAt = System.currentTimeMillis(),
            servers = home.servers,
            localSnaps = localSnaps.toMap(),
            probePrev = probePrev.mapValues { SnapshotCache.fromPrev(it.value) },
            ruNote = home.ruNote,
        )
        viewModelScope.launch(Dispatchers.IO) {
            runCatching { SnapshotCache.save(snapshotFile, body) }
            StatusWidget.refresh(getApplication())
        }
    }

    private fun historySample(p: org.amnezia.monitor.data.LocalPoll, prevTs: Long?): LocalHistory.Sample {
        val c = p.detail.current
        // при ошибке опроса prev не меняется — время берём текущее
        val nowMs = if (p.summary.status == "up") p.prev.tsMs else System.currentTimeMillis()
        // трафик между опросами: скорость × время (длинные паузы — приложение было закрыто — не считаем)
        val dt = if (prevTs == null) null else ((nowMs - prevTs) / 1000.0).takeIf { it > 0 && it <= 900 }
        return LocalHistory.Sample(
            ts = nowMs / 1000,
            up = p.summary.status == "up",
            tcpMs = c.tcpMs,
            pingMs = c.pingMs,
            cpu = c.cpu,
            mem = c.mem,
            online = p.summary.peersOnline,
            downBytes = if (dt == null) null else c.txBps?.times(dt),
            upBytes = if (dt == null) null else c.rxBps?.times(dt),
        )
    }

    private suspend fun refreshDetail(manual: Boolean) {
        gate.withLock {
            val ep = store.state.value.active ?: return
            val name = openServer ?: return
            loadDetailLocked(ep, name, manual)
        }
    }

    private suspend fun loadDetailLocked(ep: Endpoint, name: String, manual: Boolean) {
        detail = detail.copy(
            hours = hours,
            loading = detail.detail == null || detail.detail?.name != name,
            refreshing = manual && detail.detail?.name == name,
            error = if (detail.detail?.name == name) detail.error else null,
        )
        try {
            val loaded = withContext(Dispatchers.IO) { api.server(ep, name, hours) }
            if (openServer != name) return
            detail = DetailUi(detail = loaded, hours = hours)
        } catch (e: Exception) {
            if (openServer != name) return
            detail = detail.copy(error = friendlyError(e), loading = false, refreshing = false, hours = hours)
        }
    }

    // ---- обновление приложения (GitHub Releases)
    fun startUpdateCheckOnLaunch() {
        if (!update.autoCheck) return
        if (System.currentTimeMillis() - updPrefs.getLong("last", 0) < 6 * 3600_000L) return
        checkUpdate(manual = false)
    }

    fun checkUpdate(manual: Boolean) {
        if (update.checking || update.downloading) return
        update = update.copy(checking = true, error = null, message = null, upToDate = false)
        viewModelScope.launch {
            try {
                val rel = updater.latest()
                updPrefs.edit().putLong("last", System.currentTimeMillis()).apply()
                val newer = AppUpdate.isNewer(rel.version, update.current)
                val skipped = newer && updPrefs.getString("skipped", "") == rel.version
                update = update.copy(
                    checking = false, release = rel, available = newer, skipped = skipped,
                    upToDate = !newer, prompt = newer && !skipped,
                )
            } catch (e: AppUpdate.UpdateException) {
                update = update.copy(checking = false, error = if (manual) e.message else null)
            } catch (e: Exception) {
                update = update.copy(checking = false, error = if (manual) "Не удалось проверить обновления" else null)
            }
        }
    }

    /** Нажатие «Обновить»: скачать, сверить SHA-256 и передать системному установщику. */
    fun installUpdate() {
        val rel = update.release ?: return
        if (update.downloading || !update.available) return
        readyApk?.takeIf { it.isFile }?.let { pendingInstall = it; return }
        update = update.copy(downloading = true, progress = 0f, error = null, message = null, prompt = false)
        viewModelScope.launch {
            try {
                val f = updater.download(rel) { done, total ->
                    update = update.copy(progress = if (total > 0) (done.toFloat() / total).coerceIn(0f, 1f) else null)
                }
                readyApk = f
                update = update.copy(downloading = false, progress = null, message = "Файл скачан, SHA-256 совпала. Подтвердите установку в окне Android.")
                pendingInstall = f
            } catch (e: AppUpdate.UpdateException) {
                update = update.copy(downloading = false, progress = null, error = e.message)
            } catch (e: Exception) {
                update = update.copy(downloading = false, progress = null, error = "Не удалось скачать обновление")
            }
        }
    }

    fun installHandled(message: String? = null) {
        pendingInstall = null
        if (message != null) update = update.copy(message = message)
    }

    fun dismissUpdatePrompt() { update = update.copy(prompt = false) }

    fun skipUpdate() {
        val rel = update.release ?: return
        updPrefs.edit().putString("skipped", rel.version).apply()
        update = update.copy(skipped = true, prompt = false)
    }

    fun unskipUpdate() {
        updPrefs.edit().remove("skipped").apply()
        update = update.copy(skipped = false)
    }

    fun setAutoUpdateCheck(on: Boolean) {
        updPrefs.edit().putBoolean("auto", on).apply()
        update = update.copy(autoCheck = on)
    }

    private data class ExitPaint(val exit: PhoneVpn.ExitInfo?, val error: String?, val boundKey: String)

    /**
     * Страна выхода. Кэш 90 с, сброс при смене туннеля и по кнопке обновления.
     * Запрос уходит в IO. Если VPN выключен, в кэш виджета страна не пишется.
     */
    private suspend fun resolveExit(
        tunnel: PhoneVpn.TunnelSnap,
        now: Long,
        force: Boolean,
        allowIdle: Boolean,
    ): ExitPaint {
        val ctx = getApplication<Application>()
        val active = tunnel.active
        val key = PhoneVpn.vpnIdentity(active, tunnel.iface, tunnel.addresses)
        val saved = VpnExitStore.read(ctx)
        if (!active) {
            if (saved.countryCode.isNotEmpty() || saved.vpnKey.isNotEmpty()) VpnExitStore.clear(ctx)
            if (phone.exitBoundKey.isNotEmpty()) {
                idleExit = null
                idleAt = 0L
            }
            if (!allowIdle) return ExitPaint(null, null, "")
            if (!force && idleExit != null && now - idleAt < PhoneVpn.EXIT_TTL_MS) {
                return ExitPaint(idleExit, null, "")
            }
            val looked = lookupExit()
            if (looked == null) {
                return if (idleExit != null) ExitPaint(idleExit, null, "")
                else ExitPaint(null, "не удалось узнать внешний адрес", "")
            }
            noteExitSwitch(looked, now)
            idleExit = looked
            idleAt = now
            return ExitPaint(looked, null, "")
        }
        val fresh = saved.countryCode.isNotEmpty() &&
            !PhoneVpn.needsExitLookup(key, saved.vpnKey, saved.atMs, now, force)
        if (fresh) {
            VpnExitStore.toExit(saved)?.let { return ExitPaint(it, null, key) }
        }
        if (phone.exitBoundKey.isNotEmpty() && saved.vpnKey != key) {
            withContext(Dispatchers.Main) { phone = phone.copy(exitBoundKey = "") }
        }
        val looked = lookupExit()
        if (looked == null) {
            val keep = VpnExitStore.toExit(saved)?.takeIf { saved.vpnKey == key }
            if (keep != null) return ExitPaint(keep, null, key)
            return ExitPaint(null, "не удалось узнать внешний адрес", "")
        }
        noteExitSwitch(looked, now)
        VpnExitStore.write(
            ctx,
            VpnExitStore.Saved(
                vpnKey = key,
                countryCode = looked.countryCode,
                country = looked.country,
                city = looked.city.orEmpty(),
                ip = looked.ip,
                atMs = now,
            ),
        )
        return ExitPaint(looked, null, key)
    }

    private suspend fun lookupExit(): PhoneVpn.ExitInfo? = withContext(Dispatchers.IO) {
        try {
            PhoneVpnProbe.lookupExit(System.currentTimeMillis())
        } catch (_: Exception) {
            null
        }
    }

    private fun noteExitSwitch(looked: PhoneVpn.ExitInfo, now: Long) {
        val prev = uiPrefs.getString("exit_cc", null)
        val sw = PhoneVpn.exitSwitch(prev, looked.countryCode, now)
        if (sw != null) {
            switchLines.addFirst(
                PhoneVpn.exitSwitchLine(
                    PhoneVpn.russianCountryName(sw.from),
                    PhoneVpn.russianCountryName(sw.to),
                    fmtClock(now).take(5),
                ),
            )
            while (switchLines.size > 8) switchLines.removeLast()
        }
        uiPrefs.edit().putString("exit_cc", looked.countryCode).apply()
    }

    /** Лёгкая проверка туннеля, когда вкладка «VPN на телефоне» закрыта. Опрос серверов не трогает. */
    private fun syncVpnWatch() {
        registerNet()
        if (!foreground) {
            vpnJob?.cancel()
            vpnJob = null
            return
        }
        if (vpnJob?.isActive == true) return
        vpnJob = viewModelScope.launch {
            while (isActive) {
                if (phoneJob?.isActive != true) sampleVpnCountry(force = false)
                delay(10_000)
            }
        }
    }

    private suspend fun sampleVpnCountry(force: Boolean) {
        phoneGate.withLock {
            if (phoneJob?.isActive == true && !force) return@withLock
            val ctx = getApplication<Application>()
            val tunnel0 = withContext(Dispatchers.IO) {
                try {
                    PhoneVpnProbe.tunnel(ctx)
                } catch (_: Exception) {
                    PhoneVpn.TunnelSnap()
                }
            }
            val now = System.currentTimeMillis()
            val onPhone = phoneJob?.isActive == true
            val tunnel = if (onPhone) {
                tunnel0.copy(reachable = if (tunnel0.active) phone.tunnel.reachable else null)
            } else {
                tunnel0
            }
            val paint = resolveExit(tunnel, now, force, allowIdle = onPhone)
            withContext(Dispatchers.Main) {
                phone = if (onPhone) {
                    phone.copy(
                        tunnel = phone.tunnel.copy(
                            active = tunnel.active,
                            iface = tunnel.iface,
                            addresses = tunnel.addresses,
                            dns = tunnel.dns,
                            reachable = tunnel.reachable,
                        ),
                        exit = paint.exit,
                        exitError = paint.error,
                        exitBoundKey = paint.boundKey,
                        switches = switchLines.toList(),
                    )
                } else {
                    phone.copy(
                        tunnel = tunnel,
                        exit = paint.exit,
                        exitError = paint.error,
                        exitBoundKey = paint.boundKey,
                        switches = switchLines.toList(),
                    )
                }
                pushWidget()
            }
        }
    }

    private fun pushWidget() {
        val tunnel = phone.tunnel
        val exit = PhoneVpn.shownVpnExit(tunnel.active, phone.exit, phone.exitBoundKey, tunnel.iface, tunnel.addresses)
        val label = when {
            !tunnel.active -> ""
            exit == null -> "VPN активен"
            else -> PhoneVpn.widgetVpnText(true, exit.countryCode, exit.country, includeFlagEmoji = true)
        }
        if (label == lastWidgetLabel) return
        lastWidgetLabel = label
        StatusWidget.updateWidgets(getApplication())
    }

    private fun onVpnPathChanged() {
        netKick?.cancel()
        netKick = viewModelScope.launch {
            delay(400)
            if (phoneJob?.isActive == true) return@launch
            sampleVpnCountry(force = false)
        }
    }

    private fun registerNet() {
        if (vpnCallback != null || defaultCallback != null) return
        val cm = getApplication<Application>().getSystemService(ConnectivityManager::class.java) ?: return
        val vpnCb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = onVpnPathChanged()
            override fun onLost(network: Network) = onVpnPathChanged()
            override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) = onVpnPathChanged()
        }
        val defCb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = onVpnPathChanged()
            override fun onLost(network: Network) = onVpnPathChanged()
        }
        try {
            val req = NetworkRequest.Builder()
                .addTransportType(NetworkCapabilities.TRANSPORT_VPN)
                .removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
                .build()
            cm.registerNetworkCallback(req, vpnCb)
            vpnCallback = vpnCb
        } catch (_: Exception) {
        }
        try {
            cm.registerDefaultNetworkCallback(defCb)
            defaultCallback = defCb
        } catch (_: Exception) {
        }
    }

    private fun unregisterNet() {
        val cm = getApplication<Application>().getSystemService(ConnectivityManager::class.java)
        if (cm != null) {
            vpnCallback?.let { runCatching { cm.unregisterNetworkCallback(it) } }
            defaultCallback?.let { runCatching { cm.unregisterNetworkCallback(it) } }
        }
        vpnCallback = null
        defaultCallback = null
        netKick?.cancel()
        vpnJob?.cancel()
    }

    companion object {
        const val ALL_TAB = "__all__"
        const val PHONE_TAB = "__phone__"

        fun currentVersion(app: Application): String = try {
            app.packageManager.getPackageInfo(app.packageName, 0).versionName ?: "0.0.0"
        } catch (_: Exception) {
            "0.0.0"
        }

        fun factory(app: Application): ViewModelProvider.Factory = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                return MonitorViewModel(app, SettingsStore(app), MonitorApi()) as T
            }
        }
    }
}
