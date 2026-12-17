package org.studyinbox.mobile.core

import java.net.Inet4Address
import java.net.InetAddress
import java.net.URI

sealed class AddressResult {
    data class Ok(
        val origin: String,
        val trustedNetwork: Boolean,
        val warning: String?,
    ) : AddressResult()

    data class Invalid(val message: String) : AddressResult()
}

object ServerAddress {
    fun normalize(raw: String): AddressResult {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return AddressResult.Invalid("请填写电脑上的服务地址")
        if (trimmed.any { it.isWhitespace() }) return AddressResult.Invalid("地址里不能有空格")
        if (trimmed.contains('\\')) return AddressResult.Invalid("地址无法识别")
        val text = if ("://" in trimmed) trimmed else "http://$trimmed"
        val uri = try {
            URI(text)
        } catch (error: Exception) {
            return AddressResult.Invalid("地址无法识别")
        }
        val scheme = uri.scheme?.lowercase()
        if (scheme != "http" && scheme != "https") {
            return AddressResult.Invalid("只支持 http 或 https 地址")
        }
        if (!uri.userInfo.isNullOrEmpty()) return AddressResult.Invalid("地址里不能包含用户名或密码")
        if (!uri.rawQuery.isNullOrEmpty() || !uri.rawFragment.isNullOrEmpty()) {
            return AddressResult.Invalid("地址里不需要查询参数或锚点")
        }
        val host = uri.host?.trim().orEmpty()
        if (host.isEmpty() || host.contains(':')) return AddressResult.Invalid("请使用 IPv4 地址或域名")
        if (host.matches(Regex("""\d+\.\d+\.\d+\.\d+""")) && parseIpv4(host) == null) {
            return AddressResult.Invalid("IP 地址格式不正确")
        }
        val path = uri.path.orEmpty()
        if (path.isNotEmpty() && path != "/" && path != "/web" && path != "/web/") {
            return AddressResult.Invalid("只需要服务根地址，例如 http://192.168.1.8:8789")
        }
        val port = uri.port
        if (port == 0) return AddressResult.Invalid("端口不正确")
        val origin = when {
            port == -1 || (scheme == "http" && port == 80) || (scheme == "https" && port == 443) ->
                "$scheme://$host"
            else -> "$scheme://$host:$port"
        }
        val trusted = trustedNetwork(host)
        val warning = if (trusted) {
            null
        } else {
            "这个地址不在本机、局域网或 Tailscale 范围内。请确认它是你自己的演示服务。HTTP 没有加密，不要在不可信网络使用。"
        }
        return AddressResult.Ok(origin, trusted, warning)
    }

    fun trustedNetwork(host: String): Boolean {
        val name = host.lowercase()
        if (name == "localhost" || name.endsWith(".ts.net")) return true
        val ip = parseIpv4(name) ?: return false
        if (ip.isLoopbackAddress || ip.isSiteLocalAddress || ip.isLinkLocalAddress) return true
        val bytes = ip.address
        val first = bytes[0].toInt() and 0xFF
        val second = bytes[1].toInt() and 0xFF
        return first == 100 && second in 64..127
    }

    private fun parseIpv4(host: String): Inet4Address? {
        val parts = host.split('.')
        if (parts.size != 4) return null
        if (parts.any { part -> part.isEmpty() || part.any { !it.isDigit() } }) return null
        if (parts.any { it.length > 1 && it.startsWith('0') }) return null
        val numbers = parts.map { it.toIntOrNull() ?: return null }
        if (numbers.any { it !in 0..255 }) return null
        val packed = ByteArray(4) { index -> numbers[index].toByte() }
        return InetAddress.getByAddress(packed) as? Inet4Address
    }
}
