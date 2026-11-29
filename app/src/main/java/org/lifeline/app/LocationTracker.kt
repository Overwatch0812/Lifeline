package org.lifeline.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Looper
import androidx.core.content.ContextCompat
import androidx.core.location.LocationManagerCompat
import kotlinx.coroutines.flow.MutableStateFlow

/** The phone's position: what goes into reports and heartbeats. */
data class Fix(val lat: Double, val lon: Double, val accuracyM: Int, val timeMs: Long) {
    fun ageS(now: Long = System.currentTimeMillis()): Long = ((now - timeMs) / 1000).coerceAtLeast(0)
}

/**
 * Real location from the phone's own receivers, through Android's LocationManager (no Google
 * services, no internet needed). GPS works fully offline; the network/fused providers add a quicker
 * rough fix where Wi-Fi or cell data allow. The best recent fix wins.
 */
class LocationTracker(private val context: Context, private val onMoved: (Fix) -> Unit = {}) {

    enum class State { NO_PERMISSION, LOCATION_OFF, SEARCHING, OK }

    companion object {
        val fix = MutableStateFlow<Fix?>(null)
        val state = MutableStateFlow(State.SEARCHING)
        private const val UPDATE_MS = 5_000L
        private const val STALE_MS = 2 * 60_000L     // an older fix loses to any newer one
        private const val MOVED_M = 25f              // tell the mesh early when the phone moved this far
    }

    private val lm = context.getSystemService(LocationManager::class.java)
    private var listening = false
    private var lastAnnounced: Fix? = null

    private val listener = LocationListener { loc -> offer(loc) }

    fun hasPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    /** Safe to call often (screen resumed, permission just granted, location switched on). */
    @SuppressLint("MissingPermission")
    fun start() {
        if (!hasPermission()) { state.value = State.NO_PERMISSION; return }
        if (!LocationManagerCompat.isLocationEnabled(lm)) { state.value = State.LOCATION_OFF; stopListening(); return }
        if (state.value != State.OK) state.value = State.SEARCHING
        if (listening) return
        val providers = buildList {
            add(LocationManager.GPS_PROVIDER)
            add(LocationManager.NETWORK_PROVIDER)
            if (Build.VERSION.SDK_INT >= 31) add(LocationManager.FUSED_PROVIDER)
        }.filter { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) }
        for (p in providers) {
            runCatching { lm.getLastKnownLocation(p) }.getOrNull()?.let { offer(it) }
            runCatching { lm.requestLocationUpdates(p, UPDATE_MS, 0f, listener, Looper.getMainLooper()) }
        }
        listening = providers.isNotEmpty()
    }

    fun stop() = stopListening()

    private fun stopListening() {
        if (listening) runCatching { lm.removeUpdates(listener) }
        listening = false
    }

    private fun offer(loc: Location) {
        val new = Fix(loc.latitude, loc.longitude, loc.accuracy.toInt().coerceAtLeast(1), loc.time)
        val cur = fix.value
        val better = cur == null ||
            new.timeMs - cur.timeMs > STALE_MS ||                         // much newer
            (new.timeMs >= cur.timeMs && new.accuracyM <= cur.accuracyM * 2) ||   // newer and not much worse
            new.accuracyM < cur.accuracyM                                  // more precise
        if (!better) return
        fix.value = new
        state.value = State.OK
        val last = lastAnnounced
        if (last == null || distanceM(last, new) >= MOVED_M) { lastAnnounced = new; onMoved(new) }
    }

    private fun distanceM(a: Fix, b: Fix): Float {
        val out = FloatArray(1)
        Location.distanceBetween(a.lat, a.lon, b.lat, b.lon, out)
        return out[0]
    }
}
