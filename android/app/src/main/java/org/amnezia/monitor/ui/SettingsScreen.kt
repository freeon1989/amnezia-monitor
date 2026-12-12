package org.amnezia.monitor.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.Button
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import org.amnezia.monitor.MonitorViewModel
import org.amnezia.monitor.data.Endpoint
import org.amnezia.monitor.data.ImportedServer
import org.amnezia.monitor.data.CountryDetect
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import org.amnezia.monitor.data.cleanToken
import org.amnezia.monitor.data.normalizeBaseUrl

private val intervals = listOf(45, 60, 120, 180)

@Composable
private fun ImportFromAmneziaCard(
    servers: List<ImportedServer>,
    message: String?,
    paste: String,
    onPaste: (String) -> Unit,
    onPick: () -> Unit,
    onImportText: () -> Unit,
    onDelete: (ImportedServer) -> Unit,
    onCountry: (ImportedServer) -> Unit = {},
) {
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Импорт из AmneziaVPN", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
            Text(
                "Список серверов AmneziaVPN лежит в закрытой памяти приложения и зашифрован. Другое приложение его не видит, root для этого не нужен и не обязателен. Сделайте резервную копию в AmneziaVPN (Настройки → резервная копия) и выберите файл здесь, либо вставьте ссылку vpn://.",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
            Text(
                "Полная копия содержит пароль SSH: он сохраняется только в защищённом хранилище телефона и используется для команд чтения (нагрузка, пиры, трафик). Клиентский .conf или vpn:// без пароля добавит адрес. Если этот хост уже есть в панели на компьютере, цифры берутся оттуда.",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
            OutlinedButton(onClick = onPick) { Text("Выбрать файл") }
            OutlinedTextField(
                value = paste,
                onValueChange = onPaste,
                label = { Text("Или вставьте vpn:// / JSON") },
                modifier = Modifier.fillMaxWidth(),
                minLines = 2,
                maxLines = 6,
            )
            OutlinedButton(onClick = onImportText, enabled = paste.isNotBlank()) { Text("Импортировать") }
            if (message != null) Text(message, color = TextMain, style = MaterialTheme.typography.bodySmall)
            servers.forEach { srv ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    val t = CountryDetect.themeFor(srv.name, srv.country)
                    FlagImage(t.country.ifEmpty { null }, 30.dp)
                    Column(Modifier.weight(1f)) {
                        Text(srv.name, fontWeight = FontWeight.SemiBold)
                        TextButton(onClick = { onCountry(srv) }, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) {
                            Text(
                                "Страна: " + when {
                                    srv.country.isNotEmpty() -> CountryDetect.countryName(srv.country)
                                    t.country.isNotEmpty() -> "авто (${t.countryName})"
                                    else -> "авто"
                                } + " ▾",
                                style = MaterialTheme.typography.labelMedium,
                            )
                        }
                        Text(
                            "${srv.user}@${srv.host}:${srv.port} · " +
                                if (srv.hasSshAuth) "пароль SSH сохранён" else "только адрес",
                            color = Muted,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    TextButton(onClick = { onDelete(srv) }) { Text("Удалить") }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(vm: MonitorViewModel, onBack: () -> Unit) {
    val settings = vm.settings
    var editing by remember { mutableStateOf<Endpoint?>(null) }
    var creating by remember { mutableStateOf(false) }
    var pendingDelete by remember { mutableStateOf<Endpoint?>(null) }
    var formError by remember { mutableStateOf<String?>(null) }
    var testMsg by remember { mutableStateOf<String?>(null) }
    var testing by remember { mutableStateOf(false) }
    var paste by remember { mutableStateOf("") }
    var dropImport by remember { mutableStateOf<ImportedServer?>(null) }
    var countryFor by remember { mutableStateOf<ImportedServer?>(null) }
    val pickFile = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) vm.importUri(uri)
    }

    Scaffold(
        containerColor = Color.Transparent,
        topBar = {
            TopAppBar(
                title = { Text("Настройки", fontWeight = FontWeight.SemiBold) },
                navigationIcon = {
                    IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Назад") }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = Color.Transparent,
                    titleContentColor = TextMain,
                    navigationIconContentColor = TextMain,
                ),
            )
        },
    ) { padding ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            ImportFromAmneziaCard(
                servers = settings.imported,
                message = vm.importMessage,
                paste = paste,
                onPaste = { paste = it },
                onPick = { pickFile.launch(arrayOf("*/*")) },
                onImportText = { vm.importText(paste) },
                onDelete = { dropImport = it },
                onCountry = { countryFor = it },
            )
            UpdateCard(vm)
            var gallery by remember { mutableStateOf(false) }
            if (gallery) {
                HeroineGallery(
                    pinned = CountryDetect.pinCode(settings.themeOverride),
                    onDismiss = { gallery = false },
                    onPin = vm::setThemeOverride,
                    onAuto = { vm.setThemeOverride("") },
                )
            }
            AppearanceCard(
                animations = settings.animations,
                geoip = settings.geoip,
                onGallery = { gallery = true },
                onAnimations = vm::setAnimations,
                onGeoip = vm::setGeoip,
            )
            Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Прямые серверы", color = TextMain, fontWeight = FontWeight.SemiBold)
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text("Снимки conntrack (только чтение)", color = TextMain, modifier = Modifier.weight(1f))
                        androidx.compose.material3.Switch(checked = settings.ruWatch, onCheckedChange = vm::setRuWatch)
                    }
                    Text("Выключено, пока не включите. Конфиг VPN не меняется.", color = Muted, style = MaterialTheme.typography.bodySmall)
                    Text("Порог предупреждения о РФ-трафике", color = Muted, style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf(10, 20, 40).forEach { pct ->
                            FilterChip(selected = settings.ruRiskPct == pct, onClick = { vm.setRuRisk(pct) }, label = { Text("$pct%") })
                        }
                    }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text("Фоновый опрос", color = TextMain, modifier = Modifier.weight(1f))
                        androidx.compose.material3.Switch(checked = settings.backgroundPoll, onCheckedChange = vm::setBackgroundPoll)
                    }
                    if (settings.backgroundPoll) {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            listOf(15, 30, 60).forEach { m ->
                                FilterChip(selected = settings.backgroundMinutes == m, onClick = { vm.setBackgroundMinutes(m) }, label = { Text("$m мин") })
                            }
                        }
                    }
                    val askNotify = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
                        vm.setNotify(granted)
                    }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text("Уведомления о падении и блокировке", color = TextMain, modifier = Modifier.weight(1f))
                        androidx.compose.material3.Switch(
                            checked = settings.notifyChanges,
                            onCheckedChange = { on ->
                                if (!on) vm.setNotify(false)
                                else if (android.os.Build.VERSION.SDK_INT >= 33) {
                                    askNotify.launch(android.Manifest.permission.POST_NOTIFICATIONS)
                                } else vm.setNotify(true)
                            },
                        )
                    }
                }
            }
            BackupCard(vm)
            Text("Интервал обновления, пока приложение открыто", color = Muted)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                intervals.forEach { sec ->
                    FilterChip(
                        selected = settings.intervalSec == sec,
                        onClick = { vm.setInterval(sec) },
                        label = { Text("$sec с") },
                    )
                }
            }
            SectionLabel("Панели")
            if (settings.endpoints.isEmpty()) {
                Text("Пока ни одного адреса. Добавьте панель с компьютера, где запущен Amnezia Monitor.", color = Muted)
            }
            settings.endpoints.forEach { ep ->
                Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
                    Row(
                        Modifier.fillMaxWidth().padding(start = 4.dp, end = 4.dp, top = 4.dp, bottom = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = settings.active?.id == ep.id, onClick = { vm.setActive(ep.id) })
                        Column(Modifier.weight(1f)) {
                            Text(ep.label.ifBlank { "Панель" }, fontWeight = FontWeight.SemiBold)
                            Text(ep.baseUrl, color = Muted, style = MaterialTheme.typography.bodySmall)
                            Text(
                                if (ep.token.isBlank()) "токен не задан" else "токен сохранён",
                                color = Muted,
                                style = MaterialTheme.typography.labelSmall,
                            )
                        }
                        IconButton(onClick = { pendingDelete = ep }) {
                            Icon(Icons.Filled.Delete, contentDescription = "Удалить", tint = Red)
                        }
                    }
                    TextButton(onClick = {
                        editing = ep
                        creating = false
                        formError = null
                        testMsg = null
                    }, modifier = Modifier.padding(start = 12.dp, bottom = 4.dp)) { Text("Изменить") }
                }
            }
            OutlinedButton(onClick = {
                editing = Endpoint(id = vm.newId(), label = "", baseUrl = "", token = "")
                creating = true
                formError = null
                testMsg = null
            }) { Text("Добавить панель") }

            val draft = editing
            if (draft != null) {
                EndpointForm(
                    initial = draft,
                    isNew = creating,
                    error = formError,
                    testMsg = testMsg,
                    testing = testing,
                    onDismiss = { editing = null },
                    onTest = { ep ->
                        testing = true
                        testMsg = null
                        formError = null
                        vm.testEndpoint(ep) { msg ->
                            testing = false
                            testMsg = msg
                        }
                    },
                    onSave = { ep ->
                        try {
                            val clean = ep.copy(
                                label = ep.label.trim().take(40),
                                baseUrl = normalizeBaseUrl(ep.baseUrl),
                                token = cleanToken(ep.token),
                            )
                            vm.upsertEndpoint(clean, makeActive = creating || settings.active == null)
                            editing = null
                        } catch (e: IllegalArgumentException) {
                            formError = e.message
                        }
                    },
                )
            }

            Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Как открыть данные с компьютера", fontWeight = FontWeight.SemiBold)
                    Text(
                        "На ПК: Amnezia Monitor → Настройки → Телефон → разрешить чтение в локальной сети. Скопируйте адрес вида http://192.168.1.104:8765 и токен. Разрешите программу в брандмауэре для частной сети.",
                        color = Muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Text(
                        "Пока панель слушает только 127.0.0.1, телефон её не видит. Альтернатива — VPN до этого компьютера или SSH-туннель. Канал HTTP без шифрования: не открывайте порт в интернет. Пароли SSH остаются на компьютере.",
                        color = Muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
    }

    countryFor?.let { srv ->
        AlertDialog(
            onDismissRequest = { countryFor = null },
            title = { Text("Страна сервера «${srv.name}»") },
            text = {
                androidx.compose.foundation.lazy.LazyColumn(Modifier.heightIn(max = 420.dp)) {
                    item {
                        TextButton(onClick = { vm.setImportedCountry(srv.id, ""); countryFor = null }) {
                            Text("Авто — по названию" + if (settings.geoip) " или IP" else "", color = if (srv.country.isEmpty()) LocalAccent.current else TextMain)
                        }
                    }
                    items(CountryDetect.choices()) { (cc, name) ->
                        Row(
                            Modifier.fillMaxWidth().clickable { vm.setImportedCountry(srv.id, cc); countryFor = null }.padding(vertical = 6.dp, horizontal = 12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            FlagImage(cc, 24.dp)
                            Text("$name (${cc.uppercase()})", color = if (srv.country == cc) LocalAccent.current else TextMain)
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { countryFor = null }) { Text("Закрыть") } },
        )
    }

    dropImport?.let { srv ->
        AlertDialog(
            onDismissRequest = { dropImport = null },
            title = { Text("Убрать сервер из мониторинга?") },
            text = { Text("${srv.name}\n${srv.host}") },
            confirmButton = {
                TextButton(onClick = {
                    vm.deleteImported(srv.id)
                    dropImport = null
                }) { Text("Удалить") }
            },
            dismissButton = { TextButton(onClick = { dropImport = null }) { Text("Отмена") } },
        )
    }

    pendingDelete?.let { ep ->
        AlertDialog(
            onDismissRequest = { pendingDelete = null },
            title = { Text("Удалить панель?") },
            text = { Text(ep.baseUrl) },
            confirmButton = {
                TextButton(onClick = {
                    vm.deleteEndpoint(ep.id)
                    if (editing?.id == ep.id) editing = null
                    pendingDelete = null
                }) { Text("Удалить") }
            },
            dismissButton = { TextButton(onClick = { pendingDelete = null }) { Text("Отмена") } },
        )
    }
}

@Composable
private fun EndpointForm(
    initial: Endpoint,
    isNew: Boolean,
    error: String?,
    testMsg: String?,
    testing: Boolean,
    onDismiss: () -> Unit,
    onTest: (Endpoint) -> Unit,
    onSave: (Endpoint) -> Unit,
) {
    var label by remember(initial.id) { mutableStateOf(initial.label) }
    var url by remember(initial.id) { mutableStateOf(initial.baseUrl) }
    var token by remember(initial.id) { mutableStateOf(initial.token) }
    var showToken by remember(initial.id) { mutableStateOf(false) }
    var localError by remember(initial.id) { mutableStateOf<String?>(null) }
    val current = Endpoint(id = initial.id, label = label, baseUrl = url.trim(), token = token)

    Card(colors = CardDefaults.cardColors(containerColor = Card2), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(if (isNew) "Новая панель" else "Изменить панель", fontWeight = FontWeight.SemiBold)
            OutlinedTextField(
                value = label,
                onValueChange = { label = it },
                label = { Text("Название") },
                placeholder = { Text("Дом") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = url,
                onValueChange = { url = it },
                label = { Text("Адрес панели") },
                placeholder = { Text("http://192.168.1.104:8765") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = token,
                onValueChange = { token = it },
                label = { Text("Токен чтения") },
                placeholder = { Text("не нужен для туннеля на 127.0.0.1") },
                singleLine = true,
                visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
                modifier = Modifier.fillMaxWidth(),
            )
            TextButton(onClick = { showToken = !showToken }) {
                Text(if (showToken) "Скрыть токен" else "Показать токен")
            }
            val shownError = localError ?: error
            if (shownError != null) Text(shownError, color = Red, style = MaterialTheme.typography.bodySmall)
            if (testMsg != null) Text(testMsg, color = TextMain, style = MaterialTheme.typography.bodySmall)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { onSave(current) }) { Text("Сохранить") }
                OutlinedButton(enabled = !testing, onClick = {
                    try {
                        val ep = current.copy(baseUrl = normalizeBaseUrl(current.baseUrl), token = cleanToken(current.token))
                        localError = null
                        onTest(ep)
                    } catch (e: IllegalArgumentException) {
                        localError = e.message
                    }
                }) { Text(if (testing) "Проверяю…" else "Проверить") }
                TextButton(onClick = onDismiss) { Text("Отмена") }
            }
        }
    }
}

@Composable
private fun AppearanceCard(
    animations: Boolean,
    geoip: Boolean,
    onAnimations: (Boolean) -> Unit,
    onGeoip: (Boolean) -> Unit,
    onGallery: () -> Unit,
) {
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Оформление", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
            val colors = SwitchDefaults.colors(checkedTrackColor = LocalAccent.current)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("Анимации", modifier = Modifier.weight(1f))
                Switch(checked = animations, onCheckedChange = onAnimations, colors = colors)
            }
            Text(
                "Фон города страны с медленным движением, свечение, лепестки сакуры, «дыхание» героини, плавная смена сервера. Если в Android включено «Убрать анимацию», они выключаются сами.",
                color = Muted, style = MaterialTheme.typography.bodySmall,
            )
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("Страна по IP (GeoIP)", modifier = Modifier.weight(1f))
                Switch(checked = geoip, onCheckedChange = onGeoip, colors = colors)
            }
            Text(
                "Только для импортированных серверов без выбранной страны, если её не видно по названию. IP-адрес (без паролей и ключей) уходит на ip-api.com, ответ хранится 30 дней. По умолчанию выключено. Для серверов из панели ПК страну берёт сама панель.",
                color = Muted, style = MaterialTheme.typography.bodySmall,
            )
            OutlinedButton(onClick = onGallery) { Text("Галерея девушек") }
            Text(
                "63 героини стран. «Выбрать эту тему» закрепляет оформление, «Авто по серверу / VPN» снова берёт страну сервера или выхода VPN.",
                color = Muted, style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun UpdateCard(vm: MonitorViewModel) {
    val u = vm.update
    val rel = u.release
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Обновления", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
            Text("Текущая версия: ${u.current}", color = Muted)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("Проверять при запуске", modifier = Modifier.weight(1f))
                Switch(
                    checked = u.autoCheck, onCheckedChange = vm::setAutoUpdateCheck,
                    colors = SwitchDefaults.colors(checkedTrackColor = LocalAccent.current),
                )
            }
            Text(
                "Приложение только спрашивает GitHub, есть ли новый релиз. Скачивание и установка — после вашего нажатия «Обновить», установку подтверждает Android.",
                color = Muted, style = MaterialTheme.typography.bodySmall,
            )
            when {
                u.checking -> Text("Проверяю…", color = Muted)
                u.downloading -> Text(
                    "Скачиваю и проверяю контрольную сумму" + (u.progress?.let { ": ${(it * 100).toInt()}%" } ?: "…"),
                    color = Muted,
                )
                u.error != null -> Text(u.error, color = MaterialTheme.colorScheme.error)
                u.available && rel != null -> Text(
                    "Есть версия ${rel.version}" + if (u.skipped) " (вы её пропустили)" else "",
                    fontWeight = FontWeight.SemiBold,
                )
                u.upToDate -> Text("У вас последняя версия.", color = Muted)
            }
            u.message?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
            if (u.available && rel != null && !u.downloading) {
                Text(rel.notes.ifBlank { "Описание не указано." }, style = MaterialTheme.typography.bodySmall, color = Muted)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { vm.checkUpdate(manual = true) }, enabled = !u.checking && !u.downloading) {
                    Text("Проверить обновления")
                }
                if (u.available && rel != null) {
                    if (rel.hasAsset) {
                        Button(onClick = vm::installUpdate, enabled = !u.downloading) { Text("Обновить") }
                    } else if (org.amnezia.monitor.data.AppUpdate.pageOk(rel.pageUrl)) {
                        Button(onClick = { uri.openUri(rel.pageUrl) }) { Text("Страница релиза") }
                    }
                }
            }
            if (u.available && rel != null) {
                TextButton(onClick = { if (u.skipped) vm.unskipUpdate() else vm.skipUpdate() }) {
                    Text(if (u.skipped) "Показывать эту версию снова" else "Пропустить эту версию")
                }
            }
        }
    }
}

