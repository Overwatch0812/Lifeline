package org.lifeline.app

import org.json.JSONArray
import org.json.JSONObject
import java.net.URL
import java.security.MessageDigest
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.X509TrustManager

/**
 * Contract 4 — gateway API.
 *   POST /gateway/ingest   one mesh message (M, A or H)
 *   GET  /gateway/outbox   new signed warnings (W) to inject into the mesh
 * Both need the header X-Gateway-Token.
 *
 * The gateway phone reaches the laptop either
 *   - through USB:  adb -s SERIAL reverse tcp:8443 tcp:8443, so 127.0.0.1:8443 = the laptop, or
 *   - over Wi-Fi (the laptop's hotspot, no internet needed): the laptop's address, e.g. 192.168.137.1.
 * The address is read on every call, so changing it in the app takes effect straight away.
 *
 * Always HTTPS, and ONLY to the laptop's own certificate: its SHA-256 fingerprint is built into the
 * app (BuildConfig.GATEWAY_CERT_SHA256, from backend/keys/gateway_tls_cert.pem). Any other server on
 * the Wi-Fi, even one with a valid public certificate, is refused, so nobody can read or fake the
 * gateway traffic. Plain HTTP is switched off for the whole app (network_security_config.xml).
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

    /**
     * One retry when the connection itself fails (Wi-Fi hiccup, slow TLS handshake). Safe for ingest:
     * the laptop drops a report it already has (same id).
     */
    private fun request(method: String, path: String, body: String?, type: String?): Pair<Int, String> {
        val first = requestOnce(method, path, body, type)
        if (first.first != -1) return first
        Thread.sleep(500)
        return requestOnce(method, path, body, type)
    }

    private fun requestOnce(method: String, path: String, body: String?, type: String?): Pair<Int, String> {
        var conn: HttpsURLConnection? = null
        return try {
            conn = (URL(baseUrl(address()) + path).openConnection() as HttpsURLConnection).apply {
                sslSocketFactory = pinnedFactory
                hostnameVerifier = javax.net.ssl.HostnameVerifier { _, _ -> true }   // the pin below IS the check
                requestMethod = method
                connectTimeout = 5000
                readTimeout = 10000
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
        const val PORT = 8443
        const val USB_ADDRESS = "127.0.0.1:$PORT"

        /**
         * "192.168.137.1" -> "https://192.168.137.1:8443"; empty -> the USB address. Always https.
         * An old address with the plain-HTTP port 8000 (saved before HTTPS) is moved to 8443.
         */
        fun baseUrl(address: String): String {
            var host = address.trim().trimEnd('/').ifEmpty { USB_ADDRESS }
                .removePrefix("https://").removePrefix("http://")
            if (host.endsWith(":8000")) host = host.removeSuffix(":8000")
            if (!host.contains(':')) host = "$host:$PORT"
            return "https://$host"
        }

        /** Trusts exactly one certificate: the one whose SHA-256 (hex) is [pin]. */
        fun pinnedTrust(pin: String): X509TrustManager = object : X509TrustManager {
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
                throw java.security.cert.CertificateException("no client certificates")
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                val leaf = chain.firstOrNull() ?: throw java.security.cert.CertificateException("no certificate")
                val got = MessageDigest.getInstance("SHA-256").digest(leaf.encoded).joinToString("") { "%02x".format(it) }
                if (pin.length != 64 || !MessageDigest.isEqual(got.toByteArray(), pin.lowercase().toByteArray())) {
                    throw java.security.cert.CertificateException("not the command post's certificate")
                }
                leaf.checkValidity()
            }
        }

        private val pinnedFactory: SSLSocketFactory by lazy {
            SSLContext.getInstance("TLS").apply {
                init(null, arrayOf(pinnedTrust(BuildConfig.GATEWAY_CERT_SHA256)), java.security.SecureRandom())
            }.socketFactory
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
