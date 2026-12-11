package org.amnezia.monitor.data

/**
 * Российский трафик по клиентам. Список сетей не обязателен: домены .ru/.рф/.su
 * и известные сервисы считаются и без него. 127.0.0.1 никому не приписывается.
 */
object RuTraffic {
    private val labels = setOf(
        "vk.com", "vk.ru", "ok.ru", "mail.ru", "yandex.ru", "ya.ru", "dzen.ru",
        "sberbank.ru", "sber.ru", "gosuslugi.ru", "wildberries.ru", "ozon.ru",
        "avito.ru", "rutube.ru", "max.ru",
    )
    private val suffixes = listOf(".ru", ".su", ".рф", ".xn--p1ai")

    fun domainIsRu(domain: String): Boolean {
        val d = domain.trim().lowercase().trimEnd('.')
        if (d.isBlank() || '.' !in d) return false
        if (suffixes.any { d.endsWith(it) }) return true
        return labels.any { d == it || d.endsWith(".$it") }
    }

    fun isNat(ip: String): Boolean {
        val s = ip.trim()
        if (s == "::1" || s.startsWith("127.")) return true
        if (!s.startsWith("172.")) return false
        val second = s.split('.').getOrNull(1)?.toIntOrNull() ?: return false
        return second in 16..31
    }

    fun isPrivateDest(ip: String): Boolean {
        if (isNat(ip)) return true
        return ip.startsWith("10.") || ip.startsWith("192.168.") || ip.startsWith("169.254.")
    }

    /** Первый src udp/53 — туннельный адрес до NAT. 127.0.0.1 пропускается. */
    fun dnsClients(text: String): Map<String, Int> {
        val counts = linkedMapOf<String, Int>()
        val re = Regex("""src=(\S+)\s+dst=\S+\s+sport=\d+\s+dport=(\d+)""")
        for (line in text.lineSequence()) {
            if (!line.contains("udp", ignoreCase = true)) continue
            val m = re.find(line) ?: continue
            if (m.groupValues[2] != "53") continue
            val ip = m.groupValues[1]
            if (isNat(ip)) continue
            counts[ip] = (counts[ip] ?: 0) + 1
        }
        return counts
    }

    data class Flow(val src: String, val dst: String, val dport: Int, val proto: String)

    fun flows(text: String): List<Flow> {
        val re = Regex("""\b(tcp|udp)\b.*?src=(\S+)\s+dst=(\S+)\s+sport=\d+\s+dport=(\d+)""")
        val out = mutableListOf<Flow>()
        for (line in text.lineSequence()) {
            val m = re.find(line) ?: continue
            val src = m.groupValues[2]
            val dst = m.groupValues[3]
            if (isNat(src) || isPrivateDest(dst)) continue
            out.add(Flow(src, dst, m.groupValues[4].toIntOrNull() ?: 0, m.groupValues[1].lowercase()))
        }
        return out
    }

    /** Если в снимке ровно один туннельный клиент, свежий docker-адрес 172.x относится к нему. */
    fun attributeDockerIp(ip: String, dnsFlows: Map<String, Int>): String {
        if (ip.startsWith("127.") || ip == "::1" || !isNat(ip)) return ip
        val clients = dnsFlows.keys.filter { !isNat(it) }
        return if (clients.size == 1) clients[0] else ip
    }

    /** Строки delegated-ripencc: только RU ipv4 allocated/assigned. Диапазоны inclusive. */
    fun parseRipe(text: String): List<Pair<Long, Long>> {
        val raw = mutableListOf<Pair<Long, Long>>()
        for (line in text.lineSequence()) {
            if (line.isBlank() || line.startsWith("#")) continue
            val p = line.split('|')
            if (p.size < 7 || p[1] != "RU" || p[2] != "ipv4") continue
            if (p[6] != "allocated" && p[6] != "assigned") continue
            val start = ipv4(p[3]) ?: continue
            val count = p[4].toLongOrNull() ?: continue
            if (count <= 0 || count > (1L shl 24)) continue
            raw.add(start to (start + count - 1))
        }
        raw.sortBy { it.first }
        val merged = mutableListOf<Pair<Long, Long>>()
        for ((a, b) in raw) {
            val last = merged.lastOrNull()
            if (last != null && a <= last.second + 1) merged[merged.lastIndex] = last.first to maxOf(last.second, b)
            else merged.add(a to b)
        }
        return merged
    }

    fun contains(nets: List<Pair<Long, Long>>, ip: String): Boolean {
        val n = ipv4(ip) ?: return false
        var lo = 0
        var hi = nets.size - 1
        while (lo <= hi) {
            val mid = (lo + hi) / 2
            val (a, b) = nets[mid]
            when {
                n < a -> hi = mid - 1
                n > b -> lo = mid + 1
                else -> return true
            }
        }
        return false
    }

    private fun ipv4(text: String): Long? {
        val p = text.split('.')
        if (p.size != 4) return null
        var n = 0L
        for (part in p) {
            val v = part.toIntOrNull() ?: return null
            if (v !in 0..255) return null
            n = (n shl 8) or v.toLong()
        }
        return n
    }
}
