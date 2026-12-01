package org.lifeline.app

import android.Manifest
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.net.Uri
import android.provider.Settings
import androidx.core.location.LocationManagerCompat
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import org.lifeline.app.ui.LifeLineApp

/**
 * Starts the mesh (permissions, Bluetooth, Location, battery exemption) and shows the UI
 * ([LifeLineApp]: Home + Settings, in org.lifeline.app.ui).
 */
class MainActivity : ComponentActivity() {

    private val askPermissions =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            if (requiredPermissions().all(::isGranted)) startMesh()
            else Toast.makeText(
                this,
                "Allow ALL permissions (Nearby devices, Location). Settings → Apps → Lifeline → Permissions",
                Toast.LENGTH_LONG
            ).show()
        }

    /** System dialog "LifeLine wants to turn on Bluetooth" – one tap on Allow. */
    private val enableBluetooth =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
            if (r.resultCode != RESULT_OK) Toast.makeText(
                this, "Bluetooth is still off – the mesh cannot work without it", Toast.LENGTH_LONG
            ).show()
        }
    private var btAskedAt = 0L

    /**
     * Show the one-tap Bluetooth prompt. Apps may not switch it on silently (Android 13+).
     * [force] = the user asked (button / notification); otherwise at most once a minute, so a
     * "Deny" does not bring the dialog straight back on the next onResume.
     */
    private fun askForBluetooth(force: Boolean) {
        val bt = getSystemService(BluetoothManager::class.java)?.adapter ?: return
        if (bt.isEnabled) return
        val now = System.currentTimeMillis()
        if (!force && now - btAskedAt < 60_000) return
        btAskedAt = now
        val canAsk = Build.VERSION.SDK_INT < 31 || isGranted(Manifest.permission.BLUETOOTH_CONNECT)
        val ok = canAsk && runCatching {
            enableBluetooth.launch(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE))
        }.isSuccess
        if (!ok) {
            Toast.makeText(this, "Turn ON Bluetooth – the mesh needs it", Toast.LENGTH_LONG).show()
            startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS))
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.getBooleanExtra(MeshService.EXTRA_ENABLE_BT, false)) askForBluetooth(force = true)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent.getBooleanExtra(MeshService.EXTRA_ENABLE_BT, false)) btAskedAt = 0L
        val prefs = Prefs(this)
        enableEdgeToEdge()
        setContent { LifeLineApp(prefs, onConnect = ::connectToMesh) }
        val missing = (requiredPermissions() + optionalPermissions()).filterNot(::isGranted)
        if (missing.isEmpty()) startMesh() else askPermissions.launch(missing.toTypedArray())
    }

    override fun onResume() {
        super.onResume()
        checkRadios()
        MeshService.instance?.mesh?.restartIfIdle()
        MeshService.instance?.refreshLocation()   // location may have been switched on meanwhile
    }

    /**
     * Nearby silently finds NOTHING when Location services are off (Android 10–12 scan via
     * BLE / Wi-Fi, which the OS ties to the location switch) or when Bluetooth is off.
     * Permissions alone are not enough, so check the switches and send the user to turn them on.
     */
    private fun checkRadios(force: Boolean = false) {
        val lm = getSystemService(LocationManager::class.java)
        if (lm != null && !LocationManagerCompat.isLocationEnabled(lm)) {
            Toast.makeText(this, "Turn ON Location – phones cannot find each other without it", Toast.LENGTH_LONG).show()
            startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
            return
        }
        askForBluetooth(force)
    }

    /** Nearby Connections refuses to advertise/discover without these. */
    private fun requiredPermissions(): List<String> = buildList {
        if (Build.VERSION.SDK_INT >= 31) {
            add(Manifest.permission.BLUETOOTH_SCAN)
            add(Manifest.permission.BLUETOOTH_ADVERTISE)
            add(Manifest.permission.BLUETOOTH_CONNECT)
        }
        // Nearby still checks location on Android 12+ (error 8034 MISSING_PERMISSION_ACCESS_COARSE_LOCATION).
        add(Manifest.permission.ACCESS_FINE_LOCATION)
        add(Manifest.permission.ACCESS_COARSE_LOCATION)
        if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.NEARBY_WIFI_DEVICES)
        // Android 17 (API 37): Nearby aborts with 8: INTERNAL_ERROR without this one.
        if (Build.VERSION.SDK_INT >= 37) add("android.permission.ACCESS_LOCAL_NETWORK")
    }

    /** Nice to have: precise location for reports, notifications for the foreground service. */
    private fun optionalPermissions(): List<String> = buildList {
        add(Manifest.permission.ACCESS_FINE_LOCATION)
        add(Manifest.permission.ACCESS_COARSE_LOCATION)
        if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
    }.distinct()

    private fun isGranted(p: String) =
        ContextCompat.checkSelfPermission(this, p) == PackageManager.PERMISSION_GRANTED

    /** "Connect to mesh" button: check permissions + radios, then (re)join right away. */
    private fun connectToMesh() {
        val missing = requiredPermissions().filterNot(::isGranted)
        if (missing.isNotEmpty()) { askPermissions.launch(missing.toTypedArray()); return }
        checkRadios(force = true)
        val svc = MeshService.instance
        if (svc == null) startMesh() else svc.reconnect()
    }

    private fun startMesh() {
        ContextCompat.startForegroundService(this, Intent(this, MeshService::class.java))
        askBatteryExemption()
    }

    /**
     * On battery with the screen off, Doze (and MIUI / Samsung battery savers) throttle the app
     * and Bluetooth scanning, so the mesh dies as soon as the phone is unplugged.
     * Ask once to be exempt ("Allow" in the system dialog).
     */
    private fun askBatteryExemption() {
        val pm = getSystemService(PowerManager::class.java) ?: return
        if (pm.isIgnoringBatteryOptimizations(packageName)) return
        runCatching {
            startActivity(
                Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
                    .setData(Uri.parse("package:$packageName"))
            )
        }.onFailure {
            runCatching { startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
        }
    }
}
