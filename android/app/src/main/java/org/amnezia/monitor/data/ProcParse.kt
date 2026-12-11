package org.amnezia.monitor.data

/** Разбор вывода тех же read-only команд, что и у настольного агента. Приватный ключ интерфейса не читается. */
object ProcParse {
    private val NAME = Regex("^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    private val ALLOWED = Regex(
        "^(cat /proc/|head -1 /proc/stat(; sleep 1; head -1 /proc/stat)?$|nproc$|(sudo -n )?docker (ps|exec \\S+ sh -c '(awg|wg|cat|tail) )" +
            "|(sudo -n )?docker logs --tail \\d+ [\\w.-]+$" +
            "|(sudo -n )?docker inspect -f '\\{\\{\\.State\\.Pid\\}\\}' [A-Za-z0-9][A-Za-z0-9_.-]{0,63}$" +
            "|(sudo -n )?nsenter -t [1-9][0-9]{0,9} -n conntrack -L -o extended$" +
            "|(sudo -n )?cat /proc/[1-9][0-9]{0,9}/net/nf_conntrack$" +
            "|^echo AMZ_PART uptime; cat /proc/uptime; echo AMZ_PART loadavg; cat /proc/loadavg; echo AMZ_PART nproc; nproc; echo AMZ_PART meminfo; cat /proc/meminfo; echo AMZ_PART stat; head -1 /proc/stat; sleep 1; head -1 /proc/stat; echo AMZ_PART netdev; cat /proc/net/dev; echo AMZ_PART docker; (sudo -n )?docker ps -a --format '\\{\\{\\.Names\\}\\}\\|\\{\\{\\.Status\\}\\}\\|\\{\\{\\.Image\\}\\}'$)",
    )
    private val UNBOUND = Regex("""(?:^\[(\d+)\].*?)?info: ([0-9a-fA-F.:]+) (\S+?)\.? (\w+) IN\b""")
    private val SKIP_SUFFIX = listOf(".in-addr.arpa", ".ip6.arpa", ".local", ".lan", ".internal")
    private val IPV4 = Regex("""^(?:\d{1,3}\.){3}\d{1,3}$""")
    private val IPV6 = Regex("""^[0-9a-fA-F:]+$""")
    private const val DNS_DOMAINS_PER_CLIENT = 100
    private const val DNS_DOMAIN_CAP = 200
    private const val DNS_WHO_CAP = 16

    /** Как re.match в агенте: совпадение с начала строки, не обязательно до конца (кроме веток с `$`). */
    fun allowed(cmd: String): Boolean = ALLOWED.find(cmd)?.range?.first == 0

    fun safeName(name: String): String? = name.takeIf { NAME.matches(it) }

    fun uptimeSeconds(text: String): Double? = text.trim().split(" ").firstOrNull()?.toDoubleOrNull()

    fun load1(text: String): Double? = text.trim().split(" ").firstOrNull()?.toDoubleOrNull()

    fun nproc(text: String): Int? = text.trim().toIntOrNull()

    fun mem(text: String): Triple<Double, Double, Double>? {
        val vals = mutableMapOf<String, Long>()
        for (line in text.lineSequence()) {
            val m = Regex("""(\w+):\s+(\d+)""").find(line) ?: continue
            vals[m.groupValues[1]] = m.groupValues[2].toLong() * 1024
        }
        val total = vals["MemTotal"] ?: return null
        val avail = vals["MemAvailable"] ?: vals["MemFree"] ?: return null
        if (total <= 0) return null
        val used = total - avail
        val pct = (used * 1000.0 / total).toLong() / 10.0
        return Triple(pct, used.toDouble(), total.toDouble())
    }

    /** Команда чтения CPU: два снимка /proc/stat с паузой 1 с — процент виден уже с первого опроса. */
    const val STAT_CMD = "head -1 /proc/stat; sleep 1; head -1 /proc/stat"

    /** Один exec вместо отдельных cat/nproc/docker ps. Маркеры AMZ_PART режут ответ. */
    fun hostSnapCommand(docker: String = "docker"): String =
        "echo AMZ_PART uptime; cat /proc/uptime; echo AMZ_PART loadavg; cat /proc/loadavg; " +
            "echo AMZ_PART nproc; nproc; echo AMZ_PART meminfo; cat /proc/meminfo; " +
            "echo AMZ_PART stat; $STAT_CMD; echo AMZ_PART netdev; cat /proc/net/dev; " +
            "echo AMZ_PART docker; $docker ps -a --format '{{.Names}}|{{.Status}}|{{.Image}}'"

