package org.amnezia.monitor.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.ScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.AlertDialog
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.text.font.FontFamily
import org.amnezia.monitor.data.HostKeyMismatch
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import org.amnezia.monitor.HomeUi
import org.amnezia.monitor.data.ServerSummary
import org.amnezia.monitor.data.blockLabel
import org.amnezia.monitor.data.fmtAgo
import org.amnezia.monitor.data.fmtClock
import org.amnezia.monitor.data.fmtMs
import org.amnezia.monitor.data.fmtRate

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(
    home: HomeUi,
    onRefresh: () -> Unit,
    onOpen: (ServerSummary) -> Unit,
    onSettings: () -> Unit,
    onTrustHostKey: (ServerSummary) -> Unit = {},
    hostKeyMessage: String? = null,
    onDismissHostKeyMessage: () -> Unit = {},
    onSelectTab: (String) -> Unit = {},
    phone: org.amnezia.monitor.data.PhoneVpn.PhoneUi = org.amnezia.monitor.data.PhoneVpn.PhoneUi(),
    onPhoneFilter: (org.amnezia.monitor.data.PhoneVpn.AppFilter) -> Unit = {},
    onPhoneWindow: (org.amnezia.monitor.data.PhoneVpn.UsageWindow) -> Unit = {},
    onPhoneQuery: (String) -> Unit = {},
    onSpeedTest: () -> Unit = {},
    onOpenUsageSettings: () -> Unit = {},
    onCopyApps: () -> Unit = {},
    onShareApps: () -> Unit = {},
    onCheckBlock: (ServerSummary) -> Unit = {},
    onCopyDomains: () -> Unit = {},
    blockChecks: Map<String, String> = emptyMap(),
    blockBusy: Set<String> = emptySet(),
    riskNotes: Map<String, String> = emptyMap(),
    heroKey: String? = null,
) {
    var confirm by remember { mutableStateOf<ServerSummary?>(null) }
    confirm?.let { srv ->
        val mm = srv.hostKey
        if (mm != null) {
            AlertDialog(
                onDismissRequest = { confirm = null },
                title = { Text("Доверять новому ключу?") },
                text = {
                    Text(
                        "Сервер ${srv.name} (${mm.host}${if (mm.port != 22) ":" + mm.port else ""}).\n\n" +
                            "Новый ключ: ${mm.new.type} ${mm.new.fingerprint}\n\n" +
                            "Подтверждайте, только если ключ на сервере действительно меняли (переустановка, " +
                            "пересоздание у хостера) и отпечаток совпадает с выводом на сервере:\n" +
                            "ssh-keygen -lf /etc/ssh/ssh_host_${mm.new.type.lowercase()}_key.pub",
                    )
                },
                confirmButton = {
                    TextButton(onClick = { confirm = null; onTrustHostKey(srv) }) { Text("Доверять", color = Red) }
                },
                dismissButton = { TextButton(onClick = { confirm = null }) { Text("Отмена") } },
            )
        }
    }
    Scaffold(
        containerColor = Color.Transparent,
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(
                            androidx.compose.ui.text.buildAnnotatedString {
                                append("Amnezia ")
                                pushStyle(androidx.compose.ui.text.SpanStyle(color = LocalAccent.current))
                                append("Monitor")
                                pop()
                            },
                            fontWeight = FontWeight.SemiBold,
                        )
                        if (phone.tunnel.active) VpnCountryPill(phone)
                        val sub = when {
                            home.selectedTab == PHONE && phone.sampling -> "туннель обновляется..."
                            home.selectedTab == PHONE && phone.sampledAt != null -> "туннель ${fmtClock(phone.sampledAt)}"
                            home.quietRefresh && home.fromCache && home.cachedAt != null ->
                                "кэш от ${fmtClock(home.cachedAt)} · обновление..."
                            home.quietRefresh -> "обновление..."
                            home.refreshing && home.servers.isNotEmpty() -> "обновление..."
                            home.updatedAt != null -> "обновлено ${fmtClock(home.updatedAt)}"
                            home.endpointLabel.isNotBlank() -> home.endpointLabel
                            else -> "только чтение"
                        }
                        Text(sub, style = MaterialTheme.typography.labelMedium, color = Muted)
                    }
                },
                actions = {
                    IconButton(onClick = onRefresh) { Icon(Icons.Filled.Refresh, contentDescription = "Обновить") }
                    IconButton(onClick = onSettings) { Icon(Icons.Filled.Settings, contentDescription = "Настройки") }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent, titleContentColor = TextMain, actionIconContentColor = TextMain),
            )
        },
    ) { padding ->
        PullToRefreshBox(
            isRefreshing = home.refreshing,
            onRefresh = onRefresh,
            modifier = Modifier.fillMaxSize().padding(padding),
        ) {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                if (!home.hasEndpoint && home.selectedTab != PHONE) {
                    item { WelcomeCard(onSettings) }
                }
                if (home.selectedTab != PHONE && home.loading && home.servers.isEmpty()) {
                    item {
                        Row(Modifier.fillMaxWidth().padding(24.dp), horizontalArrangement = Arrangement.Center) {
                            CircularProgressIndicator(color = Indigo)
                        }
                    }
                }
                home.error?.let { err -> item { ErrorBanner(err) } }
                hostKeyMessage?.let { msg ->
                    item {
                        Card(
                            colors = CardDefaults.cardColors(containerColor = Indigo.copy(alpha = 0.14f)),
                            modifier = Modifier.fillMaxWidth().clickable(onClick = onDismissHostKeyMessage),
                        ) { Text(msg, color = TextMain, modifier = Modifier.padding(14.dp)) }
                    }
                }
                if (home.selectedTab != PHONE && home.hasEndpoint && !home.loading && home.servers.isEmpty() && home.error == null) {
                    item {
                        Text(
                            "Серверов пока нет. Добавьте их в Amnezia Monitor на компьютере.",
                            color = Muted,
                            modifier = Modifier.padding(8.dp),
                        )
                    }
                }
                item {
                    val ids = listOf(ALL, PHONE) + home.servers.map { it.localId ?: "dash:${it.name}" }
                    val selected = ids.indexOf(home.selectedTab).coerceAtLeast(0)
                    ScrollableTabRow(selectedTabIndex = selected, containerColor = Color.Transparent, edgePadding = 0.dp) {
                        Tab(selected = home.selectedTab == ALL, onClick = { onSelectTab(ALL) }, text = { Text("Все серверы") })
                        Tab(selected = home.selectedTab == PHONE, onClick = { onSelectTab(PHONE) }, text = { Text("VPN на телефоне") })
                        home.servers.forEach { server ->
                            val id = server.localId ?: "dash:${server.name}"
                            Tab(selected = home.selectedTab == id, onClick = { onSelectTab(id) }, text = { Text(server.name) })
                        }
                    }
                }
                if (home.selectedTab == PHONE) {
                    phoneVpnSection(
                        phone, onPhoneFilter, onPhoneWindow, onPhoneQuery, onSpeedTest, onOpenUsageSettings,
                        onCopyApps, onShareApps,
                    )
                } else if (home.selectedTab == ALL && home.servers.isNotEmpty()) {
                    item {
                        val best = org.amnezia.monitor.data.Advice.bestServer(home.servers)
                        if (best != null) {
                            Card(colors = CardDefaults.cardColors(containerColor = Indigo.copy(alpha = 0.16f)), modifier = Modifier.fillMaxWidth()) {
                                Text(best.text, color = TextMain, modifier = Modifier.padding(14.dp))
                            }
                        }
                    }
                    item {
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(
                                "Все серверы",
                                color = TextMain,
                                fontWeight = FontWeight.SemiBold,
                                style = MaterialTheme.typography.titleMedium,
                            )
                            val keys = home.servers.map { it.theme?.key ?: "default" }
                                .distinct()
                                .filter { it != "default" }
                                .ifEmpty { listOf("default") }
                                .take(4)
                            Box(Modifier.fillMaxWidth().height(112.dp)) {
                                keys.forEachIndexed { i, key ->
                                    Image(
                                        painterResource(heroineRes(key)),
                                        contentDescription = null,
                                        contentScale = ContentScale.Fit,
                                        alignment = Alignment.BottomCenter,
                                        modifier = Modifier
                                            .align(Alignment.BottomStart)
                                            .offset(x = (i * 64).dp)
                                            .height(112.dp)
                                            .zIndex((keys.size - i).toFloat()),
                                    )
                                }
                            }
                        }
                    }
                }
                if (home.selectedTab != PHONE && home.selectedTab == ALL) {
                    val blocks = home.servers.mapNotNull { s -> s.blockVerdict?.let { "${s.name}: $it" } }
                    if (blocks.isNotEmpty()) {
                        item { Text("Блокировки: " + blocks.joinToString(" · "), color = Muted, style = MaterialTheme.typography.bodySmall) }
                    }
                    item {
                        TextButton(onClick = onCopyDomains) { Text("Скопировать РФ-домены") }
                    }
                    home.ruNote?.let { note ->
                        item {
                            Card(colors = CardDefaults.cardColors(containerColor = Card), modifier = Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text("Российский трафик по клиентам", color = TextMain, fontWeight = FontWeight.SemiBold)
                                    Text(note, color = Muted, style = MaterialTheme.typography.bodySmall)
                                }
                            }
                        }
                    }
                }
                if (home.selectedTab != PHONE) {
                val shown = if (home.selectedTab == ALL) home.servers else home.servers.filter {
                    (it.localId ?: "dash:${it.name}") == home.selectedTab
                }
                items(shown, key = { it.localId ?: "dash:${it.name}" }) { server ->
                    val sid = server.localId ?: "dash:${server.name}"
                    ServerCard(
                        server,
                        onClick = { onOpen(server) },
                        onTrust = { confirm = server },
                        onCheck = { onCheckBlock(server) },
                        checkText = blockChecks[sid],
                        checking = sid in blockBusy,
                        risk = riskNotes[server.localId],
                    )
                }
                }
                if (heroKey != null && home.selectedTab != ALL) {
                    item(key = "country-heroine") { CountryHeroine(heroKey) }
                }
            }
        }
    }
}

