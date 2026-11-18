package app.nikontether

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import androidx.annotation.StringRes
import java.net.Inet4Address
import java.net.NetworkInterface

data class LocalAddress(val address: String, val interfaceName: String, @StringRes val network: Int)

fun localAddresses(context: Context): List<LocalAddress> {
    val kinds = networkKinds(context)
    return NetworkInterface.getNetworkInterfaces().toList()
        .filter { it.isUp && !it.isLoopback }
        .flatMap { iface ->
            iface.inetAddresses.toList().filterIsInstance<Inet4Address>().filterNot(::isClat).map {
                LocalAddress(it.hostAddress!!, iface.name, kinds[iface.name] ?: R.string.network_unjoined)
            }
        }
}

/** 192.0.0.0/29 is the phone's own IPv4 shim on IPv6-only mobile data; no camera can reach it. */
private fun isClat(address: Inet4Address): Boolean {
    val b = address.address
    return b[0] == 192.toByte() && b[1] == 0.toByte() && b[2] == 0.toByte() && b[3].toInt() and 0xF8 == 0
}

/**
 * Interfaces of networks the phone joined, by transport. The phone's own hotspot or tethering is not
 * a joined network, and its interface names vary by maker, so it has no entry here.
 */
@Suppress("DEPRECATION")
private fun networkKinds(context: Context): Map<String, Int> {
    val manager = context.getSystemService(ConnectivityManager::class.java)
    return manager.allNetworks.mapNotNull { network ->
        val name = manager.getLinkProperties(network)?.interfaceName ?: return@mapNotNull null
        val caps = manager.getNetworkCapabilities(network) ?: return@mapNotNull null
        name to when {
            // A VPN also reports the transport it runs over.
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> R.string.network_vpn
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> R.string.network_wifi
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> R.string.network_ethernet
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> R.string.network_cellular
            else -> R.string.network_other
        }
    }.toMap()
}
