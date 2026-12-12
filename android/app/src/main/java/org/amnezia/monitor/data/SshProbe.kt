package org.amnezia.monitor.data

import com.jcraft.jsch.ChannelExec
import com.jcraft.jsch.HostKey
import com.jcraft.jsch.HostKeyRepository
import com.jcraft.jsch.JSch
import com.jcraft.jsch.Logger
import com.jcraft.jsch.Session
import com.jcraft.jsch.UserInfo
import java.io.ByteArrayOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.Base64

data class ProbePrev(
    val tsMs: Long = 0,
    val cpu: Pair<Long, Long>? = null,
    val net: Map<String, Pair<Long, Long>> = emptyMap(),
    val peers: Map<String, Pair<Long, Long>> = emptyMap(),
)

data class LocalPoll(
    val summary: ServerSummary,
    val detail: ServerDetail,
    val prev: ProbePrev,
    val hostKey: HostKeyMismatch? = null,
)

/**
 * Опрос одного сервера. Команды только из белого списка чтения — те же, что у настольного агента.
 * Конфигурация сервера не меняется.
 */
object SshProbe {
    private const val CONNECT_MS = PollMerge.CONNECT_MS
    private const val COMMAND_MS = PollMerge.COMMAND_MS
    private val sessions = java.util.concurrent.ConcurrentHashMap<String, Session>()
    private val sessionLocks = java.util.concurrent.ConcurrentHashMap<String, Any>()

    class CommandTimeout(message: String) : Exception(message)

    fun closeSession(id: String) {
        sessions.remove(id)?.let { runCatching { it.disconnect() } }
    }

    fun closeSessions() {
        sessions.keys.toList().forEach { closeSession(it) }
    }
    private const val DNS_LINES = 400
    private const val DNS_UNBOUND_LINES = 1500
    private const val MAX_OUT = 400_000

    fun poll(
        server: ImportedServer,
        prev: ProbePrev?,
        knownKeys: MutableMap<String, String>,
        nowMs: Long = System.currentTimeMillis(),
        ruWatch: Boolean = false,
        ruNets: List<Pair<Long, Long>> = emptyList(),
    ): LocalPoll {
        val lock = sessionLocks.computeIfAbsent(server.id) { Any() }
        return synchronized(lock) {
            pollLocked(server, prev, knownKeys, nowMs, ruWatch, ruNets)
        }
    }

    private fun pollLocked(
        server: ImportedServer,
        prev: ProbePrev?,
        knownKeys: MutableMap<String, String>,
        nowMs: Long,
        ruWatch: Boolean,
        ruNets: List<Pair<Long, Long>>,
    ): LocalPoll {
        val tcp = tcpLatency(server.host, server.port, PollMerge.TCP_MS)
        if (!server.hasSshAuth) {
            return bare(server, tcp, nowMs, prev, if (tcp == null) "SSH-порт недоступен" else
                "Адрес импортирован без пароля SSH. Для CPU, памяти и пиров нужна полная резервная копия Amnezia или ссылка vpn:// с доступом к серверу.")
        }
        val repo = BookHostKeys(knownKeys, server.port)
        var reused = sessions[server.id]?.isConnected == true
        var attempt = 0
        val result = try {
            var done: LocalPoll? = null
            while (done == null) {
                try {
                    val cached = sessions[server.id]
                    val session = if (reused && cached != null && cached.isConnected) {
                        cached
                    } else {
                        connect(server, repo).also { sessions[server.id] = it }
                    }
                    val measured = tcp ?: tcpLatency(server.host, server.port, 4_000)
                    done = readServer(server, session, measured, prev, nowMs, ruWatch, ruNets)
                } catch (e: Exception) {
                    closeSession(server.id)
                    if (!PollMerge.retryReused(reused, attempt) || repo.mismatch != null) throw e
                    reused = false
                    attempt++
                }
            }
            done
        } catch (e: Exception) {
            val mm = repo.mismatch
            if (mm != null) {
                val text = "Ключ SSH сервера изменился — опрос остановлен до входа, пароль не отправлялся. " +
                    "Было: " + mm.old.joinToString { "${it.type} ${it.fingerprint}" } +
                    ". Сейчас: ${mm.new.type} ${mm.new.fingerprint}."
                val b = bare(server, tcp, nowMs, prev, text)
                b.copy(summary = b.summary.copy(hostKey = mm), hostKey = mm)
            } else {
                bare(server, tcp, nowMs, prev, sshError(e))
            }
        } finally {
            knownKeys.clear()
            knownKeys.putAll(repo.keys)
        }
        return result
    }

