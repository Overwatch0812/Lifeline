package org.lifeline.app

import android.content.Context
import android.os.Handler
import android.os.Looper
import com.google.android.gms.common.api.ApiException
import com.google.android.gms.nearby.Nearby
import com.google.android.gms.nearby.connection.AdvertisingOptions
import com.google.android.gms.nearby.connection.ConnectionInfo
import com.google.android.gms.nearby.connection.ConnectionLifecycleCallback
import com.google.android.gms.nearby.connection.ConnectionResolution
import com.google.android.gms.nearby.connection.ConnectionsClient
import com.google.android.gms.nearby.connection.ConnectionsStatusCodes
import com.google.android.gms.nearby.connection.DiscoveredEndpointInfo
import com.google.android.gms.nearby.connection.DiscoveryOptions
import com.google.android.gms.nearby.connection.EndpointDiscoveryCallback
import com.google.android.gms.nearby.connection.Payload
import com.google.android.gms.nearby.connection.PayloadCallback
import com.google.android.gms.nearby.connection.PayloadTransferUpdate
import com.google.android.gms.nearby.connection.Strategy

/**
 * Phone-to-phone mesh on top of Google Nearby Connections.
 *
 * - Every phone advertises AND discovers at the same time (Strategy.P2P_CLUSTER = many-to-many).
 * - Connections are accepted automatically: nobody has to tap anything in the field.
 * - Flooding: a NEW message is shown/handled once and forwarded once to all other neighbours with
 *   hops-1. A seen-set (type+id) drops duplicates. hops = 0 -> handled but not forwarded.
 * - Catch-up: when a new neighbour connects, recent M/W/A messages are sent to it, so messages
 *   also reach phones that join (or walk into range) later. Duplicates are dropped by the seen-set.
 *   The catch-up list is saved to a file (catchup.txt), so a phone that restarts on the way still
 *   carries what it collected.
 *
 * Threading: all state is touched on the MAIN thread only (Nearby callbacks arrive there).
 * send() may be called from any thread.
 */
