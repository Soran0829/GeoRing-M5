package com.georing.m5.data

data class ServerConfig(
    val serverUrl: String = "http://192.168.137.1:8000",
    val apiToken: String = ""
) {
    fun normalizedHttpBase(): String {
        var url = serverUrl.trim().trimEnd('/')
        if (url.isBlank()) return "http://192.168.137.1:8000"
        if (!url.startsWith("http://", ignoreCase = true) && !url.startsWith("https://", ignoreCase = true)) {
            url = "https://$url"
        }
        return url
    }

    fun buildWebSocketUrl(): String {
        val base = normalizedHttpBase()
        val wsBase = when {
            base.startsWith("https://", ignoreCase = true) -> "wss://" + base.substring(8)
            base.startsWith("http://", ignoreCase = true) -> "ws://" + base.substring(7)
            else -> "wss://$base"
        }
        return if (apiToken.isNotBlank()) {
            "$wsBase/ws/ui?token=${java.net.URLEncoder.encode(apiToken.trim(), "UTF-8")}"
        } else {
            "$wsBase/ws/ui"
        }
    }
}

enum class WsConnectionState {
    DISCONNECTED,
    CONNECTING,
    CONNECTED,
    AUTH_ERROR
}

data class CircleZone(
    val id: Int,
    val name: String,
    val lat: Double,
    val lon: Double,
    val radiusM: Double,
    val enabled: Boolean
)

data class TrackPoint(
    val lat: Double,
    val lon: Double,
    val inZone: Boolean,
    val recordedAt: Long
)

data class DeviceStatus(
    val connected: Boolean = false,
    val deviceId: String = "m5-plus2",
    val fix: Boolean = false,
    val lat: Double? = null,
    val lon: Double? = null,
    val sats: Int = 0,
    val hdop: Double = 99.9,
    val speedKmh: Double = 0.0,
    val battery: Int? = null,
    val uart: String? = null,
    val muted: Boolean = false,
    val inZone: Boolean = false,
    val nearestZoneName: String? = null,
    val nearestDistanceM: Double? = null,
    val matchedZoneIds: Set<Int> = emptySet(),
    val lastSeenAt: Long? = null,
    val simulated: Boolean = false
)

data class ZoneAlertEvent(
    val event: String, // "enter" | "exit"
    val deviceId: String,
    val zoneName: String,
    val distanceM: Double?,
    val timestamp: Long
)

data class GeoRingUiState(
    val config: ServerConfig = ServerConfig(),
    val wsState: WsConnectionState = WsConnectionState.DISCONNECTED,
    val device: DeviceStatus = DeviceStatus(),
    val zones: List<CircleZone> = emptyList(),
    val history: List<TrackPoint> = emptyList(),
    val isMonitorServiceRunning: Boolean = false,
    val statusMessage: String? = null
)
