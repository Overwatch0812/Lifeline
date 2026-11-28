package org.lifeline.app

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/**
 * Contract 7 — one JSON line per event in mesh_log.jsonl:  t · device · event · msg · hops
 * (plus "from" and "detail" when known).
 *
 * File: /sdcard/Android/data/org.lifeline.app/files/mesh_log.jsonl
 * Pull: adb -s SERIAL pull /sdcard/Android/data/org.lifeline.app/files/mesh_log.jsonl mesh_logs/SERIAL.jsonl
 *
 * CHECK against tools/load_mesh_logs.py: we write t as epoch MILLISECONDS.
 */
class MeshLog(context: Context, private val deviceId: String) {

    private val file = File(context.getExternalFilesDir(null) ?: context.filesDir, "mesh_log.jsonl")
    private val io = Executors.newSingleThreadExecutor()

    /** Optional: the screen shows the last lines. */
    var onLine: ((String) -> Unit)? = null

    fun write(
        event: String,
        msgId: String? = null,
        hops: Int? = null,
        from: String? = null,
        detail: String? = null,
    ) {
        val json = JSONObject().apply {
            put("t", System.currentTimeMillis())
            put("device", deviceId)
            put("event", event)
            put("msg", msgId ?: JSONObject.NULL)
            put("hops", hops ?: JSONObject.NULL)
            if (from != null) put("from", from)
            if (detail != null) put("detail", detail)
        }.toString()

        io.execute { runCatching { file.appendText(json + "\n") } }

        val short = buildString {
            append(event)
            if (msgId != null) append(" ").append(msgId)
            if (hops != null) append(" hops=").append(hops)
            if (from != null) append(" from=").append(from)
            if (detail != null) append(" ").append(detail)
        }
        onLine?.invoke(short)
    }
}
