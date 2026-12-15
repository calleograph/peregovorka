package org.peregovorka.android.ui

import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ScreenShare
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.automirrored.filled.StopScreenShare
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.livekit.android.compose.ui.ScaleType
import io.livekit.android.compose.ui.VideoTrackView
import kotlinx.coroutines.delay
import org.peregovorka.android.call.*
import kotlin.math.ceil

private enum class Sheet { Chat, People, More }

/** Экран конференции: тёмный фон, сетка участников (или демонстрация экрана на всю область), ряд кнопок управления внизу — без прокрутки. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CallScreen(calls: CallManager, onClose: () -> Unit) {
    val s by calls.ui.collectAsStateWithLifecycle()
    var sheet by remember { mutableStateOf<Sheet?>(null) }
    var confirmLeave by remember { mutableStateOf(false) }
    val view = LocalView.current
    DisposableEffect(Unit) { view.keepScreenOn = true; onDispose { view.keepScreenOn = false } }
    // Разрешения во время конференции: нажали «Включить микрофон/камеру» без доступа — система спрашивает, и после ответа устройство включается само;
    // отказ «больше не спрашивать» — понятное пояснение и переход в настройки, из которых вернувшись приложение включает устройство без перезапуска.
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val access = remember(ctx) { SystemPermissions(ctx) }
    var asking by rememberSaveable { mutableStateOf(false) }               // защита от наложения запросов при повторных нажатиях
    var askedBefore by rememberSaveable { mutableStateOf(false) }
    var settingsFor by remember { mutableStateOf<Perm?>(null) }
    val callPerms = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { _ ->
        asking = false
        calls.permissionsChanged(access::granted)
        val blocked = listOf(Perm.Mic, Perm.Camera).firstOrNull { p -> (if (p == Perm.Mic) calls.ui.value.micWanted else calls.ui.value.camWanted) && !access.granted(p) && !access.canAskAgain(p) }
        if (blocked != null) settingsFor = blocked
    }
    // Показ своего экрана: системное окно MediaProjection («Начать трансляцию»); отказ — понятное сообщение, а не тишина
    val projection = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        val d = r.data
        if (r.resultCode == android.app.Activity.RESULT_OK && d != null) calls.startScreenShare(d) else calls.screenConsentDenied()
    }
    fun askScreen() {
        val m = ctx.getSystemService(android.media.projection.MediaProjectionManager::class.java)
        runCatching { projection.launch(m.createScreenCaptureIntent()) }.onFailure { calls.screenConsentDenied() }
    }
    fun ask(p: Perm) {
        if (asking) return
        if (access.granted(p)) { if (p == Perm.Mic) calls.toggleMic() else calls.toggleCamera(); return }
        if (p == Perm.Mic) calls.wantMic() else calls.wantCamera()
        if (askedBefore && !access.canAskAgain(p)) { settingsFor = p; return }             // система окно больше не покажет — только настройки
        asking = true; askedBefore = true
        callPerms.launch(arrayOf(p.manifest))
    }
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    DisposableEffect(lifecycle) {
        val obs = androidx.lifecycle.LifecycleEventObserver { _, e -> if (e == androidx.lifecycle.Lifecycle.Event.ON_RESUME) { asking = false; calls.permissionsChanged(access::granted) } }
        lifecycle.addObserver(obs); onDispose { lifecycle.removeObserver(obs) }
    }
    val micMissing = s.micWanted && s.canMic && !access.granted(Perm.Mic) && s.phase != Phase.Ended
    val camMissing = s.camWanted && s.canCamera && !access.granted(Perm.Camera) && s.phase != Phase.Ended
    // «Назад» закрывает открытую панель, а затем спрашивает, выйти ли из конференции. Само приложение «Назад» в фон не отправляет: свернуть — жестом «Домой», звук продолжает служба.
    // Полноэкранный просмотр демонстрации: всё, кроме картинки, скрыто; панель управления появляется по касанию и прячется через несколько секунд бездействия.
    var fullscreen by rememberSaveable { mutableStateOf(false) }
    var controlsShown by remember { mutableStateOf(true) }
    val sharing = s.tiles.any { it.screen != null }
    LaunchedEffect(sharing) { if (!sharing) fullscreen = false }                         // показ закончился — обычный вид
    LaunchedEffect(fullscreen, controlsShown, sheet) { if (fullscreen && controlsShown && sheet == null) { delay(3500); controlsShown = false } }
    LaunchedEffect(fullscreen) { if (fullscreen) controlsShown = false }
    val window = (ctx as? android.app.Activity)?.window
    DisposableEffect(fullscreen, window) {
        val ctl = window?.let { androidx.core.view.WindowCompat.getInsetsController(it, view) }
        if (fullscreen) { ctl?.systemBarsBehavior = androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE; ctl?.hide(androidx.core.view.WindowInsetsCompat.Type.systemBars()) }
        onDispose { ctl?.show(androidx.core.view.WindowInsetsCompat.Type.systemBars()) }
    }
    BackHandler { if (sheet != null) { if (sheet == Sheet.Chat) calls.setChatOpen(false); sheet = null } else if (fullscreen) fullscreen = false else confirmLeave = true }
    LaunchedEffect(s.phase) { while (s.phase == Phase.Connected || s.phase == Phase.Reconnecting) { calls.refreshChat(); delay(if (s.chatOpen) 3000 else 10_000) } }
    // Плавающее окно: только изображение. Открытые панели и диалоги не показываются, но их состояние (выше) сохраняется и возвращается при разворачивании.
    if (LocalInPip.current) { PipView(calls, s); return }

    if (s.phase == Phase.Ended) {
        Column(Modifier.fillMaxSize().background(CallBg).systemBarsPadding().padding(24.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
            Text("Вы вышли из конференции", color = Color.White, style = MaterialTheme.typography.titleLarge)
            s.endReason?.let { Spacer(Modifier.height(8.dp)); Text(it, color = Color(0xFFBBC3D0)) }
            Spacer(Modifier.height(24.dp))
            Button(onClick = onClose, modifier = Modifier.heightIn(min = 52.dp)) { Text("Закрыть") }
        }
        return
    }

    val controls: @Composable () -> Unit = {
        if (s.screenOn) ScreenShareStrip(controller = s.rc.host?.name, onTake = calls::rcStopHost, onStop = calls::stopScreenShare)
        if (micMissing || camMissing) PermissionStrip(if (micMissing) Perm.Mic else Perm.Camera) { ask(if (micMissing) Perm.Mic else Perm.Camera) }
        Controls(
            s, onMic = { ask(Perm.Mic) }, onCam = { ask(Perm.Camera) }, onHand = calls::toggleHand,
            onChat = { sheet = Sheet.Chat; calls.setChatOpen(true) }, onPeople = { sheet = Sheet.People }, onMore = { sheet = Sheet.More }, onLeave = { confirmLeave = true },
        )
    }
    if (fullscreen && sharing) {
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            Stage(calls, s, fullscreen = true, onFullscreen = { fullscreen = it }, onTap = { controlsShown = !controlsShown })
            if (controlsShown) {
                Column(Modifier.align(Alignment.TopCenter).fillMaxWidth().background(Color(0xCC000000)).statusBarsPadding()) { CallTopBar(s) }
                Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Color(0xCC000000)).navigationBarsPadding()) { controls() }
            }
        }
    } else Column(Modifier.fillMaxSize().background(CallBg).systemBarsPadding()) {
        CallTopBar(s)
        Box(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 8.dp)) { Stage(calls, s, fullscreen = false, onFullscreen = { fullscreen = it }) }
        controls()
    }
    if (sheet != null) ModalBottomSheet(onDismissRequest = { if (sheet == Sheet.Chat) calls.setChatOpen(false); sheet = null }, containerColor = MaterialTheme.colorScheme.surface) {
        when (sheet) {
            Sheet.Chat -> ChatSheet(s, calls)
            Sheet.People -> PeopleSheet(s, calls)
            Sheet.More -> MoreSheet(s, calls, onScreen = { if (s.screenOn) calls.stopScreenShare() else askScreen() }) { sheet = null }
            null -> {}
        }
    }
    settingsFor?.let { p ->
        AlertDialog(
            onDismissRequest = { settingsFor = null }, title = { Text("Нужен доступ: ${p.title.lowercase()}") },
            text = { Text("Без него нельзя ${if (p == Perm.Mic) "говорить" else "показывать себя"} в конференции — ${p.why}. Android больше не показывает окно запроса: разрешите вручную в настройках приложения, затем вернитесь сюда — ${if (p == Perm.Mic) "микрофон" else "камера"} включится сам.") },
            confirmButton = { TextButton(onClick = { settingsFor = null; access.openSettings() }) { Text("Открыть настройки") } },
            dismissButton = { TextButton(onClick = { settingsFor = null }) { Text("Не сейчас") } },
        )
    }
    RemoteControlPrompts(s, calls)
    s.screenNote?.let { note ->
        AlertDialog(onDismissRequest = calls::dismissScreenNote, title = { Text("Показ экрана") }, text = { Text(note) },
            confirmButton = { TextButton(onClick = calls::dismissScreenNote) { Text("Понятно") } })
    }
    if (confirmLeave) AlertDialog(
        onDismissRequest = { confirmLeave = false }, title = { Text("Выйти из конференции?") },
        confirmButton = { TextButton(onClick = { confirmLeave = false; calls.leave() }) { Text("Выйти", color = MaterialTheme.colorScheme.error) } },
        dismissButton = { TextButton(onClick = { confirmLeave = false }) { Text("Остаться") } },
    )
}

/** Полоса над кнопками: что не разрешено и как это исправить одним нажатием. */
@Composable
private fun PermissionStrip(p: Perm, onAllow: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).clip(RoundedCornerShape(12.dp)).background(Color(0x33E0B04A)).padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("${p.title}: нет доступа — ${if (p == Perm.Mic) "вас не слышно" else "вас не видно"}", color = Color(0xFFE0B04A), style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
        TextButton(onClick = onAllow, modifier = Modifier.heightIn(min = 44.dp)) { Text("Разрешить") }
    }
}