    fun tcpLatency(host: String, port: Int, timeoutMs: Int): Double? {
        val t0 = System.nanoTime()
        return try {
            Socket().use { s -> s.connect(InetSocketAddress(host, port), timeoutMs) }
            (System.nanoTime() - t0) / 1_000_000.0
        } catch (_: Exception) {
            null
        }
    }

    /**
     * ICMP-пинг системной утилитой ping (есть на Android без root). Как у панели ПК: средний RTT, мс.
     * null — утилиты нет, ICMP закрыт или адрес странный.
     */
    fun icmpPing(host: String, count: Int = 2): Double? {
        if (!HOST_RE.matches(host)) return null
        return try {
            val p = ProcessBuilder("ping", "-c", count.toString(), "-W", "2", host)
                .redirectErrorStream(true).start()
            val out = StringBuilder()
            val reader = Thread { runCatching { out.append(p.inputStream.bufferedReader().readText()) } }
            reader.start()
            if (!p.waitFor(8, java.util.concurrent.TimeUnit.SECONDS)) { p.destroyForcibly(); return null }
            reader.join(1_000)
            parsePing(out.toString())
        } catch (_: Exception) {
            null
        }
    }

    private val HOST_RE = Regex("^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$")

    /** «rtt min/avg/max/mdev = 30.1/32.4/34.7/2.3 ms» → 32.4; иначе среднее по «time=…». */
    fun parsePing(out: String): Double? {
        Regex("= [\\d.]+/([\\d.]+)/").find(out)?.let { return it.groupValues[1].toDoubleOrNull() }
        val times = Regex("time[=<]([\\d.]+)").findAll(out).mapNotNull { it.groupValues[1].toDoubleOrNull() }.toList()
        return if (times.isEmpty()) null else times.average()
    }

    /**
     * Только обмен ключами, без входа: какой ключ хоста сервер показывает сейчас.
     * Нужен для «Доверять новому ключу» — сверить с отпечатком, который видел пользователь.
     */
    fun fetchHostKey(host: String, port: Int, algo: String? = null): ByteArray? {
        JSch.setLogger(QuietLog)
        val jsch = JSch()
        val grab = GrabHostKey()
        jsch.hostKeyRepository = grab
        val session = jsch.getSession("hostkey-probe", host, port)
        session.setConfig("StrictHostKeyChecking", "yes")
        if (algo != null) session.setConfig("server_host_key", algo)
        session.timeout = CONNECT_MS
        try {
            session.connect(CONNECT_MS)
        } catch (_: Exception) {
            // ожидаемо: GrabHostKey отклоняет ключ, вход не начинается
        } finally {
            try {
                session.disconnect()
            } catch (_: Exception) {
            }
        }
        return grab.seen
    }

    /** Ключ сервера, совпадающий с подтверждённым отпечатком, или null. */
    fun fetchMatchingKey(host: String, port: Int, fingerprint: String): ByteArray? {
        fetchHostKey(host, port)?.let { if (HostKeyBook.fingerprint(it) == fingerprint) return it }
        val algos = (JSch.getConfig("server_host_key") ?: "").split(',').filter { it.isNotBlank() }
        for (a in algos) {
            val k = fetchHostKey(host, port, a) ?: continue
            if (HostKeyBook.fingerprint(k) == fingerprint) return k
        }
        return null
    }

    private fun connect(server: ImportedServer, repo: BookHostKeys): Session {
        JSch.setLogger(QuietLog)
        val jsch = JSch()
        if (server.privateKey.isNotBlank()) {
            jsch.addIdentity("imported", server.privateKey.toByteArray(StandardCharsets.UTF_8), null, null)
        }
        jsch.hostKeyRepository = repo
        val session = jsch.getSession(server.user, server.host, server.port)
        if (server.password.isNotBlank()) session.setPassword(server.password)
        session.setConfig("StrictHostKeyChecking", "yes")
        // Сначала типы ключей, уже известные для этого хоста — без ложной «смены ключа» из-за типа.
        val defaults = (JSch.getConfig("server_host_key") ?: "").split(',').filter { it.isNotBlank() }
        val host = HostKeyBook.entryName(server.host, server.port)
        if (defaults.isNotEmpty()) {
            session.setConfig("server_host_key", HostKeyBook.preferredAlgorithms(repo.keys, host, defaults).joinToString(","))
        }
        session.setConfig("PreferredAuthentications", if (server.privateKey.isNotBlank()) "publickey,password" else "password")
        session.timeout = COMMAND_MS
        session.connect(CONNECT_MS)
        return session
    }

