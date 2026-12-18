package org.amnezia.monitor.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.amnezia.monitor.DetailUi
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.ui.draw.clip
import org.amnezia.monitor.data.Correlation
import org.amnezia.monitor.data.CountryDetect
import org.amnezia.monitor.data.ServerSummary
import org.amnezia.monitor.data.ThemeInfo
import org.amnezia.monitor.data.DnsDomain
import org.amnezia.monitor.data.DnsDomainActivity
import org.amnezia.monitor.data.DnsInfo
import org.amnezia.monitor.data.DnsWho
import org.amnezia.monitor.data.ServerDetail
import org.amnezia.monitor.data.UserRow
import org.amnezia.monitor.data.fmtAgo
import org.amnezia.monitor.data.fmtBytes
import org.amnezia.monitor.data.fmtDuration
import org.amnezia.monitor.data.fmtEventTime
import org.amnezia.monitor.data.fmtMs
import org.amnezia.monitor.data.fmtPct
import org.amnezia.monitor.data.fmtRate

private val hourChoices = listOf(6 to "6 ч", 24 to "24 ч", 72 to "3 д", 168 to "7 д")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailScreen(
    name: String,
    state: DetailUi,
    onBack: () -> Unit,
    onRefresh: () -> Unit,
    onHours: (Int) -> Unit,
    theme: ThemeInfo = CountryDetect.DEFAULT,
    servers: List<ServerSummary> = emptyList(),
    isCurrent: (ServerSummary) -> Boolean = { false },
    onSwitch: (ServerSummary) -> Unit = {},
    onCheckBlock: () -> Unit = {},
    onCopyDomains: () -> Unit = {},
    checkText: String? = null,
    checking: Boolean = false,
) {
    val detail = state.detail
    Scaffold(
        containerColor = Color.Transparent,
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(detail?.name?.ifBlank { name } ?: name, fontWeight = FontWeight.SemiBold)
                        Text(detail?.host ?: "сервер", color = Muted, style = MaterialTheme.typography.labelMedium)
                    }
                },
                navigationIcon = {
                    IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Назад") }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent, titleContentColor = TextMain, navigationIconContentColor = TextMain),
            )
        },
    ) { padding ->
        val wide = wideHeroineLayout(LocalConfiguration.current.screenWidthDp)
        Row(Modifier.fillMaxSize().padding(padding)) {
        PullToRefreshBox(
            isRefreshing = state.refreshing,
            onRefresh = onRefresh,
            modifier = Modifier.weight(1f).fillMaxHeight(),
        ) {
            Column(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(PaddingValues(16.dp)),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                if (!wide) {
                    HeroStage(
                        theme, LocalAccent.current, LocalAccent2.current,
                        cpu = detail?.current?.cpu, mem = detail?.current?.mem, status = detail?.current?.status,
                    )
                }
                if (servers.size > 1) ServerSwitcher(servers, isCurrent, onSwitch)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = onCheckBlock, enabled = !checking) { Text(if (checking) "Проверяем…" else "Проверить блокировку") }
                    Button(onClick = onCopyDomains) { Text("Скопировать РФ-домены") }
                }
                checkText?.let { Text(it, color = TextMain) }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    hourChoices.forEach { (h, label) ->
                        FilterChip(selected = state.hours == h, onClick = { onHours(h) }, label = { Text(label) })
                    }
                }
                if (state.loading && detail == null) {
                    Row(Modifier.fillMaxWidth().padding(24.dp), horizontalArrangement = Arrangement.Center) {
                        CircularProgressIndicator(color = Indigo)
                    }
                }
                state.error?.let { ErrorBanner(it) }
                if (detail != null) DetailBody(detail)
            }
        }
        if (wide) HeroineRail(listOf(theme.key), Modifier.weight(0.48f).fillMaxHeight())
        }
    }
}