@Composable
private fun CallTopBar(s: CallUi) {
    var elapsed by remember { mutableLongStateOf(0) }
    LaunchedEffect(s.startedAt) { while (true) { elapsed = (System.currentTimeMillis() - s.startedAt) / 1000; delay(1000) } }
    Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(s.roomName, color = Color.White, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                when (s.phase) { Phase.Connecting -> "Подключение…"; Phase.Reconnecting -> "Связь потеряна, восстанавливаем…"; else -> s.serverTitle },
                color = if (s.phase == Phase.Reconnecting) Color(0xFFE0B04A) else Color(0xFF9BA6B8), style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
        if (s.e2ee) Icon(Icons.Filled.Lock, "Сквозное шифрование", tint = OkColor, modifier = Modifier.padding(end = 10.dp).size(18.dp))
        Text("%d:%02d".format(elapsed / 60, elapsed % 60), color = Color(0xFF9BA6B8), style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun Stage(calls: CallManager, s: CallUi, fullscreen: Boolean = false, onFullscreen: (Boolean) -> Unit = {}, onTap: () -> Unit = {}) {
    val room = calls.room()
    val sharer = s.tiles.firstOrNull { it.screen != null }
    if (s.tiles.isEmpty() || room == null) { Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = Color.White) }; return }
    if (sharer != null) {
        // Демонстрация экрана — главное содержимое: на всё свободное место, с приближением жестами и полноэкранным режимом (ScreenStage)
        ScreenStage(calls, s, room, fullscreen, onFullscreen, onTap)
        return
    }
    val landscape = LocalConfiguration.current.screenWidthDp > LocalConfiguration.current.screenHeightDp
    val n = s.tiles.size
    val cols = when { n == 1 -> 1; landscape -> if (n <= 2) 2 else if (n <= 6) 3 else 4; n <= 4 -> 2; else -> 2 }
    val rows = ceil(n / cols.toDouble()).toInt()
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val gap = 6.dp
        val fit = (maxHeight - gap * (rows - 1)) / rows
        val h = maxOf(fit, 150.dp)
        LazyVerticalGrid(GridCells.Fixed(cols), Modifier.fillMaxSize(), horizontalArrangement = Arrangement.spacedBy(gap), verticalArrangement = Arrangement.spacedBy(gap)) {
            items(s.tiles, key = { it.key }) { t -> TileView(t, room, Modifier.height(h)) }
        }
    }
}