    private fun readServer(
        server: ImportedServer,
        session: Session,
        tcp: Double?,
        prev: ProbePrev?,
        nowMs: Long,
        ruWatch: Boolean,
        ruNets: List<Pair<Long, Long>>,
    ): LocalPoll {
        fun exec(cmd: String): String {
            if (!ProcParse.allowed(cmd)) throw SecurityException("команда вне белого списка")
            return execLimited(session, cmd).second
        }
        fun execSoft(cmd: String): String {
            if (!session.isConnected) return ""
            return try {
                exec(cmd)
            } catch (_: Exception) {
                ""
            }
        }
        val parts = ProcParse.splitSnap(exec(ProcParse.hostSnapCommand("docker")))
        val uptime = ProcParse.uptimeSeconds(parts["uptime"].orEmpty())
        val load = ProcParse.load1(parts["loadavg"].orEmpty())
        val nproc = ProcParse.nproc(parts["nproc"].orEmpty())
        val mem = ProcParse.mem(parts["meminfo"].orEmpty())
        val statText = parts["stat"].orEmpty()
        val cpu = ProcParse.cpuJiffies(statText)
        val net = ProcParse.netDev(parts["netdev"].orEmpty())
        val dt = if (prev == null) 0.0 else (nowMs - prev.tsMs) / 1000.0
        val cpuPct = ProcParse.cpuFromSamples(statText) ?: ProcParse.cpuPercent(prev?.cpu, cpu)
        val rates = ProcParse.netRates(prev?.net, net, dt)
        var docker = "docker"
        var containers = ProcParse.dockerPs(parts["docker"].orEmpty())
        var dockerError: String? = null
        if (containers.isEmpty()) {
            val alt = try {
                execCode(session, dockerPs("sudo -n docker"))
            } catch (_: Exception) {
                1 to ""
            }
            val parsed = ProcParse.dockerPs(alt.second)
            if (alt.first == 0 && parsed.isNotEmpty()) {
                docker = "sudo -n docker"
                containers = parsed
            } else if (parts["docker"].isNullOrBlank()) {
                dockerError = "docker ps не выполнен (нужны права root или группа docker)"
            }
        }
        val names = linkedMapOf<String, String>()
        val peers = mutableListOf<Pair<String, WgPeer>>()
        val exposureOf = linkedMapOf<String, Pair<String, String>>()
        for (c in containers) {
            if (!c.up || (c.type != "awg" && c.type != "wireguard")) continue
            val cname = ProcParse.safeName(c.name) ?: continue
            names.putAll(ProcParse.clientNames(execSoft(clientsCmd(docker, cname, c.type))))
            val dump = execSoft(wgCmd(docker, cname))
            if (dump.isNotBlank()) {
                exposureOf[c.name] = ProcParse.exposure(c.type, dump, execSoft(awgMetaCmd(docker, cname)))
                for (p in ProcParse.wgPeers(dump, nowMs / 1000)) {
                    peers.add(c.name to p)
                }
            }
        }
        val natDns = linkedMapOf<String, Int>()
        val flowClients = linkedMapOf<String, MutableList<String>>()
        if (ruWatch) {
            val root = docker.startsWith("sudo")
            for (c in containers) {
                if (!session.isConnected) break
                if (!c.up || (c.type != "awg" && c.type != "wireguard")) continue
                val cname = ProcParse.safeName(c.name) ?: continue
                val pid = execSoft(ProcParse.inspectPidCommand(docker, cname)).lineSequence()
                    .map { it.trim() }.lastOrNull { it.isNotEmpty() }.orEmpty()
                if (pid.isEmpty() || !pid.all { it.isDigit() }) continue
                var table = execSoft(ProcParse.conntrackCommand(root, pid))
                if (!table.contains("src=")) table = execSoft(ProcParse.procConntrackCommand(root, pid))
                for ((ip, n) in RuTraffic.dnsClients(table)) natDns[ip] = (natDns[ip] ?: 0) + n
                for (flow in RuTraffic.flows(table)) {
                    if (ruNets.isNotEmpty() && !RuTraffic.contains(ruNets, flow.dst)) continue
                    flowClients.getOrPut(flow.src) { mutableListOf() }.add("${flow.dst}:${flow.dport}")
                }
            }
        }
        val dnsC = containers.firstOrNull { it.type == "dns" && it.up }
        val dns = if (dnsC == null) {
            DnsInfo(
                "no_container",
                "На сервере нет контейнера amnezia-dns, поэтому сайты не видны.",
                null, emptyList(), emptyList(),
            )
        } else {
            val cname = ProcParse.safeName(dnsC.name)
            val text = if (cname == null || !session.isConnected) "" else {
                val log = execSoft(dnsLogCmd(docker, cname))
                if (log.isNotBlank()) log else execSoft(dnsDockerLogs(docker, cname))
            }
            ProcParse.dnsTop(text, peers.map { it.second }, names, natDns)
        }
        val users = peers.map { (container, p) ->
            val was = prev?.peers?.get(p.pubkey)
            val rateDown = if (was != null && dt > 0) (p.tx - was.second).coerceAtLeast(0) / dt else null
            val rateUp = if (was != null && dt > 0) (p.rx - was.first).coerceAtLeast(0) / dt else null
            UserRow(
                client = names[p.pubkey] ?: (p.pubkey.take(8) + "…"),
                pubkey = p.pubkey.take(10) + "…",
                container = container,
                online = p.online,
                handshakeAge = p.handshakeAge,
                endpoint = p.endpoint?.substringBeforeLast(':'),
                rateDown = rateDown,
                rateUp = rateUp,
                spark = emptyList(),
                down24h = 0.0,
                up24h = 0.0,
                downTotal = p.tx.toDouble(),
                upTotal = p.rx.toDouble(),
                exposure = exposureOf[container]?.first,
                exposureNote = exposureOf[container]?.second,
            )
        }.sortedWith(compareBy<UserRow> { !it.online }.thenByDescending { (it.downTotal ?: 0.0) + (it.upTotal ?: 0.0) })
        val online = users.count { it.online }
        val age = if (prev == null) 0.0 else dt
        val badge = ProcParse.serverExposure(exposureOf.values)
        val tunnelName = linkedMapOf<String, String>()
        for ((_, p) in peers) {
            val client = names[p.pubkey] ?: (p.pubkey.take(8) + "…")
            for (a in p.allowedIps.split(',')) {
                val ip = a.substringBefore('/').trim()
                if (ip.isNotEmpty()) tunnelName[ip] = client
            }
        }
        val ruClients = buildRu(dns, tunnelName, flowClients)
        val summary = ServerSummary(
            name = server.name,
            host = server.host,
            status = "up",
            ageSec = age,
            tcpMs = tcp,
            cpu = cpuPct,
            mem = mem?.first,
            peersOnline = online,
            peersTotal = users.size,
            rxBps = rates?.first,
            txBps = rates?.second,
            error = dockerError,
            localId = server.id,
            exposure = badge?.first,
            exposureNote = badge?.second,
        )
        val detail = ServerDetail(
            name = server.name,
            host = server.host,
            current = Current(
                status = "up",
                error = dockerError,
                ageSec = age,
                tcpMs = tcp,
                uptimeSec = uptime,
                load1 = load,
                nproc = nproc,
                cpu = cpuPct,
                mem = mem?.first,
                memUsed = mem?.second,
                memTotal = mem?.third,
                rxBps = rates?.first,
                txBps = rates?.second,
            ),
            containers = containers,
            series = null,
            users = users,
            down24h = null,
            up24h = null,
            dns = dns,
            events = emptyList(),
            ruClients = ruClients,
        )
        return LocalPoll(
            summary, detail,
            ProbePrev(
                tsMs = nowMs,
                cpu = cpu,
                net = net,
                peers = peers.associate { it.second.pubkey to (it.second.rx to it.second.tx) },
            ),
        )
    }