@Composable
private fun BackupCard(vm: MonitorViewModel) {
    var phrase by remember { mutableStateOf("") }
    var blob by remember { mutableStateOf("") }
    var msg by remember { mutableStateOf<String?>(null) }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val clipboard = androidx.compose.ui.platform.LocalClipboardManager.current
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        val raw = try {
            ctx.contentResolver.openInputStream(uri)?.use { it.readBytes().toString(Charsets.UTF_8) }
        } catch (_: Exception) {
            null
        }
        if (raw.isNullOrBlank()) {
            msg = "файл не прочитался"
            return@rememberLauncherForActivityResult
        }
        try {
            vm.importSettings(raw, phrase)
            phrase = ""
            msg = "Настройки импортированы."
        } catch (e: Exception) {
            msg = e.message ?: "не удалось импортировать"
        }
    }
    Card(colors = CardDefaults.cardColors(containerColor = Card), border = GlassBorder, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Импорт / Экспорт настроек", color = TextMain, fontWeight = FontWeight.SemiBold)
            Text(
                "Файл зашифрован парольной фразой. Фраза не сохраняется. Внутри — серверы и пароли SSH, они остаются только на устройстве.",
                color = Muted,
                style = MaterialTheme.typography.bodySmall,
            )
            OutlinedTextField(
                value = phrase,
                onValueChange = { phrase = it },
                label = { Text("Парольная фраза") },
                singleLine = true,
                visualTransformation = androidx.compose.ui.text.input.PasswordVisualTransformation(),
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = blob,
                onValueChange = { blob = it },
                label = { Text("Зашифрованный текст") },
                modifier = Modifier.fillMaxWidth(),
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    try {
                        val out = vm.exportSettings(phrase)
                        blob = out
                        clipboard.setText(androidx.compose.ui.text.AnnotatedString(out))
                        phrase = ""
                        msg = "Текст скопирован. Сохраните его в файл .amzbackup или вставьте на другом устройстве."
                    } catch (e: Exception) {
                        msg = e.message ?: "не удалось зашифровать"
                    }
                }) { Text("Экспорт") }
                OutlinedButton(onClick = { pick.launch(arrayOf("application/json", "text/plain", "*/*")) }) {
                    Text("Импорт файла")
                }
            }
            OutlinedButton(onClick = {
                try {
                    vm.importSettings(blob, phrase)
                    phrase = ""
                    msg = "Настройки импортированы."
                } catch (e: Exception) {
                    msg = e.message ?: "не удалось импортировать"
                }
            }) { Text("Импорт из текста") }
            msg?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
        }
    }
}
