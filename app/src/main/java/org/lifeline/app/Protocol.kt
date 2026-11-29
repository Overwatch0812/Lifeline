package org.lifeline.app

import java.util.Locale

/**
 * Contract 3 — the mesh message format (build guide, section 12.2):
 *
 *   M|id|hops|time|lat,lon|text                                   report (text max 300 chars)
 *   W|id|hops|issued|expires|speakAt|lat,lon,radius|hazard|action|severity|signature
 *   A|id|hops|warningId|deviceId|time                             "I heard it"
 *   H|id|hops|deviceId|time|battery|peers|lat,lon,accuracy        heartbeat (live position for the map)
 *
 * lat,lon is the phone's real GPS position; EMPTY when the phone has no fix yet.
 *
 * hops = relays still allowed (starts at 5). A phone forwards a NEW message once with hops-1.
 * The W signature does not cover hops, so relaying (changing hops) keeps the signature valid.
 *
 * CHECK against backend/protocol.py: time unit (we use epoch SECONDS) and id format.
 */
data class MeshMsg(
    val type: Char,     // 'M', 'W', 'A' or 'H'
    val id: String,     // e.g. "7F3A-12"
    val hops: Int,      // relays still allowed
    val rest: String,   // everything after the hops field, untouched
    val raw: String,    // the full line as received
) {
    /** Same message with a new hops value; all other bytes stay identical (signature stays valid). */
    fun withHops(newHops: Int): String = "$type|$id|$newHops|$rest"

    /** Fields after hops, e.g. for 'A': [warningId, deviceId, time]. */
    fun fields(): List<String> = rest.split("|")

    /** [rest] without the phone's public key and signature (M, A, H are signed by PhoneAuth). */
    fun body(): String = if (type == 'W') rest else rest.substringBeforeLast('|').substringBeforeLast('|')
}

object Protocol {
    const val START_HOPS = 5
    const val MAX_TEXT = 300
    private val TYPES = setOf('M', 'W', 'A', 'H')

    /** Strict-ish parse. Returns null for anything that does not look like our format. */
    fun parse(raw: String): MeshMsg? {
        val line = raw.trim()
        if (line.isEmpty() || line.length > 2000) return null
        val parts = line.split("|", limit = 4)
        if (parts.size < 4) return null
        val type = parts[0].singleOrNull() ?: return null
        if (type !in TYPES) return null
        val id = parts[1]
        if (id.isBlank() || id.length > 40) return null
        val hops = parts[2].toIntOrNull() ?: return null
        if (hops !in 0..10) return null
        return MeshMsg(type, id, hops, parts[3], line)
    }

    fun nowSec(): Long = System.currentTimeMillis() / 1000

    /** The separator must never appear inside free text. */
    private fun clean(text: String): String =
        text.replace('|', '/').replace('\n', ' ').replace('\r', ' ').trim().take(MAX_TEXT)

    /** 5 decimals = about 1 m. No fix -> empty field. */
    fun latLon(fix: Fix?): String =
        if (fix == null) "" else String.format(Locale.US, "%.5f,%.5f", fix.lat, fix.lon)

    fun report(id: String, fix: Fix?, text: String): String =
        "M|$id|$START_HOPS|${nowSec()}|${latLon(fix)}|${clean(text)}"

    fun ack(id: String, warningId: String, deviceId: String): String =
        "A|$id|$START_HOPS|$warningId|$deviceId|${nowSec()}"

    fun heartbeat(id: String, deviceId: String, battery: Int, peers: Int, fix: Fix?): String =
        "H|$id|$START_HOPS|$deviceId|${nowSec()}|$battery|$peers|" +
            (if (fix == null) "" else latLon(fix) + "," + fix.accuracyM)
}