    private fun buildRu(
        dns: DnsInfo,
        tunnelName: Map<String, String>,
        flowClients: Map<String, List<String>>,
    ): List<RuClient> {
        val byName = linkedMapOf<String, MutableList<String>>()
        for (c in dns.clients) {
            val tops = c.domains.filter { RuTraffic.domainIsRu(it.domain) }.map { it.domain }
            if (tops.isNotEmpty()) byName.getOrPut(c.client) { mutableListOf() }.addAll(tops)
        }
        for ((ip, labels) in flowClients) {
            val name = tunnelName[ip] ?: ip
            if (RuTraffic.isNat(name)) continue
            byName.getOrPut(name) { mutableListOf() }.addAll(labels.take(3))
        }
        return byName.map { (client, tops) -> RuClient(client, tops.size, tops.distinct().take(5)) }
            .sortedByDescending { it.flows }
    }

    private fun bare(server: ImportedServer, tcp: Double?, nowMs: Long, prev: ProbePrev?, error: String): LocalPoll {
        val status = if (tcp != null && server.hasSshAuth) "down" else if (tcp != null) "nodata" else "down"
        val summary = ServerSummary(
            name = server.name, host = server.host, status = status,
            ageSec = if (prev == null) null else (nowMs - prev.tsMs) / 1000.0,
            tcpMs = tcp, cpu = null, mem = null, peersOnline = null, peersTotal = null,
            rxBps = null, txBps = null, error = error, localId = server.id,
        )
        val detail = ServerDetail(
            name = server.name, host = server.host,
            current = Current(status = status, error = error, tcpMs = tcp, ageSec = summary.ageSec),
            containers = emptyList(), series = null, users = emptyList(),
            down24h = null, up24h = null,
            dns = DnsInfo("nodata", error, null, emptyList(), emptyList()),
            events = emptyList(),
        )
        return LocalPoll(summary, detail, prev ?: ProbePrev(tsMs = nowMs))
    }

