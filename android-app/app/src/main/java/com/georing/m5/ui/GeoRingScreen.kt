package com.georing.m5.ui

import android.graphics.Color as AndroidColor
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.VolumeOff
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.AddLocationAlt
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.MyLocation
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.NotificationsOff
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.georing.m5.data.CircleZone
import com.georing.m5.data.GeoRingRepository
import com.georing.m5.data.ServerConfig
import com.georing.m5.data.WsConnectionState
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.launch
import org.osmdroid.events.MapEventsReceiver
import org.osmdroid.tileprovider.tilesource.OnlineTileSourceBase
import org.osmdroid.tileprovider.tilesource.TileSourceFactory
import org.osmdroid.util.GeoPoint
import org.osmdroid.util.MapTileIndex
import org.osmdroid.views.MapView
import org.osmdroid.views.overlay.MapEventsOverlay
import org.osmdroid.views.overlay.Marker
import org.osmdroid.views.overlay.Polygon
import org.osmdroid.views.overlay.Polyline
import java.util.Locale
import kotlin.math.roundToInt

private val AccentBlue = Color(0xFF2563EB)
private val NeutralInk = Color(0xFF111827)
private val NeutralSubtle = Color(0xFF6B7280)
private val NeutralBorder = Color(0xFFE5E7EB)
private val NeutralSurface = Color(0xFFFFFFFF)
private val NeutralBg = Color(0xFFF9FAFB)
private val AlertRed = Color(0xFFDC2626)
private val AlertRedSoft = Color(0xFFFEE2E2)
private val OnlineGreen = Color(0xFF16A34A)
private val OnlineGreenSoft = Color(0xFFDCFCE7)

private val GsiStdTileSource = object : OnlineTileSourceBase(
    "GSI_STD",
    0,
    18,
    256,
    ".png",
    arrayOf("https://cyberjapandata.gsi.go.jp/xyz/std/")
) {
    override fun getTileURLString(pMapTileIndex: Long): String {
        val z = MapTileIndex.getZoom(pMapTileIndex)
        val x = MapTileIndex.getX(pMapTileIndex)
        val y = MapTileIndex.getY(pMapTileIndex)
        return "$baseUrl$z/$x/$y$mImageFilenameEnding"
    }
}