    fun splitSnap(text: String): Map<String, String> {
        val out = linkedMapOf<String, StringBuilder>()
        var cur: StringBuilder? = null
        for (line in text.lineSequence()) {
            if (line.startsWith("AMZ_PART ")) {
                cur = StringBuilder()
                out[line.removePrefix("AMZ_PART ").trim()] = cur
            } else if (cur != null) {
                if (cur.isNotEmpty()) cur.append('\n')
                cur.append(line)
            }
        }
        return out.mapValues { it.value.toString() }
    }

    fun inspectPidCommand(docker: String, name: String) = "$docker inspect -f '{{.State.Pid}}' $name"

    fun conntrackCommand(asRoot: Boolean, pid: String) =
        "${if (asRoot) "sudo -n " else ""}nsenter -t $pid -n conntrack -L -o extended"

    fun procConntrackCommand(asRoot: Boolean, pid: String) =
        "${if (asRoot) "sudo -n " else ""}cat /proc/$pid/net/nf_conntrack"

    private val rank = mapOf("plain" to 0, "headers" to 1, "unknown" to 2, "awg" to 3, "protected" to 4)

    /** Худший интерфейс контейнера — его и показываем на карточке сервера. */
    fun serverExposure(values: Collection<Pair<String, String>>): Pair<String, String>? =
        values.minByOrNull { rank[it.first] ?: 2 }

    private fun cpuLine(line: String): Pair<Long, Long>? {
        val parts = line.trim().split(Regex("\\s+"))
        if (parts.firstOrNull() != "cpu") return null
        val nums = parts.drop(1).take(8).map { it.toLongOrNull() ?: return null }
        if (nums.size < 4) return null
        val idle = nums[3] + (nums.getOrNull(4) ?: 0L)
        val total = nums.sum()
        return (total - idle) to total
    }

    /** Все строки «cpu …» по порядку (busy, total). Строки cpu0, cpu1 … и мусор пропускаются. */
    fun cpuSamples(text: String): List<Pair<Long, Long>> = text.lineSequence().mapNotNull { cpuLine(it) }.toList()

    /** Последний снимок — база для следующего опроса. */
    fun cpuJiffies(text: String): Pair<Long, Long>? = cpuSamples(text).lastOrNull()

    /** Процент между первым и последним снимком одной команды; null — если снимок один. */
    fun cpuFromSamples(text: String): Double? {
        val s = cpuSamples(text)
        return if (s.size >= 2) cpuPercent(s.first(), s.last()) else null
    }

    fun cpuPercent(prev: Pair<Long, Long>?, cur: Pair<Long, Long>?): Double? {
        if (prev == null || cur == null) return null
        val dt = cur.second - prev.second
        if (dt <= 0) return null
        return ((cur.first - prev.first).toDouble() * 100.0 / dt).coerceIn(0.0, 100.0).let { (it * 10).toLong() / 10.0 }
    }

    fun netDev(text: String): Map<String, Pair<Long, Long>> {
        val res = linkedMapOf<String, Pair<Long, Long>>()
        for (line in text.lineSequence()) {
            val idx = line.indexOf(':')
            if (idx < 0) continue
            val iface = line.substring(0, idx).trim()
            if (iface == "lo" || iface.startsWith("veth")) continue
            val f = line.substring(idx + 1).trim().split(Regex("\\s+"))
            if (f.size >= 9) {
                val rx = f[0].toLongOrNull() ?: continue
                val tx = f[8].toLongOrNull() ?: continue
                res[iface] = rx to tx
            }
        }
        return res
    }

    fun netRates(prev: Map<String, Pair<Long, Long>>?, cur: Map<String, Pair<Long, Long>>, dtSec: Double): Pair<Double, Double>? {
        if (prev == null || dtSec <= 0) return null
        var rx = 0L
        var tx = 0L
        for ((iface, now) in cur) {
            val was = prev[iface] ?: continue
            rx += (now.first - was.first).coerceAtLeast(0)
            tx += (now.second - was.second).coerceAtLeast(0)
        }
        return rx / dtSec to tx / dtSec
    }