class MeshManager(
    context: Context,
    val myId: String,                                   // 4-char phone id, also our Nearby endpoint name
    private val log: MeshLog,
    private val neverConnectTo: () -> String = { "" },  // debug: force multi-hop (guide step A7)
) {

    interface Listener {
        /** A NEW message: received from the mesh, or sent by this phone (fromName = null). */
        fun onMessage(msg: MeshMsg, fromName: String?) {}
        fun onPeersChanged(names: List<String>) {}
        fun onStatus(text: String) {}
    }

    companion object {
        const val SERVICE_ID = "org.lifeline.mesh"      // must be identical on all phones
        private val STRATEGY: Strategy = Strategy.P2P_CLUSTER
        private const val SEEN_MAX = 5000
        // Catch-up store: long enough for a runner/vehicle carrying reports back to the command post.
        private const val RECENT_MAX = 500
        private const val RECENT_TTL_MS = 6 * 60 * 60 * 1000L
        private const val FALLBACK_REQUEST_MS = 2_500L     // bigger-id phone asks if the other did not
        private const val RETRY_MIN_MS = 1_200L            // retry delay after a failed connect: 1.2–2.4 s
        private const val MAX_REQUEST_FAILURES = 3         // then the endpoint is probably gone: rescan
        private const val WATCHDOG_MS = 12_000L            // nobody connected: rescan this often
    }

    var listener: Listener? = null

    /**
     * Return false to DROP a message completely: not shown, not marked as seen, not forwarded.
     * MeshService plugs the warning signature check in here (WarningAuth).
     *
     * It runs BEFORE the seen-set on purpose: otherwise a fake "CP-5" that arrives first would be
     * remembered as seen, and the real CP-5 from the command post would then be dropped as a repeat.
     */
    var accept: (MeshMsg) -> Boolean = { true }

    private val client: ConnectionsClient = Nearby.getConnectionsClient(context.applicationContext)
    private val main = Handler(Looper.getMainLooper())

    private val connected = LinkedHashMap<String, String>()   // endpointId -> phone name
    private val found = HashMap<String, String>()             // discovered endpointId -> phone name
    private val pending = HashSet<String>()                   // connection request / accept in progress
    private val seen = object : LinkedHashMap<String, Long>(256, 0.75f, false) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Long>?): Boolean =
            size > SEEN_MAX
    }
    private val recent = ArrayDeque<Pair<Long, String>>()    // (time, line to forward) for catch-up
    private val recentFile = java.io.File(context.filesDir, "catchup.txt")
    private val disk = java.util.concurrent.Executors.newSingleThreadExecutor()

    init { loadRecent() }
    private val requestFailures = HashMap<String, Int>()      // endpointId -> failed requests in a row
    private val dropped = HashSet<String>()                   // stale links we disconnected ourselves
    private var running = false
    private var radioProblem: String? = null                  // e.g. "Bluetooth is OFF" (set by the service)

    val peerCount: Int get() = connected.size

    // ------------------------------------------------------------------ lifecycle

    // Shown on screen so a tester can tell which half fails: "ADV ok | DISC FAILED 8034".
    private var advState = "starting"
    private var discState = "starting"
    private var advFailures = 0
    private var discFailures = 0
    private var lastStartMs = 0L

    fun start() {
        if (running) return
        running = true
        lastStartMs = System.currentTimeMillis()
        advFailures = 0; discFailures = 0
        advState = "starting"; discState = "starting"
        // A previous session can still be active (errors 8001 / 8002): clear it first.
        client.stopAdvertising()
        client.stopDiscovery()
        client.stopAllEndpoints()
        // Starting again in the same instant as the stop can fail inside Play services with
        // STATUS_ERROR (8). Give it a moment to tear down.
        later(800) { startAdvertising() }
        later(1_100) { startDiscovery() }
        later(WATCHDOG_MS) { watchdog() }
        showState()
    }

    /** "Connect to mesh" button, or Bluetooth just came back on: restart everything now. Any thread. */
    fun reconnect() {
        main.post {
            if (System.currentTimeMillis() - lastStartMs < 2_000) return@post   // double tap
            // Already linked or a link is being set up: a full restart would throw that away and
            // start from zero (the main cause of slow rejoins in field tests). Just rescan instead.
            if (running && radioProblem == null && (connected.isNotEmpty() || pending.isNotEmpty())) {
                log.write("reconnect_skipped", detail = if (connected.isNotEmpty()) "connected" else "connecting")
                refreshDiscovery()
                showState()
                return@post
            }
            radioProblem = null
            log.write("reconnect")
            stop()
            start()
        }
    }

    /** The service saw Bluetooth go OFF: stop cleanly and tell the user, instead of error spam. */
    fun radioOff(reason: String) {
        main.post {
            log.write("radio_off", detail = reason)
            stop()
            radioProblem = reason
            advState = "off"; discState = "off"
            showState()
        }
    }

    /**
     * Restart only the scan. Discovery then reports every phone that is still in range again,
     * so a phone that dropped out is found in ~1 s instead of whenever the next scan cycle sees it.
     */
    private fun refreshDiscovery() {
        if (!running) return
        client.stopDiscovery()
        later(300) { startDiscovery() }
    }

    /** While nobody is connected, rescan regularly so a phone that comes back is picked up fast. */
    private fun watchdog() {
        if (connected.isEmpty() && pending.isEmpty()) refreshDiscovery()
        later(WATCHDOG_MS) { watchdog() }
    }

    /**
     * Restart advertising + discovery when nobody is connected. Discovery started while
     * Location/Bluetooth was OFF "succeeds" but never finds anyone, so restart it after the user
     * turned the radios on (called from MainActivity.onResume). Rate-limited: permission dialogs
     * pause/resume the activity many times, and rapid stop/start makes Nearby fail. Any thread.
     */
    fun restartIfIdle() {
        main.post {
            if (!running || connected.isNotEmpty() || pending.isNotEmpty()) return@post
            if (System.currentTimeMillis() - lastStartMs < 20_000) return@post
            log.write("restart_radios")
            stop()
            start()
        }
    }

    fun stop() {
        running = false
        main.removeCallbacksAndMessages(null)
        client.stopAdvertising()
        client.stopDiscovery()
        client.stopAllEndpoints()
        connected.clear(); found.clear(); pending.clear(); requestFailures.clear(); dropped.clear()
        peersChanged()
    }

    private fun startAdvertising() {
        // After repeated failures fall back to BLE-only (low power) advertising: some phones
        // fail the full Bluetooth Classic + Wi-Fi advertising with STATUS_ERROR (8).
        val lowPower = advFailures >= 3 && advFailures % 2 == 1
        val options = AdvertisingOptions.Builder().setStrategy(STRATEGY).setLowPower(lowPower).build()
        client.startAdvertising(myId, SERVICE_ID, lifecycle, options)
            .addOnSuccessListener {
                advFailures = 0
                advState = if (lowPower) "ok (BLE only)" else "ok"
                log.write("advertising", detail = if (lowPower) "low power" else null)
                showState()
            }
            .addOnFailureListener { e ->
                if (code(e) == ConnectionsStatusCodes.STATUS_ALREADY_ADVERTISING) return@addOnFailureListener
                advFailures++
                advState = "FAILED ${code(e) ?: "?"}"
                failed("advertising" + if (lowPower) " (low power)" else "", e)
                client.stopAdvertising()
                later(backoff(advFailures)) { startAdvertising() }
            }
    }

    private fun startDiscovery() {
        val lowPower = discFailures >= 3 && discFailures % 2 == 1
        val options = DiscoveryOptions.Builder().setStrategy(STRATEGY).setLowPower(lowPower).build()
        client.startDiscovery(SERVICE_ID, discovery, options)
            .addOnSuccessListener {
                discFailures = 0
                discState = if (lowPower) "ok (BLE only)" else "ok"
                log.write("discovering", detail = if (lowPower) "low power" else null)
                showState()
            }
            .addOnFailureListener { e ->
                if (code(e) == ConnectionsStatusCodes.STATUS_ALREADY_DISCOVERING) return@addOnFailureListener
                discFailures++
                discState = "FAILED ${code(e) ?: "?"}"
                failed("discovery" + if (lowPower) " (low power)" else "", e)
                client.stopDiscovery()
                later(backoff(discFailures)) { startDiscovery() }
            }
    }

    private fun backoff(failures: Int): Long = minOf(5_000L * failures, 30_000L)

    private fun showState() {
        val headline = when {
            radioProblem != null -> "$radioProblem – turn it on, the mesh rejoins by itself"
            !running -> "Not in the mesh – tap Connect to mesh"
            advState.startsWith("FAILED") || discState.startsWith("FAILED") ->
                "This phone cannot use Nearby right now (retrying)"
            connected.isNotEmpty() -> "In the mesh"
            pending.isNotEmpty() -> "Connecting…"
            else -> "Searching for phones…"
        }
        // Advertising / discovery state only when one is NOT ok (e.g. "DISC FAILED 8034"), to tell which half fails.
        val radios = listOfNotNull(
            if (advState != "ok") "ADV $advState" else null,
            if (discState != "ok") "DISC $discState" else null,
        )
        status("$headline\n" + (radios + "found ${foundPhones()}" + "connected ${connected.size}").joinToString(" | "))
    }

    private fun retryDelay() = RETRY_MIN_MS + (0..RETRY_MIN_MS.toInt()).random()

    /** Count PHONES, not endpoint ids (one phone can show up under several ids). */
    private fun foundPhones(): Int = found.values.toSet().size

    // ------------------------------------------------------------------ discovery + connections

    private val discovery = object : EndpointDiscoveryCallback() {
        override fun onEndpointFound(endpointId: String, info: DiscoveredEndpointInfo) {
            if (info.serviceId != SERVICE_ID) return
            val name = info.endpointName
            // Same phone seen again under a new endpointId: forget its old, unused ids.
            found.entries.removeAll { (id, n) ->
                n == name && id != endpointId && id !in connected && id !in pending
            }
            found[endpointId] = name
            log.write("found", detail = name)
            showState()
            if (isBlocked(name)) { log.write("skip_debug", detail = name); return }

            // Both phones discover each other. To avoid two requests colliding, only the phone
            // with the smaller id asks. Fallback: if the other phone never asks, ask anyway.
            if (myId < name) {
                requestConnection(endpointId)
            } else {
                later(FALLBACK_REQUEST_MS) {
                    if (endpointId in found && endpointId !in connected && endpointId !in pending) {
                        requestConnection(endpointId)
                    }
                }
            }
        }

        override fun onEndpointLost(endpointId: String) {
            found.remove(endpointId)
            requestFailures.remove(endpointId)
            showState()
        }
    }

    /** Nearby can re-discover a phone we are ALREADY connected to under a new endpointId. */
    private fun alreadyLinked(name: String, endpointId: String): Boolean =
        connected.any { (id, n) -> n == name && id != endpointId } ||
            pending.any { id -> id != endpointId && found[id] == name }

    private fun requestConnection(endpointId: String) {
        if (!running || endpointId in connected || endpointId in pending) return
        val name = found[endpointId] ?: return
        // Asking again for a phone that is already connected fails with 8012 every few seconds
        // and the extra Bluetooth traffic can break the working link.
        if (alreadyLinked(name, endpointId)) return
        pending += endpointId
        showState()
        client.requestConnection(myId, endpointId, lifecycle)
            .addOnFailureListener { e ->
                pending -= endpointId
                if (code(e) == ConnectionsStatusCodes.STATUS_ALREADY_CONNECTED_TO_ENDPOINT) return@addOnFailureListener
                // A phone that left (e.g. turned Bluetooth off) is not OUR error: log it, no red text.
                log.write("request_failed", detail = "$name code=${code(e)}")
                retryOrForget(endpointId, name)
            }
    }

    /** Retry a few times quickly; then assume that endpoint id is dead and rescan for the phone. */
    private fun retryOrForget(endpointId: String, name: String) {
        val n = (requestFailures[endpointId] ?: 0) + 1
        requestFailures[endpointId] = n
        if (n >= MAX_REQUEST_FAILURES) {
            log.write("endpoint_stale", detail = name)
            found.remove(endpointId)
            requestFailures.remove(endpointId)
            showState()
            refreshDiscovery()   // if the phone is still around it is found again under a fresh id
        } else {
            showState()
            later(retryDelay()) { requestConnection(endpointId) }
        }
    }

    private val lifecycle = object : ConnectionLifecycleCallback() {
        override fun onConnectionInitiated(endpointId: String, info: ConnectionInfo) {
            val name = info.endpointName
            if (isBlocked(name)) {
                client.rejectConnection(endpointId)
                log.write("reject_debug", detail = name)
                return
            }
            val stale = connected.filter { (id, n) -> n == name && id != endpointId }.keys.toList()
            if (stale.isNotEmpty()) {
                // A phone we think we are linked to is asking to connect again. It only asks when it
                // has NO link to us (requestConnection checks), so it lost ours: Bluetooth off/on,
                // airplane mode or an app restart. Our old link is dead but Bluetooth only notices
                // after ~25 s, so drop it now and take the new one instead of refusing it.
                stale.forEach { id ->
                    connected.remove(id); found.remove(id); dropped += id
                    client.disconnectFromEndpoint(id)
                }
                log.write("replace_stale_link", detail = name)
                peersChanged()
            }
            found[endpointId] = name
            pending += endpointId
            // No human in the loop: accept automatically.
            client.acceptConnection(endpointId, payloads)
                .addOnFailureListener { e ->
                    pending -= endpointId
                    log.write("accept_failed", detail = "$name code=${code(e)}")
                    showState()
                }
        }

        override fun onConnectionResult(endpointId: String, result: ConnectionResolution) {
            pending -= endpointId
            val name = found[endpointId] ?: endpointId
            if (result.status.statusCode == ConnectionsStatusCodes.STATUS_CONNECTION_REJECTED &&
                connected.values.contains(name)) {
                return  // the other phone refused a duplicate link: we are still connected
            }
            if (result.status.statusCode == ConnectionsStatusCodes.STATUS_OK) {
                connected[endpointId] = name
                requestFailures.remove(endpointId)
                log.write("connected", detail = name)
                peersChanged()
                catchUp(endpointId)
            } else {
                log.write("connect_failed", detail = "$name code=${result.status.statusCode}")
                retryOrForget(endpointId, name)
            }
        }

        override fun onDisconnected(endpointId: String) {
            if (!running) return   // late callback after stop(): state is already cleared
            if (dropped.remove(endpointId)) return   // a stale link we replaced on purpose
            val name = connected.remove(endpointId) ?: found[endpointId] ?: endpointId
            pending -= endpointId
            // The old endpoint id is useless now; the phone gets a fresh one when found again.
            found.remove(endpointId)
            log.write("disconnected", detail = name)
            peersChanged()
            // Rescan right away: if the phone is still in range it is found again within ~1 s
            // and onEndpointFound reconnects. If it left, the watchdog keeps looking.
            refreshDiscovery()
            later(retryDelay()) {
                found.filter { (_, n) -> n == name }.keys.forEach { requestConnection(it) }
            }
        }
    }

    // ------------------------------------------------------------------ data

    private val payloads = object : PayloadCallback() {
        override fun onPayloadReceived(endpointId: String, payload: Payload) {
            if (payload.type != Payload.Type.BYTES) return
            val raw = payload.asBytes()?.toString(Charsets.UTF_8) ?: return
            handleIncoming(raw, endpointId)
        }

        override fun onPayloadTransferUpdate(endpointId: String, update: PayloadTransferUpdate) {
            // BYTES payloads (< 32 KB) arrive in one piece; nothing to do.
        }
    }

    /**
     * Send a message that STARTS here: a report, an "Got it", a heartbeat,
     * or (on the gateway phone) a signed W line from the laptop outbox. Any thread.
     */
    fun send(raw: String) {
        main.post { sendNow(raw) }
    }

    private fun sendNow(raw: String) {
        val msg = Protocol.parse(raw)
        if (msg == null) { log.write("bad_format_local", detail = raw.take(80)); return }
        if (!accept(msg)) return                        // e.g. a warning with a bad signature
        if (!markSeen(msg)) return                      // already sent / already received
        log.write("send", msg.id, msg.hops, detail = "to ${connected.size}")
        listener?.onMessage(msg, null)                  // this phone handles its own message too
        if (msg.type != 'H') remember(msg.raw)
        val targets = connected.keys.toList()
        if (targets.isNotEmpty()) client.sendPayload(targets, bytes(msg.raw))
    }

    private fun handleIncoming(raw: String, fromEndpoint: String) {
        val fromName = connected[fromEndpoint] ?: found[fromEndpoint] ?: fromEndpoint
        val msg = Protocol.parse(raw)
        if (msg == null) {
            log.write("bad_format", from = fromName, detail = raw.take(80))
            return
        }
        // Before markSeen: a rejected fake must not block the real message with the same id.
        if (seen.containsKey("${msg.type}|${msg.id}")) {
            log.write("duplicate", msg.id, msg.hops, fromName)
            return
        }
        if (!accept(msg)) return
        if (!markSeen(msg)) {
            log.write("duplicate", msg.id, msg.hops, fromName)
            return
        }
        log.write("receive", msg.id, msg.hops, fromName, detail = msg.type.toString())
        listener?.onMessage(msg, fromName)
        forward(msg, exceptEndpoint = fromEndpoint)
    }

    /** Forward once to every neighbour except the one we got it from. */
    private fun forward(msg: MeshMsg, exceptEndpoint: String?) {
        if (msg.hops <= 0) return
        val out = msg.withHops(msg.hops - 1)
        if (msg.type != 'H') remember(out)
        val targets = connected.keys.filter { it != exceptEndpoint }
        if (targets.isEmpty()) return
        client.sendPayload(targets, bytes(out))
        log.write("relay", msg.id, msg.hops - 1, detail = "to ${targets.size}")
    }

    /** Returns true if the message is new. */
    private fun markSeen(msg: MeshMsg): Boolean {
        val key = "${msg.type}|${msg.id}"
        if (seen.containsKey(key)) return false
        seen[key] = System.currentTimeMillis()
        return true
    }

    private fun remember(line: String) {
        val now = System.currentTimeMillis()
        recent.addLast(now to line)
        while (recent.size > RECENT_MAX) recent.removeFirst()
        while (recent.isNotEmpty() && now - recent.first().first > RECENT_TTL_MS) recent.removeFirst()
        saveRecent()
    }

    /** Write the catch-up list off the main thread: "time<TAB>line" per line, via a temp file. */
    private fun saveRecent() {
        val snapshot = recent.joinToString("\n") { "${it.first}\t${it.second}" }
        disk.execute {
            runCatching {
                val tmp = java.io.File(recentFile.path + ".tmp")
                tmp.writeText(snapshot, Charsets.UTF_8)
                if (!tmp.renameTo(recentFile)) { recentFile.delete(); tmp.renameTo(recentFile) }
            }.onFailure { log.write("error", detail = "catch-up save failed: ${it.message}") }
        }
    }

    /**
     * After a restart: reload the saved catch-up list (still within the time limit) and mark those
     * messages as seen, so they are carried on but not shown or handled a second time.
     */
    private fun loadRecent() {
        val now = System.currentTimeMillis()
        val lines = runCatching { recentFile.readLines(Charsets.UTF_8) }.getOrDefault(emptyList())
        for (row in lines) {
            val tab = row.indexOf('\t')
            if (tab <= 0) continue
            val time = row.substring(0, tab).toLongOrNull() ?: continue
            val line = row.substring(tab + 1)
            if (now - time > RECENT_TTL_MS || now < time) continue
            val msg = Protocol.parse(line) ?: continue
            recent.addLast(time to line)
            markSeen(msg)
        }
        while (recent.size > RECENT_MAX) recent.removeFirst()
        if (recent.isNotEmpty()) log.write("catch_up_restored", detail = "${recent.size} msgs")
    }

    /** New neighbour: give it what we have seen recently. Its seen-set drops what it already knows. */
    private fun catchUp(endpointId: String) {
        val now = System.currentTimeMillis()
        val lines = recent.filter { now - it.first <= RECENT_TTL_MS }.map { it.second }
        if (lines.isEmpty()) return
        lines.forEach { client.sendPayload(endpointId, bytes(it)) }
        log.write("catch_up", detail = "${lines.size} msgs to ${connected[endpointId]}")
    }

    // ------------------------------------------------------------------ helpers

    private fun bytes(s: String) = Payload.fromBytes(s.toByteArray(Charsets.UTF_8))

    private fun isBlocked(name: String): Boolean {
        val block = neverConnectTo().trim()
        return block.isNotEmpty() && name.equals(block, ignoreCase = true)
    }

    private fun code(e: Exception): Int? = (e as? ApiException)?.statusCode

    private fun failed(what: String, e: Exception) {
        val c = code(e)
        val text = "$what FAILED" + (if (c != null) " code=$c" else "") + " ${e.message ?: ""}"
        log.write("error", detail = text)
        showState()
    }

    private fun later(ms: Long, block: () -> Unit) {
        main.postDelayed({ if (running) block() }, ms)
    }

    private fun peersChanged() {
        listener?.onPeersChanged(connected.values.toList())
        showState()
    }

    private fun status(text: String) {
        listener?.onStatus(text)
    }
}
