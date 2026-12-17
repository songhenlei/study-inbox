package org.studyinbox.mobile.login

import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class YuketangLandingTest {
    private val wide = "width=1200, initial-scale=0.340, minimum-scale=0.2, maximum-scale=4, user-scalable=yes"

    @Test
    fun lockedLandingFitsAndOpensLoginInThisWebView() {
        val html = """
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1, user-scalable=no">
            <a href="/web" target="_blank" class="right loginweb">登录网页版</a>
        """.trimIndent()
        val rewritten = YuketangLanding.rewrite(html, wide)
        requireNotNull(rewritten)
        assertTrue(rewritten.contains("content=\"$wide\""))
        assertFalse(rewritten.contains("user-scalable=no"))
        assertFalse(rewritten.contains("target="))
        assertTrue(rewritten.contains("href=\"/web\""))
        assertTrue(rewritten.contains("登录网页版"))
    }

    @Test
    fun loginShellAndOtherPagesStayUntouched() {
        val shell = """
            <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, minimum-scale=1, user-scalable=no">
            <title>雨课堂网页版-登录</title>
        """.trimIndent()
        assertNull(YuketangLanding.rewrite(shell, wide))
        assertNull(YuketangLanding.rewrite("<form><input type=\"password\"></form>", wide))
    }
}