/** Флаги всех серверов: нажатие — переход на другой сервер (фон, героиня и цвета плавно сменяются). */
@Composable
private fun ServerSwitcher(servers: List<ServerSummary>, isCurrent: (ServerSummary) -> Boolean, onSwitch: (ServerSummary) -> Unit) {
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        servers.forEach { s ->
            val on = isCurrent(s)
            val accent = s.theme?.let { Color(it.accent) } ?: Indigo
            Row(
                Modifier
                    .clip(RoundedCornerShape(14.dp))
                    .background(if (on) accent.copy(alpha = 0.22f) else Card)
                    .border(1.dp, if (on) accent else Line, RoundedCornerShape(14.dp))
                    .clickable(enabled = !on) { onSwitch(s) }
                    .padding(horizontal = 10.dp, vertical = 7.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                FlagWithDot(s.theme?.country, s.status, 26.dp)
                Text(s.name, style = MaterialTheme.typography.labelLarge, color = TextMain, maxLines = 1)
            }
        }
    }
}

@Composable
private fun DetailBody(d: ServerDetail) {
    val c = d.current
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                StatusChip(c.status)
                Text("опрос ${fmtAgo(c.ageSec)}", color = Muted, style = MaterialTheme.typography.labelMedium)
            }
            if (!c.error.isNullOrBlank()) Text(c.error, color = Red)
            if (c.stale) {
                Text("Сервер сейчас недоступен. Цифры ниже — с последнего успешного опроса.", color = Amber, style = MaterialTheme.typography.bodySmall)
            }
            Meter("CPU", c.cpu)
            Meter("Память", c.mem)
            Text(
                "Память ${fmtBytes(c.memUsed)} / ${fmtBytes(c.memTotal)}",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        MiniKpi("Задержка", fmtMs(c.tcpMs), "ping ${fmtMs(c.pingMs)}", Modifier.weight(1f))
        MiniKpi("Доступность", if (c.availability == null) "—" else "${c.availability}%", "средняя ${fmtMs(c.latencyAvg)}", Modifier.weight(1f))
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        MiniKpi("Аптайм", fmtDuration(c.uptimeSec), "load ${c.load1 ?: "—"} / ${c.nproc ?: "—"}", Modifier.weight(1f))
        MiniKpi("Трафик", "↓ ${fmtRate(c.txBps)}", "↑ ${fmtRate(c.rxBps)}", Modifier.weight(1f))
    }
    if (d.containers.isNotEmpty()) {
        SectionLabel("Контейнеры")
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            d.containers.forEach { box ->
                val color = if (box.up) Green else Red
                Text(
                    "${box.name}${box.type?.let { " · $it" } ?: ""}",
                    color = color,
                    modifier = Modifier
                        .background(Card2, RoundedCornerShape(8.dp))
                        .padding(horizontal = 10.dp, vertical = 6.dp),
                    style = MaterialTheme.typography.labelMedium,
                )
            }
        }
    }
    val series = d.series
    if (series != null && (series.cpu.isNotEmpty() || series.downBytes.isNotEmpty())) {
        Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                SectionLabel("CPU и память", "CPU ${fmtPct(c.cpu)}")
                LineChart(series.cpu, LocalAccent.current, yMax = 100f)
                LineChart(series.mem, Cyan, yMax = 100f)
                Text("Цвет страны — CPU, бирюзовый — память. Пустые промежутки — не было опроса.", color = Muted, style = MaterialTheme.typography.labelSmall)
                SectionLabel("Трафик интерфейса", "↓ отдан  ↑ принят")
                DualBarChart(series.downBytes, series.upBytes)
                Text(
                    "За период: ↓ ${fmtBytes(d.down24h)}  ↑ ${fmtBytes(d.up24h)}",
                    color = Muted,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    } else {
        Text("Истории для графиков пока нет — дождитесь нескольких опросов.", color = Muted)
    }
    SectionLabel("Пользователи", "${d.users.count { it.online }} онлайн")
    if (d.users.isEmpty()) {
        Text("Пиров WireGuard/AmneziaWG нет в последнем опросе.", color = Muted)
    }
    d.users.forEach { UserCard(it) }
    CorrBlock(d.correlation)
    DnsBlock(d.name, d.dns)
    if (d.events.isNotEmpty()) {
        SectionLabel("События")
        Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                d.events.take(25).forEach { ev ->
                    Column {
                        Text(fmtEventTime(ev.ts), color = Muted, style = MaterialTheme.typography.labelSmall)
                        Text(ev.message, color = TextMain, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}

@Composable
private fun MiniKpi(title: String, value: String, sub: String, modifier: Modifier = Modifier) {
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = modifier) {
        Column(Modifier.padding(12.dp)) {
            Text(title, color = Muted, style = MaterialTheme.typography.labelMedium)
            Text(value, fontWeight = FontWeight.SemiBold)
            Text(sub, color = Muted, style = MaterialTheme.typography.labelSmall)
        }
    }
}

@Composable
private fun UserCard(u: UserRow) {
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(u.client, fontWeight = FontWeight.SemiBold)
                    if (u.exposure == "plain" || u.exposure == "headers") {
                        Text(
                            if (u.exposure == "plain") "без обфускации" else "handshake как WG",
                            color = Amber,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    } else if (u.exposure == "awg" || u.exposure == "protected") {
                        Text(
                            if (u.exposure == "protected") "AWG (защита заголовков)" else "AWG",
                            color = Green,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                    val sub = listOfNotNull(u.container, u.endpoint, u.pubkey).joinToString(" · ")
                    if (sub.isNotBlank()) Text(sub, color = Muted, style = MaterialTheme.typography.labelSmall)
                }
                StatusChip(if (u.online) "up" else "down", label = if (u.online) "онлайн" else "офлайн")
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Column {
                    Text("↓ ${fmtRate(u.rateDown)}   ↑ ${fmtRate(u.rateUp)}", color = TextMain, style = MaterialTheme.typography.bodySmall)
                    Text(
                        "24 ч ↓ ${fmtBytes(u.down24h)}  ↑ ${fmtBytes(u.up24h)}",
                        color = Muted,
                        style = MaterialTheme.typography.labelSmall,
                    )
                    Text(
                        "всего ↓ ${fmtBytes(u.downTotal)}  ↑ ${fmtBytes(u.upTotal)} · handshake ${fmtDuration(u.handshakeAge)}",
                        color = Muted,
                        style = MaterialTheme.typography.labelSmall,
                    )
                }
                if (u.spark.isNotEmpty()) Sparkline(u.spark, if (u.online) Green else Muted)
            }
        }
    }
}

@Composable
private fun CorrBlock(corr: Correlation?) {
    if (corr == null) return
    val soon = corr.matches.flatMap { it.hits }.filter { it.soon }.map { it.client }.distinct()
    SectionLabel("Блокировки и клиенты", if (soon.isEmpty()) null else "есть близкие совпадения")
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (corr.blocks.isEmpty()) {
                Text(
                    "Проверок блокировок за это окно нет. Сами они не запускаются, пока фоновая проверка выключена.",
                    color = Muted,
                    style = MaterialTheme.typography.bodySmall,
                )
            } else {
                val span = (corr.now - corr.since).coerceAtLeast(1.0)
                fun pct(ts: Double) = ((ts - corr.since) / span).toFloat().coerceIn(0f, 1f)
                CorrTrack("Проверки", corr.blocks.map { pct(it.ts) to if (it.worsened) Red else Green })
                corr.clients.forEach { client ->
                    val hot = client.client in soon
                    CorrTrack(
                        client.client,
                        client.marks.map { pct(it.ts) to if (it.kind == "dns") Cyan else if (it.kind == "connect") Amber else Green },
                        hot,
                    )
                }
            }
            corr.matches.forEach { m ->
                val who = if (m.hits.isEmpty()) {
                    "рядом по времени активных клиентов не видно"
                } else {
                    m.hits.joinToString("; ") { h ->
                        val kind = when (h.kind) {
                            "handshake" -> "handshake"
                            "connect" -> "подключение"
                            else -> "DNS"
                        }
                        "${h.client} — $kind за ${fmtDuration(h.lagSec)} до проверки" + if (h.soon) " (вскоре)" else ""
                    }
                }
                Text(who, color = if (m.hits.any { it.soon }) Amber else TextMain, style = MaterialTheme.typography.bodySmall)
            }
            Text(
                "Зелёная точка — handshake, бирюзовая — DNS, янтарная — подключение, красная черта — блокировка.",
                color = Muted,
                style = MaterialTheme.typography.labelSmall,
            )
            corr.note?.let { Text(it, color = Muted, style = MaterialTheme.typography.labelSmall) }
        }
    }
}

