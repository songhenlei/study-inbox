package org.studyinbox.mobile.core.sync

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import org.studyinbox.mobile.core.ApiErrorKind
import org.studyinbox.mobile.core.ApiException
import org.studyinbox.mobile.core.local.AgentFileBridge
import org.studyinbox.mobile.core.local.TaskIdentity
import org.studyinbox.mobile.core.pcTokenHeaders
import org.studyinbox.mobile.core.ApiParser
import org.studyinbox.mobile.core.HttpRequest
import org.studyinbox.mobile.core.HttpTransport
import org.studyinbox.mobile.core.ServerAddress
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.TransportException
import org.studyinbox.mobile.core.apiJson
import org.studyinbox.mobile.core.local.PcTaskTypes
import org.studyinbox.mobile.core.local.PendingOp
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit

@Serializable
data class DeviceOp(
    val op: String,
    val id: String,
    val status: String? = null,
)

@Serializable
data class DeviceSyncRequest(
    @SerialName("device_id") val deviceId: String,
    val platform: String,
    val claim: Boolean = false,
    val items: List<StudyTask>,
    val ops: List<DeviceOp>,
    @SerialName("client_time") val clientTime: String,
)

@Serializable
data class DeviceSyncResponse(
    val ok: Boolean = false,
    val platform: String = "",
    val owner: String? = null,
    val revision: Long = 0,
    @SerialName("server_time") val serverTime: String? = null,
    val items: List<StudyTask> = emptyList(),
    val ignored: List<String> = emptyList(),
    val deleted: List<String> = emptyList(),
    @SerialName("status_overrides") val statusOverrides: List<String> = emptyList(),
    @SerialName("owns_platform") val ownsPlatform: Boolean = false,
)

private val syncJson = Json {
    ignoreUnknownKeys = true
    encodeDefaults = true
    explicitNulls = false
}

object DeviceSyncClock {
    fun naive(millis: Long): String = Instant.ofEpochMilli(millis)
        .atOffset(ZoneOffset.ofHours(8))
        .toLocalDateTime()
        .withNano(0)
        .format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss"))

    fun offset(millis: Long): String = Instant.ofEpochMilli(millis)
        .atOffset(ZoneOffset.ofHours(8))
        .truncatedTo(ChronoUnit.SECONDS)
        .format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
}

/** `POST /api/device/sync` 客户端。失败不改本地库，由调用方保留 pending_ops。 */
class DeviceSyncClient(
    private val transport: HttpTransport,
    private val baseUrl: () -> String,
    private val token: () -> String,
) {
    fun encode(request: DeviceSyncRequest): String = syncJson.encodeToString(request)

    fun push(request: DeviceSyncRequest): DeviceSyncResponse {
        validate(request)
        val origin = origin()
        val headers = pcTokenHeaders(token())
        val response = try {
            transport.execute(
                HttpRequest(
                    method = "POST",
                    url = origin + "/api/device/sync",
                    body = encode(request),
                    timeoutMs = 60_000,
                    headers = headers,
                ),
            )
        } catch (error: TransportException) {
            throw ApiException(ApiErrorKind.NETWORK, "电脑暂时连不上，手机上的记录和未同步操作都还在。", cause = error)
        }
        if (response.status !in 200..299) {
            val message = when (response.status) {
                401, 403 -> "电脑拒绝了同步。请确认设置里的 token 与电脑 STUDY_INBOX_AGENT_TOKEN 一致，并且服务是 start.cmd lan。"
                422 -> "电脑没有接受这批任务：" + ApiParser.messageForStatus(response.status, response.body)
                else -> ApiParser.messageForStatus(response.status, response.body)
            }
            throw ApiException(ApiErrorKind.HTTP, message, response.status)
        }
        return decode(response.body, request.platform)
    }

    fun decode(body: String, platform: String): DeviceSyncResponse {
        val element = try {
            apiJson.parseToJsonElement(body)
        } catch (error: Exception) {
            throw ApiException(ApiErrorKind.PARSE, "电脑返回的同步结果无法解析")
        }
        if (element !is JsonObject || "items" !in element) {
            throw ApiException(ApiErrorKind.PARSE, "电脑返回的同步结果缺少任务列表")
        }
        val parsed = try {
            apiJson.decodeFromJsonElement(DeviceSyncResponse.serializer(), element)
        } catch (error: Exception) {
            throw ApiException(ApiErrorKind.PARSE, "电脑返回的同步结果无法解析")
        }
        if (!parsed.ok && element["ok"]?.toString() != "true") {
            throw ApiException(ApiErrorKind.PARSE, "电脑没有确认这次同步")
        }
        if (parsed.platform.isNotBlank() && parsed.platform != platform) {
            throw ApiException(ApiErrorKind.PARSE, "电脑返回的平台与请求不一致")
        }
        if (parsed.items.any { it.source != platform || it.id.isBlank() }) {
            throw ApiException(ApiErrorKind.PARSE, "电脑返回了不属于该平台的任务，手机没有改本地数据")
        }
        return parsed
    }

    fun requestFor(
        deviceId: String,
        platform: String,
        items: List<StudyTask>,
        ops: List<PendingOp>,
        millis: Long,
    ): DeviceSyncRequest {
        val sending = items.filter {
            it.type in PcTaskTypes.v1 && (it.nativeId != null || !it.id.matches(hashId) ||
                it.id == TaskIdentity.makeId(it.source, null, it.title, it.course, it.type))
        }
        val stayHome = items.asSequence().filter { it.type !in PcTaskTypes.v1 }.map { it.id }.toSet()
        return DeviceSyncRequest(
            deviceId = deviceId,
            platform = platform,
            items = sending,
            ops = ops.filter { it.taskId !in stayHome && it.op != AgentFileBridge.AGENT_QUEUE }.map { DeviceOp(op = it.op, id = it.taskId, status = it.status) },
            clientTime = DeviceSyncClock.offset(millis),
        )
    }

    private val hashId = Regex("[0-9a-f]{12}")

    private fun validate(request: DeviceSyncRequest) {
        if (request.platform.isBlank()) throw ApiException(ApiErrorKind.CONFIG, "平台代码无效")
        if (request.items.any { it.source != request.platform }) {
            throw ApiException(ApiErrorKind.CONFIG, "任务快照里有不属于该平台的记录，已取消发送")
        }
    }

    private fun origin(): String {
        val raw = baseUrl().trim()
        if (raw.isEmpty()) throw ApiException(ApiErrorKind.CONFIG, "还没有填写电脑地址")
        return when (val parsed = ServerAddress.normalize(raw)) {
            is org.studyinbox.mobile.core.AddressResult.Ok -> parsed.origin
            is org.studyinbox.mobile.core.AddressResult.Invalid -> throw ApiException(ApiErrorKind.CONFIG, parsed.message)
        }
    }
}