@Composable
fun GeoRingTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = lightColorScheme(
            primary = AccentBlue,
            onPrimary = Color.White,
            background = NeutralBg,
            surface = NeutralSurface,
            onSurface = NeutralInk,
            error = AlertRed
        ),
        content = content
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GeoRingScreen(
    repository: GeoRingRepository,
    onToggleMonitorService: (Boolean) -> Unit
) {
    val state by repository.state.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    val snackbarHostState = remember { SnackbarHostState() }

    var showSettingsDialog by remember { mutableStateOf(false) }
    var pendingZonePoint by remember { mutableStateOf<GeoPoint?>(null) }
    var useGsiMap by remember { mutableStateOf(false) }
    var mapFocusTarget by remember { mutableStateOf<GeoPoint?>(null) }
    var autoFollow by remember { mutableStateOf(true) }

    val qrScannerLauncher = rememberLauncherForActivityResult(ScanContract()) { result ->
        val raw = result.contents
        if (!raw.isNullOrBlank()) {
            val parsed = ServerConfig.parseQrPayload(raw)
            if (parsed != null) {
                repository.updateConfigAndReconnect(parsed.serverUrl, parsed.apiToken)
                showSettingsDialog = false
            } else {
                scope.launch {
                    snackbarHostState.showSnackbar("GeoRing-M5用のQRコードではありません")
                }
            }
        }
    }

    fun launchQrScanner() {
        val options = ScanOptions().apply {
            setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            setPrompt("PC画面の GeoRing-M5 接続QRコードを読み取ってください")
            setBeepEnabled(true)
            setOrientationLocked(false)
        }
        qrScannerLauncher.launch(options)
    }

    LaunchedEffect(state.statusMessage) {
        val msg = state.statusMessage
        if (msg != null) {
            snackbarHostState.showSnackbar(msg)
            repository.clearStatusMessage()
        }
    }

    Scaffold(
        containerColor = NeutralBg,
        snackbarHost = { SnackbarHost(snackbarHostState) },
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(
                            text = "GeoRing-M5",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold
                        )
                        val wsLabel = when (state.wsState) {
                            WsConnectionState.CONNECTED -> "サーバー接続中"
                            WsConnectionState.CONNECTING -> "サーバー接続待ち..."
                            WsConnectionState.AUTH_ERROR -> "トークン認証エラー"
                            WsConnectionState.DISCONNECTED -> "サーバー未接続"
                        }
                        Text(
                            text = wsLabel,
                            style = MaterialTheme.typography.labelSmall,
                            color = if (state.wsState == WsConnectionState.CONNECTED) OnlineGreen else NeutralSubtle
                        )
                    }
                },
                actions = {
                    val m5Online = state.device.connected
                    Surface(
                        shape = RoundedCornerShape(999.dp),
                        color = if (m5Online) OnlineGreenSoft else Color(0xFFE5E7EB)
                    ) {
                        Text(
                            text = if (m5Online) "M5 オンライン" else "M5 未接続",
                            style = MaterialTheme.typography.labelSmall,
                            fontWeight = FontWeight.Bold,
                            color = if (m5Online) OnlineGreen else NeutralSubtle,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
                        )
                    }
                    IconButton(onClick = { onToggleMonitorService(!state.isMonitorServiceRunning) }) {
                        Icon(
                            imageVector = if (state.isMonitorServiceRunning) {
                                Icons.Rounded.NotificationsActive
                            } else {
                                Icons.Rounded.NotificationsOff
                            },
                            contentDescription = "バックグラウンド通知監視切替",
                            tint = if (state.isMonitorServiceRunning) AccentBlue else NeutralSubtle
                        )
                    }
                    IconButton(onClick = { showSettingsDialog = true }) {
                        Icon(
                            imageVector = Icons.Rounded.Settings,
                            contentDescription = "サーバー接続設定",
                            tint = NeutralInk
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = NeutralSurface,
                    titleContentColor = NeutralInk
                )
            )
        }
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .navigationBarsPadding()
        ) {
            if (state.device.sosActive) {
                Surface(
                    color = Color(0xFF7F1D1D),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "【緊急SOS】転倒・衝撃を検知！",
                                color = Color.White,
                                fontWeight = FontWeight.Bold,
                                style = MaterialTheme.typography.bodyMedium
                            )
                            val peakStr = state.device.sosPeakG?.let {
                                String.format(Locale.US, "最大 %.1fG", it)
                            } ?: ""
                            Text(
                                text = "${state.device.deviceId} $peakStr",
                                color = Color(0xFFFECACA),
                                style = MaterialTheme.typography.labelSmall
                            )
                        }
                        Button(
                            onClick = { scope.launch { repository.clearSos() } },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = Color.White,
                                contentColor = Color(0xFF7F1D1D)
                            ),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp),
                            shape = RoundedCornerShape(8.dp)
                        ) {
                            Text("SOS解除", fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }
            }

            if (state.device.inZone) {
                Surface(
                    color = AlertRed,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 10.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        val prefix = if (state.device.triggeredMode == "exit") "安全圏から離脱中" else "エリア侵入中"
                        Text(
                            text = "$prefix: ${state.device.nearestZoneName ?: "設定円"}",
                            color = Color.White,
                            fontWeight = FontWeight.Bold,
                            style = MaterialTheme.typography.bodyMedium
                        )
                        state.device.nearestDistanceM?.let { dist ->
                            Text(
                                text = String.format(Locale.US, "%.1f m", dist),
                                color = Color.White,
                                fontWeight = FontWeight.Bold
                            )
                        }
                    }
                }
            }

            // Top Half: Free OpenStreetMap / GSI MapView
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1.15f)
            ) {
                GeoRingOsmMap(
                    deviceLat = state.device.lat,
                    deviceLon = state.device.lon,
                    deviceInZone = state.device.inZone,
                    deviceLabel = state.device.deviceId,
                    zones = state.zones,
                    matchedZoneIds = state.device.matchedZoneIds,
                    history = state.history,
                    useGsiMap = useGsiMap,
                    autoFollow = autoFollow,
                    focusTarget = mapFocusTarget,
                    onFocusConsumed = { mapFocusTarget = null },
                    onMapLongPress = { point -> pendingZonePoint = point }
                )

                // Map overlay controls
                Row(
                    modifier = Modifier
                        .align(Alignment.TopStart)
                        .padding(10.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    FilterChip(
                        selected = !useGsiMap,
                        onClick = { useGsiMap = false },
                        label = { Text("OSM") }
                    )
                    FilterChip(
                        selected = useGsiMap,
                        onClick = { useGsiMap = true },
                        label = { Text("地理院地図") }
                    )
                }

                Surface(
                    shape = RoundedCornerShape(999.dp),
                    color = NeutralInk.copy(alpha = 0.82f),
                    modifier = Modifier
                        .align(Alignment.BottomCenter)
                        .padding(bottom = 10.dp)
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.AddLocationAlt,
                            contentDescription = null,
                            tint = Color.White,
                            modifier = Modifier.size(16.dp)
                        )
                        Text(
                            text = "地図を長押しで円形エリアを追加",
                            color = Color.White,
                            style = MaterialTheme.typography.labelSmall
                        )
                    }
                }
            }

            HorizontalDivider(color = NeutralBorder)

            // Bottom Half: Telemetry, Remote Controls, and Zone List
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
                    .background(NeutralBg)
            ) {
                // Telemetry + Remote action bar
                Surface(color = NeutralSurface) {
                    Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            MiniMetric(
                                label = "GPS衛星",
                                value = if (state.device.fix) "${state.device.sats}基 (OK)" else "探索(${state.device.sats})"
                            )
                            MiniMetric(
                                label = "最寄り距離",
                                value = state.device.nearestDistanceM?.let {
                                    String.format(Locale.US, "%.1fm", it)
                                } ?: "--"
                            )
                            MiniMetric(
                                label = "電源 / モード",
                                value = buildString {
                                    append(state.device.battery?.let { "$it%" } ?: "--")
                                    if (state.device.powerSave) append(" 省電")
                                }
                            )
                            MiniMetric(
                                label = "速度",
                                value = String.format(Locale.US, "%.1fkm/h", state.device.speedKmh)
                            )
                        }

                        Spacer(modifier = Modifier.height(8.dp))

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            Button(
                                onClick = { scope.launch { repository.triggerBuzzerTest() } },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(10.dp),
                                contentPadding = PaddingValues(vertical = 8.dp),
                                colors = ButtonDefaults.buttonColors(containerColor = AccentBlue)
                            ) {
                                Icon(
                                    imageVector = Icons.AutoMirrored.Rounded.VolumeUp,
                                    contentDescription = null,
                                    modifier = Modifier.size(16.dp)
                                )
                                Spacer(modifier = Modifier.width(6.dp))
                                Text("ブザー鳴動", style = MaterialTheme.typography.labelMedium)
                            }

                            OutlinedButton(
                                onClick = { scope.launch { repository.toggleMute() } },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(10.dp),
                                contentPadding = PaddingValues(vertical = 8.dp),
                                border = BorderStroke(1.dp, NeutralBorder)
                            ) {
                                Icon(
                                    imageVector = Icons.AutoMirrored.Rounded.VolumeOff,
                                    contentDescription = null,
                                    tint = NeutralInk,
                                    modifier = Modifier.size(16.dp)
                                )
                                Spacer(modifier = Modifier.width(4.dp))
                                Text(
                                    text = if (state.device.muted) "ミュート中" else "ミュートOFF",
                                    color = NeutralInk,
                                    style = MaterialTheme.typography.labelMedium
                                )
                            }

                            OutlinedButton(
                                onClick = {
                                    val lat = state.device.lat
                                    val lon = state.device.lon
                                    if (lat != null && lon != null) {
                                        mapFocusTarget = GeoPoint(lat, lon)
                                    }
                                },
                                shape = RoundedCornerShape(10.dp),
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp),
                                border = BorderStroke(1.dp, NeutralBorder)
                            ) {
                                Icon(
                                    imageVector = Icons.Rounded.MyLocation,
                                    contentDescription = "M5位置へ移動",
                                    tint = NeutralInk,
                                    modifier = Modifier.size(18.dp)
                                )
                            }
                        }
                    }
                }

                HorizontalDivider(color = NeutralBorder)

                LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    item(key = "zones_header") {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = "円形エリア (${state.zones.size}件)",
                                style = MaterialTheme.typography.titleSmall,
                                fontWeight = FontWeight.Bold
                            )
                            TextButton(
                                onClick = { scope.launch { repository.clearHistory() } },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp)
                            ) {
                                Text("軌跡クリア", style = MaterialTheme.typography.labelSmall)
                            }
                        }
                    }

                    if (state.zones.isEmpty()) {
                        item(key = "empty_zones") {
                            Text(
                                text = "地図を長押しすると円形エリアを登録して M5StickC Plus2 へ即時同期できます。",
                                style = MaterialTheme.typography.bodySmall,
                                color = NeutralSubtle
                            )
                        }
                    } else {
                        items(items = state.zones, key = { it.id }) { zone ->
                            val isMatched = zone.id in state.device.matchedZoneIds
                            ZoneCard(
                                zone = zone,
                                isMatched = isMatched,
                                onFocus = { mapFocusTarget = GeoPoint(zone.lat, zone.lon) },
                                onToggle = { scope.launch { repository.toggleZone(zone) } },
                                onDelete = { scope.launch { repository.deleteZone(zone.id) } }
                            )
                        }
                    }
                }
            }
        }
    }

    if (showSettingsDialog) {
        ConnectionSettingsDialog(
            initialUrl = state.config.serverUrl,
            initialToken = state.config.apiToken,
            autoFollow = autoFollow,
            monitorRunning = state.isMonitorServiceRunning,
            onDismiss = { showSettingsDialog = false },
            onScanQr = { launchQrScanner() },
            onSave = { url, token, follow ->
                autoFollow = follow
                repository.updateConfigAndReconnect(url, token)
                showSettingsDialog = false
            },
            onToggleMonitor = onToggleMonitorService
        )
    }

    pendingZonePoint?.let { point ->
        AddZoneDialog(
            point = point,
            defaultName = "エリア ${state.zones.size + 1}",
            onDismiss = { pendingZonePoint = null },
            onConfirm = { name, radius, mode ->
                scope.launch {
                    repository.createZone(name, point.latitude, point.longitude, radius, mode)
                }
                pendingZonePoint = null
            }
        )
    }
}

