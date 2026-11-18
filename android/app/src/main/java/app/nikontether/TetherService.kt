package app.nikontether

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import app.nikontether.ftp.FtpServer
import app.nikontether.ftp.Outcome
import app.nikontether.ftp.Upload
import app.nikontether.save.MediaStoreAlbum
import app.nikontether.save.SavePipeline
import app.nikontether.save.UploadResult
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.flow.updateAndGet
import java.io.File
import java.io.IOException

class TetherService : Service() {
    private var server: FtpServer? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
        } else if (server == null) {
            startServer()
        }
        return START_NOT_STICKY
    }

    private fun startServer() {
        TetherState.current.value = TetherState.Running()
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.channel_name), NotificationManager.IMPORTANCE_LOW),
        )
        // connectedDevice, not dataSync: dataSync stops after 6 hours a day on Android 15+, too short for a shoot.
        ServiceCompat.startForeground(
            this, NOTIFICATION_ID, notification(TetherState.Running()),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
        )
        val incoming = File(noBackupFilesDir, "incoming").apply {
            deleteRecursively()
            mkdirs()
        }
        val pipeline = SavePipeline(MediaStoreAlbum(contentResolver))
        val ftp = FtpServer(Settings.ftpConfig(this), incoming, { onUpload(pipeline, it) }, { Log.i(TAG, it) })
        try {
            ftp.start()
        } catch (e: IOException) {
            Log.e(TAG, "cannot listen on ${Settings.PORT}", e)
            TetherState.current.value = TetherState.Failed(getString(R.string.error_port, Settings.PORT, e.message))
            stopSelf()
            return
        }
        server = ftp
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "NikonTether:ftp").apply { acquire() }
        // From API 34 this mode becomes a low-latency lock that only works with the screen on, so it would do nothing.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            @Suppress("DEPRECATION")
            wifiLock = getSystemService(WifiManager::class.java)
                .createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "NikonTether:ftp").apply { acquire() }
        }
    }

    private fun onUpload(pipeline: SavePipeline, upload: Upload): Outcome {
        val result = pipeline.save(upload)
        when (result) {
            is UploadResult.Saved -> Log.i(TAG, "saved ${upload.name} as ${result.name} (${result.uri})")
            is UploadResult.Failed -> Log.e(TAG, "could not save ${upload.name}", result.error)
            else -> Log.w(TAG, "discarded ${upload.name}: $result")
        }
        if (result is UploadResult.Saved) {
            val state = TetherState.current.updateAndGet {
                if (it is TetherState.Running) it.copy(received = it.received + 1, last = result.name) else it
            }
            if (state is TetherState.Running) {
                getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification(state))
            }
        }
        return when (result) {
            is UploadResult.Saved -> Outcome.KEPT
            is UploadResult.NotJpeg -> Outcome.IGNORED
            is UploadResult.Truncated, is UploadResult.Failed -> Outcome.RETRY
        }
    }

    override fun onDestroy() {
        server?.stop()
        wakeLock?.release()
        wifiLock?.release()
        TetherState.current.update { if (it is TetherState.Failed) it else TetherState.Stopped }
    }

    private fun notification(state: TetherState.Running): Notification {
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val stop = PendingIntent.getService(
            this, 0, Intent(this, TetherService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.notification_title, Settings.PORT))
            .setContentText(getString(R.string.received_count, state.received))
            .setContentIntent(open)
            .addAction(0, getString(R.string.stop), stop)
            .setOngoing(true)
            .build()
    }

    companion object {
        private const val TAG = "NikonTether"
        private const val CHANNEL = "tether"
        private const val NOTIFICATION_ID = 1
        private const val ACTION_STOP = "app.nikontether.STOP"

        fun start(context: Context) =
            ContextCompat.startForegroundService(context, Intent(context, TetherService::class.java))

        fun stop(context: Context) = context.stopService(Intent(context, TetherService::class.java))
    }
}