    private fun execCode(session: Session, cmd: String): Pair<Int, String> {
        if (!ProcParse.allowed(cmd)) throw SecurityException("команда вне белого списка")
        return execLimited(session, cmd)
    }

    private fun execLimited(session: Session, cmd: String): Pair<Int, String> {
        val channel = session.openChannel("exec") as ChannelExec
        channel.setCommand(cmd)
        channel.setInputStream(null)
        val err = ByteArrayOutputStream()
        channel.setErrStream(err)
        val input = channel.inputStream
        channel.connect(COMMAND_MS)
        val out = ByteArrayOutputStream()
        val buf = ByteArray(4096)
        val start = System.currentTimeMillis()
        var timedOut = false
        while (true) {
            while (input.available() > 0) {
                val n = input.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
                if (out.size() > MAX_OUT) break
            }
            if (channel.isClosed || out.size() > MAX_OUT) break
            if (System.currentTimeMillis() - start > COMMAND_MS) {
                timedOut = true
                break
            }
            Thread.sleep(30)
        }
        while (input.available() > 0 && out.size() <= MAX_OUT) {
            val n = input.read(buf)
            if (n < 0) break
            out.write(buf, 0, n)
        }
        val rc = if (timedOut) -1 else channel.exitStatus
        channel.disconnect()
        if (timedOut) throw CommandTimeout("команда не ответила за ${COMMAND_MS / 1000} с")
        val text = (out.toString(StandardCharsets.UTF_8.name()) + err.toString(StandardCharsets.UTF_8.name()))
        val clipped = if (text.length > MAX_OUT) text.substring(0, MAX_OUT) else text
        return (if (rc < 0) 1 else rc) to clipped
    }

    private fun dockerPs(docker: String) = "$docker ps -a --format '{{.Names}}|{{.Status}}|{{.Image}}'"

    private fun wgCmd(docker: String, name: String) =
        "$docker exec $name sh -c 'awg show all dump 2>/dev/null || wg show all dump'"

    private fun awgMetaCmd(docker: String, name: String) =
        "$docker exec $name sh -c 'awg show all 2>/dev/null || wg show all; echo ${ProcParse.AWG_SPLIT}; " +
            "cat /opt/amnezia/awg/awg0.conf /opt/amnezia/awg/wg0.conf /opt/amnezia/wireguard/wg0.conf 2>/dev/null'"

    private fun clientsCmd(docker: String, name: String, type: String) =
        "$docker exec $name sh -c 'cat /opt/amnezia/$type/clientsTable 2>/dev/null || cat /opt/amnezia/*/clientsTable 2>/dev/null'"

