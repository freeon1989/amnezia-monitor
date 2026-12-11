package org.amnezia.monitor.data

import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.File

/**
 * Последний снимок экрана на диске, чтобы при запуске не ждать сеть.
 * Пароли SSH, ключи и токен панели сюда не пишутся: они остаются в EncryptedSharedPreferences.
 */
object SnapshotCache {
    const val FILE = "ui_snapshot.v1.json"
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    @Serializable
    data class PrevSnap(
        val tsMs: Long = 0,
        val cpuBusy: Long? = null,
        val cpuTotal: Long? = null,
        val net: Map<String, List<Long>> = emptyMap(),
        val peers: Map<String, List<Long>> = emptyMap(),
    )

    @Serializable
    data class FileBody(
        val cachedAt: Long,
        val servers: List<ServerSummary> = emptyList(),
        val localSnaps: Map<String, ServerDetail> = emptyMap(),
        val probePrev: Map<String, PrevSnap> = emptyMap(),
        val ruNote: String? = null,
    )

    fun load(file: File?): FileBody? {
        if (file == null || !file.isFile) return null
        return try {
            val text = file.readText()
            if (text.isBlank()) return null
            json.decodeFromString<FileBody>(text)
        } catch (_: Exception) {
            null
        }
    }

    fun save(file: File?, body: FileBody) {
        val dest = file ?: return
        val clean = body.copy(servers = body.servers.map { it.copy(theme = null) })
        val text = json.encodeToString(clean)
        val tmp = File(dest.path + ".tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(dest)) {
            dest.delete()
            tmp.renameTo(dest)
        }
    }

    fun fromPrev(p: ProbePrev) = PrevSnap(
        tsMs = p.tsMs,
        cpuBusy = p.cpu?.first,
        cpuTotal = p.cpu?.second,
        net = p.net.mapValues { listOf(it.value.first, it.value.second) },
        peers = p.peers.mapValues { listOf(it.value.first, it.value.second) },
    )

    fun toPrev(s: PrevSnap) = ProbePrev(
        tsMs = s.tsMs,
        cpu = if (s.cpuBusy != null && s.cpuTotal != null) s.cpuBusy to s.cpuTotal else null,
        net = s.net.mapNotNull { (k, v) -> if (v.size >= 2) k to (v[0] to v[1]) else null }.toMap(),
        peers = s.peers.mapNotNull { (k, v) -> if (v.size >= 2) k to (v[0] to v[1]) else null }.toMap(),
    )
}
