package org.studyinbox.mobile.core.local

import java.net.URI

/** 五个平台的登录入口和会话判据，与 `adapters/login.py` 对齐。 */
data class PlatformSpec(
    val id: String,
    val label: String,
    val loginUrl: String,
    val homePrefix: String,
    val cookieNames: Set<String>,
    val cookieUrls: List<String>,
    val extraUrls: List<String> = emptyList(),
)

object PlatformCatalog {
    const val DESKTOP_UA =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"

    val ALL: List<PlatformSpec> = listOf(
        PlatformSpec(
            id = "yiban",
            label = "易班优课",
            loginUrl = "https://www.yiban.cn/login",
            homePrefix = "https://www.yiban.cn/",
            cookieNames = setOf("yiban_user_token", "user_token", "sessionid", "yiban_id", "user_id"),
            cookieUrls = listOf("https://www.yiban.cn/", "https://www.yooc.me/"),
            extraUrls = listOf("https://www.yooc.me/dashboard/mygroup"),
        ),
        PlatformSpec(
            id = "yuketang",
            label = "雨课堂",
            loginUrl = "https://www.yuketang.cn/web",
            homePrefix = "https://www.yuketang.cn/v2/web/index",
            cookieNames = setOf("sessionid"),
            cookieUrls = listOf("https://www.yuketang.cn/"),
        ),
        PlatformSpec(
            id = "jw",
            label = "教务",
            loginUrl = "https://jwglxt.zstu.edu.cn/sso/jasiglogin",
            homePrefix = "https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html",
            cookieNames = emptySet(),
            cookieUrls = listOf("https://jwglxt.zstu.edu.cn/", "https://sso.zstu.edu.cn/"),
        ),
        PlatformSpec(
            id = "mooc",
            label = "中国大学MOOC",
            loginUrl = "https://www.icourse163.org/member/login.htm",
            homePrefix = "",
            cookieNames = setOf("STUDY_SESS", "STUDY_INFO", "P_INFO"),
            cookieUrls = listOf("https://www.icourse163.org/"),
        ),
        PlatformSpec(
            id = "chaoxing",
            label = "学习通",
            loginUrl = "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com",
            homePrefix = "https://i.chaoxing.com/base",
            cookieNames = setOf("_uid", "uf"),
            cookieUrls = listOf(
                "https://i.chaoxing.com/",
                "https://mooc1.chaoxing.com/",
                "https://mooc1-api.chaoxing.com/",
                "https://passport2.chaoxing.com/",
            ),
        ),
    )

    fun get(id: String): PlatformSpec? = ALL.firstOrNull { it.id == id }

    /** 清过登录就是未登录，否则看会话 cookie。教务不走这里，它只认本地到达首页的标记。 */
    fun loggedIn(platform: String, cookieHeader: String, cleared: Boolean = false): Boolean {
        if (cleared) return false
        val spec = get(platform) ?: return false
        return cookieHeaderHas(cookieHeader, spec.cookieNames)
    }

    fun cookieExpirations(platform: String): List<Pair<String, String>> {
        val spec = get(platform) ?: return emptyList()
        if (platform != "jw") {
            return spec.cookieUrls.flatMap { url ->
                spec.cookieNames.flatMap { name -> expireCookieHeaders(url, name).map { url to it } }
            }
        }
        return listOf(
            Triple("https://jwglxt.zstu.edu.cn/jwglxt/", "JSESSIONID", "/jwglxt"),
            Triple("https://jwglxt.zstu.edu.cn/", "JSESSIONID", "/"),
            Triple("https://jwglxt.zstu.edu.cn/", "route", "/"),
            Triple("https://sso.zstu.edu.cn/", "SOURCEID_TGC", "/"),
            Triple("https://sso.zstu.edu.cn/", "SESSION", "/"),
        ).flatMap { (url, name, path) ->
            expireCookieHeaders(url, name, path, includeParentDomain = false).map { url to it }
        }
    }

    /** 让 CookieManager 既能清掉 host-only，也能清掉 Domain=.example.com 这种登录 cookie。 */
    fun expireCookieHeaders(url: String, name: String, path: String = "/", includeParentDomain: Boolean = true): List<String> {
        val base = "$name=; Max-Age=0; Path=$path"
        val host = runCatching { URI(url).host }.getOrNull()?.trim().orEmpty()
        if (host.isEmpty()) return listOf(base)
        val domains = linkedSetOf(host, ".$host")
        val parent = host.substringAfter('.', "")
        if (includeParentDomain && parent.contains('.')) domains += ".$parent"
        return listOf(base) + domains.map { "$base; Domain=$it" }
    }

    fun sessionReady(platform: String, url: String, cookieHeader: String): Boolean {
        val spec = get(platform) ?: return false
        if (cookieHeaderHas(cookieHeader, spec.cookieNames)) return true
        // homePrefix 是站点根（如 https://www.yiban.cn/）时会盖住 /login。登录页本身不算成功。
        if (homeReached(spec.homePrefix, url)) return true
        if (platform == "yiban" && (url.startsWith("https://www.yooc.me/group/") || url.startsWith("https://www.yooc.me/dashboard"))) {
            return true
        }
        return false
    }

    /** 停在 home 前缀上，且路径不是 `/login`、`/login?...`、`/login#...`、`/login/`。 */
    private fun homeReached(homePrefix: String, url: String): Boolean {
        if (homePrefix.isEmpty() || !url.startsWith(homePrefix)) return false
        val rest = url.substring(homePrefix.length)
        if (rest.isEmpty() || rest.startsWith("?") || rest.startsWith("#")) return true
        val path = rest.substringBefore('?').substringBefore('#')
        return path != "login" && path != "/login" && !path.startsWith("login/") && !path.startsWith("/login/")
    }

    fun cookieHeaderHas(header: String, names: Set<String>): Boolean {
        if (names.isEmpty() || header.isBlank()) return false
        val present = header.split(';').map { it.substringBefore('=').trim() }.toSet()
        return names.any { it in present }
    }

    fun cookieValue(header: String, name: String): String? =
        header.split(';')
            .map { it.trim() }
            .firstOrNull { it.startsWith("$name=") }
            ?.substringAfter('=')
            ?.takeIf { it.isNotEmpty() }
}
