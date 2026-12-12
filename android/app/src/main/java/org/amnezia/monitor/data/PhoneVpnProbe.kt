package org.amnezia.monitor.data

import android.app.AppOpsManager
import android.content.Context
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.TrafficStats
import android.os.Build
import android.os.Process
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.TimeUnit

/**
 * Чтение VPN и трафика на этом телефоне. Наружу уходит только запрос «какой у меня адрес»
 * и короткая проверка связи. Список приложений остаётся в памяти процесса.
 */
object PhoneVpnProbe {
    private val exitClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(5, TimeUnit.SECONDS)
        .callTimeout(5, TimeUnit.SECONDS)
        .followRedirects(true)
        .followSslRedirects(true)
        .build()
    private val speedClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .callTimeout(10, TimeUnit.SECONDS)
        .followRedirects(true)
        .build()

    fun tunnel(context: Context): PhoneVpn.TunnelSnap {
        val cm = context.applicationContext.getSystemService(ConnectivityManager::class.java) ?: return PhoneVpn.TunnelSnap()
        val network = vpnNetwork(cm) ?: return PhoneVpn.TunnelSnap(active = false)
        val lp = cm.getLinkProperties(network)
        val addrs = lp?.linkAddresses.orEmpty().mapNotNull { it.address.hostAddress }
            .filter { it.isNotBlank() && !it.startsWith("fe80") && it != "0.0.0.0" }
        val dns = lp?.dnsServers.orEmpty().mapNotNull { it.hostAddress }.filter { it.isNotBlank() }
        return PhoneVpn.TunnelSnap(
            active = true,
            iface = lp?.interfaceName?.takeIf { it.isNotBlank() },
            addresses = addrs,
            dns = dns,
        )
    }

    /** TCP до 443. Второй адрес — только если первый не ответил. */
    fun rtt(): Double? {
        tcpRtt("1.1.1.1", 443, 2500)?.let { return it }
        return tcpRtt("connectivitycheck.gstatic.com", 443, 2500)
    }

