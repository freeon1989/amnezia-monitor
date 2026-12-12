package org.amnezia.monitor.data

/**
 * Как собирать главный экран, пока опрос ещё идёт.
 * Уже показанные серверы не исчезают, если соседний ещё не ответил или ответ не удался.
 */
object PollMerge {
    const val CONNECT_MS = 20_000
    const val COMMAND_MS = 30_000
    const val TCP_MS = 15_000
    const val AUTO_GAP_MS = 20_000L

    /** Повтор только для уже открытой сессии и только один раз. */
    fun retryReused(reused: Boolean, attempt: Int): Boolean = reused && attempt == 0

    /** Автообновление не стартует, если данные свежие. Ручное — всегда. */
    fun skipAuto(lastSuccessMs: Long?, nowMs: Long, manual: Boolean, gapMs: Long = AUTO_GAP_MS): Boolean =
        !manual && lastSuccessMs != null && nowMs - lastSuccessMs < gapMs

    fun serverKey(server: ServerSummary): String = server.localId ?: "dash:${server.name}"

    /**
     * Неудачный опрос не затирает последнюю удачную карточку: статус и цифры остаются,
     * появляется короткая пометка.
     */
    fun applyUpdate(previous: ServerSummary?, update: ServerSummary): ServerSummary {
        if (update.staleNote != null) return update
        if (update.status != "up" && previous != null && previous.status == "up") {
            return previous.copy(staleNote = update.error ?: "нет свежих данных")
        }
        return update.copy(staleNote = null)
    }

    /**
     * @param localOrder id импортированных серверов в стабильном порядке
     * @param updates только те, чей опрос уже закончился
     */
    fun merge(
        previous: List<ServerSummary>,
        dash: List<ServerSummary>,
        dashFailed: Boolean,
        localOrder: List<String>,
        updates: Map<String, ServerSummary>,
    ): List<ServerSummary> {
        val prev = previous.associateBy { serverKey(it) }
        val out = ArrayList<ServerSummary>()
        val seen = HashSet<String>()
        if (dashFailed) {
            for (old in previous) {
                if (old.localId != null) continue
                val key = serverKey(old)
                if (seen.add(key)) out.add(old)
            }
        } else {
            for (row in dash) {
                val key = serverKey(row)
                if (!seen.add(key)) continue
                out.add(applyUpdate(prev[key], row))
            }
        }
        for (id in localOrder) {
            if (!seen.add(id)) continue
            val upd = updates[id]
            val old = prev[id]
            when {
                upd != null -> out.add(applyUpdate(old, upd))
                old != null -> out.add(old)
            }
        }
        return out
    }
}
