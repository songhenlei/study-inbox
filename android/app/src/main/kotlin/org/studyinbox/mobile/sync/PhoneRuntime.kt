package org.studyinbox.mobile.sync

import android.content.Context
import org.studyinbox.mobile.core.local.LocalTaskBook
import org.studyinbox.mobile.core.local.PlatformCatalog
import org.studyinbox.mobile.core.sync.PhoneInboxModel
import org.studyinbox.mobile.core.sync.PlatformSessions
import org.studyinbox.mobile.data.SqliteTaskPersistence
import org.studyinbox.mobile.login.PlatformLoginActivity
import org.studyinbox.mobile.net.AndroidHttpTransport
import java.util.UUID

class AndroidSessions(private val book: LocalTaskBook) : PlatformSessions {
    override fun loggedIn(platform: String): Boolean {
        val cleared = book.meta("session.cleared.$platform") == "1"
        if (platform == "jw") return !cleared && book.meta("session.ok.jw") == "1"
        val spec = PlatformCatalog.get(platform) ?: return false
        val header = PlatformLoginActivity.cookieHeader(spec.cookieUrls)
        return PlatformCatalog.loggedIn(platform, header, cleared)
    }

    override fun markLoggedIn(platform: String) {
        book.putMeta("session.ok.$platform", "1")
        book.putMeta("session.cleared.$platform", "0")
    }

    override fun markLoggedOut(platform: String) {
        book.putMeta("session.ok.$platform", "0")
        book.putMeta("session.cleared.$platform", "1")
    }
}

class PhoneRuntime(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val urls = UrlHolder(prefs.getString(KEY_URL, "").orEmpty())
    private val tokens = TokenHolder(prefs.getString(KEY_TOKEN, "").orEmpty())
    val book = taskBook(app)
    val sessions = AndroidSessions(book)
    val model = PhoneInboxModel(
        book = book,
        sessions = sessions,
        fetcher = AndroidPlatformFetcher(app),
        transport = AndroidHttpTransport(),
        pcUrl = urls::get,
        pcToken = tokens::get,
        deviceId = deviceId(),
    )

    fun saveUrl(origin: String) {
        urls.set(origin)
        prefs.edit().putString(KEY_URL, origin).apply()
    }

    fun clearUrl() {
        urls.set("")
        prefs.edit().remove(KEY_URL).apply()
    }

    fun saveToken(token: String) {
        tokens.set(token)
        prefs.edit().putString(KEY_TOKEN, token).apply()
    }

    fun clearPlatformCookies(platform: String) {
        val spec = PlatformCatalog.get(platform) ?: return
        PlatformLoginActivity.clearCookies(spec.cookieUrls, spec.cookieNames)
    }

    private fun deviceId(): String {
        val existing = prefs.getString(KEY_DEVICE, null)
        if (!existing.isNullOrBlank()) return existing
        val created = "android-" + UUID.randomUUID().toString().replace("-", "").take(12)
        prefs.edit().putString(KEY_DEVICE, created).apply()
        return created
    }

    private class UrlHolder(initial: String) {
        @Volatile private var value: String = initial
        fun get(): String = value
        fun set(next: String) { value = next }
    }

    private class TokenHolder(initial: String) {
        @Volatile private var value: String = initial
        fun get(): String = value
        fun set(next: String) { value = next }
    }

    companion object {
        @Volatile private var sharedBook: LocalTaskBook? = null

        private fun taskBook(context: Context): LocalTaskBook = sharedBook ?: synchronized(this) {
            sharedBook ?: LocalTaskBook(SqliteTaskPersistence(context)).also { sharedBook = it }
        }

        const val PREFS = "study_inbox"
        const val KEY_URL = "base_url"
        const val KEY_TOKEN = "agent_token"
        const val KEY_DEVICE = "device_id"
    }
}