    /** Журнал Amnezia Unbound (как у настольной программы) и два последних архива; старые пути — запасные. */
    private fun dnsLogCmd(docker: String, name: String) =
        "$docker exec $name sh -c 'tail -n $DNS_UNBOUND_LINES /opt/unbound/etc/unbound/unbound.log 2>/dev/null; " +
            "for f in \$(ls -1 /opt/unbound/etc/unbound/log-archive/unbound-*.log 2>/dev/null | sort | tail -n 2); " +
            "do tail -n $DNS_UNBOUND_LINES \"\$f\"; done; " +
            "tail -n $DNS_LINES /opt/adguardhome/work/data/querylog.json 2>/dev/null || tail -n $DNS_LINES /var/log/unbound/unbound.log 2>/dev/null || tail -n $DNS_LINES /var/log/unbound.log 2>/dev/null'"

    private fun dnsDockerLogs(docker: String, name: String) = "$docker logs --tail $DNS_LINES $name"

    private fun sshError(e: Exception): String {
        val msg = e.message.orEmpty()
        return when {
            msg.contains("Auth fail", true) || msg.contains("authentication", true) ||
                e.javaClass.simpleName.contains("Auth") ->
                "SSH отклонил вход. В клиентском конфиге пароля нет — нужна полная резервная копия."
            msg.contains("HostKey", true) || msg.contains("reject HostKey", true) ->
                "Ключ хоста не принят, подключение остановлено"
            msg.contains("timeout", true) || e.javaClass.simpleName.contains("Timeout") -> "Таймаут SSH"
            msg.contains("белого списка") -> "Внутренняя ошибка: команда не из списка чтения"
            else -> "SSH: ${e.javaClass.simpleName}"
        }
    }

    private object QuietLog : Logger {
        override fun isEnabled(level: Int) = false
        override fun log(level: Int, message: String?) = Unit
    }

    private class BookHostKeys(seed: Map<String, String>, private val port: Int) : HostKeyRepository {
        val keys: MutableMap<String, String> = seed.toMutableMap()
        var mismatch: HostKeyMismatch? = null

        override fun check(host: String?, key: ByteArray?): Int {
            if (host == null || key == null) return HostKeyRepository.NOT_INCLUDED
            return when (HostKeyBook.check(keys, host, key)) {
                HostKeyBook.Result.NEW -> {
                    HostKeyBook.add(keys, host, key)   // первый вход (TOFU)
                    HostKeyRepository.OK
                }
                HostKeyBook.Result.OK -> HostKeyRepository.OK
                else -> {
                    mismatch = HostKeyBook.mismatch(keys, host, port, key)
                    HostKeyRepository.CHANGED
                }
            }
        }

        override fun add(hostkey: HostKey?, ui: UserInfo?) {
            // Новый ключ записывается в check(); замена — только через «Доверять новому ключу».
        }

        override fun remove(host: String?, type: String?) = Unit
        override fun remove(host: String?, type: String?, key: ByteArray?) = Unit
        override fun getKnownHostsRepositoryID(): String = "app"
        override fun getHostKey(): Array<HostKey> = emptyArray()
        override fun getHostKey(host: String?, type: String?): Array<HostKey> {
            if (host == null) return emptyArray()
            return HostKeyBook.known(keys, host)
                .filter { type == null || it.key == type }
                .mapNotNull { runCatching { HostKey(host, it.value) }.getOrNull() }
                .toTypedArray()
        }
    }

    /** Запоминает ключ и отклоняет его: соединение рвётся до входа. */
    private class GrabHostKey : HostKeyRepository {
        var seen: ByteArray? = null
        override fun check(host: String?, key: ByteArray?): Int {
            seen = key
            return HostKeyRepository.NOT_INCLUDED
        }
        override fun add(hostkey: HostKey?, ui: UserInfo?) = Unit
        override fun remove(host: String?, type: String?) = Unit
        override fun remove(host: String?, type: String?, key: ByteArray?) = Unit
        override fun getKnownHostsRepositoryID(): String = "probe"
        override fun getHostKey(): Array<HostKey> = emptyArray()
        override fun getHostKey(host: String?, type: String?): Array<HostKey> = emptyArray()
    }
}
