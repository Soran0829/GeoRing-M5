package com.georing.m5.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.georing.m5.GeoRingApplication
import com.georing.m5.MainActivity
import com.georing.m5.R
import com.georing.m5.data.SosAlertEvent
import com.georing.m5.data.ZoneAlertEvent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class GeoRingMonitorService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    override fun onCreate() {
        super.onCreate()
        createNotificationChannels()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }

        val app = application as GeoRingApplication
        app.repository.setMonitorServiceRunning(true)
        app.repository.connect()

        startForeground(FOREGROUND_NOTIF_ID, buildOngoingNotification("M5StickC Plus2 をリアルタイム監視中"))

        scope.launch {
            app.repository.alerts.collect { alert ->
                postZoneAlertNotification(alert)
            }
        }

        scope.launch {
            app.repository.sosAlerts.collect { sos ->
                if (sos.active) {
                    postSosAlertNotification(sos)
                }
            }
        }

        return START_STICKY
    }

    override fun onDestroy() {
        val app = application as GeoRingApplication
        app.repository.setMonitorServiceRunning(false)
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun buildOngoingNotification(text: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, CHANNEL_MONITOR_ID)
            .setSmallIcon(R.drawable.ic_launcher)
            .setContentTitle("GeoRing-M5 監視中")
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(openIntent)
            .build()
    }

    private fun postZoneAlertNotification(alert: ZoneAlertEvent) {
        val distText = alert.distanceM?.let { String.format("%.1fm", it) } ?: ""
        val (title, body) = when (alert.event) {
            "exit_breach" -> "【警告】安全圏から離脱！" to "${alert.deviceId} が「${alert.zoneName}」の外へ出ました ($distText)"
            "cleared" -> "エリア警告解除" to "${alert.deviceId} の「${alert.zoneName}」警告が解除されました"
            else -> "【警告】エリア侵入を検知！" to "${alert.deviceId} が「${alert.zoneName}」に入りました ($distText)"
        }

        val openIntent = PendingIntent.getActivity(
            this,
            1,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notif = NotificationCompat.Builder(this, CHANNEL_ALERT_ID)
            .setSmallIcon(R.drawable.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setContentIntent(openIntent)
            .build()

        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify((alert.timestamp % 100000).toInt() + 100, notif)
    }

    private fun postSosAlertNotification(sos: SosAlertEvent) {
        val peakStr = if (sos.peakG > 0.0) String.format(" (最大 %.1fG)", sos.peakG) else ""
        val openIntent = PendingIntent.getActivity(
            this,
            2,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notif = NotificationCompat.Builder(this, CHANNEL_ALERT_ID)
            .setSmallIcon(R.drawable.ic_launcher)
            .setContentTitle("【緊急SOS】転倒・強い衝撃を検知！")
            .setContentText("${sos.deviceId} で転倒/衝撃が発生しました$peakStr。アプリで位置を確認してください。")
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setAutoCancel(true)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setContentIntent(openIntent)
            .build()

        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(9999, notif)
    }

    private fun createNotificationChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

            val monitorChannel = NotificationChannel(
                CHANNEL_MONITOR_ID,
                "リアルタイム監視",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "M5StickC Plus2 の位置監視をバックグラウンドで維持します"
            }

            val alertChannel = NotificationChannel(
                CHANNEL_ALERT_ID,
                "エリア侵入アラート",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "円形ジオフェンスへの侵入・退出時に音とバイブで通知します"
                enableVibration(true)
            }

            nm.createNotificationChannel(monitorChannel)
            nm.createNotificationChannel(alertChannel)
        }
    }

    companion object {
        private const val CHANNEL_MONITOR_ID = "georing_monitor"
        private const val CHANNEL_ALERT_ID = "georing_alert"
        private const val FOREGROUND_NOTIF_ID = 1001
        const val ACTION_STOP = "com.georing.m5.STOP_MONITOR"

        fun start(context: Context) {
            val intent = Intent(context, GeoRingMonitorService::class.java)
            ContextCompat.startForegroundService(context, intent)
        }

        fun stop(context: Context) {
            val intent = Intent(context, GeoRingMonitorService::class.java).apply {
                action = ACTION_STOP
            }
            context.startService(intent)
        }
    }
}