@Composable
private fun CorrTrack(label: String, marks: List<Pair<Float, Color>>, hot: Boolean = false) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            label,
            modifier = Modifier.width(108.dp),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            color = if (hot) Amber else TextMain,
            style = MaterialTheme.typography.labelSmall,
        )
        BoxWithConstraints(
            Modifier
                .weight(1f)
                .height(14.dp)
                .background(Card2, RoundedCornerShape(8.dp)),
        ) {
            marks.forEach { (at, color) ->
                Box(
                    Modifier
                        .offset(x = maxWidth * at.coerceIn(0f, 1f))
                        .width(3.dp)
                        .fillMaxHeight()
                        .background(color, RoundedCornerShape(2.dp)),
                )
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DnsBlock(server: String, dns: DnsInfo) {
    SectionLabel("Сайты по DNS", dns.queries?.let { "$it запросов" })
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (dns.status != "ok") {
                Text(dns.note ?: "DNS-журнал недоступен.", color = Amber, style = MaterialTheme.typography.bodySmall)
                Text(
                    "Журнал выключен, пока его не включат в Amnezia Monitor на компьютере. Сам он не включается.",
                    color = Muted,
                    style = MaterialTheme.typography.labelSmall,
                )
            } else if (dns.clients.isEmpty() && dns.domains.isEmpty()) {
                LegacyDns(dns)
            } else {
                DnsActivity(server, dns)
            }
        }
    }
}

