package org.lifeline.app

import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.security.MessageDigest
import java.util.Base64

/**
 * Checks that a warning (W line) really comes from the command post (roadmap step 4).
 *
 * The laptop signs every warning with its Ed25519 PRIVATE key (backend/signing.py). This app has
 * the matching PUBLIC key built in (BuildConfig.WARNING_PUBLIC_KEY, read from
 * backend/keys/warning_public.key at build time). A warning that fails here is not shown, does not
 * notify anybody and is not passed on.
 *
 *   W|id|hops|issued|expires|speakAt|lat,lon,radius|hazard|action|severity|signature
 *   signed text = the same line WITHOUT hops and without the signature (relays change hops):
 *   W|id|issued|expires|speakAt|lat,lon,radius|hazard|action|severity
 *
 * BouncyCastle is used because Android only has Ed25519 built in from Android 13, and the
 * phones go back to Android 10.
 */
object WarningAuth {

    enum class Result(val reason: String) {
        OK("ok"),
        NO_KEY("this app was built without the command post's key"),
        BAD_FORMAT("not a valid warning"),
        BAD_SIGNATURE("not signed by the command post"),
        EXPIRED("expired"),
    }

    /** Clocks on phones drift: accept a warning this long after its expiry time. */
    const val CLOCK_GRACE_S = 15 * 60L

    private const val FIELDS = 8   // issued|expires|speakAt|geo|hazard|action|severity|signature

    fun check(msg: MeshMsg, publicKeyB64: String, nowSec: Long): Result {
        if (msg.type != 'W') return Result.BAD_FORMAT
        val key = decodeKey(publicKeyB64) ?: return Result.NO_KEY
        val f = msg.fields()
        if (f.size != FIELDS) return Result.BAD_FORMAT
        val sig = decodeSignature(f.last()) ?: return Result.BAD_SIGNATURE
        val signed = "W|${msg.id}|" + msg.rest.substringBeforeLast('|')
        val ok = runCatching {
            Ed25519Signer().run {
                init(false, Ed25519PublicKeyParameters(key, 0))
                val bytes = signed.toByteArray(Charsets.UTF_8)
                update(bytes, 0, bytes.size)
                verifySignature(sig)
            }
        }.getOrDefault(false)
        if (!ok) return Result.BAD_SIGNATURE
        // Checked AFTER the signature, so the times can be trusted. Stops an old real warning
        // from being replayed days later.
        val expires = f[1].toLongOrNull() ?: return Result.BAD_FORMAT
        if (nowSec > expires + CLOCK_GRACE_S) return Result.EXPIRED
        return Result.OK
    }

    /** First 8 hex of sha256(public key): the laptop prints the same, so you can see they match. */
    fun fingerprint(publicKeyB64: String): String? = decodeKey(publicKeyB64)?.let { k ->
        MessageDigest.getInstance("SHA-256").digest(k).joinToString("") { "%02x".format(it) }.take(8)
    }

    private fun decodeKey(b64: String): ByteArray? =
        runCatching { Base64.getDecoder().decode(b64.trim()) }.getOrNull()?.takeIf { it.size == 32 }

    private fun decodeSignature(s: String): ByteArray? =
        runCatching { Base64.getUrlDecoder().decode(s) }.getOrNull()?.takeIf { it.size == 64 }
}
