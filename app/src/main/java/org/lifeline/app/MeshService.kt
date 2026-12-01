package org.lifeline.app

import android.Manifest
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.content.BroadcastReceiver
import android.content.IntentFilter
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import androidx.core.content.ContextCompat
import android.os.BatteryManager
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.flow.MutableStateFlow
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * Foreground service: keeps the mesh running with the screen off.
 * Also does the gateway job (contract 4) when "Gateway mode" is ON:
 *   - every new M / A / H message  -> POST /gateway/ingest
 *   - every 3 s GET /gateway/outbox -> signed W lines are sent into the mesh
 * And sends a heartbeat (H) every 60 s.
 */
/** One line in the Messages list. warningId != null -> show an "I heard it" button. */
data class UiMessage(val text: String, val warningId: String? = null)

class MeshService : Service(), MeshManager.Listener {

    companion object {
        @Volatile var instance: MeshService? = null

        // Read by the screen (Compose collects these).
        val peers = MutableStateFlow<List<String>>(emptyList())
        val logLines = MutableStateFlow<List<String>>(emptyList())
        val status = MutableStateFlow("starting…")
        val gatewayStatus = MutableStateFlow("")
        /** Reports and confirmations the gateway holds because the laptop has not taken them yet. */
        val pendingCount = MutableStateFlow(0)
        /** Reports (M) and warnings (W), newest first. */
        val messages = MutableStateFlow<List<UiMessage>>(emptyList())
        /** Warning ids this phone already confirmed with "I heard it". */
        val acked = MutableStateFlow<Set<String>>(emptySet())

        /** Hook for the warning player: called for every NEW message (W, A, …) on this phone. */
        @Volatile var onMessageHook: ((MeshMsg, String?) -> Unit)? = null

        private const val CHANNEL = "mesh"
        private const val WARN_CHANNEL = "warnings"
        private const val NOTIF_ID = 1
        private const val BT_NOTIF_ID = 2
        /** MainActivity extra: show the system "turn on Bluetooth" prompt right away. */
        const val EXTRA_ENABLE_BT = "enable_bt"
        private const val HEARTBEAT_S = 60L
        private const val OUTBOX_POLL_S = 3L
        private const val PENDING_MAX = 1000          // gateway queue cap; the oldest go first when full
    }

    lateinit var prefs: Prefs
        private set
    private lateinit var log: MeshLog
    lateinit var mesh: MeshManager
        private set
    private lateinit var gateway: GatewayClient
    private lateinit var location: LocationTracker
    @Volatile private var lastHeartbeatMs = 0L
    private val bg: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor()
    private var wakeLock: PowerManager.WakeLock? = null

