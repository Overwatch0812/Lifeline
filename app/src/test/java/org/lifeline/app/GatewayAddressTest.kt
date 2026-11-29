package org.lifeline.app

import org.junit.Assert.assertEquals
import org.junit.Test

/** What people type into "Laptop address" -> the URL the gateway calls. */
class GatewayAddressTest {
    @Test fun usbDefault() = assertEquals("http://127.0.0.1:8000", GatewayClient.baseUrl(GatewayClient.USB_ADDRESS))
    @Test fun emptyMeansUsb() = assertEquals("http://127.0.0.1:8000", GatewayClient.baseUrl("  "))
    @Test fun wifiWithPort() = assertEquals("http://192.168.137.1:8000", GatewayClient.baseUrl("192.168.137.1:8000"))
    @Test fun wifiWithoutPortGets8000() = assertEquals("http://192.168.137.1:8000", GatewayClient.baseUrl("192.168.137.1"))
    @Test fun fullUrlKept() = assertEquals("http://10.0.0.5:9000", GatewayClient.baseUrl("http://10.0.0.5:9000/"))
}
