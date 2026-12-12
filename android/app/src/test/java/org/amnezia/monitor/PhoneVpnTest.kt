package org.amnezia.monitor

import org.amnezia.monitor.data.PhoneVpn
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Классификатор пакетов, джиттер, смена выхода и дельта трафика. Только плейсхолдеры. */
class PhoneVpnTest {
    @Test
    fun ruPackagesAndHeuristic() {
        assertEquals("банк", PhoneVpn.matchRu("ru.sberbankmobile")?.category)
        assertEquals("банк", PhoneVpn.matchRu("com.idamob.tinkoff.android")?.category)
        assertEquals("банк", PhoneVpn.matchRu("ru.vtb24.mobilebanking.android")?.category)
        assertEquals("банк", PhoneVpn.matchRu("ru.alfabank.mobile.android")?.category)
        assertEquals("банк", PhoneVpn.matchRu("ru.gazprombank.android.mobilebank")?.category)
        assertEquals("банк", PhoneVpn.matchRu("ru.raiffeisen.rmobile")?.category)
        assertEquals("мессенджер", PhoneVpn.matchRu("ru.oneme.app")?.category)
        assertEquals("соцсеть", PhoneVpn.matchRu("com.vkontakte.android")?.category)
        assertEquals("соцсеть", PhoneVpn.matchRu("ru.ok.android")?.category)
        assertEquals("госуслуги", PhoneVpn.matchRu("ru.rostel")?.category)
        assertEquals("госуслуги", PhoneVpn.matchRu("ru.fns.lkfl")?.category)
        assertEquals("яндекс", PhoneVpn.matchRu("ru.yandex.browser")?.category)
        assertEquals("яндекс", PhoneVpn.matchRu("com.yandex.browser")?.category)
        assertEquals("оператор", PhoneVpn.matchRu("ru.mts.mymts")?.category)
        assertEquals("оператор", PhoneVpn.matchRu("ru.megafon.mlk")?.category)
        assertEquals("оператор", PhoneVpn.matchRu("ru.beeline.services")?.category)
        assertEquals("оператор", PhoneVpn.matchRu("ru.tele2.mytele2")?.category)
        assertEquals("маркетплейс", PhoneVpn.matchRu("ru.ozon.app.android")?.category)
        assertEquals("маркетплейс", PhoneVpn.matchRu("com.wildberries.ru")?.category)
        assertEquals("маркетплейс", PhoneVpn.matchRu("com.avito.android")?.category)
        assertEquals("сервис", PhoneVpn.matchRu("ru.kinopoisk")?.category)
        assertEquals("сервис", PhoneVpn.matchRu("ru.dublgis.dgismobile")?.category)
        assertEquals("магазин", PhoneVpn.matchRu("ru.vk.store")?.category)
        assertEquals("пакет ru.*", PhoneVpn.matchRu("ru.example.tool")?.category)
        assertEquals(PhoneVpn.BADGE, "Кандидат в исключения VPN (РФ)")
        assertNull(PhoneVpn.matchRu("com.example.notes"))
        assertNull(PhoneVpn.matchRu("org.amnezia.monitor"))
    }

    @Test
    fun jitterSkipsGaps() {
        assertEquals(1.5, PhoneVpn.jitterMs(listOf(10.0, 12.0, 11.0))!!, 0.001)
        assertNull(PhoneVpn.jitterMs(listOf(10.0, null, 20.0)))
        assertEquals(4.0, PhoneVpn.jitterMs(listOf(10.0, 14.0, null, 14.0, 10.0))!!, 0.001)
        val ring = PhoneVpn.pushLatency(List(PhoneVpn.LATENCY_CAP) { 1.0 }, 2.0)
        assertEquals(PhoneVpn.LATENCY_CAP, ring.size)
        assertEquals(2.0, ring.last()!!, 0.001)
    }