@Composable
private fun TileView(t: Tile, room: io.livekit.android.room.Room, modifier: Modifier) {
    Box(modifier.clip(RoundedCornerShape(12.dp)).background(Color(0xFF1B2230)).then(if (t.speaking) Modifier.border(BorderStroke(2.dp, Color(0xFF6F98FF)), RoundedCornerShape(12.dp)) else Modifier)) {
        if (t.camera != null) VideoTrackView(videoTrack = t.camera, passedRoom = room, mirror = t.isLocal, scaleType = ScaleType.Fill, modifier = Modifier.fillMaxSize())
        else Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Box(Modifier.size(56.dp).clip(CircleShape).background(Color(0xFF2B3A5E)), contentAlignment = Alignment.Center) {
                Text(t.name.trim().take(1).uppercase(), color = Color.White, style = MaterialTheme.typography.titleLarge)
            }
        }
        NameChip(if (t.isLocal) "${t.name} (вы)" else t.name, t.micOn, Modifier.align(Alignment.BottomStart).padding(6.dp))
        if (t.hand) Icon(Icons.Filled.PanTool, "Поднята рука", tint = Color(0xFFE0B04A), modifier = Modifier.align(Alignment.TopEnd).padding(8.dp).size(20.dp))
    }
}

@Composable
private fun NameChip(name: String, micOn: Boolean, modifier: Modifier) {
    Row(modifier.clip(RoundedCornerShape(8.dp)).background(Color(0x99000000)).padding(horizontal = 8.dp, vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
        if (!micOn) { Icon(Icons.Filled.MicOff, "Микрофон выключен", tint = Color(0xFFE0605A), modifier = Modifier.size(14.dp)); Spacer(Modifier.width(4.dp)) }
        Text(name, color = Color.White, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun Controls(s: CallUi, onMic: () -> Unit, onCam: () -> Unit, onHand: () -> Unit, onChat: () -> Unit, onPeople: () -> Unit, onMore: () -> Unit, onLeave: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
        CtrlButton(if (s.micOn) Icons.Filled.Mic else Icons.Filled.MicOff, if (s.micOn) "Выключить микрофон" else "Включить микрофон", on = s.micOn, enabled = s.canMic, onClick = onMic)
        CtrlButton(if (s.camOn) Icons.Filled.Videocam else Icons.Filled.VideocamOff, if (s.camOn) "Выключить камеру" else "Включить камеру", on = s.camOn, enabled = s.canCamera, onClick = onCam)
        CtrlButton(Icons.Filled.PanTool, if (s.handUp) "Опустить руку" else "Поднять руку", on = s.handUp, accent = true, onClick = onHand)
        CtrlButton(Icons.Filled.Chat, "Чат", badge = s.unread, onClick = onChat)
        CtrlButton(Icons.Filled.People, "Участники", badge = 0, onClick = onPeople)
        CtrlButton(Icons.Filled.MoreHoriz, "Ещё", onClick = onMore)
        CtrlButton(Icons.Filled.CallEnd, "Выйти из конференции", danger = true, onClick = onLeave)
    }
}

@Composable
private fun RowScope.CtrlButton(icon: ImageVector, label: String, on: Boolean = false, accent: Boolean = false, danger: Boolean = false, enabled: Boolean = true, badge: Int = 0, onClick: () -> Unit) {
    val bg = when { danger -> Color(0xFFCC3535); accent && on -> Color(0xFFE0B04A); !on && icon == Icons.Filled.MicOff || !on && icon == Icons.Filled.VideocamOff -> Color(0xFF3A1F1D); else -> Color(0xFF263042) }
    val fg = if (accent && on) Color(0xFF1A1405) else Color.White
    Box(Modifier.weight(1f).widthIn(max = 56.dp).heightIn(min = 48.dp).height(48.dp), contentAlignment = Alignment.Center) {
        FilledIconButton(
            onClick = onClick, enabled = enabled, modifier = Modifier.fillMaxSize(), shape = RoundedCornerShape(14.dp),
            colors = IconButtonDefaults.filledIconButtonColors(containerColor = bg, contentColor = fg, disabledContainerColor = Color(0xFF1B2230), disabledContentColor = Color(0xFF5A6578)),
        ) { Icon(icon, label, Modifier.size(24.dp)) }
        if (badge > 0) Badge(Modifier.align(Alignment.TopEnd)) { Text(if (badge > 9) "9+" else "$badge") }
    }
}

@Composable
private fun ChatSheet(s: CallUi, calls: CallManager) {
    var text by remember { mutableStateOf("") }
    val list = rememberLazyListState()
    LaunchedEffect(s.chat.size) { if (s.chat.isNotEmpty()) list.animateScrollToItem(s.chat.lastIndex) }
    Column(Modifier.fillMaxWidth().heightIn(max = 520.dp).imePadding().navigationBarsPadding().padding(horizontal = 16.dp).padding(bottom = 8.dp)) {
        Text("Чат встречи", style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(bottom = 8.dp))
        LazyColumn(Modifier.weight(1f, fill = false), state = list, verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (s.chat.isEmpty()) item { Text("Сообщений пока нет.", color = MaterialTheme.colorScheme.onSurfaceVariant) }
            items(s.chat, key = { it.id }) { m ->
                val mine = m.authorId != null && m.authorId == calls.myId()
                Column(Modifier.fillMaxWidth(), horizontalAlignment = if (mine) Alignment.End else Alignment.Start) {
                    Surface(color = if (mine) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant, shape = RoundedCornerShape(12.dp)) {
                        Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
                            if (!mine) Text(m.author, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                            Text(m.text)
                        }
                    }
                }
            }
        }
        Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = text, onValueChange = { text = it.take(4000) }, modifier = Modifier.weight(1f), placeholder = { Text("Сообщение") }, maxLines = 4,
                keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onSend = { calls.sendChat(text); text = "" }),
            )
            IconButton(onClick = { calls.sendChat(text); text = "" }, enabled = text.isNotBlank(), modifier = Modifier.size(52.dp)) { Icon(Icons.AutoMirrored.Filled.Send, "Отправить") }
        }
    }
}

