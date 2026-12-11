package org.amnezia.monitor

import org.amnezia.monitor.data.Current
import org.amnezia.monitor.data.DnsInfo
import org.amnezia.monitor.data.ProcParse
import org.amnezia.monitor.data.RuTraffic
import org.amnezia.monitor.data.ServerDetail
import org.amnezia.monitor.data.ServerSummary
import org.amnezia.monitor.data.SnapshotCache
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Кэш снимка, составная команда чтения и привязка DNS после NAT. Только плейсхолдеры. */
class FastStartTest {
    @get:Rule val tmp = TemporaryFolder()

    @Test
    fun snapshotRoundTripOmitsSecrets() {
        val file = tmp.newFile("ui_snapshot.v1.json")
        val summary = ServerSummary(
            name = "test1", host = "203.0.113.10", status = "up", ageSec = 3.0, tcpMs = 20.0,
            cpu = 10.0, mem = 40.0, peersOnline = 1, peersTotal = 2, rxBps = 1.0, txBps = 2.0,
            error = null, exposure = "protected", exposureNote = "заголовки закрыты",
        )
        val detail = ServerDetail(
            name = "test1", host = "203.0.113.10",
            current = Current(status = "up", error = null),
            containers = emptyList(), series = null, users = emptyList(),
            down24h = null, up24h = null,
            dns = DnsInfo("ok", null, 1, emptyList(), emptyList()),
            events = emptyList(),
        )
        SnapshotCache.save(file, SnapshotCache.FileBody(
            cachedAt = 1_700_000_000_000,
            servers = listOf(summary),
            localSnaps = mapOf("id-1" to detail),
            probePrev = mapOf("id-1" to SnapshotCache.PrevSnap(tsMs = 50, cpuBusy = 1, cpuTotal = 4)),
            ruNote = "Мама — 2",
        ))
        val text = file.readText()
        assertFalse(text.contains("password"))
        assertFalse(text.contains("privateKey"))
        assertFalse(text.contains("BEGIN "))
        val back = SnapshotCache.load(file)
        assertEquals("test1", back!!.servers[0].name)
        assertEquals("protected", back.servers[0].exposure)
        assertEquals(50L, back.probePrev["id-1"]!!.tsMs)
        assertEquals("Мама — 2", back.ruNote)
        file.writeText("{not json")
        assertNull(SnapshotCache.load(file))
    }

    @Test
    fun compoundCommandIsAllowlistedAndSplits() {
        val cmd = ProcParse.hostSnapCommand("docker")
        assertTrue(ProcParse.allowed(cmd))
        assertTrue(ProcParse.allowed(ProcParse.hostSnapCommand("sudo -n docker")))
        assertFalse(ProcParse.allowed("$cmd; rm -rf /"))
        assertTrue(ProcParse.allowed(ProcParse.inspectPidCommand("docker", "amnezia-awg2")))
        assertTrue(ProcParse.allowed(ProcParse.conntrackCommand(true, "4242")))
        assertFalse(ProcParse.allowed("nsenter -t 4242 -n conntrack -L -o extended; reboot"))
        val parts = ProcParse.splitSnap(
            "AMZ_PART uptime\n100.5 1\nAMZ_PART nproc\n2\nAMZ_PART docker\namnezia-awg|Up|amnezia\n",
        )
        assertEquals("100.5 1", parts["uptime"])
        assertEquals("2", parts["nproc"])
    }

    @Test
    fun conntrackAttributesDockerDnsAndRuDomains() {
        val table = "ipv4 2 udp 17 20 src=10.8.1.2 dst=172.17.0.3 sport=1 dport=53 packets=1 bytes=1 " +
            "src=172.17.0.3 dst=10.8.1.2 sport=53 dport=1"
        val flows = RuTraffic.dnsClients(table)
        assertEquals(mapOf("10.8.1.2" to 1), flows)
        assertEquals("10.8.1.2", RuTraffic.attributeDockerIp("172.17.0.4", flows))
        assertEquals("127.0.0.1", RuTraffic.attributeDockerIp("127.0.0.1", flows))
        assertTrue(RuTraffic.domainIsRu("www.example.ru"))
        assertTrue(RuTraffic.domainIsRu("vk.com"))
        assertFalse(RuTraffic.domainIsRu("example.com"))
        val nets = RuTraffic.parseRipe(
            "ripencc|RU|ipv4|203.0.113.0|256|20200101|allocated\n" +
                "ripencc|US|ipv4|198.51.100.0|256|20200101|allocated\n",
        )
        assertTrue(RuTraffic.contains(nets, "203.0.113.10"))
        assertFalse(RuTraffic.contains(nets, "198.51.100.1"))
        val badge = ProcParse.serverExposure(listOf("protected" to "ok", "plain" to "wg"))
        assertEquals("plain", badge?.first)
    }
}
