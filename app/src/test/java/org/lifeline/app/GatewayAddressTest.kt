package org.lifeline.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.security.cert.CertificateException

/** What people type into "Laptop address" -> the URL the gateway calls (always HTTPS). */
class GatewayAddressTest {
    @Test fun usbDefault() = assertEquals("https://127.0.0.1:8443", GatewayClient.baseUrl(GatewayClient.USB_ADDRESS))
    @Test fun emptyMeansUsb() = assertEquals("https://127.0.0.1:8443", GatewayClient.baseUrl("  "))
    @Test fun wifiWithoutPortGets8443() = assertEquals("https://192.168.137.1:8443", GatewayClient.baseUrl("192.168.137.1"))
    @Test fun oldPlainHttpAddressIsUpgraded() =
        assertEquals("https://192.168.137.1:8443", GatewayClient.baseUrl("http://192.168.137.1:8000/"))
    @Test fun otherPortKeptButHttps() = assertEquals("https://10.0.0.5:9000", GatewayClient.baseUrl("http://10.0.0.5:9000/"))

    @Test fun pinWithoutCertificateRefuses() {
        assertThrows(CertificateException::class.java) {
            GatewayClient.pinnedTrust("00".repeat(32)).checkServerTrusted(emptyArray(), "ECDHE_ECDSA")
        }
    }
}