    fun dockerPs(text: String): List<ContainerRow> {
        val out = mutableListOf<ContainerRow>()
        for (line in text.lineSequence()) {
            val parts = line.trim().split("|")
            if (parts.size < 2 || parts[0].isBlank()) continue
            val name = parts[0]
            val status = parts[1]
            val image = parts.getOrElse(2) { "" }
            if (!name.startsWith("amnezia") && "amnezia" !in image) continue
            if (safeName(name) == null) continue
            out.add(ContainerRow(name = name, type = containerType(name), up = status.lowercase().startsWith("up"), status = status))
        }
        return out
    }

    fun containerType(name: String): String {
        val n = name.lowercase()
        for (t in listOf("awg", "wireguard", "xray", "openvpn", "cloak", "shadowsocks", "ipsec", "dns", "sftp", "tor")) {
            if (t in n) return t
        }
        return "other"
    }

    fun wgPeers(text: String, nowSec: Long, onlineSec: Int = 180): List<WgPeer> {
        val peers = mutableListOf<WgPeer>()
        for (line in text.lineSequence()) {
            val f = line.trimEnd('\n').split('\t')
            if (f.size != 9) continue
            val hs = f[5].toLongOrNull() ?: continue
            val rx = f[6].toLongOrNull() ?: continue
            val tx = f[7].toLongOrNull() ?: continue
            val age = if (hs > 0) (nowSec - hs).toDouble() else null
            peers.add(
                WgPeer(
                    pubkey = f[1],
                    endpoint = f[3].takeUnless { it.isBlank() || it == "(none)" },
                    allowedIps = f[4],
                    handshake = hs,
                    handshakeAge = age,
                    rx = rx,
                    tx = tx,
                    online = age != null && age < onlineSec,
                ),
            )
        }
        return peers
    }

    fun clientNames(text: String): Map<String, String> {
        val el = runCatching {
            kotlinx.serialization.json.Json.parseToJsonElement(text)
        }.getOrNull() ?: return emptyMap()
        val arr = el as? kotlinx.serialization.json.JsonArray ?: return emptyMap()
        val res = linkedMapOf<String, String>()
        for (item in arr) {
            val o = item as? kotlinx.serialization.json.JsonObject ?: continue
            val id = (o["clientId"] as? kotlinx.serialization.json.JsonPrimitive)?.content ?: continue
            val user = o["userData"] as? kotlinx.serialization.json.JsonObject
            val name = (user?.get("clientName") as? kotlinx.serialization.json.JsonPrimitive)?.content
            if (!name.isNullOrBlank()) res[id] = name
        }
        return res
    }