    private val btReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1)) {
                BluetoothAdapter.STATE_OFF -> { mesh.radioOff("Bluetooth is OFF"); showBluetoothOff() }
                BluetoothAdapter.STATE_ON -> {
                    getSystemService(NotificationManager::class.java).cancel(BT_NOTIF_ID)
                    mesh.reconnect()
                }
            }
        }
    }

    /** "Connect to mesh" button on the screen. */
    fun reconnect() = mesh.reconnect()

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        startInForeground()

        log = MeshLog(this, prefs.deviceId)
        log.onLine = { line -> logLines.value = (listOf(line) + logLines.value).take(60) }
        loadMessages()   // the list shown before the app was closed

        mesh = MeshManager(this, prefs.deviceId, log, neverConnectTo = { prefs.neverConnectTo })
        mesh.listener = this
        // Only warnings signed by the command post are shown, notified and passed on.
        // Reports, confirmations and heartbeats must be signed by the phone that started them.
        PhoneAuth.init(this)
        mesh.accept = { m -> if (m.type == 'W') checkWarning(m) else checkPhone(m) }

        gateway = GatewayClient(address = { prefs.laptopAddress }, token = { prefs.gatewayToken })
        synchronized(pending) { pendingCount.value = pending.count { !it.startsWith("H|") } }   // saved from last run

        // Keep the CPU awake with the screen off, otherwise Doze stops the mesh on battery
        // (it works while plugged into a laptop because Doze never runs while charging).
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Lifeline:mesh")
            .apply { setReferenceCounted(false); acquire() }

        mesh.start()
        instance = this

        // Real position for reports and the dashboard map. Moved far: tell the mesh now, not in 60 s.
        location = LocationTracker(this) {
            if (System.currentTimeMillis() - lastHeartbeatMs > 15_000) bg.execute { sendHeartbeat() }
        }
        location.start()

        // Bluetooth switched off/on on THIS phone: pause cleanly, rejoin automatically.
        ContextCompat.registerReceiver(
            this, btReceiver, IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED),
            ContextCompat.RECEIVER_NOT_EXPORTED   // system broadcasts still arrive
        )
        if (getSystemService(BluetoothManager::class.java)?.adapter?.isEnabled == false) {
            mesh.radioOff("Bluetooth is OFF")
            showBluetoothOff()
        }

        bg.scheduleWithFixedDelay({ sendHeartbeat() }, 15, HEARTBEAT_S, TimeUnit.SECONDS)
        bg.scheduleWithFixedDelay({ pollOutbox() }, 2, OUTBOX_POLL_S, TimeUnit.SECONDS)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (::location.isInitialized) location.start()   // permission may have been granted since
        return START_STICKY
    }

    /** The screen came back (maybe location was switched on, or permission granted). */
    fun refreshLocation() = location.start()

    override fun onDestroy() {
        instance = null
        runCatching { unregisterReceiver(btReceiver) }
        bg.shutdownNow()
        location.stop()
        mesh.stop()
        wakeLock?.let { if (it.isHeld) it.release() }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    // ------------------------------------------------------------------ actions for the screen

    /** Sent with the phone's real position (empty if it has none yet; the text still goes out). */
    fun sendReport(text: String) {
        mesh.send(PhoneAuth.sign(Protocol.report(prefs.nextMessageId(), LocationTracker.fix.value, text)))
    }

    /** Call this when the person taps "I heard it". Once per warning. */
    fun sendAck(warningId: String) {
        if (warningId in acked.value) return
        acked.value = acked.value + warningId
        mesh.send(PhoneAuth.sign(Protocol.ack(prefs.nextMessageId(), warningId, prefs.deviceId)))
    }

    // ------------------------------------------------------------------ MeshManager.Listener

    override fun onMessage(msg: MeshMsg, fromName: String?) {
        onMessageHook?.invoke(msg, fromName)
        if (msg.type == 'M') {
            // M rest = time|lat,lon|text  (text never contains '|')
            val text = msg.body().split("|", limit = 3).getOrNull(2).orEmpty()
            val origin = msg.id.substringBefore('-')          // id = "<phoneId>-<n>"
            val line = if (fromName == null) "me: $text"
                       else if (origin == fromName) "$origin: $text"
                       else "$origin (via $fromName): $text"
            addMessage(UiMessage(line))
        }
        if (msg.type == 'W') {
            // W rest = issued|expires|speakAt|lat,lon,radius|hazard|action|severity|signature
            val f = msg.rest.split("|")
            val hazard = f.getOrNull(4).orEmpty()
            val action = f.getOrNull(5).orEmpty()
            val severity = f.getOrNull(6).orEmpty()
            val line = "⚠ WARNING [$severity] $hazard: $action" +
                (if (fromName != null) "  (via $fromName)" else "  (from laptop)")
            addMessage(UiMessage(line, warningId = msg.id))
            showWarningNotification(msg.id, "$hazard – $severity", action)
        }
        // Gateway: forward reports, confirmations and heartbeats to the laptop. Never send W back.
        // They wait in a saved queue until the laptop takes them, so nothing is lost while it is unreachable.
        if (prefs.gatewayMode && msg.type in setOf('M', 'A', 'H')) {
            queueForLaptop(msg)
            bg.execute { flushToLaptop() }
        }
    }

    // ------------------------------------------------------------------ on-screen list (saved)

    // The screen's message list is saved to a file, so it is still there after the app restarts.
    // One line per message: "<warningId or empty><TAB><text>", newest first.
    private val uiFile by lazy { java.io.File(filesDir, "ui_messages.txt") }
    private val uiDisk = java.util.concurrent.Executors.newSingleThreadExecutor()

    private fun addMessage(m: UiMessage) {
        messages.value = (listOf(m) + messages.value).take(100)
        val snapshot = messages.value.joinToString("\n") {
            "${it.warningId.orEmpty()}\t${it.text.replace('\n', ' ').replace('\t', ' ')}"
        }
        uiDisk.execute {
            runCatching {
                val tmp = java.io.File(uiFile.path + ".tmp")
                tmp.writeText(snapshot, Charsets.UTF_8)
                if (!tmp.renameTo(uiFile)) { uiFile.delete(); tmp.renameTo(uiFile) }
            }
        }
    }

    private fun loadMessages() {
        if (messages.value.isNotEmpty()) return            // process still alive: keep what is shown
        val rows = runCatching { uiFile.readLines(Charsets.UTF_8) }.getOrDefault(emptyList())
        messages.value = rows.mapNotNull { row ->
            val tab = row.indexOf('\t')
            if (tab < 0) null
            else UiMessage(row.substring(tab + 1), warningId = row.substring(0, tab).ifEmpty { null })
        }.take(100)
    }

    // ------------------------------------------------------------------ warning signatures

    private val blocked = HashSet<String>()   // ids already reported as blocked (main thread only)

    /** Runs on the main thread (MeshManager). False = drop the warning everywhere. */
    private fun checkWarning(m: MeshMsg): Boolean {
        val result = WarningAuth.check(m, BuildConfig.WARNING_PUBLIC_KEY, Protocol.nowSec())
        if (result == WarningAuth.Result.OK) return true
        log.write("warning_rejected", m.id, m.hops, detail = result.name)
        // The same fake arrives from every neighbour: tell the user once per id.
        if (blocked.add("${m.id}|${result.name}")) {
            val line = "✗ Blocked warning ${m.id}: ${result.reason}"
            addMessage(UiMessage(line))
        }
        return false
    }

    /** Runs on the main thread (MeshManager). False = drop the message: fake, changed or unsigned. */
    private fun checkPhone(m: MeshMsg): Boolean {
        val result = PhoneAuth.check(m)
        if (result == PhoneAuth.Result.OK) return true
        log.write("phone_msg_rejected", m.id, m.hops, detail = result.name)
        if (m.type == 'M' && blocked.add("${m.id}|${result.name}")) {
            val line = "✗ Blocked report ${m.id}: ${result.reason}"
            addMessage(UiMessage(line))
        }
        return false
    }

    // ------------------------------------------------------------------ gateway queue

    private val pendingFile by lazy { java.io.File(filesDir, "gateway_pending.txt") }
    private val pending: MutableList<String> by lazy {
        runCatching { pendingFile.readLines().filter { it.isNotBlank() }.toMutableList() }.getOrDefault(mutableListOf())
    }

    private fun queueForLaptop(msg: MeshMsg) {
        synchronized(pending) {
            if (pending.any { it.split("|").getOrNull(1) == msg.id }) return
            if (msg.type == 'H') {
                // only the newest heartbeat per phone matters: H rest = deviceId|time|battery|peers
                val device = msg.rest.substringBefore('|')
                pending.removeAll { it.startsWith("H|") && it.split("|").getOrNull(3) == device }
            }
            pending.add(msg.raw)
            while (pending.size > PENDING_MAX) pending.removeAt(0)
            savePending()
        }
    }

    /** Call with the pending lock held, after every change to the list. */
    private fun savePending() {
        runCatching { pendingFile.writeText(pending.joinToString("\n")) }
        // Reports and "I heard it" only: heartbeats are housekeeping, counting them would confuse.
        pendingCount.value = pending.count { !it.startsWith("H|") }
    }

    /** "Discard waiting messages" button: drop everything the laptop has not taken yet. */
    fun discardPending() {
        val n = synchronized(pending) {
            val n = pending.size
            pending.clear()
            savePending()
            n
        }
        log.write("gateway_discarded", detail = "$n messages")
    }

    /** Send waiting messages to the laptop in order; stop at the first one it can't take. Runs on bg. */
    private fun flushToLaptop() {
        if (!prefs.gatewayMode) return
        var sent = 0
        while (true) {
            val raw = synchronized(pending) { pending.firstOrNull() } ?: break
            val id = raw.split("|").getOrNull(1).orEmpty()
            val code = gateway.ingest(raw)
            when {
                code == -1 -> { gatewayFailed("GATEWAY (laptop NOT reachable)"); break }
                code == 401 || code == 403 -> { setGateway("GATEWAY (wrong token)"); break }
                code in 500..599 -> { log.write("ingest_http_$code", id, detail = gateway.lastError); break }
                // 2xx: taken. Other 4xx: the laptop will never take this line, so drop it rather than block the queue.
                else -> {
                    if (code in 200..299) { log.write("ingest_ok", id); sent++ }
                    else log.write("ingest_http_$code", id, detail = gateway.lastError)
                    synchronized(pending) { pending.remove(raw); savePending() }
                }
            }
        }
        if (sent > 1) log.write("gateway_backlog_sent", detail = "$sent messages")
    }

    override fun onPeersChanged(names: List<String>) {
        peers.value = names
        updateNotification()
    }

    override fun onStatus(text: String) {
        status.value = text
    }

    // ------------------------------------------------------------------ background jobs

    private fun sendHeartbeat() {
        val battery = (getSystemService(Context.BATTERY_SERVICE) as BatteryManager)
            .getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        lastHeartbeatMs = System.currentTimeMillis()
        mesh.send(PhoneAuth.sign(Protocol.heartbeat(prefs.nextMessageId(), prefs.deviceId, battery, peers.value.size,
            LocationTracker.fix.value)))
    }

    private fun pollOutbox() {
        if (!prefs.gatewayMode) { setGateway(""); return }
        val warnings = gateway.outbox()
        if (warnings == null) {
            if (gateway.lastError.startsWith("HTTP 401") || gateway.lastError.startsWith("HTTP 403"))
                setGateway("GATEWAY (wrong token)")
            else gatewayFailed("GATEWAY (laptop NOT reachable at ${prefs.laptopAddress})")
            return
        }
        gatewayFails.set(0)
        setGateway("GATEWAY (laptop OK)")
        // The laptop is reachable: send anything that waited while it was not.
        flushToLaptop()
        // The seen-set in MeshManager drops warnings that were already injected.
        warnings.forEach { mesh.send(it) }
    }

    /** Consecutive failed calls to the laptop; reset by the next successful poll. */
    private val gatewayFails = java.util.concurrent.atomic.AtomicInteger(0)

    /** One lost request on Wi-Fi is normal: only show "NOT reachable" after 3 failures in a row. */
    private fun gatewayFailed(text: String) {
        val n = gatewayFails.incrementAndGet()
        log.write("gateway_fail", detail = "$n in a row: ${gateway.lastError}")
        if (n >= 3) setGateway(text)
    }

    private fun setGateway(text: String) {
        if (gatewayStatus.value != text) {
            gatewayStatus.value = text
            if (text.isNotEmpty()) log.write("gateway", detail = text)
        }
    }

    // ------------------------------------------------------------------ foreground notification

    private fun startInForeground() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "Lifeline mesh", NotificationManager.IMPORTANCE_LOW)
        )
        // Nearby Connections checks location even on Android 12+. "While in use" location only
        // reaches a foreground service that has the LOCATION type, so add it when it is granted
        // (asking for it without the permission throws a SecurityException on Android 14+).
        val hasLocation = ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_COARSE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
        var type = ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
        if (hasLocation) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION
        startForeground(NOTIF_ID, buildNotification(), type)
    }

    private fun buildNotification(): Notification =
        NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .setContentTitle("Lifeline mesh · Phone ${prefs.deviceId}")
            .setContentText("connected phones: ${peers.value.size}")
            .setOngoing(true)
            .build()

    /** Loud, separate notification for each warning so it is seen even with the app closed. */
    private fun showWarningNotification(id: String, title: String, text: String) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(WARN_CHANNEL, "Lifeline warnings", NotificationManager.IMPORTANCE_HIGH)
        )
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        val n = NotificationCompat.Builder(this, WARN_CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle("⚠ $title")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        runCatching { nm.notify(id.hashCode(), n) }   // no POST_NOTIFICATIONS: still in Messages list
    }

    /**
     * Bluetooth went off (often airplane mode). Apps may not switch it on by themselves since
     * Android 13, so the next best thing: an alert whose tap shows the one-tap system prompt.
     */
    private fun showBluetoothOff() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(WARN_CHANNEL, "Lifeline warnings", NotificationManager.IMPORTANCE_HIGH)
        )
        val turnOn = PendingIntent.getActivity(
            this, BT_NOTIF_ID,
            Intent(this, MainActivity::class.java)
                .putExtra(EXTRA_ENABLE_BT, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val n = NotificationCompat.Builder(this, WARN_CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle("Mesh stopped: Bluetooth is off")
            .setContentText("Tap to turn it back on. Airplane mode switches it off.")
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(turnOn)
            .addAction(0, "Turn on Bluetooth", turnOn)
            .setOnlyAlertOnce(true)
            .setAutoCancel(true)
            .build()
        runCatching { nm.notify(BT_NOTIF_ID, n) }
    }

    private fun updateNotification() {
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID, buildNotification())
    }
}
