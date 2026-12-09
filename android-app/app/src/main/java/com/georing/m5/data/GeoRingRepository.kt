package com.georing.m5.data

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class GeoRingRepository(context: Context) {

    private val configStore = ConfigStore(context.applicationContext)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val client = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    private val _state = MutableStateFlow(GeoRingUiState(config = configStore.load()))
    val state: StateFlow<GeoRingUiState> = _state.asStateFlow()

    private val _alerts = MutableSharedFlow<ZoneAlertEvent>(extraBufferCapacity = 16)
    val alerts: SharedFlow<ZoneAlertEvent> = _alerts.asSharedFlow()

    private val _sosAlerts = MutableSharedFlow<SosAlertEvent>(extraBufferCapacity = 8)
    val sosAlerts: SharedFlow<SosAlertEvent> = _sosAlerts.asSharedFlow()

    private var webSocket: WebSocket? = null
    private var reconnectJob: Job? = null
    private var shouldStayConnected: Boolean = false

    fun updateConfigAndReconnect(serverUrl: String, apiToken: String) {
        val newConfig = ServerConfig(serverUrl = serverUrl.trim(), apiToken = apiToken.trim())
        configStore.save(newConfig)
        _state.update { it.copy(config = newConfig, statusMessage = "接続先を更新しました") }
        disconnect()
        connect()
    }

    fun setMonitorServiceRunning(running: Boolean) {
        _state.update { it.copy(isMonitorServiceRunning = running) }
    }

    fun clearStatusMessage() {
        _state.update { it.copy(statusMessage = null) }
    }

    fun connect() {
        shouldStayConnected = true
        reconnectJob?.cancel()
        if (webSocket != null && _state.value.wsState == WsConnectionState.CONNECTED) {
            return
        }
        openWebSocketInternal()
    }

    fun disconnect() {
        shouldStayConnected = false
        reconnectJob?.cancel()
        webSocket?.close(1000, "Client closed")
        webSocket = null
        _state.update { it.copy(wsState = WsConnectionState.DISCONNECTED) }
    }

    private fun openWebSocketInternal() {
        webSocket?.cancel()
        webSocket = null

        val cfg = _state.value.config
        val wsUrl = try {
            cfg.buildWebSocketUrl()
        } catch (e: Exception) {
            _state.update {
                it.copy(
                    wsState = WsConnectionState.DISCONNECTED,
                    statusMessage = "URL形式が正しくありません"
                )
            }
            return
        }

        _state.update { it.copy(wsState = WsConnectionState.CONNECTING) }
        val request = Request.Builder().url(wsUrl).build()
        webSocket = client.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    _state.update { it.copy(wsState = WsConnectionState.CONNECTED) }
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    handleIncomingJson(text)
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(1000, null)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    this@GeoRingRepository.webSocket = null
                    if (code == 4401) {
                        _state.update {
                            it.copy(
                                wsState = WsConnectionState.AUTH_ERROR,
                                statusMessage = "APIトークンが一致しません（設定を確認してください）"
                            )
                        }
                        return
                    }
                    _state.update { it.copy(wsState = WsConnectionState.DISCONNECTED) }
                    scheduleReconnect()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    this@GeoRingRepository.webSocket = null
                    val isAuthErr = response?.code == 401 || response?.code == 403
                    _state.update {
                        it.copy(
                            wsState = if (isAuthErr) WsConnectionState.AUTH_ERROR else WsConnectionState.DISCONNECTED
                        )
                    }
                    if (!isAuthErr) {
                        scheduleReconnect()
                    }
                }
            }
        )
    }

    private fun scheduleReconnect() {
        if (!shouldStayConnected) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(3_000)
            if (shouldStayConnected && webSocket == null) {
                openWebSocketInternal()
            }
        }
    }

    private fun handleIncomingJson(raw: String) {
        val obj = try {
            JSONObject(raw)
        } catch (_: Exception) {
            return
        }

        when (obj.optString("type")) {
            "snapshot" -> {
                val device = parseDevice(obj.optJSONObject("device"))
                val zones = parseZones(obj.optJSONArray("zones"))
                val history = parseHistory(obj.optJSONArray("history"))
                _state.update {
                    it.copy(
                        device = device,
                        zones = zones,
                        history = history
                    )
                }
            }

            "zones" -> {
                val zones = parseZones(obj.optJSONArray("zones"))
                _state.update { it.copy(zones = zones) }
            }

            "device" -> {
                val device = parseDevice(obj.optJSONObject("device"))
                _state.update { it.copy(device = device) }
            }

            "position" -> {
                val device = parseDevice(obj.optJSONObject("device"))
                val pointObj = obj.optJSONObject("point")
                val newPoint = pointObj?.let { parseTrackPoint(it) }
                _state.update { current ->
                    val updatedHistory = if (newPoint != null) {
                        (current.history + newPoint).takeLast(500)
                    } else {
                        current.history
                    }
                    current.copy(device = device, history = updatedHistory)
                }
            }

            "zone_alert" -> {
                val alert = ZoneAlertEvent(
                    event = obj.optString("event", "enter"),
                    mode = obj.optString("mode", "enter"),
                    deviceId = obj.optString("device_id", "m5-plus2"),
                    zoneName = obj.optString("zone_name", "エリア"),
                    distanceM = if (obj.isNull("distance_m")) null else obj.optDouble("distance_m"),
                    timestamp = obj.optLong("timestamp", System.currentTimeMillis())
                )
                _alerts.tryEmit(alert)
            }

            "sos_alert" -> {
                val sos = SosAlertEvent(
                    active = obj.optBoolean("active", true),
                    deviceId = obj.optString("device_id", "m5-plus2"),
                    reason = obj.optString("reason", "fall"),
                    peakG = obj.optDouble("peak_g", 0.0),
                    timestamp = obj.optLong("timestamp", System.currentTimeMillis())
                )
                _sosAlerts.tryEmit(sos)
            }

            "history_cleared" -> {
                _state.update { it.copy(history = emptyList()) }
            }
        }
    }

    suspend fun createZone(
        name: String,
        lat: Double,
        lon: Double,
        radiusM: Double,
        mode: String = "enter"
    ): Result<Unit> =
        postJson(
            path = "/api/zones",
            body = JSONObject().apply {
                put("name", name)
                put("lat", lat)
                put("lon", lon)
                put("radius_m", radiusM)
                put("enabled", true)
                put("mode", mode)
            },
            successMsg = "「$name」(${if (mode == "exit") "離脱" else "侵入"}) を登録しM5へ同期しました"
        )

    suspend fun clearSos(): Result<Unit> =
        postJson(
            path = "/api/sos/clear",
            body = JSONObject(),
            successMsg = "SOSアラートを解除しました"
        )

    suspend fun toggleZone(zone: CircleZone): Result<Unit> =
        sendJson(
            method = "PUT",
            path = "/api/zones/${zone.id}",
            body = JSONObject().apply { put("enabled", !zone.enabled) },
            successMsg = null
        )

    suspend fun deleteZone(zoneId: Int): Result<Unit> =
        sendJson(
            method = "DELETE",
            path = "/api/zones/$zoneId",
            body = null,
            successMsg = "エリアを削除しました"
        )

    suspend fun triggerBuzzerTest(): Result<Unit> =
        postJson(
            path = "/api/buzzer/test",
            body = JSONObject().apply {
                put("freq", 4000)
                put("duration_ms", 450)
            },
            successMsg = "M5へブザーテストを送信しました"
        )

    suspend fun toggleMute(): Result<Unit> {
        val nextMuted = !_state.value.device.muted
        return postJson(
            path = "/api/buzzer/mute",
            body = JSONObject().apply { put("muted", nextMuted) },
            successMsg = if (nextMuted) "M5ブザーをミュートにしました" else "M5ブザーのミュートを解除しました"
        )
    }

    suspend fun clearHistory(): Result<Unit> =
        sendJson(
            method = "DELETE",
            path = "/api/history",
            body = null,
            successMsg = "GPS軌跡をクリアしました"
        )

    private suspend fun postJson(path: String, body: JSONObject, successMsg: String?): Result<Unit> =
        sendJson("POST", path, body, successMsg)

    private suspend fun sendJson(
        method: String,
        path: String,
        body: JSONObject?,
        successMsg: String?
    ): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val cfg = _state.value.config
            val url = cfg.normalizedHttpBase() + path
            val reqBody = body?.toString()?.toRequestBody("application/json; charset=utf-8".toMediaType())

            val builder = Request.Builder().url(url)
            if (cfg.apiToken.isNotBlank()) {
                builder.header("Authorization", "Bearer ${cfg.apiToken.trim()}")
            }
            when (method) {
                "POST" -> builder.post(reqBody ?: "".toRequestBody(null))
                "PUT" -> builder.put(reqBody ?: "".toRequestBody(null))
                "DELETE" -> builder.delete(reqBody)
                else -> builder.get()
            }

            client.newCall(builder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    val msg = if (resp.code == 401) "APIトークン認証エラー (401)" else "サーバーエラー (${resp.code})"
                    throw IllegalStateException(msg)
                }
            }
            if (successMsg != null) {
                _state.update { it.copy(statusMessage = successMsg) }
            }
        }.onFailure { err ->
            _state.update { it.copy(statusMessage = err.message ?: "通信エラー") }
        }
    }

    private fun parseDevice(obj: JSONObject?): DeviceStatus {
        if (obj == null) return DeviceStatus()
        val matched = mutableSetOf<Int>()
        val matchedArr = obj.optJSONArray("matched_zone_ids")
        if (matchedArr != null) {
            for (i in 0 until matchedArr.length()) {
                matched.add(matchedArr.optInt(i))
            }
        }
        return DeviceStatus(
            connected = obj.optBoolean("connected", false),
            deviceId = obj.optString("device_id", "m5-plus2"),
            fix = obj.optBoolean("fix", false),
            lat = if (obj.isNull("lat")) null else obj.optDouble("lat"),
            lon = if (obj.isNull("lon")) null else obj.optDouble("lon"),
            sats = obj.optInt("sats", 0),
            hdop = obj.optDouble("hdop", 99.9),
            speedKmh = obj.optDouble("speed_kmh", 0.0),
            battery = if (obj.isNull("battery")) null else obj.optInt("battery"),
            uart = if (obj.isNull("uart")) null else obj.optString("uart"),
            muted = obj.optBoolean("muted", false),
            powerSave = obj.optBoolean("power_save", false),
            sosActive = obj.optBoolean("sos_active", false),
            sosReason = if (obj.isNull("sos_reason")) null else obj.optString("sos_reason"),
            sosPeakG = if (obj.isNull("sos_peak_g")) null else obj.optDouble("sos_peak_g"),
            inZone = obj.optBoolean("in_zone", false),
            triggeredMode = if (obj.isNull("triggered_mode")) null else obj.optString("triggered_mode"),
            nearestZoneName = if (obj.isNull("nearest_zone_name")) null else obj.optString("nearest_zone_name"),
            nearestDistanceM = if (obj.isNull("nearest_distance_m")) null else obj.optDouble("nearest_distance_m"),
            matchedZoneIds = matched,
            lastSeenAt = if (obj.isNull("last_seen_at")) null else obj.optLong("last_seen_at"),
            simulated = obj.optBoolean("simulated", false)
        )
    }

    private fun parseZones(arr: JSONArray?): List<CircleZone> {
        if (arr == null) return emptyList()
        return List(arr.length()) { i ->
            val o = arr.getJSONObject(i)
            CircleZone(
                id = o.optInt("id"),
                name = o.optString("name", "エリア"),
                lat = o.optDouble("lat"),
                lon = o.optDouble("lon"),
                radiusM = o.optDouble("radius_m", 20.0),
                enabled = o.optBoolean("enabled", true),
                mode = o.optString("mode", "enter")
            )
        }
    }

    private fun parseHistory(arr: JSONArray?): List<TrackPoint> {
        if (arr == null) return emptyList()
        return List(arr.length()) { i -> parseTrackPoint(arr.getJSONObject(i)) }
    }

    private fun parseTrackPoint(o: JSONObject): TrackPoint = TrackPoint(
        lat = o.optDouble("lat"),
        lon = o.optDouble("lon"),
        inZone = o.optBoolean("in_zone", false),
        recordedAt = o.optLong("recorded_at", 0L)
    )
}