@Composable
private fun PeopleSheet(s: CallUi, calls: CallManager) {
    Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp).padding(bottom = 16.dp)) {
        Text("Участники: ${s.tiles.size}", style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(bottom = 8.dp))
        LazyColumn(Modifier.heightIn(max = 420.dp)) {
            items(s.tiles, key = { it.key }) { t ->
                Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(if (t.isLocal) "${t.name} (вы)" else t.name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (t.hand) Icon(Icons.Filled.PanTool, "Поднята рука", tint = Color(0xFFD19A2A), modifier = Modifier.size(20.dp).padding(end = 4.dp))
                    Icon(if (t.micOn) Icons.Filled.Mic else Icons.Filled.MicOff, if (t.micOn) "Микрофон включён" else "Микрофон выключен", Modifier.size(20.dp),
                        tint = if (t.micOn) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.error)
                }
            }
        }
        OutlinedButton(onClick = calls::toggleHand, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(top = 8.dp)) { Text(if (s.handUp) "Опустить руку" else "Поднять руку") }
    }
}

/** Полоса над кнопками, пока идёт показ своего экрана: участники видят экран телефона; остановить — одним нажатием. Управляет участник — его имя и «Забрать». */
@Composable
private fun ScreenShareStrip(controller: String?, onTake: () -> Unit, onStop: () -> Unit) {
    Row(Modifier.fillMaxWidth().background(Color(0xFF14365F)).padding(horizontal = 12.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.AutoMirrored.Filled.ScreenShare, null, tint = Color.White, modifier = Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
        Text(if (controller != null) "Экраном управляет $controller" else "Вы показываете экран", color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (controller != null) TextButton(onClick = onTake, modifier = Modifier.heightIn(min = 48.dp)) { Text("Забрать", color = Color.White) }
        else TextButton(onClick = onStop, modifier = Modifier.heightIn(min = 48.dp)) { Text("Остановить", color = Color.White) }
    }
}

/**
 * Управление экраном на экране встречи: запрос «Разрешить управление?» — небольшой карточкой справа внизу, плавно выезжает и не забирает фокус
 * (то же в уведомлении, если приложение свёрнуто); после «Да» без включённой службы — подсказка, как её включить; короткие сообщения просящему.
 */
@Composable
private fun RemoteControlPrompts(s: CallUi, calls: CallManager) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val shown = s.rcAsk != null || s.rcSetup
    val anim = remember { androidx.compose.animation.core.MutableTransitionState(false) }
    anim.targetState = shown
    if (anim.currentState || anim.targetState) androidx.compose.ui.window.Popup(alignment = Alignment.BottomEnd, offset = androidx.compose.ui.unit.IntOffset(0, -260)) {
        androidx.compose.animation.AnimatedVisibility(anim, enter = androidx.compose.animation.slideInHorizontally { it } + androidx.compose.animation.fadeIn(),
            exit = androidx.compose.animation.slideOutHorizontally { it } + androidx.compose.animation.fadeOut()) {
            Surface(Modifier.padding(12.dp).widthIn(max = 340.dp), shape = RoundedCornerShape(14.dp), tonalElevation = 6.dp, shadowElevation = 8.dp,
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
                Column(Modifier.padding(14.dp)) {
                    if (s.rcSetup) {
                        Text("Включите управление экраном", style = MaterialTheme.typography.titleSmall)
                        Text("Настройки → Специальные возможности → «Peregovorka — управление экраном». Если переключатель недоступен: Настройки → Приложения → Peregovorka → ⋮ → «Разрешить ограниченные настройки».",
                             style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
                        Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.End) {
                            TextButton(onClick = { calls.rcChoose(false) }) { Text("Отмена") }
                            Button(onClick = { runCatching { ctx.startActivity(org.peregovorka.android.remote.RemoteInputService.settingsIntent(ctx)) } }) { Text("Открыть настройки") }
                        }
                    } else {
                        Text("Разрешить управление экраном?", style = MaterialTheme.typography.titleSmall)
                        Text(s.rcAsk.orEmpty(), style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
                        Text("Сможет нажимать и листать на показываемом экране. Забрать — кнопкой «Забрать» или в уведомлении.",
                             style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
                        Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.End) {
                            TextButton(onClick = { calls.rcChoose(false) }) { Text("Нет") }
                            Button(onClick = { if (calls.rcChoose(true)) runCatching { ctx.startActivity(org.peregovorka.android.remote.RemoteInputService.settingsIntent(ctx)) } }) { Text("Да, разрешить") }
                        }
                    }
                }
            }
        }
    }
    s.rcNote?.let { note ->
        LaunchedEffect(note) { delay(5_000); calls.dismissRcNote() }
        androidx.compose.ui.window.Popup(alignment = Alignment.TopCenter, offset = androidx.compose.ui.unit.IntOffset(0, 160)) {
            Surface(onClick = { calls.dismissRcNote() }, modifier = Modifier.padding(horizontal = 16.dp).widthIn(max = 420.dp), shape = RoundedCornerShape(12.dp), color = Color(0xEE1B2230)) {
                Text(note, color = Color.White, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp))
            }
        }
    }
}

@Composable
private fun MoreSheet(s: CallUi, calls: CallManager, onScreen: () -> Unit, close: () -> Unit) {
    Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp).padding(bottom = 16.dp)) {
        Text("Ещё", style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(bottom = 8.dp))
        if (s.canScreen) {
            TextButton(onClick = { close(); onScreen() }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                Icon(if (s.screenOn) Icons.AutoMirrored.Filled.StopScreenShare else Icons.AutoMirrored.Filled.ScreenShare, null); Spacer(Modifier.width(12.dp))
                Text(if (s.screenOn) "Остановить показ экрана" else "Показать экран", Modifier.weight(1f))
            }
            if (!s.screenOn) Text("Участники увидят всё, что на экране телефона, в том числе уведомления. На заблокированном экране изображение не передаётся.",
                style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(start = 12.dp, bottom = 4.dp))
        }
        if (s.camOn) TextButton(onClick = { calls.flipCamera(); close() }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Icon(Icons.Filled.FlipCameraAndroid, null); Spacer(Modifier.width(12.dp)); Text("Переключить камеру", Modifier.weight(1f)) }
        val devices = remember(s.audioDevice, s.phase) { calls.audioDevices() }
        if (devices.isNotEmpty()) {
            Text("Звук", style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(top = 8.dp))
            devices.forEach { d ->
                TextButton(onClick = { calls.selectAudio(d); close() }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                    Text(audioTitle(d.name), Modifier.weight(1f)); if (d.name == s.audioDevice) Icon(Icons.Filled.Check, "Выбрано")
                }
            }
        }
    }
}

private fun audioTitle(n: String) = when (n) { "Speakerphone" -> "Громкая связь"; "Earpiece" -> "Разговорный динамик"; "WiredHeadset" -> "Проводная гарнитура"; "BluetoothHeadset" -> "Bluetooth-гарнитура"; else -> n }
