package org.amnezia.monitor.widget

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import org.amnezia.monitor.MainActivity
import org.amnezia.monitor.R
import org.amnezia.monitor.data.SnapshotCache
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Виджет читает только файл снимка. Секретов там нет. */
class StatusWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val body = SnapshotCache.load(File(context.filesDir, SnapshotCache.FILE))
        for (id in ids) manager.updateAppWidget(id, views(context, body))
    }

    companion object {
        fun refresh(context: Context) {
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
    }
}
