package org.lifeline.app

import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.security.MessageDigest
import java.util.Base64

/**
 * The phone's warning check. No key material is stored in this file: the test key is DERIVED at run
 * time from a public label (sha256), exactly as backend/tests/conftest.py derives its test key.
 *
 * Laptop and phone agree on the signed bytes: SIGNED_TEXT below is the same literal string that
 * backend/tests/test_signing.py::test_signed_text_matches_the_app_test checks the Python code produces.
 * The real key never appears in the repo.
 */
class WarningAuthTest {

    private companion object {
        const val SIGNED_TEXT =
            "W|CP-7|1800000000|1800003600|1800000000|52.52000,13.40500,500|FIRE|Leave building 4 now|critical"

        fun seed(label: String): ByteArray = MessageDigest.getInstance("SHA-256").digest(label.toByteArray())

        fun publicKeyB64(label: String): String =
            Base64.getEncoder().encodeToString(Ed25519PrivateKeyParameters(seed(label), 0).generatePublicKey().encoded)

        fun sign(label: String, text: String): String {
            val signer = Ed25519Signer().apply { init(true, Ed25519PrivateKeyParameters(seed(label), 0)) }
            val bytes = text.toByteArray(Charsets.UTF_8)
            signer.update(bytes, 0, bytes.size)
            return Base64.getUrlEncoder().withoutPadding().encodeToString(signer.generateSignature())
        }

        const val LABEL = "lifeline-test-signing-key"
    }

    private val testKey = publicKeyB64(LABEL)
    /** The mesh line: hops (5) goes after the id, the signature last. */
    private val signed = SIGNED_TEXT.replaceFirst("W|CP-7|", "W|CP-7|5|") + "|" + sign(LABEL, SIGNED_TEXT)
    private val issued = 1_800_000_000L
    private val expires = issued + 3600

    private fun check(line: String, key: String = testKey, now: Long = issued + 60) =
        WarningAuth.check(Protocol.parse(line)!!, key, now)

    @Test fun genuineWarningIsAccepted() =
        assertEquals(WarningAuth.Result.OK, check(signed))

    @Test fun relayedCopyWithFewerHopsStillPasses() {
        // every relay lowers hops; the signature does not cover hops
        val relayed = Protocol.parse(signed)!!.withHops(2)
        assertEquals(WarningAuth.Result.OK, check(relayed))
    }

    @Test fun changedTextIsRejected() =
        assertEquals(WarningAuth.Result.BAD_SIGNATURE,
            check(signed.replace("Leave building 4 now", "Stay inside building 4")))

    @Test fun changedSeverityAreaOrIdIsRejected() {
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(signed.replace("|critical|", "|low|")))
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(signed.replace("13.40500,500", "13.40500,50000")))
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(signed.replace("W|CP-7|", "W|CP-8|")))
    }

    @Test fun unsignedAndGarbageSignaturesAreRejected() {
        val unsigned = signed.substringBeforeLast('|') + "|UNSIGNED"
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(unsigned))
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(signed.substringBeforeLast('|') + "|" + "A".repeat(86)))
    }

    @Test fun anotherKeyIsRejected() {
        val otherKey = publicKeyB64("some-other-key")   // valid key, not the one that signed
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(signed, key = otherKey))
    }

    @Test fun signatureFromAnotherKeyIsRejected() {
        val forged = SIGNED_TEXT.replaceFirst("W|CP-7|", "W|CP-7|5|") + "|" + sign("attacker", SIGNED_TEXT)
        assertEquals(WarningAuth.Result.BAD_SIGNATURE, check(forged))
    }

    @Test fun missingKeyRejectsEverything() {
        assertEquals(WarningAuth.Result.NO_KEY, check(signed, key = ""))
        assertEquals(WarningAuth.Result.NO_KEY, check(signed, key = "short"))
    }

    @Test fun expiryAllowsClockDriftThenRejects() {
        assertEquals(WarningAuth.Result.OK, check(signed, now = expires + WarningAuth.CLOCK_GRACE_S))
        assertEquals(WarningAuth.Result.EXPIRED, check(signed, now = expires + WarningAuth.CLOCK_GRACE_S + 1))
    }

    @Test fun wrongFieldCountIsBadFormat() =
        assertEquals(WarningAuth.Result.BAD_FORMAT, check("W|CP-7|5|1800000000|1800003600|sig"))

    @Test fun fingerprintMatchesTheLaptopFormat() {
        assertEquals(8, WarningAuth.fingerprint(testKey)!!.length)
        assertNotNull(WarningAuth.fingerprint(testKey))
        assertNull(WarningAuth.fingerprint(""))
    }
}
