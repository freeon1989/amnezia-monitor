package org.amnezia.monitor.widget

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import org.amnezia.monitor.data.AppSettings
import org.amnezia.monitor.data.SettingsStore
import org.amnezia.monitor.data.SnapshotCache
import org.amnezia.monitor.data.SshProbe
import java.io.File
import java.util.concurrent.TimeUnit

/** Фоновый опрос включается только в настройках. По умолчанию выключен. */
object BackgroundPoll {
    private const val NAME = "amnezia-poll"
    const val CHANNEL = "amnezia-status"

    fun sync(context: Context, settings: AppSettings) {
        val wm = WorkManager.getInstance(context)
        if (!settings.backgroundPoll) {
            wm.cancelUniqueWork(NAME)
            return
        }
        val minutes = settings.backgroundMinutes.coerceIn(15, 60).toLong()
        val req = PeriodicWorkRequestBuilder<PollWorker>(minutes, TimeUnit.MINUTES).build()
        wm.enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.UPDATE, req)
    }
}

class PollWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val store = SettingsStore(applicationContext)
        val settings = store.state.value
        if (!settings.backgroundPoll) return Result.success()
        val prev = SnapshotCache.load(File(applicationContext.filesDir, SnapshotCache.FILE))
        val keys = store.readHostKeys().toMutableMap()
        val rows = prev?.servers?.toMutableList() ?: mutableListOf()
        val snaps = prev?.localSnaps?.toMutableMap() ?: mutableMapOf()
        val prevMap = prev?.probePrev?.toMutableMap() ?: mutableMapOf()
        for (srv in settings.imported) {
            val before = rows.indexOfFirst { it.localId == srv.id }.let { if (it >= 0) rows[it] else null }
            val polled = SshProbe.poll(
                srv,
                prevMap[srv.id]?.let { SnapshotCache.toPrev(it) },
                keys,
                ruWatch = settings.ruWatch,
            )
            val summary = polled.summary
            val idx = rows.indexOfFirst { it.localId == srv.id }
            if (idx >= 0) rows[idx] = summary else rows.add(summary)
            snaps[srv.id] = polled.detail
            prevMap[srv.id] = SnapshotCache.fromPrev(polled.prev)
            if (settings.notifyChanges) notifyChange(before?.status, summary.status, before?.blockVerdict, summary.blockVerdict, summary.name)
        }
        store.writeHostKeys(keys)
        val body = SnapshotCache.FileBody(
            cachedAt = System.currentTimeMillis(),
            servers = rows,
            localSnaps = snaps,
            probePrev = prevMap,
            ruNote = prev?.ruNote,
        )
        SnapshotCache.save(File(applicationContext.filesDir, SnapshotCache.FILE), body)
        StatusWidget.refresh(applicationContext)
        return Result.success()
    }

    private fun notifyChange(oldStatus: String?, status: String, oldBlock: String?, block: String?, name: String) {
        val down = status == "down" && oldStatus == "up"
        val blocked = block == "blocked_ru" && oldBlock != "blocked_ru"
        if (!down && !blocked) return
        val mgr = applicationContext.getSystemService(NotificationManager::class.java) ?: return
        if (Build.VERSION.SDK_INT >= 26 && mgr.getNotificationChannel(BackgroundPoll.CHANNEL) == null) {
            mgr.createNotificationChannel(NotificationChannel(BackgroundPoll.CHANNEL, "Состояние серверов", NotificationManager.IMPORTANCE_DEFAULT))
        }
        val text = if (down) "$name недоступен" else "$name: блокировка в РФ"
        val note = NotificationCompat.Builder(applicationContext, BackgroundPoll.CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Amnezia Monitor")
            .setContentText(text)
            .setAutoCancel(true)
            .build()
        mgr.notify(name.hashCode(), note)
    }
}

fun notifyText(context: Context, text: String) {
    val mgr = context.applicationContext.getSystemService(NotificationManager::class.java) ?: return
    if (Build.VERSION.SDK_INT >= 26 && mgr.getNotificationChannel(BackgroundPoll.CHANNEL) == null) {
        mgr.createNotificationChannel(
            NotificationChannel(BackgroundPoll.CHANNEL, "Состояние серверов", NotificationManager.IMPORTANCE_DEFAULT),
        )
    }
    val note = NotificationCompat.Builder(context.applicationContext, BackgroundPoll.CHANNEL)
        .setSmallIcon(android.R.drawable.stat_notify_sync)
        .setContentTitle("Amnezia Monitor")
        .setContentText(text)
        .setStyle(NotificationCompat.BigTextStyle().bigText(text))
        .setAutoCancel(true)
        .build()
    mgr.notify(text.hashCode(), note)
}
