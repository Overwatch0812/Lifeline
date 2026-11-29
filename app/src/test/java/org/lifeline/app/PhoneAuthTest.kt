package org.lifeline.app

import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import java.security.MessageDigest

/** Phone signatures (same format as backend/phone_auth.py and backend/tests/conftest.py sign_line). */
class PhoneAuthTest {
    private fun key(label: String) =
        Ed25519PrivateKeyParameters(MessageDigest.getInstance("SHA-256").digest(label.toByteArray()), 0)

    private val b313 = key("test-phone-B313")
    private fun parse(line: String) = Protocol.parse(line)!!

    @Before fun reset() = PhoneAuth.forgetAll()

    @Test fun signedReportIsAccepted() {
        val m = parse(PhoneAuth.sign("M|B313-1|5|1800000000|52.5,13.4|fire on floor 2", b313))
        assertEquals(PhoneAuth.Result.OK, PhoneAuth.check(m))
        assertEquals("1800000000|52.5,13.4|fire on floor 2", m.body())
    }

    /** Byte-for-byte what backend/tests/conftest.py sign_line makes: both sides sign the same text. */
    @Test fun sameSignatureAsTheBackend() = assertEquals(
        "M|B313-1|5|1800000000|52.5,13.4|fire on floor 2|lQUY5XnsF8lLfDCGkOMod3nhD+zCDYvE5U7bGK3hhFw=|" +
            "18DgrsYGK1liP3SGwfelDnCHeuMzzgiwGq5B7HpWnDmCa7l8myCSjKiEdHBPV4uz_w6qM0Cu8GZ0z37r_Ws6CQ",
        PhoneAuth.sign("M|B313-1|5|1800000000|52.5,13.4|fire on floor 2", b313))

    @Test fun relayedCopyStillVerifies() {
        val m = parse(PhoneAuth.sign("M|B313-1|5|1800000000||hi", b313))
        assertEquals(PhoneAuth.Result.OK, PhoneAuth.check(parse(m.withHops(2))))
    }

    @Test fun changedTextIsRejected() {
        val forged = PhoneAuth.sign("M|B313-1|5|1800000000||all fine", b313).replace("all fine", "run")
        assertEquals(PhoneAuth.Result.BAD_SIGNATURE, PhoneAuth.check(parse(forged)))
    }

    @Test fun unsignedIsRejected() =
        assertEquals(PhoneAuth.Result.UNSIGNED, PhoneAuth.check(parse("M|B313-1|5|1800000000||hi")))

    @Test fun impostorWithAnotherKeyIsRejected() {
        PhoneAuth.check(parse(PhoneAuth.sign("M|B313-1|5|1800000000||real", b313)))
        val fake = PhoneAuth.sign("M|B313-2|5|1800000000||fake", key("impostor"))
        assertEquals(PhoneAuth.Result.KEY_CHANGED, PhoneAuth.check(parse(fake)))
    }

    @Test fun ackForAnotherPhoneIsRejected() =
        assertEquals(PhoneAuth.Result.WRONG_SENDER,
            PhoneAuth.check(parse(PhoneAuth.sign("A|B313-3|5|CP-1|17B9|1800000000", b313))))
}
