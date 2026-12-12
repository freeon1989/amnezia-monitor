package org.amnezia.monitor.widget

import android.content.Context
import org.amnezia.monitor.data.PhoneVpn
import org.amnezia.monitor.data.PhoneVpnProbe
import org.amnezia.monitor.data.VpnExitStore
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Проверка туннеля и GeoIP для виджета. Не блокирует UI и не трогает опрос серверов.
 * Повторный вызов, пока предыдущий ещё идёт, не ставит второй запрос в сеть.
 */
object VpnExitRefresh {
    private val pool = Executors.newSingleThreadExecutor { r ->
        Thread(r, "vpn-country").apply { isDaemon = true }
    }
    private val running = AtomicBoolean(false)
    private val again = AtomicBoolean(false)

    fun schedule(context: Context, onChanged: () -> Unit) {
        val app = context.applicationContext
        if (!running.compareAndSet(false, true)) {
            again.set(true)
            return
        }
        pool.execute {
            try {
                if (run(app)) onChanged()
            } finally {
                running.set(false)
                if (again.getAndSet(false)) schedule(app, onChanged)
            }
        }
    }

    private fun run(context: Context): Boolean {
        val tunnel = try {
            PhoneVpnProbe.tunnel(context)
        } catch (_: Exception) {
            return false
        }
        if (!tunnel.active) {
            val had = VpnExitStore.read(context)
            if (had.countryCode.isEmpty() && had.vpnKey.isEmpty()) return false
            VpnExitStore.clear(context)
            return true
        }
        val now = System.currentTimeMillis()
        val key = PhoneVpn.vpnIdentity(true, tunnel.iface, tunnel.addresses)
        val saved = VpnExitStore.read(context)
        if (saved.countryCode.isNotEmpty() && !PhoneVpn.needsExitLookup(key, saved.vpnKey, saved.atMs, now, force = false)) {
            return false
        }
        val looked = try {
            PhoneVpnProbe.lookupExit(now)
        } catch (_: Exception) {
            null
        } ?: return false
        VpnExitStore.write(
            context,
            VpnExitStore.Saved(
                vpnKey = key,
                countryCode = looked.countryCode,
                country = looked.country,
                city = looked.city.orEmpty(),
                ip = looked.ip,
                atMs = now,
            ),
        )
        return true
    }
}
