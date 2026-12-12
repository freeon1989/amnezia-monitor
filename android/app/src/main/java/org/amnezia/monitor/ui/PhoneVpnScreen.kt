package org.amnezia.monitor.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.amnezia.monitor.data.PhoneVpn
import java.util.Locale
import org.amnezia.monitor.data.fmtBytes
import org.amnezia.monitor.data.fmtClock
import org.amnezia.monitor.data.fmtMs
import org.amnezia.monitor.data.fmtRate

@OptIn(ExperimentalMaterial3Api::class)
fun LazyListScope.phoneVpnSection(
    phone: PhoneVpn.PhoneUi,
    onFilter: (PhoneVpn.AppFilter) -> Unit,
    onWindow: (PhoneVpn.UsageWindow) -> Unit,
    onQuery: (String) -> Unit,
    onSpeedTest: () -> Unit,
    onOpenUsageSettings: () -> Unit,
    onCopyApps: () -> Unit,
    onShareApps: () -> Unit,
) {
    item { TunnelCard(phone) }
    item { ExitCard(phone) }
    item { LatencyCard(phone) }
    item { SpeedCard(phone, onSpeedTest) }
    item { AppsHeader(phone, onFilter, onWindow, onQuery, onOpenUsageSettings, onCopyApps, onShareApps) }
    if (phone.apps.isEmpty()) {
        item {
            Text(
                when {
                    phone.filter == PhoneVpn.AppFilter.ACTIVE && !phone.usageGranted ->
                        "Сначала откройте доступ к статистике — тогда здесь будут приложения с трафиком."
                    phone.query.isNotBlank() -> "Ничего не найдено."
                    phone.filter == PhoneVpn.AppFilter.RU -> "Российских приложений в списке установленных не видно."
                    else -> "Список приложений ещё пуст."
                },
                color = Muted,
                modifier = Modifier.padding(horizontal = 4.dp),
            )
        }
    } else {
        items(phone.apps, key = { it.packageName }) { app ->
            AppLine(app, phone.usageGranted)
        }
    }
}

@Composable
fun VpnFlag(code: String, width: Dp) {
    val cc = code.trim().lowercase(Locale.US)
    if (ThemeRes.FLAGS.containsKey(cc)) {
        FlagImage(cc, width)
    } else {
        Text(PhoneVpn.countryFlag(code).ifBlank { "🌐" }, fontSize = (width.value * 0.72f).sp)
    }
}

