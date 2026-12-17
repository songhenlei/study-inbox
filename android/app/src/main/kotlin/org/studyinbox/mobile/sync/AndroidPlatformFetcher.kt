package org.studyinbox.mobile.sync

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.adapters.ChaoxingParser
import org.studyinbox.mobile.core.adapters.JwParser
import org.studyinbox.mobile.core.adapters.MoocParser
import org.studyinbox.mobile.core.adapters.YibanParser
import org.studyinbox.mobile.core.adapters.YuketangParser
import org.studyinbox.mobile.core.local.PlatformCatalog
import org.studyinbox.mobile.core.sync.FetchResult
import org.studyinbox.mobile.core.sync.PlatformFetcher
import java.io.IOException
import java.net.URLEncoder
import java.time.LocalDate
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

class AndroidPlatformFetcher(
    context: Context,
    private val pages: PageClient = PageClient(),
    private val htmlFallback: ((String) -> String?)? = WebViewHtmlLoader(context.applicationContext)::load,
) : PlatformFetcher {
    override fun fetch(platform: String, now: String): FetchResult = try {
        when (platform) {
            "yiban" -> yiban(now)
            "yuketang" -> yuketang(now)
            "jw" -> jw(now)
            "mooc" -> mooc(now)
            "chaoxing" -> chaoxing(now)
            else -> FetchResult.Failure("error", "未知平台")
        }
    } catch (error: FetchStop) {
        FetchResult.Failure(error.state, error.message ?: "同步失败")
    } catch (error: IOException) {
        if (platform == "jw") {
            FetchResult.Failure("needs_vpn", "连接教务系统失败。请连上校园网或 aTrust 零信任后再试。旧记录还在。")
        } else {
            FetchResult.Failure("error", "网络中断，旧记录还在。")
        }
    }

    private fun yiban(now: String): FetchResult {
        val joined = pages.get(
            "https://www.yooc.me/group/joined?_=${System.currentTimeMillis()}&page=1",
            mapOf("Referer" to "https://www.yooc.me/dashboard/mygroup"),
        )
        stopIfNeeded("yiban", joined)
        val groups = YibanParser.groups(joined.body).take(MAX_GROUPS)
        if (groups.isEmpty() && ("/login" in joined.url || joined.body.contains("登录"))) {
            stop("needs_reauth", "易班优课登录已过期，请在手机上重新登录。旧记录还在。")
        }
        val items = mutableListOf<StudyTask>()
        for ((id, name) in groups) {
            val homework = pages.get("https://www.yooc.me/group/$id/homeworks", mapOf("Referer" to "https://www.yooc.me/"))
            val exams = pages.get("https://www.yooc.me/group/$id/exams", mapOf("Referer" to "https://www.yooc.me/"))
            if (homework.status == 200 && "/login" in homework.url) stop("needs_reauth", "易班优课登录已过期，请在手机上重新登录。旧记录还在。")
            val rows = YibanParser.homeworks(homework.body)
            val details = linkedMapOf<String, String?>()
            for (row in rows.take(MAX_DETAILS)) {
                val href = row.href
                if (href.isBlank()) continue
                val url = if (href.startsWith("http")) href else "https://www.yooc.me" + if (href.startsWith("/")) href else "/$href"
                val detail = pages.get(url, mapOf("Referer" to "https://www.yooc.me/group/$id/homeworks"))
                details[url] = if (detail.status == 200) detail.body else null
            }
            items += YibanParser.tasks(id, name, homework.body, exams.body, details, now)
        }
        return FetchResult.Tasks(items)
    }

    private fun yuketang(now: String): FetchResult {
        val courses = pages.get(
            "https://www.yuketang.cn/v2/api/web/courses/list?identity=2",
            mapOf("Referer" to "https://www.yuketang.cn/v2/web/index", "Accept" to "application/json"),
        )
        stopIfNeeded("yuketang", courses)
        val rooms = YuketangParser.classrooms(courses.body)
            ?: stop("needs_reauth", "雨课堂登录已过期，请在手机上重新登录。旧记录还在。")
        val exams = pages.get(
            "https://www.yuketang.cn/api/v3/classroom/on-lesson-upcoming-exam",
            mapOf("Referer" to "https://www.yuketang.cn/v2/web/index", "Accept" to "application/json"),
        )
        val items = mutableListOf<StudyTask>()
        items += YuketangParser.tasksFromCourseList(rooms, now)
        if (exams.status == 200) items += YuketangParser.upcoming(exams.body, now)
        var skipped = 0
        for ((cid, display) in rooms.entries.take(MAX_ROOMS)) {
            val headers = classroomHeaders(cid, null)
            val skuBody = pages.get(
                "https://www.yuketang.cn/c27/online_courseware/course/classroom/$cid/0/sku_list/?term=latest&uv_id=2962&classroom_id=$cid",
                headers,
            )
            val sku = if (skuBody.status == 200) YuketangParser.skuId(skuBody.body) else null
            val todo = if (sku != null) {
                pages.get(
                    "https://www.yuketang.cn/c27/online_courseware/course/classroom/$cid/$sku/todo_list/?client_type=web",
                    classroomHeaders(cid, sku),
                ).let { if (it.status == 200) it.body else null }
            } else {
                null
            }
            val logs = pages.get(
                "https://www.yuketang.cn/v2/api/web/logs/learn/$cid?actype=-1&page=0&offset=50&sort=-1",
                classroomHeaders(cid, sku),
            )
            if (logs.status != 200 && todo == null) skipped += 1
            items += YuketangParser.activities(cid, display, todo, if (logs.status == 200) logs.body else null, now)
        }
        if (rooms.size > MAX_ROOMS) skipped += rooms.size - MAX_ROOMS
        val note = if (skipped > 0) "有 $skipped 门课这次没读全" else null
        return FetchResult.Tasks(items, note)
    }

    private fun jw(now: String): FetchResult {
        val today = LocalDate.now()
        val (xnm, xqm) = JwParser.guessTerm(today.year, today.monthValue)
        val form = "xnm=$xnm&xqm=$xqm&queryModel.showCount=50&queryModel.currentPage=1"
        val headers = mapOf(
            "Content-Type" to "application/x-www-form-urlencoded;charset=UTF-8",
            "X-Requested-With" to "XMLHttpRequest",
            "Accept" to "application/json, text/javascript, */*; q=0.01",
            "Referer" to JwParser.EXAM_NOTICE_URL,
        )
        val exams = pages.post(
            "https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?doType=query&gnmkdm=N358105",
            form,
            headers,
        )
        stopIfNeeded("jw", exams)
        val scores = pages.post(
            "https://jwglxt.zstu.edu.cn/jwglxt/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005",
            form,
            headers,
        )
        val batches = mutableMapOf<String, List<String>>()
        if (exams.body.contains("未放开") || exams.body.contains("不可查")) {
            val listed = pages.post(
                "https://jwglxt.zstu.edu.cn/jwglxt/ksglcommon/common_cxKsmcByXnxq.html?gnmkdm=N358105",
                "xnm=$xnm&xqm=$xqm",
                headers,
            )
            if (listed.status == 200) {
                for ((name, id) in JwParser.batchNames(listed.body)) {
                    val sessions = pages.post(
                        "https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxKssjByKsmc.html?gnmkdm=N358105",
                        "xnm=$xnm&xqm=$xqm&ksmcdmb_id=${URLEncoder.encode(id, Charsets.UTF_8)}",
                        headers,
                    )
                    if (sessions.status == 200) {
                        val times = JwParser.sessionTimes(sessions.body)
                        if (times.isNotEmpty()) batches[name] = times
                    }
                }
            }
        }
        val scoreBody = if (scores.status == 200) scores.body else null
        return FetchResult.Tasks(JwParser.exams(exams.body, scoreBody, batches, now))
    }

    private fun mooc(now: String): FetchResult {
        val jar = pages.cookieHeader("https://www.icourse163.org/")
        val csrf = PlatformCatalog.cookieValue(jar, "NTESSTUDYSI")
        if (csrf.isNullOrBlank() || !PlatformCatalog.cookieHeaderHas(jar, setOf("STUDY_SESS", "STUDY_INFO", "P_INFO"))) {
            stop("needs_reauth", "中国大学 MOOC 登录已过期，请在手机上重新登录。旧记录还在。")
        }
        val discovered = mutableListOf<org.studyinbox.mobile.core.adapters.MoocCourse>()
        val seen = mutableSetOf<String>()
        for (page in 1..MAX_MOOC_PAGES) {
            val body = pages.post(
                "https://www.icourse163.org/web/j/learnerCourseRpcBean.getMyLearnedCoursePanelList.rpc?csrfKey=${URLEncoder.encode(csrf, Charsets.UTF_8)}",
                "type=30&p=$page&psize=20&courseType=0",
                mapOf(
                    "Content-Type" to "application/x-www-form-urlencoded;charset=UTF-8",
                    "Referer" to "https://www.icourse163.org/",
                ),
            )
            stopIfNeeded("mooc", body)
            if (MoocParser.needsReauth(body.body)) stop("needs_reauth", "中国大学 MOOC 登录已过期，请在手机上重新登录。旧记录还在。")
            val (rows, more) = MoocParser.learnedCourses(body.body)
            for (row in rows) {
                if (row.slug in seen) continue
                seen += row.slug
                discovered += row
            }
            if (!more) break
        }
        val items = mutableListOf<StudyTask>()
        var missed = 0
        for (course in discovered.take(MAX_COURSES)) {
            val tid = course.termId
            if (tid.isNullOrBlank()) {
                missed += 1
                continue
            }
            val referer = "https://www.icourse163.org/learn/${course.slug}?tid=$tid"
            val exams = pages.post(
                "https://www.icourse163.org/web/j/courseBean.getNewExamList.rpc?csrfKey=${URLEncoder.encode(csrf, Charsets.UTF_8)}",
                "termId=${URLEncoder.encode(tid, Charsets.UTF_8)}",
                mapOf(
                    "Content-Type" to "application/x-www-form-urlencoded;charset=UTF-8",
                    "Referer" to referer,
                ),
            )
            if (exams.status == 200 && !MoocParser.needsReauth(exams.body)) {
                items += MoocParser.exams(course.slug, course.name.ifBlank { course.slug }, tid, exams.body, now)
            } else {
                missed += 1
            }
        }
        if (discovered.size > MAX_COURSES) missed += discovered.size - MAX_COURSES
        val note = if (missed > 0) "有 $missed 门课的考试没读到。章节视频不在这一版里" else "这一版只同步考试，不同步章节视频"
        return FetchResult.Tasks(items, note)
    }

    private fun chaoxing(now: String): FetchResult {
        val list = pages.get(
            "https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1",
            mapOf("Referer" to "https://i.chaoxing.com/"),
        )
        stopIfNeeded("chaoxing", list)
        val courses = ChaoxingParser.courses(list.body)
            ?: stop("needs_reauth", "学习通登录已过期，请在手机上重新登录。旧记录还在。")
        val items = mutableListOf<StudyTask>()
        var missed = 0
        for (course in courses.take(MAX_COURSES)) {
            val middleUrl = ChaoxingParser.middleUrl(course)
            var page = pages.get(middleUrl, mapOf("Referer" to "https://i.chaoxing.com/"))
            if (ChaoxingParser.looksLikeLogin(page.url, page.body)) {
                stop("needs_reauth", "学习通登录已过期，请在手机上重新登录。旧记录还在。")
            }
            var html = page.body
            var work = ChaoxingParser.workUrl(course, html, page.url)
            if (work == null) {
                val fallback = htmlFallback?.invoke(middleUrl)
                if (!fallback.isNullOrBlank()) {
                    html = fallback
                    work = ChaoxingParser.workUrl(course, html, middleUrl)
                }
            }
            if (work == null) {
                missed += 1
            } else {
                val workPage = pages.get(work, mapOf("Referer" to middleUrl))
                if (workPage.status == 200 && !ChaoxingParser.looksLikeLogin(workPage.url, workPage.body)) {
                    items += ChaoxingParser.works(workPage.body, course, now)
                } else {
                    missed += 1
                }
            }
            val examUrl = ChaoxingParser.examListUrl(course, html)
            if (examUrl != null) {
                val examPage = pages.get(examUrl, mapOf("Referer" to middleUrl))
                if (examPage.status == 200 && !ChaoxingParser.looksLikeLogin(examPage.url, examPage.body)) {
                    items += ChaoxingParser.exams(examPage.body, course, now)
                }
            }
        }
        if (courses.size > MAX_COURSES) missed += courses.size - MAX_COURSES
        val note = if (missed > 0) "有 $missed 门课缺少作业 enc，HTTP 和页面都没读到" else null
        return FetchResult.Tasks(items, note)
    }

    private fun classroomHeaders(cid: String, sku: String?): Map<String, String> {
        val headers = linkedMapOf(
            "Referer" to "https://www.yuketang.cn/v2/web/studentLog/$cid?university_id=2962&platform_id=3",
            "xtbz" to "ykt",
            "xt-agent" to "web",
            "uv-id" to "2962",
            "university-id" to "2962",
            "classroom-id" to cid,
            "Accept" to "application/json",
        )
        if (sku != null) headers["sku-id"] = sku
        return headers
    }

    private fun stopIfNeeded(platform: String, page: Page) {
        val body = page.body
        if (page.status == 483 || "仅限内网" in body || "零信任" in body) {
            stop("needs_vpn", "需要连接校园网或零信任（aTrust）。旧记录还在。")
        }
        if (page.status == 401 || page.status == 403) {
            stop("needs_reauth", "${PlatformCatalog.get(platform)?.label ?: platform}登录已过期，请在手机上重新登录。旧记录还在。")
        }
        if (platform == "jw" && ("sso.zstu.edu.cn/login" in page.url || "login_slogin" in page.url)) {
            stop("needs_reauth", "教务登录已过期，请在手机上重新登录。旧记录还在。")
        }
        if (platform == "chaoxing" && "passport2.chaoxing.com" in page.url) {
            stop("needs_reauth", "学习通登录已过期，请在手机上重新登录。旧记录还在。")
        }
    }

    private fun stop(state: String, message: String): Nothing = throw FetchStop(state, message)

    private class FetchStop(val state: String, message: String) : RuntimeException(message)

    private companion object {
        const val MAX_GROUPS = 30
        const val MAX_DETAILS = 40
        const val MAX_ROOMS = 12
        const val MAX_COURSES = 12
        const val MAX_MOOC_PAGES = 4
    }
}

