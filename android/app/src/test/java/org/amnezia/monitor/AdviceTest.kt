package org.amnezia.monitor

import kotlinx.serialization.json.Json
import org.amnezia.monitor.data.Advice
import org.amnezia.monitor.data.PhoneVpn
import org.amnezia.monitor.data.ServerSummary
import org.amnezia.monitor.data.SettingsBackup
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Риск, список исключений, перенос настроек, лучший сервер и разбор check-host. */
class AdviceTest {
    @Test
    fun riskDedupAndDomains() {
        val hit = Advice.assess("Иван", "us", 34, 100, listOf("max.ru", "www.sber.ru"), 20)
        assertTrue(hit!!.reason.contains("34% РФ-трафика"))
        assertTrue(hit.reason.contains("MAX"))
        assertTrue(hit.reason.contains("Сбер"))
        assertNull(Advice.assess("Иван", "ru", 90, 100, listOf("sber.ru"), 20))
        assertNull(Advice.assess("127.0.0.1", "de", 90, 100, listOf("sber.ru"), 20))
        val only = Advice.assess("Мама", "nl", 1, 100, listOf("www.nalog.gov.ru"), 20)
        assertEquals("(Налоги)", only!!.reason)
        assertTrue(Advice.allowEvent(null, 1_000))
        assertFalse(Advice.allowEvent(1_000, 1_000 + 60_000))
        assertTrue(Advice.allowEvent(1_000, 1_000 + Advice.COOLDOWN_MS))
        assertEquals(listOf("sber.ru", "max.ru"), Advice.ruDomains(listOf("a.sber.ru", "sber.ru", "example.com", "www.max.ru")))
    }

    @Test
    fun exclusionListAndBestServer() {
        val rows = listOf(
            PhoneVpn.AppRow("ru.sberbankmobile", "Сбер", 1, null, null, PhoneVpn.RuMatch("банк")),
            PhoneVpn.AppRow("com.example.notes", "Notes", 2, null, null, null),
        )
        assertEquals("Сбер — ru.sberbankmobile", Advice.formatApps(rows))
        assertTrue(Advice.formatPackagesJson(rows).contains("ru.sberbankmobile"))
        assertFalse(Advice.formatPackagesJson(rows).contains("com.example.notes"))
        val servers = listOf(
            summary("USA", "up", "blocked_ru", 10.0, 1.0),
            summary("Sweden", "up", "ok", 38.0, 12.0),
            summary("Piter", "down", "ok", 5.0, 1.0),
        )
        val best = Advice.bestServer(servers)
        assertEquals("Sweden", best!!.name)
        assertTrue(best.text.contains("38 мс"))
        assertTrue(best.text.contains("без блокировок"))
    }

    @Test
    fun backupRoundTripAndWrongPassword() {
        val doc = SettingsBackup.seal("""{"host":"203.0.113.10","password":"secret-demo"}""", "correct-phrase")
        assertFalse(doc.contains("secret-demo"))
        assertTrue(SettingsBackup.open(doc, "correct-phrase").contains("203.0.113.10"))
        var failed = false
        try {
            SettingsBackup.open(doc, "wrong-phrase")
        } catch (_: SettingsBackup.BackupException) {
            failed = true
        }
        assertTrue(failed)
    }

    @Test
    fun blockCheckParser() {
        val json = Json.parseToJsonElement("""[{"time":0.038}]""")
        assertEquals(true, Advice.parseTcp(json))
        assertEquals(false, Advice.parseTcp(Json.parseToJsonElement("""[{"error":"connection timed out"}]""")))
        assertNull(Advice.parseTcp(null))
        assertEquals("ok", Advice.blockVerdict(listOf(true, true), listOf(true, false)))
        assertEquals("blocked_ru", Advice.blockVerdict(listOf(false, false), listOf(true, true)))
        assertEquals("down", Advice.blockVerdict(listOf(false), listOf(false, false)))
        assertEquals("Вероятно заблокирован ТСПУ: недоступен из РФ, но доступен из мира", Advice.blockTitle("blocked_ru"))
    }

    private fun summary(name: String, status: String, verdict: String, tcp: Double, cpu: Double) = ServerSummary(
        name = name, host = "203.0.113.10", status = status, ageSec = 1.0, tcpMs = tcp,
        cpu = cpu, mem = 40.0, peersOnline = 1, peersTotal = 1, rxBps = 0.0, txBps = 0.0,
        error = null, blockVerdict = verdict,
    )
}