@Composable
private fun GeoRingOsmMap(
    deviceLat: Double?,
    deviceLon: Double?,
    deviceInZone: Boolean,
    deviceLabel: String,
    zones: List<CircleZone>,
    matchedZoneIds: Set<Int>,
    history: List<com.georing.m5.data.TrackPoint>,
    useGsiMap: Boolean,
    autoFollow: Boolean,
    focusTarget: GeoPoint?,
    onFocusConsumed: () -> Unit,
    onMapLongPress: (GeoPoint) -> Unit
) {
    val context = LocalContext.current
    val mapView = remember {
        MapView(context).apply {
            setTileSource(TileSourceFactory.MAPNIK)
            setMultiTouchControls(true)
            controller.setZoom(17.0)
            controller.setCenter(GeoPoint(35.681236, 139.767125))
        }
    }

    var hasCenteredOnce by remember { mutableStateOf(false) }

    DisposableEffect(mapView) {
        mapView.onResume()
        onDispose {
            mapView.onPause()
            mapView.onDetach()
        }
    }

    AndroidView(
        factory = { mapView },
        modifier = Modifier.fillMaxSize(),
        update = { map ->
            val targetTile = if (useGsiMap) GsiStdTileSource else TileSourceFactory.MAPNIK
            if (map.tileProvider.tileSource.name() != targetTile.name()) {
                map.setTileSource(targetTile)
            }

            map.overlays.clear()

            // Long-press receiver for creating circular geofence
            map.overlays.add(
                MapEventsOverlay(
                    object : MapEventsReceiver {
                        override fun singleTapConfirmedHelper(p: GeoPoint?): Boolean = false
                        override fun longPressHelper(p: GeoPoint?): Boolean {
                            if (p != null) onMapLongPress(p)
                            return true
                        }
                    }
                )
            )

            // Draw circular geofences
            zones.forEach { z ->
                val matched = z.id in matchedZoneIds
                val isExit = z.mode == "exit"
                val strokeColor = when {
                    !z.enabled -> AndroidColor.GRAY
                    matched -> AndroidColor.rgb(220, 38, 38)
                    isExit -> AndroidColor.rgb(22, 163, 74)
                    else -> AndroidColor.rgb(37, 99, 235)
                }
                val fillColor = when {
                    !z.enabled -> AndroidColor.argb(20, 156, 163, 175)
                    matched -> AndroidColor.argb(72, 220, 38, 38)
                    isExit -> AndroidColor.argb(38, 22, 163, 74)
                    else -> AndroidColor.argb(40, 37, 99, 235)
                }
                val modePrefix = if (isExit) "[離脱] " else "[侵入] "
                val polygon = Polygon(map).apply {
                    points = Polygon.pointsAsCircle(GeoPoint(z.lat, z.lon), z.radiusM)
                    title = "$modePrefix${z.name} (${z.radiusM.roundToInt()}m)"
                    outlinePaint.color = strokeColor
                    outlinePaint.strokeWidth = if (matched) 6f else 4f
                    fillPaint.color = fillColor
                }
                map.overlays.add(polygon)
            }

            // Draw GPS track polyline
            if (history.size >= 2) {
                val line = Polyline(map).apply {
                    setPoints(history.map { GeoPoint(it.lat, it.lon) })
                    outlinePaint.color = AndroidColor.rgb(37, 99, 235)
                    outlinePaint.strokeWidth = 7f
                }
                map.overlays.add(line)
            }

            // Draw M5 device marker
            if (deviceLat != null && deviceLon != null) {
                val pt = GeoPoint(deviceLat, deviceLon)
                val marker = Marker(map).apply {
                    position = pt
                    setAnchor(Marker.ANCHOR_CENTER, Marker.ANCHOR_BOTTOM)
                    title = if (deviceInZone) "$deviceLabel (侵入中!)" else deviceLabel
                }
                map.overlays.add(marker)

                if (autoFollow || !hasCenteredOnce) {
                    map.controller.animateTo(pt)
                    hasCenteredOnce = true
                }
            }

            if (focusTarget != null) {
                map.controller.animateTo(focusTarget)
                map.controller.setZoom(18.0)
                onFocusConsumed()
            }

            map.invalidate()
        }
    )
}

