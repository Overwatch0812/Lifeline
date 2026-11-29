package org.lifeline.app

import android.content.Context
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.security.SecureRandom
import java.util.Base64

/**
 * Phone identity (must match backend/phone_auth.py).
 *
 * Every phone has its OWN Ed25519 key pair, made on the phone the first time the app runs; the
 * private key stays in the app's private storage and never leaves the phone. Every message the phone
 * STARTS (report M, "I heard it" A, heartbeat H) gets two more fields:
 *
 *     ...|<public key, base64>|<signature, base64url>
 *
 * The signature covers the line without hops (relays change hops) and without itself. Every phone
 * that receives a message checks it before showing or relaying it, and remembers the first key each
 * phone id used: a device that claims to be another phone (different key) is dropped.
 */
object PhoneAuth {

    enum class Result(val reason: String) {
        OK("ok"),
        UNSIGNED("unsigned (old app version)"),
        BAD_SIGNATURE("signature does not match: changed or forged"),
        WRONG_SENDER("the phone id inside does not match the sender"),
        KEY_CHANGED("this phone id is already used with another key: possible impersonation"),
    }

    private val PHONE_ID = Regex("^[0-9A-F]{4}$")
    private const val PINNED_MAX = 2000

    /** phone id -> first public key seen (main thread only). */
    private val pinned = object : LinkedHashMap<String, String>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, String>?) = size > PINNED_MAX
    }

    // ---------------------------------------------------------------- this phone's key

    private const val PREF_KEY = "devicePrivateKey"
    @Volatile private var mine: Ed25519PrivateKeyParameters? = null

    fun init(context: Context) {
        if (mine != null) return
        val p = context.getSharedPreferences("lifeline", Context.MODE_PRIVATE)
        val saved = p.getString(PREF_KEY, null)?.let { runCatching { Base64.getDecoder().decode(it) }.getOrNull() }
        mine = if (saved != null && saved.size == 32) Ed25519PrivateKeyParameters(saved, 0) else {
            val k = Ed25519PrivateKeyParameters(SecureRandom())
            p.edit().putString(PREF_KEY, Base64.getEncoder().encodeToString(k.encoded)).apply()
            k
        }
    }

    fun myPublicKey(): String = Base64.getEncoder().encodeToString(key().generatePublicKey().encoded)

    private fun key(): Ed25519PrivateKeyParameters = mine ?: error("PhoneAuth.init() not called")

    /** "T|id|hops|rest" -> "T|id|hops|rest|<pub>|<sig>". */
    fun sign(line: String, privateKey: Ed25519PrivateKeyParameters = key()): String {
        val pub = Base64.getEncoder().encodeToString(privateKey.generatePublicKey().encoded)
        val withKey = "$line|$pub"
        val signer = Ed25519Signer().apply { init(true, privateKey) }
        val bytes = withoutHops(withKey).toByteArray(Charsets.UTF_8)
        signer.update(bytes, 0, bytes.size)
        return withKey + "|" + Base64.getUrlEncoder().withoutPadding().encodeToString(signer.generateSignature())
    }

    // ---------------------------------------------------------------- checking others

    /** For M, A, H. Call on the main thread (the pinned map is not synchronised). */
    fun check(msg: MeshMsg): Result {
        val f = msg.fields()
        if (f.size < 3) return Result.UNSIGNED
        val pubB64 = f[f.size - 2]
        val pub = runCatching { Base64.getDecoder().decode(pubB64) }.getOrNull()
        val sig = runCatching { Base64.getUrlDecoder().decode(f.last()) }.getOrNull()
        if (pub == null || pub.size != 32 || sig == null || sig.size != 64) return Result.UNSIGNED
        val signed = "${msg.type}|${msg.id}|" + msg.rest.substringBeforeLast('|')
        val ok = runCatching {
            Ed25519Signer().run {
                init(false, Ed25519PublicKeyParameters(pub, 0))
                val bytes = signed.toByteArray(Charsets.UTF_8)
                update(bytes, 0, bytes.size)
                verifySignature(sig)
            }
        }.getOrDefault(false)
        if (!ok) return Result.BAD_SIGNATURE

        val origin = msg.id.substringBefore('-')
        if (!PHONE_ID.matches(origin)) return Result.WRONG_SENDER
        val claimed = when (msg.type) {
            'A' -> f.getOrNull(1)       // A|id|hops|warningId|deviceId|time|pub|sig
            'H' -> f.getOrNull(0)       // H|id|hops|deviceId|time|...|pub|sig
            else -> origin
        }
        if (claimed != origin) return Result.WRONG_SENDER

        val known = pinned[origin]
        if (known == null) pinned[origin] = pubB64 else if (known != pubB64) return Result.KEY_CHANGED
        return Result.OK
    }

    /** Test hook. */
    internal fun forgetAll() = pinned.clear()

    private fun withoutHops(line: String): String {
        val p = line.split("|", limit = 4)
        return "${p[0]}|${p[1]}|${p[3]}"
    }
}
