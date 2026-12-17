package org.studyinbox.mobile.login

/**
 * 雨课堂官网用 `width=device-width, user-scalable=no`，桌面版顶栏的「登录网页版」会画到屏幕外。
 * 只改带 `loginweb` 的落地页；`/web` 登录壳仍用它自己的视口。
 */
internal object YuketangLanding {
    private val userScalableNo = Regex("""user-scalable\s*=\s*no""", RegexOption.IGNORE_CASE)
    private val viewportMeta = Regex(
        """<meta\b[^>]*\bname\s*=\s*(['"])viewport\1[^>]*>""",
        RegexOption.IGNORE_CASE,
    )
    private val contentAttr = Regex(
        """\bcontent\s*=\s*(['"])[^'"]*\1""",
        RegexOption.IGNORE_CASE,
    )
    private val loginAnchor = Regex(
        """<a\b[^>]*\bloginweb\b[^>]*>""",
        RegexOption.IGNORE_CASE,
    )
    private val blankTarget = Regex(
        """\s+target\s*=\s*(['"])_blank\1""",
        RegexOption.IGNORE_CASE,
    )

    /** 返回改过的 HTML；没有锁死视口或没有登录入口时返回 null，调用方应让 WebView 自己加载。 */
    fun rewrite(html: String, viewportContent: String): String? {
        if (!html.contains("loginweb") || !userScalableNo.containsMatchIn(html)) return null
        val widened = viewportMeta.replace(html) { match ->
            val tag = match.value
            if (!userScalableNo.containsMatchIn(tag)) return@replace tag
            val content = contentAttr.find(tag) ?: return@replace tag
            val quote = content.groupValues[1]
            tag.replaceRange(content.range, "content=$quote$viewportContent$quote")
        }
        val opened = loginAnchor.replace(widened) { match ->
            match.value.replace(blankTarget, "")
        }
        return opened.takeIf { it != html }
    }
}
