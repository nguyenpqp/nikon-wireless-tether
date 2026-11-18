package app.nikontether

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.net.Inet4Address
import java.net.NetworkInterface

data class LocalAddress(val address: String, val interfaceName: String, val network: Int)

fun localAddresses(context: Context): List<LocalAddress> {
    val kinds = networkKinds(context)
    return NetworkInterface.getNetworkInterfaces().toList()
        .filter { it.isUp && !it.isLoopback }
        .flatMap { iface ->
            iface.inetAddresses.toList().filterIsInstance<Inet4Address>().map {
                LocalAddress(it.hostAddress!!, iface.name, kinds[iface.name] ?: unjoinedKind(iface.name))
            }
        }
}

/** A hotspot belongs to no network the phone joined; its interface names vary by maker (ap0, swlan0, wlan1). */
private fun unjoinedKind(name: String) =
    if (HOTSPOT_PREFIXES.any { name.startsWith(it) }) R.string.network_hotspot else R.string.network_other

private val HOTSPOT_PREFIXES = listOf("ap", "swlan", "softap", "wlan")

/** Interfaces of networks the phone joined, by transport. */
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