class PageClient(
    private val client: OkHttpClient = OkHttpClient.Builder()
        .followRedirects(true)
        .followSslRedirects(true)
        .retryOnConnectionFailure(false)
        .callTimeout(25, TimeUnit.SECONDS)
        .build(),
) {
    fun cookieHeader(url: String): String = CookieManager.getInstance().getCookie(url).orEmpty()

    fun get(url: String, headers: Map<String, String>): Page = execute("GET", url, null, headers)

    fun post(url: String, form: String, headers: Map<String, String>): Page = execute("POST", url, form, headers)

    private fun execute(method: String, url: String, form: String?, headers: Map<String, String>): Page {
        val body = form?.toRequestBody("application/x-www-form-urlencoded;charset=UTF-8".toMediaType())
        val builder = Request.Builder().url(url).header("User-Agent", PlatformCatalog.DESKTOP_UA)
        val cookie = cookieHeader(url)
        if (cookie.isNotBlank()) builder.header("Cookie", cookie)
        headers.forEach { (name, value) -> builder.header(name, value) }
        builder.method(method, if (method == "POST") body ?: "".toRequestBody(null) else null)
        client.newCall(builder.build()).execute().use { response ->
            return Page(response.code, response.request.url.toString(), response.body?.string().orEmpty())
        }
    }
}

