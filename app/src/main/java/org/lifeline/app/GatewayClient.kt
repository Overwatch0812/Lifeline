package org.lifeline.app

import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Contract 4 — gateway API.
 *   POST /gateway/ingest   one mesh message (M, A or H)
 *   GET  /gateway/outbox   new signed warnings (W) to inject into the mesh
 * Both need the header X-Gateway-Token.
 *
 * The gateway phone reaches the laptop either
 *   - through USB:  adb -s SERIAL reverse tcp:8000 tcp:8000, so 127.0.0.1:8000 = the laptop, or
 *   - over Wi-Fi (the laptop's hotspot, no internet needed): the laptop's address, e.g. 192.168.137.1:8000.
 * The address is read on every call, so changing it in the app takes effect straight away.
 *
 * All calls are BLOCKING — call them from a background thread (MeshService does this).
 *
 * CHECK backend/server.py: what body does /gateway/ingest expect?
 *   - JSON like {"message": "M|..."}  -> ingestAsJson = true, ingestJsonKey = "message" (default)
 *   - JSON with another key           -> change ingestJsonKey
 *   - the raw line as plain text      -> ingestAsJson = false
 */
class GatewayClient(
    private val address: () -> String = { USB_ADDRESS },
    private val token: () -> String,
) {
    var ingestAsJson = true
    var ingestJsonKey = "message"

    /** Returns the HTTP status code, or -1 if the laptop is not reachable. */
    fun ingest(raw: String): Int {
        val body: String
        val type: String
        if (ingestAsJson) {
            body = JSONObject().put(ingestJsonKey, raw).toString()
            type = "application/json"
        } else {
            body = raw
            type = "text/plain; charset=utf-8"
        }
        return request("POST", "/gateway/ingest", body, type).first
    }

    /** Returns the W lines waiting in the outbox, or null if the laptop is not reachable / refuses. */
    fun outbox(): List<String>? {
        val (code, text) = request("GET", "/gateway/outbox", null, null)
        if (code !in 200..299) return null
        return extractWarnings(text)
    }

    /** Last error text, for the status line. */
    @Volatile var lastError: String = ""

    private fun request(method: String, path: String, body: String?, type: String?): Pair<Int, String> {
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(baseUrl(address()) + path).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = 3000
                readTimeout = 5000
                setRequestProperty("X-Gateway-Token", token().trim())
                setRequestProperty("Accept", "application/json, text/plain")
            }
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", type)
                conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            if (code !in 200..299) lastError = "HTTP $code ${text.take(120)}"
            code to text
        } catch (e: Exception) {
            lastError = e.javaClass.simpleName + ": " + (e.message ?: "")
            -1 to ""
        } finally {
            conn?.disconnect()
        }
    }

    companion object {
        const val USB_ADDRESS = "127.0.0.1:8000"

        /** "192.168.137.1" -> "http://192.168.137.1:8000"; empty -> the USB address. */
        fun baseUrl(address: String): String {
            var a = address.trim().trimEnd('/').ifEmpty { USB_ADDRESS }
            if (!a.startsWith("http://") && !a.startsWith("https://")) a = "http://$a"
            val hostPart = a.substringAfter("://")
            if (!hostPart.contains(':')) a = "$a:8000"
            return a
        }

        /**
         * Accepts any reasonable outbox shape: a JSON array of strings, a JSON object that contains
         * such strings anywhere (e.g. {"warnings": [...]} or [{"message": "W|..."}]), or plain text
         * with one W line per line. Returns every string that starts with "W|".
         */
        fun extractWarnings(text: String): List<String> {
            val out = mutableListOf<String>()
            fun walk(v: Any?) {
                when (v) {
                    is String -> if (v.trim().startsWith("W|")) out += v.trim()
                    is JSONArray -> for (i in 0 until v.length()) walk(v.opt(i))
                    is JSONObject -> v.keys().forEach { k -> walk(v.opt(k)) }
                }
            }
            val t = text.trim()
            runCatching {
                when {
                    t.startsWith("[") -> walk(JSONArray(t))
                    t.startsWith("{") -> walk(JSONObject(t))
                    else -> t.lines().forEach { walk(it) }
                }
            }
            return out
        }
    }
}
