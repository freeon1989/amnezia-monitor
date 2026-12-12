package org.amnezia.monitor.data

import android.content.Context

/**
 * Короткий кэш страны активного VPN на этом телефоне.
 * Его читают экран и виджет. Паролей и ключей здесь нет.
 * Адрес выхода — только чтобы показать его пользователю, в снимок серверов он не пишется.
 */
object VpnExitStore {
    private const val PREF = "vpn_exit_cache"
    private val lock = Any()

    data class Saved(
        val vpnKey: String = "",
        val countryCode: String = "",
        val country: String = "",
        val city: String = "",
        val ip: String = "",
        val atMs: Long = 0L,
    )

    fun read(context: Context): Saved = synchronized(lock) {
        val p = context.applicationContext.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        Saved(
            vpnKey = p.getString("key", "").orEmpty(),
            countryCode = p.getString("cc", "").orEmpty(),
            country = p.getString("country", "").orEmpty(),
            city = p.getString("city", "").orEmpty(),
            ip = p.getString("ip", "").orEmpty(),
            atMs = p.getLong("at", 0L),
        )
    }

    fun write(context: Context, saved: Saved) = synchronized(lock) {
        context.applicationContext.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .edit()
            .putString("key", saved.vpnKey)
            .putString("cc", saved.countryCode)
            .putString("country", saved.country)
            .putString("city", saved.city)
            .putString("ip", saved.ip)
            .putLong("at", saved.atMs)
            .commit()
    }

    fun clear(context: Context) = write(context, Saved())

    fun toExit(saved: Saved): PhoneVpn.ExitInfo? {
        if (saved.countryCode.length != 2 || saved.ip.isBlank()) return null
        return PhoneVpn.ExitInfo(
            ip = saved.ip,
            countryCode = saved.countryCode.uppercase(),
            country = saved.country.ifBlank { saved.countryCode },
            city = saved.city.ifBlank { null },
            isp = null,
            asn = null,
            atMs = saved.atMs,
        )
    }
}