@Composable
private fun MiniMetric(label: String, value: String) {
    Column(horizontalAlignment = Alignment.Start) {
        Text(text = label, style = MaterialTheme.typography.labelSmall, color = NeutralSubtle)
        Text(
            text = value,
            style = MaterialTheme.typography.labelLarge,
            fontWeight = FontWeight.Bold,
            color = NeutralInk
        )
    }
}

@Composable
private fun ZoneCard(
    zone: CircleZone,
    isMatched: Boolean,
    onFocus: () -> Unit,
    onToggle: () -> Unit,
    onDelete: () -> Unit
) {
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = if (isMatched) AlertRedSoft else NeutralSurface,
        border = BorderStroke(1.dp, if (isMatched) AlertRed else NeutralBorder),
        modifier = Modifier.fillMaxWidth(),
        onClick = onFocus
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                val modeTag = if (zone.mode == "exit") "[離脱]" else "[侵入]"
                Text(
                    text = "$modeTag ${zone.name}  (半径 ${zone.radiusM.roundToInt()}m)",
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Text(
                    text = String.format(Locale.US, "%.6f, %.6f", zone.lat, zone.lon),
                    style = MaterialTheme.typography.labelSmall,
                    color = NeutralSubtle
                )
            }
            Switch(checked = zone.enabled, onCheckedChange = { onToggle() })
            IconButton(onClick = onDelete) {
                Icon(
                    imageVector = Icons.Rounded.DeleteOutline,
                    contentDescription = "削除",
                    tint = AlertRed
                )
            }
        }
    }
}

