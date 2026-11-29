package org.lifeline.app

import android.content.Context
import kotlin.random.Random

/** Settings stored on the phone. */
class Prefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("lifeline", Context.MODE_PRIVATE)

    /** 4-character phone id, e.g. "7F3A". Created once, then fixed. Write it on a label on the phone. */
    val deviceId: String
        get() {
            p.getString("deviceId", null)?.let { return it }
            val id = "%04X".format(Random.nextInt(0x1000, 0x10000))
            p.edit().putString("deviceId", id).apply()
            return id
        }

    /** Next message id, e.g. "7F3A-12". Survives app restarts, so ids never repeat. */
    @Synchronized
    fun nextMessageId(): String {
        val n = p.getInt("counter", 0) + 1
        p.edit().putInt("counter", n).apply()
        return "$deviceId-$n"
    }

    var gatewayMode: Boolean
        get() = p.getBoolean("gatewayMode", false)
        set(v) = p.edit().putBoolean("gatewayMode", v).apply()

    var gatewayToken: String
        get() = p.getString("gatewayToken", "") ?: ""
        set(v) = p.edit().putString("gatewayToken", v.trim()).apply()

    /** Where the laptop is: 127.0.0.1:8000 over the USB cable, or its Wi-Fi address, e.g. 192.168.137.1:8000. */
    var laptopAddress: String
        get() = p.getString("laptopAddress", GatewayClient.USB_ADDRESS) ?: GatewayClient.USB_ADDRESS
        set(v) = p.edit().putString("laptopAddress", v.trim()).apply()

    /** Debug (guide step A7): never connect to this phone id, to force a multi-hop path. */
    var neverConnectTo: String
        get() = p.getString("neverConnectTo", "") ?: ""
        set(v) = p.edit().putString("neverConnectTo", v.trim().uppercase()).apply()

    var demoLat: Double
        get() = p.getString("demoLat", "52.52000")!!.toDoubleOrNull() ?: 52.52
        set(v) = p.edit().putString("demoLat", v.toString()).apply()

    var demoLon: Double
        get() = p.getString("demoLon", "13.40500")!!.toDoubleOrNull() ?: 13.405
        set(v) = p.edit().putString("demoLon", v.toString()).apply()
}