@Composable
private fun WelcomeCard(onSettings: () -> Unit) {
    Card(
        colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Подключите панель", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            Text(
                "Импортируйте серверы из AmneziaVPN (резервная копия или vpn://) или укажите адрес панели на компьютере, например http://192.168.1.104:8765. Пароли SSH сохраняются только в защищённом хранилище телефона.",
                color = Muted,
            )
            TextButton(onClick = onSettings) { Text("Открыть настройки") }
        }
    }
}

@Composable
fun ErrorBanner(text: String) {
    Card(colors = CardDefaults.cardColors(containerColor = Red.copy(alpha = 0.12f)), modifier = Modifier.fillMaxWidth()) {
        Text(text, color = Red, modifier = Modifier.padding(14.dp))
    }
}

private const val ALL = "__all__"
private const val PHONE = "__phone__"

@Composable
private fun ServerCard(
    server: ServerSummary,
    onClick: () -> Unit,
    onTrust: () -> Unit,
    onCheck: () -> Unit,
    checkText: String?,
    checking: Boolean,
    risk: String?,
) {
    val theme = server.theme
    val accent = theme?.let { Color(it.accent) } ?: Indigo
    Card(
        colors = CardDefaults.cardColors(containerColor = Card),
        border = androidx.compose.foundation.BorderStroke(1.dp, accent.copy(alpha = 0.32f)),
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                FlagWithDot(theme?.country, server.status)
                Column(Modifier.weight(1f)) {
                    Text(server.name, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
                    val exp = when (server.exposure) {
                        "plain" -> "без обфускации" to Amber
                        "headers" -> "handshake как WG" to Amber
                        "awg" -> "AWG" to Green
                        "protected" -> "AWG (защита заголовков)" to Green
                        "unknown" -> "не прочиталось" to Muted
                        else -> null
                    }
                    if (exp != null) {
                        Text(exp.first, color = exp.second, style = MaterialTheme.typography.labelSmall)
                    }
                    if (!theme?.countryName.isNullOrBlank()) {
                        Text(theme!!.countryName, color = Color(theme.accent2).let { if (it == Color.White) Muted else it }, style = MaterialTheme.typography.labelSmall)
                    }
                    val host = server.host ?: "—"
                    val latency = if (server.tcpMs != null) fmtMs(server.tcpMs) else "—"
                    Text("$host · $latency · ${fmtAgo(server.ageSec)}", color = Muted, style = MaterialTheme.typography.bodySmall)
                }
                StatusChip(server.status)
            }
            Meter("CPU", server.cpu)
            Meter("Память", server.mem)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                val peers = if (server.peersOnline == null && server.peersTotal == null) "—"
                else "${server.peersOnline ?: 0} / ${server.peersTotal ?: 0}"
                Text("Пиры $peers", color = TextMain, style = MaterialTheme.typography.bodyMedium)
                Text(
                    "↓ ${fmtRate(server.txBps)}   ↑ ${fmtRate(server.rxBps)}",
                    color = Muted,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            risk?.let { Text(it, color = Amber, style = MaterialTheme.typography.bodySmall) }
            TextButton(onClick = onCheck, enabled = !checking && !server.host.isNullOrBlank()) {
                Text(if (checking) "Проверяем…" else "Проверить блокировку")
            }
            checkText?.let { Text(it, color = TextMain, style = MaterialTheme.typography.bodySmall) }
            server.staleNote?.let { Text(it, color = Amber, style = MaterialTheme.typography.bodySmall) }
            val blk = blockLabel(server.blockVerdict)
            if (blk != null) {
                val color = when (server.blockVerdict) {
                    "ok" -> Green
                    "blocked_ru", "down" -> Red
                    "partial" -> Amber
                    else -> Muted
                }
                val ago = server.blockTs?.let { fmtAgo(System.currentTimeMillis() / 1000.0 - it) }
                Text(if (ago != null) "$blk · $ago" else blk, color = color, style = MaterialTheme.typography.bodySmall)
            }
            val mm = server.hostKey
            if (mm != null) {
                HostKeyBlock(mm, onTrust)
            } else if (!server.error.isNullOrBlank() && server.status != "up") {
                Text(server.error, color = Red, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
private fun HostKeyBlock(mm: HostKeyMismatch, onTrust: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            "Ключ SSH сервера не совпадает с сохранённым. Опрос остановлен до входа — пароль не отправлялся." +
                if (mm.typeChanged) " Сервер показал ключ другого типа." else "",
            color = Red,
            style = MaterialTheme.typography.bodySmall,
        )
        Text("Было:", color = Muted, style = MaterialTheme.typography.labelMedium)
        for (k in mm.old) {
            Text("${k.type} ${k.fingerprint}", color = TextMain, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
        }
        Text("Сейчас:", color = Muted, style = MaterialTheme.typography.labelMedium)
        Text("${mm.new.type} ${mm.new.fingerprint}", color = TextMain, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
        TextButton(onClick = onTrust) { Text("Доверять новому ключу", color = Red) }
    }
}

/** Героиня страны внизу списка: под карточками, текст не перекрывает. */
@Composable
private fun CountryHeroine(key: String) {
    Box(Modifier.fillMaxWidth().height(360.dp), contentAlignment = Alignment.BottomCenter) {
        Image(
            painterResource(heroineRes(key)),
            contentDescription = null,
            contentScale = ContentScale.Fit,
            alignment = Alignment.BottomCenter,
            modifier = Modifier.height(360.dp),
        )
    }
}
