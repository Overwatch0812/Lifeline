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
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TextButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat

/**
 * TEST SCREEN for the mesh: phone id, connected phones, gateway status, send a report, live log.
 * If your starter kit has its own MainActivity with the full UI, keep that one and copy only the
 * permission part (requiredPermissions + startMesh) from here.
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
        setContent {
            MaterialTheme {
                Surface(Modifier.fillMaxSize()) { MeshScreen(prefs, onConnect = ::connectToMesh) }
            }
        }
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

@Composable
private fun MeshScreen(prefs: Prefs, onConnect: () -> Unit) {
    val peers by MeshService.peers.collectAsState()
    val status by MeshService.status.collectAsState()
    val gateway by MeshService.gatewayStatus.collectAsState()
    val messages by MeshService.messages.collectAsState()
    val acked by MeshService.acked.collectAsState()
    val waitingCount by MeshService.pendingCount.collectAsState()
    var confirmDiscard by remember { mutableStateOf(false) }

    var text by remember { mutableStateOf("") }
    var gatewayOn by remember { mutableStateOf(prefs.gatewayMode) }
    var token by remember { mutableStateOf(prefs.gatewayToken) }
    var address by remember { mutableStateOf(prefs.laptopAddress) }
    var never by remember { mutableStateOf(prefs.neverConnectTo) }
    val fix by LocationTracker.fix.collectAsState()
    val locState by LocationTracker.state.collectAsState()

    Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Phone ${prefs.deviceId}", style = MaterialTheme.typography.headlineSmall)
        Text(
            "build ${BuildConfig.BUILD_TIME} · warning key " +
                (WarningAuth.fingerprint(BuildConfig.WARNING_PUBLIC_KEY) ?: "MISSING (warnings are rejected)"),
            style = MaterialTheme.typography.labelSmall
        )
        Text("connected phones: ${peers.size}  ${peers.joinToString()}")
        // The real position that goes into every report and onto the command-post map.
        Text(
            when (locState) {
                LocationTracker.State.NO_PERMISSION -> "📍 Location permission needed (reports go out without a position)"
                LocationTracker.State.LOCATION_OFF -> "📍 Location is OFF: turn it on (reports go out without a position)"
                else -> fix?.let { f ->
                    String.format(java.util.Locale.US, "📍 %.5f, %.5f  ±%d m · %s", f.lat, f.lon, f.accuracyM,
                        if (f.ageS() < 60) "now" else "${f.ageS() / 60} min ago")
                } ?: "📍 Finding your position… (outdoors GPS takes up to a minute)"
            },
            style = MaterialTheme.typography.bodySmall
        )
        Text(status, style = MaterialTheme.typography.bodySmall)
        if (peers.isEmpty()) {
            // Not connected to anybody: let the user force a fresh join right away.
            Button(
                onClick = onConnect,
                modifier = Modifier.fillMaxWidth()
            ) { Text("Connect to mesh") }
        }
        if (gateway.isNotEmpty()) {
            val waiting = if (waitingCount > 0) " – $waitingCount message${if (waitingCount == 1) "" else "s"} waiting" else ""
            Text(gateway + waiting, style = MaterialTheme.typography.titleMedium)
        }
        if (gatewayOn && waitingCount > 0) {
            OutlinedButton(onClick = { confirmDiscard = true }, modifier = Modifier.fillMaxWidth()) {
                Text("Discard waiting messages")
            }
        }
        if (confirmDiscard) {
            AlertDialog(
                onDismissRequest = { confirmDiscard = false },
                title = { Text("Discard $waitingCount waiting message${if (waitingCount == 1) "" else "s"}?") },
                text = {
                    Text("They have not reached the laptop yet. Once discarded they are gone for good. " +
                        "Keep them if they could be real reports: they are sent as soon as the laptop accepts this phone.")
                },
                confirmButton = {
                    TextButton(onClick = { MeshService.instance?.discardPending(); confirmDiscard = false }) {
                        Text("Discard")
                    }
                },
                dismissButton = { TextButton(onClick = { confirmDiscard = false }) { Text("Keep") } },
            )
        }

        OutlinedTextField(
            value = text, onValueChange = { text = it.take(Protocol.MAX_TEXT) },
            label = { Text("Message (any language)") }, modifier = Modifier.fillMaxWidth()
        )
        Button(
            onClick = {
                val svc = MeshService.instance
                if (svc != null && text.isNotBlank()) { svc.sendReport(text); text = "" }
            },
            modifier = Modifier.fillMaxWidth()
        ) { Text("Send") }

        HorizontalDivider()
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Gateway mode")
            Spacer(Modifier.width(8.dp))
            Switch(checked = gatewayOn, onCheckedChange = { gatewayOn = it; prefs.gatewayMode = it })
        }
        if (gatewayOn) {
            OutlinedTextField(
                value = token, onValueChange = { token = it; prefs.gatewayToken = it },
                label = { Text("Gateway token") }, singleLine = true, modifier = Modifier.fillMaxWidth()
            )
            OutlinedTextField(
                value = address, onValueChange = { address = it; prefs.laptopAddress = it },
                label = { Text("Laptop address") },
                supportingText = { Text("USB cable: ${GatewayClient.USB_ADDRESS}. Wi-Fi: the address the laptop shows, e.g. 192.168.137.1 (HTTPS, port 8443)") },
                singleLine = true, modifier = Modifier.fillMaxWidth()
            )
        }
        OutlinedTextField(
            value = never, onValueChange = { never = it; prefs.neverConnectTo = it },
            label = { Text("Debug: never connect to phone id (restart app)") },
            singleLine = true, modifier = Modifier.fillMaxWidth()
        )

        HorizontalDivider()
        Text("Messages", style = MaterialTheme.typography.titleSmall)
        LazyColumn(Modifier.fillMaxWidth().weight(1f)) {
            if (messages.isEmpty()) item { Text("no messages yet", style = MaterialTheme.typography.bodySmall) }
            items(messages) { m ->
                if (m.warningId == null) {
                    Text(m.text, style = MaterialTheme.typography.bodyLarge)
                } else {
                    Column(Modifier.padding(vertical = 4.dp)) {
                        Text(m.text, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.error)
                        if (m.warningId in acked) {
                            Text("✓ confirmed", style = MaterialTheme.typography.bodySmall)
                        } else {
                            Button(onClick = { MeshService.instance?.sendAck(m.warningId) }) { Text("I heard it") }
                        }
                    }
                }
            }
        }

    }
}