data class Page(val status: Int, val url: String, val body: String)

class WebViewHtmlLoader(private val context: Context) {
    fun load(url: String): String? {
        val latch = CountDownLatch(1)
        val out = AtomicReference<String?>(null)
        val holder = AtomicReference<WebView?>(null)
        Handler(Looper.getMainLooper()).post {
            try {
                val web = WebView(context)
                holder.set(web)
                web.settings.javaScriptEnabled = true
                web.settings.domStorageEnabled = true
                web.settings.userAgentString = PlatformCatalog.DESKTOP_UA
                CookieManager.getInstance().setAcceptCookie(true)
                CookieManager.getInstance().setAcceptThirdPartyCookies(web, true)
                web.webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView, finishedUrl: String) {
                        view.evaluateJavascript("document.documentElement.outerHTML") { raw ->
                            out.set(decodeJs(raw))
                            view.destroy()
                            latch.countDown()
                        }
                    }
                }
                web.loadUrl(url)
            } catch (error: Exception) {
                latch.countDown()
            }
        }
        val finished = latch.await(20, TimeUnit.SECONDS)
        if (!finished) Handler(Looper.getMainLooper()).post { holder.get()?.destroy() }
        return out.get()
    }

    private fun decodeJs(raw: String?): String? {
        if (raw.isNullOrBlank() || raw == "null") return null
        return runCatching {
            val element = Json.parseToJsonElement(raw)
            (element as? JsonPrimitive)?.contentOrNull
        }.getOrNull()
    }
}