@Composable
private fun AddZoneDialog(
    point: GeoPoint,
    defaultName: String,
    onDismiss: () -> Unit,
    onConfirm: (String, Double, String) -> Unit
) {
    var name by remember { mutableStateOf(defaultName) }
    var radius by remember { mutableFloatStateOf(20f) }
    var mode by remember { mutableStateOf("enter") }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = NeutralSurface,
        title = { Text("円形エリアを追加") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = String.format(Locale.US, "中心: %.6f, %.6f", point.latitude, point.longitude),
                    style = MaterialTheme.typography.labelMedium,
                    color = NeutralSubtle
                )
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text("エリア名") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(
                        text = "アラート条件",
                        style = MaterialTheme.typography.labelMedium,
                        color = NeutralInk
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(
                            selected = mode == "enter",
                            onClick = { mode = "enter" },
                            label = { Text("侵入で鳴る") }
                        )
                        FilterChip(
                            selected = mode == "exit",
                            onClick = { mode = "exit" },
                            label = { Text("離脱で鳴る") }
                        )
                    }
                }
                Column {
                    Text(
                        text = "半径: ${radius.roundToInt()} m",
                        fontWeight = FontWeight.Bold,
                        color = AccentBlue
                    )
                    Slider(
                        value = radius,
                        onValueChange = { radius = it },
                        valueRange = 5f..500f
                    )
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onConfirm(name.trim().ifBlank { defaultName }, radius.toDouble(), mode) },
                colors = ButtonDefaults.buttonColors(containerColor = AccentBlue)
            ) {
                Text("登録してM5へ同期")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("キャンセル")
            }
        }
    )
}

