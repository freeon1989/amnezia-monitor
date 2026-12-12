package org.amnezia.monitor.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import org.amnezia.monitor.data.CountryDetect
import org.amnezia.monitor.data.ThemeData

/** Сетка 63 героинь и крупный просмотр с закреплением темы. */
@Composable
fun HeroineGallery(
    pinned: String,
    onDismiss: () -> Unit,
    onPin: (String) -> Unit,
    onAuto: () -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var preview by remember { mutableStateOf<String?>(null) }
    val codes = remember(query) {
        CountryDetect.heroineCodes().filter { CountryDetect.galleryHit(it, query) }
    }
    Dialog(
        onDismissRequest = {
            if (preview != null) preview = null else onDismiss()
        },
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier.fillMaxSize().padding(10.dp),
            shape = RoundedCornerShape(22.dp),
            color = Color(0xF0140C33),
        ) {
            Box(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().padding(horizontal = 12.dp, vertical = 8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "Галерея девушек",
                        modifier = Modifier.weight(1f),
                        fontWeight = FontWeight.SemiBold,
                        style = MaterialTheme.typography.titleLarge,
                        color = TextMain,
                    )
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Filled.Close, contentDescription = "Закрыть", tint = TextMain)
                    }
                }
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    placeholder = { Text("Россия, Sweden или jp") },
                )
                Text(
                    if (codes.isEmpty()) "Ничего не найдено" else "${codes.size} из 63",
                    color = Muted,
                    style = MaterialTheme.typography.labelMedium,
                    modifier = Modifier.padding(top = 8.dp, bottom = 4.dp),
                )
                LazyVerticalGrid(
                    columns = GridCells.Adaptive(148.dp),
                    contentPadding = PaddingValues(bottom = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    modifier = Modifier.fillMaxSize(),
                ) {
                    items(codes, key = { it }) { code ->
                        GalleryTile(code, selected = code == pinned, onClick = { preview = code })
                    }
                }
            }
            val code = preview
            if (code != null) {
                BackHandler { preview = null }
                HeroinePreview(
                    code = code,
                    note = when {
                        pinned == code -> "Сейчас выбрана эта тема"
                        pinned.isNotEmpty() -> "Сейчас закреплена другая тема"
                        else -> "Сейчас: авто по серверу / VPN"
                    },
                    onBack = { preview = null },
                    onPin = { onPin(code) },
                    onAuto = onAuto,
                )
            }
            }
        }
    }
}

@Composable
private fun GalleryTile(code: String, selected: Boolean, onClick: () -> Unit) {
    val spec = ThemeData.THEMES.getValue(code)
    val shape = RoundedCornerShape(16.dp)
    val accent = Color(spec.accent)
    Box(
        Modifier
            .fillMaxWidth()
            .height(188.dp)
            .clip(shape)
            .border(1.dp, if (selected) accent else Line, shape)
            .clickable(onClick = onClick),
    ) {
        Image(
            painterResource(backgroundRes(code)),
            contentDescription = null,
            contentScale = ContentScale.Crop,
            modifier = Modifier.fillMaxSize(),
        )
        Image(
            painterResource(heroineRes(code)),
            contentDescription = spec.name,
            contentScale = ContentScale.Fit,
            alignment = Alignment.BottomEnd,
            modifier = Modifier.align(Alignment.BottomEnd).padding(end = 4.dp, bottom = 4.dp).fillMaxHeight(0.90f).fillMaxWidth(0.70f),
        )
        Box(
            Modifier.fillMaxSize().background(
                Brush.verticalGradient(listOf(Color(0x1405040F), Color(0xE605040F))),
            ),
        )
        Row(
            Modifier.align(Alignment.BottomStart).padding(8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            FlagImage(code, 22.dp)
            Text(spec.name, color = Color.White, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 13.sp)
        }
    }
}

@Composable
private fun HeroinePreview(
    code: String,
    note: String,
    onBack: () -> Unit,
    onPin: () -> Unit,
    onAuto: () -> Unit,
) {
    val spec = ThemeData.THEMES.getValue(code)
    val en = ThemeData.EN_NAMES[code].orEmpty()
    Box(Modifier.fillMaxSize().background(Color(0xF005040F))) {
        Image(
            painterResource(backgroundRes(code)),
            contentDescription = null,
            contentScale = ContentScale.Crop,
            modifier = Modifier.fillMaxSize(),
        )
        Box(
            Modifier.fillMaxSize().background(
                Brush.horizontalGradient(listOf(Color(0xF005040F), Color(0xB805040F), Color(0x3305040F))),
            ),
        )
        Box(
            Modifier.fillMaxSize().background(
                Brush.verticalGradient(listOf(Color.Transparent, Color(0xE605040F))),
            ),
        )
        Image(
            painterResource(heroineRes(code)),
            contentDescription = spec.name,
            contentScale = ContentScale.Fit,
            alignment = Alignment.BottomEnd,
            modifier = Modifier.align(Alignment.BottomEnd).padding(end = 8.dp, bottom = 8.dp).fillMaxHeight(0.88f).fillMaxWidth(0.58f),
        )
        Column(
            Modifier.align(Alignment.BottomStart).fillMaxWidth(0.62f).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            FlagImage(code, 48.dp)
            Text(spec.name, color = Color.White, fontWeight = FontWeight.Bold, fontSize = 26.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text("$en · ${code.uppercase()}", color = Color(0xFFEFEAFF), fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(note, color = Muted, fontSize = 13.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Button(onClick = onPin, modifier = Modifier.fillMaxWidth()) { Text("Выбрать эту тему") }
            OutlinedButton(onClick = onAuto, modifier = Modifier.fillMaxWidth()) { Text("Авто по серверу / VPN") }
            OutlinedButton(onClick = onBack, modifier = Modifier.fillMaxWidth()) { Text("К списку") }
        }
    }
}
