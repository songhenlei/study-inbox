package org.studyinbox.mobile.data

import android.content.Context
import android.util.AtomicFile
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.studyinbox.mobile.core.DeviceOverview
import org.studyinbox.mobile.core.obj
import org.studyinbox.mobile.core.text
import java.io.File

class PcOverviewCache(context: Context) {
    private val file = AtomicFile(File(context.filesDir, "device-overview.json"))

    @Synchronized
    fun read(origin: String): DeviceOverview? = runCatching {
        val cached = Json.parseToJsonElement(file.readFully().toString(Charsets.UTF_8)) as JsonObject
        if (cached.text("origin") != origin) return null
        DeviceOverview.decode(checkNotNull(cached.obj("data")).toString(), checkNotNull(cached.text("fetched_at")))
    }.getOrNull()

    @Synchronized
    fun save(origin: String, overview: DeviceOverview) {
        val bytes = buildJsonObject {
            put("origin", origin)
            put("fetched_at", overview.fetchedAt)
            put("data", overview.payload)
        }.toString().toByteArray(Charsets.UTF_8)
        require(bytes.size <= 8 * 1024 * 1024) { "电脑返回的数据太大，无法保存到手机" }
        val output = file.startWrite()
        try {
            output.write(bytes)
            file.finishWrite(output)
        } catch (error: Exception) {
            file.failWrite(output)
            throw error
        }
    }
}