@Composable
private fun LegacyDns(dns: DnsInfo) {
    if (dns.top.isEmpty()) {
        Text("Запросов за период нет.", color = Muted)
        return
    }
    val max = dns.top.maxOf { it.count }.coerceAtLeast(1)
    dns.top.forEach { site ->
        Column {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(site.site, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                Text(site.count.toString(), color = Muted, style = MaterialTheme.typography.labelSmall)
            }
            DnsBar(site.count, max)
        }
    }
    dns.perUser.forEach { user ->
        Text(user.client, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(top = 6.dp))
        Text(
            user.top.joinToString(" · ") { "${it.site} (${it.count})" },
            color = Muted,
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DnsActivity(server: String, dns: DnsInfo) {
    var mode by remember(server) { mutableStateOf("client") }
    var selected by remember(server) { mutableStateOf<String?>(null) }
    var query by remember(server) { mutableStateOf("") }
    var byTime by remember(server) { mutableStateOf(false) }
    var picked by remember(server) { mutableStateOf<String?>(null) }
    val client = selected?.let { name -> dns.clients.firstOrNull { it.client == name } }
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FilterChip(selected = mode == "client", onClick = { mode = "client" }, label = { Text("Клиенты") })
        FilterChip(selected = mode == "domain", onClick = { mode = "domain" }, label = { Text("Домены") })
        FilterChip(selected = !byTime, onClick = { byTime = false }, label = { Text("По частоте") })
        FilterChip(selected = byTime, onClick = { byTime = true }, label = { Text("По времени") })
    }
    OutlinedTextField(
        value = query,
        onValueChange = { query = it },
        modifier = Modifier.fillMaxWidth(),
        singleLine = true,
        label = { Text("Фильтр по домену") },
    )
    if (mode == "client") {
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(selected = client == null, onClick = { selected = null }, label = { Text("Все") })
            dns.clients.forEach { u ->
                FilterChip(
                    selected = client?.client == u.client,
                    onClick = { selected = u.client },
                    label = { Text("${u.client} ${u.total}", maxLines = 1) },
                )
            }
        }
    }
    if (mode == "client") {
        if (client != null) {
            val rows = client.domains.filter { it.matches(query) }.orderedDomains(byTime)
            DnsDomainList(rows, picked) { name ->
                picked = name
                mode = "domain"
            }
            if (client.truncated) {
                Text(
                    "Показаны ${client.domains.size} из ${client.domainsTotal} доменов — самые частые и самые свежие.",
                    color = Muted,
                    style = MaterialTheme.typography.labelSmall,
                )
            }
            if (!client.mapped) {
                Text("Имя пира не найдено: в журнале только этот адрес туннеля.", color = Amber, style = MaterialTheme.typography.labelSmall)
            }
        } else {
            val rows = dns.domains.filter { it.matches(query) }.orderedActivity(byTime)
                .map { DnsDomain(it.domain, it.site, it.count, it.lastTs) }
            DnsDomainList(rows, null) { name ->
                picked = name
                mode = "domain"
            }
            if (dns.domainsTruncated) {
                Text(
                    "Показаны ${dns.domains.size} из ${dns.domainsTotal} доменов — самые частые и самые свежие.",
                    color = Muted,
                    style = MaterialTheme.typography.labelSmall,
                )
            }
        }
    } else {
        val rows = dns.domains.filter { it.matches(query) }.orderedActivity(byTime)
        val focus = picked?.let { name -> dns.domains.firstOrNull { it.domain == name } ?: domainFromClients(dns, name) }
        if (focus != null) DnsWhoCard(focus, byTime)
        if (rows.isEmpty()) {
            Text("Нет доменов по этому фильтру.", color = Muted, style = MaterialTheme.typography.bodySmall)
        }
        val max = rows.maxOfOrNull { it.count }?.coerceAtLeast(1) ?: 1
        rows.forEach { row ->
            DomainLine(row.domain, row.count, row.lastTs, max, picked == row.domain) {
                picked = if (picked == row.domain) null else row.domain
                mode = "domain"
            }
            if (row.clients.isNotEmpty()) {
                Text(
                    row.clients.take(4).joinToString(" · ") { "${it.client} ${it.count}" } +
                        if (row.clientsTotal > 4) " · …" else "",
                    color = Muted,
                    style = MaterialTheme.typography.labelSmall,
                )
            }
        }
        if (dns.domainsTruncated) {
            Text(
                "Показаны ${dns.domains.size} из ${dns.domainsTotal} доменов — самые частые и самые свежие.",
                color = Muted,
                style = MaterialTheme.typography.labelSmall,
            )
        }
    }
    if (dns.unmappedQueries > 0) {
        Text(
            "Запросов без имени пира: ${dns.unmappedQueries}. Вместо имени показан IP из журнала.",
            color = Amber,
            style = MaterialTheme.typography.labelSmall,
        )
    }
    dns.note?.let { Text(it, color = Muted, style = MaterialTheme.typography.labelSmall) }
    Text(
        "Имя берётся из clientsTable по ключу пира, чей адрес в туннеле совпал с IP запроса. Видны домены, не страницы. Журнал сам не включается.",
        color = Muted,
        style = MaterialTheme.typography.labelSmall,
    )
}

@Composable
private fun DnsWhoCard(domain: DnsDomainActivity, byTime: Boolean) {
    val who = if (byTime) {
        domain.clients.sortedWith(compareByDescending<DnsWho> { it.lastTs ?: 0.0 }.thenByDescending { it.count })
    } else {
        domain.clients.sortedWith(compareByDescending<DnsWho> { it.count }.thenByDescending { it.lastTs ?: 0.0 })
    }
    Column(
        Modifier
            .fillMaxWidth()
            .background(LocalAccent.current.copy(alpha = 0.12f), RoundedCornerShape(12.dp))
            .padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(domain.domain, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text(
            "${domain.count} запр., последний ${domain.lastTs?.let { fmtEventTime(it) } ?: "—"}",
            color = Muted,
            style = MaterialTheme.typography.labelSmall,
        )
        who.forEach { c ->
            Text(
                "${c.client} — ${c.count}, ${c.lastTs?.let { fmtEventTime(it) } ?: "—"}${if (c.mapped) "" else " · IP без пира"}",
                style = MaterialTheme.typography.bodySmall,
            )
        }
        if (domain.clientsTotal > domain.clients.size) {
            Text("Показаны ${domain.clients.size} из ${domain.clientsTotal}.", color = Muted, style = MaterialTheme.typography.labelSmall)
        }
    }
}

@Composable
private fun DnsDomainList(rows: List<DnsDomain>, picked: String?, onPick: (String) -> Unit) {
    if (rows.isEmpty()) {
        Text("Нет доменов по этому фильтру.", color = Muted, style = MaterialTheme.typography.bodySmall)
        return
    }
    val max = rows.maxOf { it.count }.coerceAtLeast(1)
    rows.forEach { row ->
        DomainLine(row.domain, row.count, row.lastTs, max, picked == row.domain) { onPick(row.domain) }
    }
}

@Composable
private fun DomainLine(domain: String, count: Int, lastTs: Double?, max: Int, selected: Boolean, onClick: () -> Unit) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(if (selected) LocalAccent.current.copy(alpha = 0.18f) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 4.dp, vertical = 3.dp),
    ) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text(domain, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
            Text(count.toString(), color = Muted, style = MaterialTheme.typography.labelSmall)
        }
        DnsBar(count, max)
        Text(
            if (lastTs == null) "время неизвестно" else fmtEventTime(lastTs),
            color = Muted,
            style = MaterialTheme.typography.labelSmall,
        )
    }
}

