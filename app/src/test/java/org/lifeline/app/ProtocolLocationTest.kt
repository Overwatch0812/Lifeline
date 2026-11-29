package org.lifeline.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The real position in reports and heartbeats (must match backend/protocol.py). */
class ProtocolLocationTest {
    private val fix = Fix(18.520431, 73.856744, 9, 0)

    @Test fun reportCarriesThePosition() {
        val m = Protocol.parse(Protocol.report("17B9-1", fix, "help"))!!
        assertEquals("18.52043,73.85674", m.fields()[1])
        assertEquals("help", m.fields()[2])
    }

    @Test fun reportWithoutFixHasAnEmptyPosition() {
        val m = Protocol.parse(Protocol.report("17B9-1", null, "help"))!!
        assertEquals("", m.fields()[1])
        assertEquals("help", m.fields()[2])
    }

    @Test fun heartbeatCarriesPositionAndAccuracy() {
        val f = Protocol.parse(Protocol.heartbeat("17B9-2", "17B9", 80, 1, fix))!!.fields()
        assertEquals(listOf("17B9", "80", "1", "18.52043,73.85674,9"), listOf(f[0], f[2], f[3], f[4]))
    }

    @Test fun heartbeatWithoutFixEndsEmpty() {
        val line = Protocol.heartbeat("17B9-2", "17B9", 80, 1, null)
        assertTrue(line.endsWith("|80|1|"))
    }
}