@Composable
private fun ConnectionSettingsDialog(
    initialUrl: String,
    initialToken: String,
    autoFollow: Boolean,
    monitorRunning: Boolean,
    onDismiss: () -> Unit,
    onScanQr: () -> Unit,
    onSave: (String, String, Boolean) -> Unit,
    onToggleMonitor: (Boolean) -> Unit
) {
    var url by remember { mutableStateOf(initialUrl) }
    var token by remember { mutableStateOf(initialToken) }
    var follow by remember { mutableStateOf(autoFollow) }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = NeutralSurface,
        title = { Text("サーバー接続設定") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(
                    onClick = onScanQr,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = NeutralInk)
                ) {
                    Icon(
                        imageVector = Icons.Rounded.QrCodeScanner,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("QRコードで自動入力")
                }
                OutlinedTextField(
                    value = url,
                    onValueChange = { url = it },
                    label = { Text("サーバーURL") },
                    placeholder = { Text("https://xxxx.trycloudflare.com") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = token,
                    onValueChange = { token = it },
                    label = { Text("APIトークン（遠隔公開時のみ）") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("M5位置へ自動追従", style = MaterialTheme.typography.bodyMedium)
                    Switch(checked = follow, onCheckedChange = { follow = it })
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text("バックグラウンド通知監視", style = MaterialTheme.typography.bodyMedium)
                    Switch(checked = monitorRunning, onCheckedChange = onToggleMonitor)
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onSave(url, token, follow) },
                colors = ButtonDefaults.buttonColors(containerColor = AccentBlue)
            ) {
                Text("保存して接続")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("閉じる")
            }
        }
    )
}
