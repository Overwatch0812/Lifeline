package org.lifeline.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The phone's warning check against a line SIGNED BY THE BACKEND'S PYTHON CODE (backend/signing.py,
 * protocol.Warning.signed_part) with a fixed test key, so these tests prove laptop and phone agree
 * on the exact bytes that are signed. Test key only: the real key never appears in the repo.
 */
class WarningAuthTest {

    private val testKey = "A6EHv/POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg="
    private val signed = "W|CP-7|5|1800000000|1800003600|1800000000|52.52000,13.40500,500|FIRE|" +
        "Leave building 4 now|critical|" +
        "AMH2yTCRKP3lqltY5OP-TTsQ4tGmFngaIvN_UI-CGvgZ6shmLi5EolMtNTlvn1W5u3Kbei-I7plQY8rz3sk6CQ"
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
        val otherKey = "X/kwTm1imRPA0DUhQzvQDeiSo37S0bwuogDquv1rBuN="   // valid shape, different key
        val r = check(signed, key = otherKey)
        assert(r == WarningAuth.Result.BAD_SIGNATURE || r == WarningAuth.Result.NO_KEY) { r }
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