    @Test
    fun exitSwitchAndDomesticFlag() {
        assertNull(PhoneVpn.exitSwitch(null, "Финляндия", 1))
        assertNull(PhoneVpn.exitSwitch("Финляндия", "Финляндия", 1))
        val sw = PhoneVpn.exitSwitch("Финляндия", "Германия", 1_700_000_000_000)
        assertEquals("Финляндия", sw!!.from)
        assertEquals("Германия", sw.to)
        assertEquals("Смена выхода: Финляндия → Германия в 12:00", PhoneVpn.exitSwitchLine(sw.from, sw.to, "12:00"))
        assertTrue(PhoneVpn.domesticExit("ru"))
        assertTrue(!PhoneVpn.domesticExit("FI"))
        val who = PhoneVpn.parseExitJson(
            """{"success":true,"ip":"203.0.113.10","country":"Finland","country_code":"FI","city":"Helsinki","connection":{"asn":64500,"isp":"Example"}}""",
            50,
        )
        assertEquals("FI", who!!.countryCode)
        assertEquals("Finland", who.country)
        assertEquals("AS64500", who.asn)
        assertEquals("203.0.113.10", who.ip)
        val info = PhoneVpn.parseExitJson(
            """{"ip":"203.0.113.11","city":"Berlin","country":"DE","org":"AS64501 Example"}""",
            60,
        )
        assertEquals("DE", info!!.countryCode)
        assertEquals("DE", info.country)
        assertNull(PhoneVpn.parseExitJson("""{"success":false}""", 1))
        val api = PhoneVpn.parseExitJson(
            """{"ip":"203.0.113.21","city":"Berlin","country":"DE","country_name":"Germany","country_code":"DE","org":"Example","asn":"AS64501"}""",
            70,
        )
        assertEquals("DE", api!!.countryCode)
        assertEquals("Germany", api.country)
        assertEquals("Berlin", api.city)
        assertEquals("Example", api.isp)
        assertEquals("AS64501", api.asn)
        val geo = PhoneVpn.parseExitJson(
            """{"ip":"203.0.113.20","country":"Netherlands","country_code":"NL","city":"Amsterdam","organization":"Example ISP","asn":64500}""",
            80,
        )
        assertEquals("NL", geo!!.countryCode)
        assertEquals("Netherlands", geo.country)
        assertEquals("Amsterdam", geo.city)
        assertEquals("Example ISP", geo.isp)
        assertEquals("AS64500", geo.asn)
        assertNull(PhoneVpn.parseExitJson("""{"error":true,"reason":"RateLimited"}""", 1))
        assertEquals(5.0, PhoneVpn.mbps(625_000, 1000)!!, 0.001)
    }

    @Test
    fun trafficDeltaAndAppMerge() {
        val prev = PhoneVpn.TrafficPoint(1_000, 2_000, 0)
        val now = PhoneVpn.TrafficPoint(5_000, 2_000, 2_000)
        val step = PhoneVpn.stepTraffic(prev, now, 10, 20)
        assertEquals(2_000.0, step.rxBps!!, 0.001)
        assertEquals(0.0, step.txBps!!, 0.001)
        assertEquals(4_010L, step.sessionRx)
        assertEquals(20L, step.sessionTx)
        val reset = PhoneVpn.stepTraffic(now, PhoneVpn.TrafficPoint(100, 100, 4_000), step.sessionRx, step.sessionTx)
        assertNull(reset.rxBps)
        assertEquals(step.sessionRx, reset.sessionRx)

        assertTrue(PhoneVpn.keepApp(isSystem = false, isUpdatedSystem = false, launchable = false))
        assertTrue(PhoneVpn.keepApp(isSystem = true, isUpdatedSystem = true, launchable = false))
        assertTrue(PhoneVpn.keepApp(isSystem = true, isUpdatedSystem = false, launchable = true))
        assertTrue(!PhoneVpn.keepApp(isSystem = true, isUpdatedSystem = false, launchable = false))

        val apps = listOf(
            PhoneVpn.InstalledRef("ru.sberbankmobile", "Сбер", 10),
            PhoneVpn.InstalledRef("com.example.notes", "Notes", 11),
            PhoneVpn.InstalledRef("ru.example.tool", "Tool", 12),
        )
        val traffic = mapOf(10 to (100L to 5L), 11 to (0L to 0L))
        val ru = PhoneVpn.mergeApps(apps, null, PhoneVpn.AppFilter.RU, "")
        assertEquals(listOf("ru.example.tool", "ru.sberbankmobile"), ru.map { it.packageName })
        assertNull(ru.first().rx)
        val active = PhoneVpn.mergeApps(apps, traffic, PhoneVpn.AppFilter.ACTIVE, "")
        assertEquals(listOf("ru.sberbankmobile"), active.map { it.packageName })
        assertEquals(100L, active[0].rx)
        val zeros = PhoneVpn.mergeApps(apps, traffic, PhoneVpn.AppFilter.ALL, "notes")
        assertEquals("com.example.notes", zeros.single().packageName)
        assertEquals(0L, zeros.single().rx)
        assertTrue(PhoneVpn.mergeApps(apps, null, PhoneVpn.AppFilter.ACTIVE, "").isEmpty())
    }

