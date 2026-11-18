package app.nikontether

import android.content.Context
import app.nikontether.ftp.FtpConfig
import java.security.SecureRandom

object Settings {
    const val PORT = 2121
    const val USER = "nikon"
    val PASSIVE_PORTS = 60000..60100

    /** Generated on first use and kept, so the profile saved in the camera keeps working. */
    @Synchronized
    fun password(context: Context): String {
        val prefs = context.getSharedPreferences("settings", Context.MODE_PRIVATE)
        prefs.getString("password", null)?.let { return it }
        val password = "%08d".format(SecureRandom().nextInt(100_000_000))
        prefs.edit().putString("password", password).commit()
        return password
    }

    fun ftpConfig(context: Context) = FtpConfig(PORT, USER, password(context), PASSIVE_PORTS)
}
