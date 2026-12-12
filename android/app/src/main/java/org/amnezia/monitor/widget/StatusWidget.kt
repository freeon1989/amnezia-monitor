package org.amnezia.monitor.widget

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.view.View
import android.widget.RemoteViews
import org.amnezia.monitor.MainActivity
import org.amnezia.monitor.R
import org.amnezia.monitor.data.PhoneVpn
import org.amnezia.monitor.data.PhoneVpnProbe
import org.amnezia.monitor.data.SnapshotCache
import org.amnezia.monitor.data.VpnExitStore
import org.amnezia.monitor.ui.ThemeRes
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Виджет читает снимок серверов и кэш страны VPN. Секретов там нет. */
class StatusWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        refresh(context)
    }

    companion object {
        fun refresh(context: Context) {
            updateWidgets(context)
            VpnExitRefresh.schedule(context) { updateWidgets(context.applicationContext) }
        }

        /** Перерисовать виджет из снимка серверов и кэша страны. В сеть не ходит. */
        fun updateWidgets(context: Context) {
            val manager = AppWidgetManager.getInstance(context) ?: return
            val ids = manager.getAppWidgetIds(
                android.content.ComponentName(context, StatusWidget::class.java),
            )
            if (ids.isEmpty()) return
            val body = SnapshotCache.load(File(context.filesDir, SnapshotCache.FILE))
            for (id in ids) manager.updateAppWidget(id, views(context, body))
        }

        private fun views(context: Context, body: SnapshotCache.FileBody?): RemoteViews {
            val views = RemoteViews(context.packageName, R.layout.widget_status)
            val servers = body?.servers.orEmpty()
            val up = servers.count { it.status == "up" }
            val down = servers.count { it.status == "down" }
            val online = servers.sumOf { it.peersOnline ?: 0 }
            views.setTextViewText(R.id.widget_title, "Amnezia Monitor")
            paintVpn(context, views)
            views.setTextViewText(R.id.widget_line, if (servers.isEmpty()) "нет снимка" else "работает $up · недоступно $down")
            views.setTextViewText(R.id.widget_sub, "клиенты онлайн: $online")
            val whenText = body?.cachedAt?.let {
                SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(it))
            } ?: "—"
            views.setTextViewText(R.id.widget_time, whenText)
            val open = PendingIntent.getActivity(
                context, 0, Intent(context, MainActivity::class.java),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            views.setOnClickPendingIntent(R.id.widget_root, open)
            return views
        }

        /** Страна только при живом туннеле. Ошибка проверки прячет строку, а не оставляет старую страну. */
        private fun paintVpn(context: Context, views: RemoteViews) {
            val tunnel = try {
                PhoneVpnProbe.tunnel(context)
            } catch (_: Exception) {
                null
            }
            val active = tunnel?.active == true
            val saved = try {
                VpnExitStore.read(context)
            } catch (_: Exception) {
                VpnExitStore.Saved()
            }
            val key = if (tunnel == null) "" else PhoneVpn.vpnIdentity(tunnel.active, tunnel.iface, tunnel.addresses)
            val exit = if (active && saved.vpnKey == key && saved.countryCode.length == 2) saved else null
            if (!active) {
                views.setViewVisibility(R.id.widget_vpn, View.GONE)
                return
            }
            views.setViewVisibility(R.id.widget_vpn, View.VISIBLE)
            val cc = exit?.countryCode.orEmpty()
            val drawable = ThemeRes.FLAGS[cc.lowercase(Locale.US)]
            val text = if (exit == null) {
                "VPN активен"
            } else {
                PhoneVpn.widgetVpnText(true, cc, exit.country, includeFlagEmoji = drawable == null)
            }
            views.setTextViewText(R.id.widget_vpn_text, text)
            if (drawable != null && exit != null) {
                views.setViewVisibility(R.id.widget_vpn_flag, View.VISIBLE)
                views.setImageViewResource(R.id.widget_vpn_flag, drawable)
            } else {
                views.setViewVisibility(R.id.widget_vpn_flag, View.GONE)
            }
        }
    }
}
