package com.neuraldeck.chat.util

import android.content.Context
import android.location.Geocoder
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.os.CancellationSignal
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.Locale
import java.util.concurrent.Executors
import kotlin.coroutines.resume

/** The freshest fix the phone has, asking for a new one when the last is older than five minutes. Needs the location permission. */
@Suppress("MissingPermission")
suspend fun currentLocation(c: Context): Location? {
    val lm = c.getSystemService(Context.LOCATION_SERVICE) as LocationManager
    val providers = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER).filter { lm.allProviders.contains(it) }
    var loc = providers.mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }.maxByOrNull { it.time }
    val stale = loc == null || System.currentTimeMillis() - loc.time > 5 * 60_000
    if (stale && Build.VERSION.SDK_INT >= 30) {
        val fresh = withTimeoutOrNull(15_000) {
            suspendCancellableCoroutine<Location?> { cont ->
                val provider = providers.firstOrNull { lm.isProviderEnabled(it) && it != LocationManager.PASSIVE_PROVIDER }
                    ?: run { cont.resume(null); return@suspendCancellableCoroutine }
                val cs = CancellationSignal()
                cont.invokeOnCancellation { cs.cancel() }
                lm.getCurrentLocation(provider, cs, Executors.newSingleThreadExecutor()) { l -> if (cont.isActive) cont.resume(l) }
            }
        }
        if (fresh != null) loc = fresh
    }
    return loc
}

/** The postal address at the phone's position, one line per part, or null. */
suspend fun currentAddress(c: Context): String? {
    val l = currentLocation(c) ?: return null
    val addr = withContext(Dispatchers.IO) {
        runCatching {
            @Suppress("DEPRECATION")
            Geocoder(c, Locale.getDefault()).getFromLocation(l.latitude, l.longitude, 1)?.firstOrNull()
        }.getOrNull()
    } ?: return null
    val lines = (0..addr.maxAddressLineIndex).map { addr.getAddressLine(it) }.filter { it.isNotBlank() }
    return lines.joinToString("\n").ifBlank { listOfNotNull(addr.locality, addr.adminArea, addr.postalCode, addr.countryName).joinToString(", ") }.ifBlank { null }
}