@Composable
private fun DnsBar(count: Int, max: Int) {
    Box(
        Modifier
            .padding(top = 3.dp)
            .fillMaxWidth()
            .height(8.dp)
            .background(Card2, RoundedCornerShape(6.dp)),
    ) {
        Box(
            Modifier
                .fillMaxWidth((count.toFloat() / max).coerceIn(0f, 1f))
                .height(8.dp)
                .background(LocalAccent.current, RoundedCornerShape(6.dp)),
        )
    }
}

private fun DnsDomain.matches(q: String): Boolean =
    q.isBlank() || domain.contains(q, ignoreCase = true) || site.contains(q, ignoreCase = true)

private fun DnsDomainActivity.matches(q: String): Boolean =
    q.isBlank() || domain.contains(q, ignoreCase = true) || site.contains(q, ignoreCase = true)

private fun List<DnsDomain>.orderedDomains(byTime: Boolean): List<DnsDomain> =
    if (byTime) sortedWith(compareByDescending<DnsDomain> { it.lastTs ?: 0.0 }.thenByDescending { it.count })
    else sortedWith(compareByDescending<DnsDomain> { it.count }.thenByDescending { it.lastTs ?: 0.0 })

private fun List<DnsDomainActivity>.orderedActivity(byTime: Boolean): List<DnsDomainActivity> =
    if (byTime) sortedWith(compareByDescending<DnsDomainActivity> { it.lastTs ?: 0.0 }.thenByDescending { it.count })
    else sortedWith(compareByDescending<DnsDomainActivity> { it.count }.thenByDescending { it.lastTs ?: 0.0 })

private fun domainFromClients(dns: DnsInfo, name: String): DnsDomainActivity? {
    val who = ArrayList<DnsWho>()
    var site = ""
    for (u in dns.clients) {
        val hit = u.domains.firstOrNull { it.domain == name } ?: continue
        if (site.isEmpty()) site = hit.site
        who.add(DnsWho(u.client, hit.count, hit.lastTs, u.mapped))
    }
    if (who.isEmpty()) return null
    return DnsDomainActivity(
        domain = name,
        site = site,
        count = who.sumOf { it.count },
        lastTs = who.mapNotNull { it.lastTs }.maxOrNull(),
        clients = who,
        clientsTotal = who.size,
    )
}