    fun dnsTop(
        text: String,
        peers: List<WgPeer>,
        names: Map<String, String> = emptyMap(),
        natDns: Map<String, Int> = emptyMap(),
    ): DnsInfo {
        val ipToClient = linkedMapOf<String, String>()
        for (p in peers) {
            val named = names[p.pubkey]?.trim().orEmpty()
            val client = if (named.isNotEmpty()) named else p.pubkey.take(8) + "…"
            for (a in p.allowedIps.split(',')) {
                val ip = a.trim().substringBefore('/').trim()
                if (ip.isNotEmpty()) ipToClient[ip] = client
            }
        }
        val counts = linkedMapOf<String, Int>()
        val perSite = linkedMapOf<String, MutableMap<String, Int>>()
        val perDomain = linkedMapOf<String, DomAcc>()
        val ipsOf = linkedMapOf<String, MutableSet<String>>()
        val byDomain = linkedMapOf<String, DomWho>()
        var queries = 0
        for (line in text.lineSequence()) {
            val row = dnsLine(line.trim()) ?: continue
            queries++
            val site = rootDomain(row.domain)
            counts[site] = (counts[site] ?: 0) + 1
            val ip = RuTraffic.attributeDockerIp(row.ip, natDns)
            val known = ipToClient[ip]
            val client = known ?: ip
            val mapped = known != null && !looksLikeIp(client)
            val sites = perSite.getOrPut(client) { linkedMapOf() }
            sites[site] = (sites[site] ?: 0) + 1
            ipsOf.getOrPut(client) { linkedSetOf() }.add(ip)
            val dom = perDomain.getOrPut(client) { DomAcc() }.domains.getOrPut(row.domain) { Hit(site) }
            dom.n += 1
            dom.last = later(dom.last, row.ts)
            val bucket = byDomain.getOrPut(row.domain) { DomWho(site) }
            val who = bucket.who.getOrPut(client) { HitWho(mapped) }
            who.n += 1
            who.last = later(who.last, row.ts)
        }
        if (queries == 0) {
            return DnsInfo(
                "no_log",
                "Журнал DNS на сервере пуст или не включён. Включить его можно в Amnezia Monitor на компьютере: кнопка «Включить DNS-журнал» на карточке сервера.",
                null, emptyList(), emptyList(),
            )
        }
        val top = counts.entries.sortedByDescending { it.value }.take(12).map { DnsSite(it.key, it.value) }
        val users = perSite.map { (client, sites) ->
            val items = sites.entries.sortedByDescending { it.value }.take(8).map { DnsSite(it.key, it.value) }
            DnsUser(client, sites.values.sum(), items)
        }.sortedByDescending { it.total }
        val clients = perDomain.map { (client, acc) ->
            val doms = acc.domains.map { (domain, hit) ->
                DnsDomain(domain, hit.site, hit.n, hit.last)
            }
            val shown = pickRows(doms, DNS_DOMAINS_PER_CLIENT, { it.domain }, { it.count }, { it.lastTs })
            val last = doms.mapNotNull { it.lastTs }.maxOrNull()
            DnsClientActivity(
                client = client,
                total = doms.sumOf { it.count },
                lastTs = last,
                mapped = !looksLikeIp(client),
                ips = ipsOf[client].orEmpty().sorted(),
                domains = shown,
                domainsTotal = doms.size,
                truncated = shown.size < doms.size,
            )
        }.sortedByDescending { it.total }
        val domains = byDomain.map { (domain, bucket) ->
            val who = bucket.who.map { (client, hit) ->
                DnsWho(client, hit.n, hit.last, hit.mapped)
            }.sortedWith(compareByDescending<DnsWho> { it.count }.thenByDescending { it.lastTs ?: 0.0 }.thenBy { it.client })
            val last = who.mapNotNull { it.lastTs }.maxOrNull()
            DnsDomainActivity(
                domain = domain,
                site = bucket.site,
                count = who.sumOf { it.count },
                lastTs = last,
                clients = who.take(DNS_WHO_CAP),
                clientsTotal = who.size,
            )
        }
        val shownDomains = pickRows(domains, DNS_DOMAIN_CAP, { it.domain }, { it.count }, { it.lastTs })
        val unmapped = clients.filter { !it.mapped }.sumOf { it.total }
        return DnsInfo(
            status = "ok",
            note = null,
            queries = queries,
            top = top,
            perUser = users,
            clients = clients,
            domains = shownDomains,
            unmappedQueries = unmapped,
            domainsTotal = domains.size,
            domainsTruncated = shownDomains.size < domains.size,
        )
    }

    private class Hit(val site: String) {
        var n: Int = 0
        var last: Double? = null
    }

    private class HitWho(val mapped: Boolean) {
        var n: Int = 0
        var last: Double? = null
    }

    private class DomAcc {
        val domains = linkedMapOf<String, Hit>()
    }

    private class DomWho(val site: String) {
        val who = linkedMapOf<String, HitWho>()
    }

    private data class DnsRow(val ts: Double?, val ip: String, val domain: String)

    private fun later(cur: Double?, ts: Double?): Double? {
        if (ts == null) return cur
        if (cur == null || ts > cur) return ts
        return cur
    }

    private fun looksLikeIp(value: String): Boolean {
        if (IPV4.matches(value)) return true
        return ':' in value && IPV6.matches(value)
    }

    private fun <T> pickRows(
        items: List<T>,
        cap: Int,
        id: (T) -> String,
        n: (T) -> Int,
        ts: (T) -> Double?,
    ): List<T> {
        if (items.size <= cap) return items
        val byN = items.sortedWith(compareByDescending<T> { n(it) }.thenByDescending { ts(it) ?: 0.0 }.thenBy { id(it) })
        val byT = items.sortedWith(compareByDescending<T> { ts(it) ?: 0.0 }.thenByDescending { n(it) }.thenBy { id(it) })
        val fresh = maxOf(1, cap / 3)
        val freq = cap - fresh
        val chosen = ArrayList<T>(cap)
        val seen = HashSet<String>()
        for (d in byN.take(freq)) {
            chosen.add(d)
            seen.add(id(d))
        }
        for (d in byT) {
            val k = id(d)
            if (k in seen) continue
            chosen.add(d)
            seen.add(k)
            if (chosen.size >= cap) break
        }
        return chosen
    }