    @Test
    fun vpnCountryCacheAndWidgetLabel() {
        assertEquals(
            listOf("https://ipwho.is/", "https://ipapi.co/json/", "https://get.geojs.io/v1/ip/geo.json"),
            PhoneVpn.EXIT_URLS,
        )
        assertTrue(PhoneVpn.EXIT_URLS.all { it.startsWith("https://") })
        assertEquals("", PhoneVpn.vpnIdentity(false, "tun0", listOf("10.8.0.2")))
        assertEquals("tun0|10.8.0.2", PhoneVpn.vpnIdentity(true, "tun0", listOf("10.8.0.2")))
        assertTrue(PhoneVpn.needsExitLookup("tun0|10.8.0.2", "", 0L, 1_000L, force = false))
        assertFalse(PhoneVpn.needsExitLookup("tun0|10.8.0.2", "tun0|10.8.0.2", 1_000L, 50_000L, force = false))
        assertTrue(PhoneVpn.needsExitLookup("tun0|10.8.0.2", "tun0|10.8.0.2", 1_000L, 1_000L + PhoneVpn.EXIT_TTL_MS, force = false))
        assertTrue(PhoneVpn.needsExitLookup("wg0|10.0.0.2", "tun0|10.8.0.2", 1_000L, 2_000L, force = false))
        assertTrue(PhoneVpn.needsExitLookup("tun0|10.8.0.2", "tun0|10.8.0.2", 1_000L, 2_000L, force = true))
        val exit = PhoneVpn.ExitInfo("203.0.113.10", "NL", "Netherlands", "Amsterdam", null, null, 50)
        assertNull(PhoneVpn.shownVpnExit(false, exit, "tun0|10.8.0.2", "tun0", listOf("10.8.0.2")))
        assertNull(PhoneVpn.shownVpnExit(true, exit, "old", "tun0", listOf("10.8.0.2")))
        assertEquals(exit, PhoneVpn.shownVpnExit(true, exit, "tun0|10.8.0.2", "tun0", listOf("10.8.0.2")))
        assertEquals("Нидерланды", PhoneVpn.russianCountryName("nl", "Netherlands"))
        assertEquals("Германия", PhoneVpn.russianCountryName("DE", "Germany"))
        assertEquals("Exampleland", PhoneVpn.russianCountryName("zz", "Exampleland"))
        assertEquals("", PhoneVpn.widgetVpnText(false, "NL", "Netherlands"))
        assertEquals("VPN активен", PhoneVpn.widgetVpnText(true, "", ""))
        assertEquals("VPN: 🇳🇱 Нидерланды", PhoneVpn.widgetVpnText(true, "NL", "Netherlands", includeFlagEmoji = true))
        assertEquals("VPN: Нидерланды", PhoneVpn.widgetVpnText(true, "NL", "Netherlands", includeFlagEmoji = false))
        assertEquals("🇳🇱", PhoneVpn.countryFlag("nl"))
        assertEquals("", PhoneVpn.countryFlag("n"))
    }
}