    fun lookupExit(atMs: Long): PhoneVpn.ExitInfo? {
        for (url in PhoneVpn.EXIT_URLS) {
            if (!url.startsWith("https://")) continue
            val text = try {
                val req = Request.Builder()
                    .url(url)
                    .header("Accept", "application/json")
                    .header("User-Agent", "AmneziaMonitor")
                    .build()
                exitClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) null else resp.body?.string()
                }
            } catch (_: Exception) {
                null
            } ?: continue
            PhoneVpn.parseExitJson(text, atMs)?.let { return it }
        }
        return null
    }

    /** Ручная кнопка. Не вызывается сама. */
    fun speedTest(): Pair<Double?, String?> {
        val req = Request.Builder().url("https://speed.cloudflare.com/__down?bytes=5000000").build()
        val t0 = System.nanoTime()
        return try {
            speedClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return null to "ответ ${resp.code}"
                val body = resp.body ?: return null to "пустой ответ"
                val buf = ByteArray(8192)
                var n = 0L
                body.byteStream().use { input ->
                    while (true) {
                        val r = input.read(buf)
                        if (r < 0) break
                        n += r
                    }
                }
                val ms = (System.nanoTime() - t0) / 1_000_000
                PhoneVpn.mbps(n, ms) to null
            }
        } catch (_: Exception) {
            null to "не успели скачать"
        }
    }

    fun totals(nowMs: Long = System.currentTimeMillis()): PhoneVpn.TrafficPoint =
        PhoneVpn.TrafficPoint(TrafficStats.getTotalRxBytes(), TrafficStats.getTotalTxBytes(), nowMs)

    fun usageGranted(context: Context): Boolean {
        val app = context.applicationContext
        val ops = app.getSystemService(AppOpsManager::class.java) ?: return false
        val mode = if (Build.VERSION.SDK_INT >= 29) {
            ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), app.packageName)
        } else {
            @Suppress("DEPRECATION")
            ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), app.packageName)
        }
        return mode == AppOpsManager.MODE_ALLOWED
    }

    fun installed(context: Context): List<PhoneVpn.InstalledRef> {
        val pm = context.applicationContext.packageManager
        val apps = if (Build.VERSION.SDK_INT >= 33) {
            pm.getInstalledApplications(PackageManager.ApplicationInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            pm.getInstalledApplications(0)
        }
        val out = ArrayList<PhoneVpn.InstalledRef>(apps.size)
        for (ai in apps) {
            val system = ai.flags and ApplicationInfo.FLAG_SYSTEM != 0
            val updated = ai.flags and ApplicationInfo.FLAG_UPDATED_SYSTEM_APP != 0
            val launchable = pm.getLaunchIntentForPackage(ai.packageName) != null
            if (!PhoneVpn.keepApp(system, updated, launchable)) continue
            val label = try {
                pm.getApplicationLabel(ai).toString()
            } catch (_: Exception) {
                ai.packageName
            }
            out.add(PhoneVpn.InstalledRef(ai.packageName, label, ai.uid))
        }
        return out
    }

    /** Wi-Fi и мобильная сеть вместе. Пустая карта и текст ошибки, если прошивка не отдала статистику. */
    @Suppress("DEPRECATION")
    fun usage(context: Context, startMs: Long, endMs: Long): Pair<Map<Int, Pair<Long, Long>>, String?> {
        val nsm = context.applicationContext.getSystemService(android.app.usage.NetworkStatsManager::class.java)
            ?: return emptyMap<Int, Pair<Long, Long>>() to "статистика сети недоступна"
        val acc = HashMap<Int, Pair<Long, Long>>()
        var any = false
        var denied = false
        for (type in intArrayOf(ConnectivityManager.TYPE_WIFI, ConnectivityManager.TYPE_MOBILE)) {
            val opened = openSummary(nsm, type, startMs, endMs)
            val stats = opened.stats
            if (opened.denied) denied = true
            if (stats == null) continue
            any = true
            try {
                val bucket = android.app.usage.NetworkStats.Bucket()
                while (stats.hasNextBucket()) {
                    stats.getNextBucket(bucket)
                    val prev = acc[bucket.uid]
                    acc[bucket.uid] = (prev?.first ?: 0L) + bucket.rxBytes to (prev?.second ?: 0L) + bucket.txBytes
                }
            } finally {
                try {
                    stats.close()
                } catch (_: Exception) {
                }
            }
        }
        val err = when {
            any -> null
            denied -> "нет доступа к статистике"
            else -> "статистика сети недоступна на этой прошивке"
        }
        return acc to err
    }

    private data class Opened(val stats: android.app.usage.NetworkStats?, val denied: Boolean)

    @Suppress("DEPRECATION")
    private fun openSummary(
        nsm: android.app.usage.NetworkStatsManager,
        type: Int,
        startMs: Long,
        endMs: Long,
    ): Opened {
        return try {
            Opened(nsm.querySummary(type, null, startMs, endMs), false)
        } catch (_: SecurityException) {
            Opened(null, true)
        } catch (_: Exception) {
            try {
                Opened(nsm.querySummary(type, "", startMs, endMs), false)
            } catch (_: SecurityException) {
                Opened(null, true)
            } catch (_: Exception) {
                Opened(null, false)
            }
        }
    }

    private fun vpnNetwork(cm: ConnectivityManager): android.net.Network? {
        val active = cm.activeNetwork
        if (active != null && cm.getNetworkCapabilities(active)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true) {
            return active
        }
        return cm.allNetworks.firstOrNull {
            cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
        }
    }

    private fun tcpRtt(host: String, port: Int, timeoutMs: Int): Double? {
        val t0 = System.nanoTime()
        return try {
            Socket().use { it.connect(InetSocketAddress(host, port), timeoutMs) }
            (System.nanoTime() - t0) / 1_000_000.0
        } catch (_: Exception) {
            null
        }
    }
}