    private fun dnsLine(line: String): DnsRow? {
        if (line.isEmpty()) return null
        if (line.startsWith("{")) {
            val o = runCatching {
                kotlinx.serialization.json.Json.parseToJsonElement(line) as? kotlinx.serialization.json.JsonObject
            }.getOrNull() ?: return null
            val qh = (o["QH"] as? kotlinx.serialization.json.JsonPrimitive)?.content ?: return null
            val ip = (o["IP"] as? kotlinx.serialization.json.JsonPrimitive)?.content ?: return null
            val dom = qh.trim('.').lowercase()
            if (!keepDomain(dom)) return null
            val rawT = (o["T"] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content
            val ts = rawT?.let { runCatching { java.time.Instant.parse(it).epochSecond.toDouble() }.getOrNull() }
            return DnsRow(ts, ip, dom)
        }
        val m = UNBOUND.find(line) ?: return null
        val dom = m.groupValues[3].trim('.').lowercase()
        if (!keepDomain(dom)) return null
        val ts = m.groupValues[1].toDoubleOrNull()
        return DnsRow(ts, m.groupValues[2], dom)
    }

    private fun keepDomain(dom: String): Boolean {
        if (dom.isBlank() || "." !in dom || dom == "localhost") return false
        return SKIP_SUFFIX.none { dom.endsWith(it) }
    }

    private fun rootDomain(domain: String): String {
        val parts = domain.trim('.').lowercase().split('.')
        val sld = setOf("co", "com", "org", "net", "gov", "edu", "ac")
        if (parts.size >= 3 && parts.last().length == 2 && parts[parts.size - 2] in sld) {
            return parts.takeLast(3).joinToString(".")
        }
        return parts.takeLast(2).joinToString(".")
    }

    private val AWG_SHOW = Regex("""(?i)^\s*(jc|jmin|jmax|s[1-4]|h[1-4])\s*:\s*(\S+)\s*$""")
    private val AWG_CONF = Regex("""(?i)^\s*(jc|jmin|jmax|s[1-4]|h[1-4])\s*=\s*(\S+)\s*$""")
    const val AWG_SPLIT = "AMNEZIA_AWG_SPLIT"

    /** plain / headers / awg / unknown. Числа Jc и H в результат не входят — только вердикт и пояснение. */
    fun exposure(proto: String, dump: String, meta: String = ""): Pair<String, String> {
        val params = linkedMapOf<String, String>()
        readDump(dump, params)
        val parts = meta.split(AWG_SPLIT, limit = 2)
        val show = linkedMapOf<String, String>()
        val omitted = readShow(parts.getOrElse(0) { "" }, show)
        val conf = linkedMapOf<String, String>()
        readConf(parts.getOrElse(1) { "" }, conf)
        for ((k, v) in conf) if (k !in params) params[k] = v
        for ((k, v) in show) if (k !in params) params[k] = v
        val headersOmitted = omitted && listOf("h1", "h2", "h3", "h4").none { it in params }
        return classifyExposure(proto, params, headersOmitted)
    }

    private fun readDump(text: String, into: MutableMap<String, String>) {
        for (line in text.lineSequence()) {
            val f = line.trimEnd('\n').split('\t')
            if (f.size < 14 || f.size == 9 || f.getOrNull(3)?.all { it.isDigit() } != true) continue
            val old = f[4] == "off" || f[4].startsWith("0x")
            val keys = if (old) {
                listOf("jc", "jmin", "jmax", "s1", "s2", "h1", "h2", "h3", "h4")
            } else {
                if (f.size < 15) continue
                listOf("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4")
            }
            val chunk = if (old) f.drop(5) else f.drop(4)
            keys.forEachIndexed { i, key ->
                val raw = chunk.getOrNull(i)?.trim().orEmpty()
                if (raw.isNotEmpty() && raw != "(null)" && raw != "(none)" && key !in into) into[key] = raw
            }
            if (!old && f.size > 20) {
                val hk = f[20].trim()
                if (hk.isNotEmpty() && hk != "(null)" && hk != "(none)" && !hk.equals("off", true)) into["_hp"] = "1"
                if (f.size > 27 && f[27].trim().equals("on", true)) into["_rt"] = "1"
                if (f.size > 28 && f[28].trim().equals("on", true)) into["_dc"] = "1"
            }
        }
    }

    private fun readShow(text: String, into: MutableMap<String, String>): Boolean {
        var saw = false
        for (line in text.lineSequence()) {
            val low = line.trim().lowercase()
            if (low.startsWith("interface:")) {
                saw = true
                continue
            }
            if ("private key" in low || "preshared key" in low || "public key" in low) continue
            if ("header protection" in low) {
                val valPart = line.substringAfter(":", "").trim()
                if (valPart.isNotEmpty() && !valPart.equals("(none)", true) && !valPart.equals("(null)", true) &&
                    !valPart.equals("off", true)
                ) into["_hp"] = "1"
                continue
            }
            if (low.startsWith("random trailers:") && low.endsWith("on")) {
                into["_rt"] = "1"
                continue
            }
            if (low.contains("disable cookies:") && low.endsWith("on")) {
                into["_dc"] = "1"
                continue
            }
            val m = AWG_SHOW.find(line) ?: continue
            into.putIfAbsent(m.groupValues[1].lowercase(), m.groupValues[2])
        }
        return saw && listOf("h1", "h2", "h3", "h4").none { it in into }
    }

    private fun readConf(text: String, into: MutableMap<String, String>) {
        for (line in text.lineSequence()) {
            if (Regex("""(?i)^\s*(PrivateKey|PresharedKey|PublicKey)\s*=""").containsMatchIn(line)) continue
            val hk = Regex("""(?i)^\s*HeaderProtectionKey\s*=\s*(\S+)""").find(line)
            if (hk != null) {
                val v = hk.groupValues[1]
                if (!v.equals("(none)", true) && !v.equals("(null)", true) && !v.equals("off", true)) into["_hp"] = "1"
                continue
            }
            val flag = Regex("""(?i)^\s*(RandomTrailers|DisableCookies)\s*=\s*(\S+)""").find(line)
            if (flag != null && flag.groupValues[2].equals("on", true)) {
                into[if (flag.groupValues[1].equals("RandomTrailers", true)) "_rt" else "_dc"] = "1"
                continue
            }
            val m = AWG_CONF.find(line) ?: continue
            into.putIfAbsent(m.groupValues[1].lowercase(), m.groupValues[2])
        }
    }

    private fun headerDefault(value: String?, n: Int): Boolean {
        if (value == null) return false
        val s = value.trim()
        return s == n.toString() || s == "$n-$n"
    }

    private fun classifyExposure(proto: String, params: Map<String, String>, headersOmitted: Boolean): Pair<String, String> {
        val hasH = (1..4).all { params["h$it"]?.isNotBlank() == true }
        val headersDefault = if (headersOmitted && !hasH) {
            true
        } else {
            hasH && (1..4).all { headerDefault(params["h$it"], it) }
        }
        if (params["_hp"] == "1" || params["_rt"] == "1" || params["_dc"] == "1" ||
            listOf("s3", "s4").any { (params[it]?.toIntOrNull() ?: 0) > 0 }
        ) {
            return "protected" to "Новый AmneziaWG: заголовки закрыты ключом защиты (или заданы S3/S4, RandomTrailers). " +
                "H1–H4 = 1–4 здесь норма и не значит «чистый WireGuard». Сам ключ монитор не хранит."
        }
        val junk = listOf("jc", "s1", "s2").any { (params[it]?.toIntOrNull() ?: 0) > 0 }
        if ((hasH || headersOmitted) && !headersDefault && hasH) {
            return "awg" to "H1–H4 на интерфейсе не равны 1–4, заголовки не как у чистого WireGuard. " +
                "Клиент с другими H1–H4 сессию не установит. Свой Jc клиента по SSH не виден."
        }
        if (headersDefault && junk) {
            return "headers" to "Старый AmneziaWG без защиты заголовков: H1–H4 = 1–4. Мусор Jc/S1/S2 есть, " +
                "но сам handshake DPI часто узнаёт. Параметры общие на интерфейс, не на клиента."
        }
        if (headersDefault) {
            return "plain" to "Обфускации нет: H1–H4 = 1–4, Jc и S1/S2 нулевые или не заданы. " +
                "Любой клиент этого интерфейса светит порт как обычный WireGuard."
        }
        if (proto == "wireguard") {
            return "plain" to "Контейнер WireGuard, не AmneziaWG. Handshake и размер пакетов как у обычного WG."
        }
        return "unknown" to "Jc и H1–H4 не прочитались. Нельзя сказать, обфусцирован ли интерфейс."
    }
}

data class WgPeer(
    val pubkey: String,
    val endpoint: String?,
    val allowedIps: String,
    val handshake: Long,
    val handshakeAge: Double?,
    val rx: Long,
    val tx: Long,
    val online: Boolean,
)
