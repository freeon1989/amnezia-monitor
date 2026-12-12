package org.amnezia.monitor

import org.amnezia.monitor.data.PollMerge
import org.amnezia.monitor.data.ServerSummary
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Повтор SSH-сессии, таймауты и тихий фон: карточка не пропадает, пока опрос не готов. */
class PollMergeTest {
    @Test
    fun reusedSessionRetriesOnce() {
        assertTrue(PollMerge.retryReused(reused = true, attempt = 0))
        assertFalse(PollMerge.retryReused(reused = true, attempt = 1))
        assertFalse(PollMerge.retryReused(reused = false, attempt = 0))
        assertEquals(20_000, PollMerge.CONNECT_MS)
        assertEquals(30_000, PollMerge.COMMAND_MS)
        assertTrue(PollMerge.COMMAND_MS > PollMerge.CONNECT_MS)
    }

    @Test
    fun autoRefreshThrottledUntilGap() {
        assertTrue(PollMerge.skipAuto(1_000, 1_000 + 5_000, manual = false))
        assertFalse(PollMerge.skipAuto(1_000, 1_000 + PollMerge.AUTO_GAP_MS, manual = false))
        assertFalse(PollMerge.skipAuto(1_000, 1_000 + 1, manual = true))
        assertFalse(PollMerge.skipAuto(null, 5_000, manual = false))
    }

    @Test
    fun failedPollKeepsLastGoodCard() {
        val previous = row("a", "up", peers = 3, error = null)
        val failed = row("a", "down", peers = null, error = "SSH-порт недоступен")
        val kept = PollMerge.applyUpdate(previous, failed)
        assertEquals("up", kept.status)
        assertEquals(3, kept.peersOnline)
        assertEquals("SSH-порт недоступен", kept.staleNote)
        val fresh = PollMerge.applyUpdate(kept, row("a", "up", peers = 4, error = null))
        assertEquals(4, fresh.peersOnline)
        assertNull(fresh.staleNote)
    }

    @Test
    fun unfinishedServerStaysOnScreen() {
        val previous = listOf(row("slow", "up", peers = 2, error = null), row("fast", "up", peers = 1, error = null))
        val merged = PollMerge.merge(
            previous = previous,
            dash = emptyList(),
            dashFailed = false,
            localOrder = listOf("slow", "fast"),
            updates = mapOf("fast" to row("fast", "up", peers = 5, error = null)),
        )
        assertEquals(listOf("slow", "fast"), merged.map { it.localId })
        assertEquals(2, merged[0].peersOnline)
        assertEquals(5, merged[1].peersOnline)
    }

    private fun row(id: String, status: String, peers: Int?, error: String?) = ServerSummary(
        name = id, host = "203.0.113.10", status = status, ageSec = 1.0, tcpMs = 20.0,
        cpu = 10.0, mem = 10.0, peersOnline = peers, peersTotal = peers, rxBps = 1.0, txBps = 1.0,
        error = error, localId = id,
    )
}