/** Компактный бейдж шапки: флаг и русское имя, либо «VPN активен», если страну ещё не узнали. */
@Composable
fun VpnCountryPill(phone: PhoneVpn.PhoneUi) {
    if (!phone.tunnel.active) return
    val exit = PhoneVpn.shownVpnExit(
        phone.tunnel.active, phone.exit, phone.exitBoundKey, phone.tunnel.iface, phone.tunnel.addresses,
    )
    val emoji = exit != null && !ThemeRes.FLAGS.containsKey(exit.countryCode.trim().lowercase(Locale.US))
    Row(
        Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(Green.copy(alpha = 0.16f))
            .padding(horizontal = 8.dp, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        if (exit != null && !emoji) VpnFlag(exit.countryCode, 16.dp)
        Text(
            PhoneVpn.widgetVpnText(true, exit?.countryCode.orEmpty(), exit?.country.orEmpty(), includeFlagEmoji = emoji),
            color = Green,
            style = MaterialTheme.typography.labelMedium,
            maxLines = 1,
        )
    }
}

@Composable
private fun VpnCountryBanner(phone: PhoneVpn.PhoneUi) {
    if (!phone.tunnel.active) return
    val exit = PhoneVpn.shownVpnExit(
        phone.tunnel.active, phone.exit, phone.exitBoundKey, phone.tunnel.iface, phone.tunnel.addresses,
    )
    if (exit == null) {
        Text(
            if (phone.exitError != null) "VPN активен · страна выхода недоступна" else "VPN активен · узнаём страну…",
            color = TextMain,
            fontWeight = FontWeight.SemiBold,
            style = MaterialTheme.typography.titleMedium,
        )
        return
    }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        VpnFlag(exit.countryCode, 36.dp)
        Column {
            Text(
                PhoneVpn.russianCountryName(exit.countryCode, exit.country),
                color = TextMain,
                fontWeight = FontWeight.SemiBold,
                style = MaterialTheme.typography.titleMedium,
            )
            val sub = listOfNotNull(exit.city, exit.ip).joinToString(" · ")
            if (sub.isNotBlank()) Text(sub, color = Muted, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun TunnelCard(phone: PhoneVpn.PhoneUi) {
    val t = phone.tunnel
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            VpnCountryBanner(phone)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text("Туннель", color = TextMain, fontWeight = FontWeight.SemiBold)
                StatusChip(if (t.active) "up" else "down", label = if (t.active) "VPN активен" else "VPN выключен")
            }
            Text("Интерфейс: ${t.iface ?: "—"}", color = TextMain)
            Text("Адрес в туннеле: ${t.addresses.joinToString().ifBlank { "—" }}", color = TextMain)
            Text("DNS: ${t.dns.joinToString().ifBlank { "—" }}", color = TextMain)
            val link = when {
                !t.active -> "Туннель не поднят."
                t.reachable == false -> "Туннель поднят, но интернета нет."
                t.reachable == true -> "Пробный адрес отвечает."
                else -> "Проверяем связь…"
            }
            Text(link, color = if (t.reachable == false) Amber else Muted, style = MaterialTheme.typography.bodySmall)
            Text(
                "При раздельном туннеле добавьте Amnezia Monitor в VPN, если хотите увидеть адрес выхода, а не сети телефона.",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun ExitCard(phone: PhoneVpn.PhoneUi) {
    val e = phone.exit
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("Внешний выход", color = TextMain, fontWeight = FontWeight.SemiBold)
            if (e == null) {
                Text(phone.exitError ?: "Узнаем адрес, когда вкладка открыта.", color = Muted)
            } else {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    VpnFlag(e.countryCode, 32.dp)
                    Column {
                        Text(
                            PhoneVpn.russianCountryName(e.countryCode, e.country),
                            color = TextMain,
                            fontWeight = FontWeight.SemiBold,
                            style = MaterialTheme.typography.titleMedium,
                        )
                        val place = listOfNotNull(e.city, e.ip).joinToString(" · ")
                        if (place.isNotBlank()) Text(place, color = Muted, style = MaterialTheme.typography.bodySmall)
                    }
                }
                val who = listOfNotNull(e.asn, e.isp).joinToString(" · ").ifBlank { "—" }
                Text(who, color = Muted, style = MaterialTheme.typography.bodySmall)
                if (PhoneVpn.domesticExit(e.countryCode)) {
                    Text(
                        "Выход в РФ: трафик, похоже, не уходит за рубеж. DNS: ${phone.tunnel.dns.joinToString().ifBlank { "—" }}",
                        color = Amber,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
            phone.switches.firstOrNull()?.let { Text(it, color = Cyan, style = MaterialTheme.typography.bodySmall) }
            Text(
                "Запрос внешнего адреса уходит только с этой вкладки. Список приложений не передаётся.",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun LatencyCard(phone: PhoneVpn.PhoneUi) {
    val last = phone.latency.lastOrNull { it != null }
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("Задержка", color = TextMain, fontWeight = FontWeight.SemiBold)
                Text(fmtMs(last), color = TextMain)
            }
            if (phone.latency.isEmpty()) {
                Text("Копим замеры…", color = Muted, style = MaterialTheme.typography.bodySmall)
            } else {
                LineChart(phone.latency, Cyan)
            }
            Text("Джиттер ${fmtMs(phone.jitterMs)}", color = Muted, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun SpeedCard(phone: PhoneVpn.PhoneUi, onSpeedTest: () -> Unit) {
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Скорость", color = TextMain, fontWeight = FontWeight.SemiBold)
            Text("↓ ${fmtRate(phone.rxBps)} · ↑ ${fmtRate(phone.txBps)}", color = TextMain)
            Text(
                "За сессию на вкладке ↓ ${fmtBytes(phone.sessionRx.toDouble())} · ↑ ${fmtBytes(phone.sessionTx.toDouble())}",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
            Button(onClick = onSpeedTest, enabled = !phone.speedTesting) {
                if (phone.speedTesting) {
                    CircularProgressIndicator(color = TextMain, modifier = Modifier.padding(end = 8.dp).size(16.dp), strokeWidth = 2.dp)
                }
                Text(if (phone.speedTesting) "Мерим…" else "Тест скорости")
            }
            phone.speedMbps?.let { Text(PhoneVpn.fmtMbps(it), color = Green) }
            phone.speedError?.let { Text(it, color = Amber, style = MaterialTheme.typography.bodySmall) }
            Text(
                "Тест качает короткий файл только по кнопке и сам не запускается.",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun AppsHeader(
    phone: PhoneVpn.PhoneUi,
    onFilter: (PhoneVpn.AppFilter) -> Unit,
    onWindow: (PhoneVpn.UsageWindow) -> Unit,
    onQuery: (String) -> Unit,
    onOpenUsageSettings: () -> Unit,
    onCopyApps: () -> Unit,
    onShareApps: () -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Активные приложения по трафику", color = TextMain, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
        Text(
            "Без root Android не показывает, какое приложение проверяет флаг VPN и пошёл ли его трафик через туннель или мимо него. Здесь общий трафик телефона, чтобы найти российские приложения в фоне. Список никуда не отправляется и в журнал не пишется.",
            color = Muted,
            style = MaterialTheme.typography.bodySmall,
        )
        if (!phone.usageGranted) {
            Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        "Трафик по приложениям выключен, пока вы сами не откроете доступ. Установленные приложения, в том числе российские, уже видны.",
                        color = TextMain,
                    )
                    OutlinedButton(onClick = onOpenUsageSettings) { Text("Открыть доступ к статистике") }
                }
            }
        }
        phone.usageError?.let { Text(it, color = Amber, style = MaterialTheme.typography.bodySmall) }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            PhoneVpn.AppFilter.entries.forEach { f ->
                FilterChip(selected = phone.filter == f, onClick = { onFilter(f) }, label = { Text(f.label) })
            }
        }
        if (phone.usageGranted) {
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PhoneVpn.UsageWindow.entries.forEach { w ->
                    FilterChip(selected = phone.window == w, onClick = { onWindow(w) }, label = { Text(w.label) })
                }
            }
        }
        Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = onCopyApps, modifier = Modifier.fillMaxWidth()) {
                Text("Копировать список РФ-приложений", maxLines = 1, softWrap = false)
            }
            OutlinedButton(onClick = onShareApps, modifier = Modifier.fillMaxWidth()) {
                Text("Экспорт для AmneziaVPN", maxLines = 1, softWrap = false)
            }
        }
        OutlinedTextField(
            value = phone.query,
            onValueChange = onQuery,
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            placeholder = { Text("Имя или пакет") },
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        )
        phone.sampledAt?.let {
            Text("Обновлено ${fmtClock(it)}", color = Muted, style = MaterialTheme.typography.labelMedium)
        }
    }
}

@Composable
private fun AppLine(app: PhoneVpn.AppRow, usageGranted: Boolean) {
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(app.label, color = TextMain, fontWeight = FontWeight.SemiBold)
            Text(app.packageName, color = Muted, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace)
            app.ru?.let {
                Text("${PhoneVpn.BADGE} · ${it.category}", color = Amber, style = MaterialTheme.typography.labelMedium)
            }
            Text(trafficLine(app, usageGranted), color = TextMain, style = MaterialTheme.typography.bodySmall)
        }
    }
}

private fun trafficLine(app: PhoneVpn.AppRow, usageGranted: Boolean): String {
    if (!usageGranted || app.rx == null || app.tx == null) return "трафик появится после доступа к статистике"
    if (app.rx + app.tx <= 0L) return "нет трафика за период"
    return "↓ ${fmtBytes(app.rx.toDouble())} · ↑ ${fmtBytes(app.tx.toDouble())}"
}
