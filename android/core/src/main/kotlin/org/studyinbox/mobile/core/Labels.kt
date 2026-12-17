package org.studyinbox.mobile.core

import java.time.Instant

fun sourceLabel(source: String): String = when (source) {
    "chaoxing", "xuexitong" -> "学习通"
    "yiban" -> "易班优课"
    "yuketang" -> "雨课堂"
    "jw", "jiaowu", "jwxt" -> "教务"
    "mooc" -> "中国大学MOOC"
    "manual" -> "手动"
    else -> source.ifBlank { "未知平台" }
}

fun typeLabel(type: String): String = when (type) {
    "homework" -> "作业"
    "exam" -> "考试"
    "notice" -> "通知"
    "course" -> "课程"
    else -> type.ifBlank { "事务" }
}

fun statusLabel(status: String): String = when (status) {
    "todo" -> "未完成"
    "done" -> "已完成"
    "unknown" -> "待确认"
    else -> status.ifBlank { "未知状态" }
}

fun urlKindLabel(kind: String?): String = when (kind) {
    "detail" -> "详情页"
    "course" -> "课程页"
    "notice" -> "通知"
    "none", null, "" -> "无链接"
    else -> kind
}

fun sourceStateLabel(state: String?): String = when (state) {
    "ok" -> "正常"
    "stale" -> "数据可能过期"
    "needs_reauth" -> "登录已失效"
    "manual" -> "手动添加"
    null, "" -> "未知"
    else -> state
}

fun statusFilterLabel(filter: StatusFilter): String = when (filter) {
    StatusFilter.ALL -> "全部"
    StatusFilter.UNFINISHED -> "未完成"
    StatusFilter.DONE -> "已完成"
    StatusFilter.UNKNOWN -> "待确认"
    StatusFilter.WITHIN_WEEK -> "7 天内"
}

fun typeFilterLabel(filter: TypeFilter): String = when (filter) {
    TypeFilter.ALL -> "全部"
    TypeFilter.HOMEWORK -> "作业"
    TypeFilter.EXAM -> "考试"
    TypeFilter.NOTICE -> "通知"
    TypeFilter.COURSE -> "课程"
}

fun dueText(task: StudyTask, now: Long): String {
    val due = BeijingTime.parse(task.dueAt)
    if (due == null) {
        val hint = task.dueDateHint?.trim().orEmpty()
        return if (hint.isEmpty()) "无截止时间" else "截止日期待定：$hint"
    }
    val date = Instant.ofEpochMilli(due).atOffset(BeijingTime.ZONE)
    val stamp = "%02d-%02d %02d:%02d".format(date.monthValue, date.dayOfMonth, date.hour, date.minute)
    val delta = due - now
    val abs = kotlin.math.abs(delta)
    val days = abs / BeijingTime.DAY
    val hours = (abs % BeijingTime.DAY) / BeijingTime.HOUR
    return if (delta < 0) {
        val amount = when {
            days > 0 -> "$days 天"
            hours > 0 -> "$hours 小时"
            else -> "不足 1 小时"
        }
        "$stamp · 已过期 $amount"
    } else {
        val parts = listOfNotNull(
            if (days > 0) "$days 天" else null,
            if (hours > 0) "$hours 小时" else null,
        )
        if (parts.isEmpty()) "$stamp · 还剩不到 1 小时" else "$stamp · 还剩 ${parts.joinToString(" ")}"
    }
}

fun syncedAgo(value: String?, now: Long): String? {
    val time = BeijingTime.parse(value) ?: return null
    if (time > now) return "刚刚"
    val days = BeijingTime.calendarDays(time, now)
    if (days == 1L) return "昨天"
    if (days > 1) return "$days 天前"
    val minutes = ((now - time) / 60_000).coerceAtLeast(0)
    return when {
        minutes < 1 -> "刚刚"
        minutes < 60 -> "$minutes 分钟前"
        else -> "${minutes / 60} 小时前"
    }
}

fun syncStatusText(item: PlatformAdapter, now: Long): String {
    val state = item.sync
    return when (state?.state) {
        "running" -> "正在同步"
        "needs_reauth" -> "登录已过期 · 旧记录还在"
        "needs_vpn" -> "需要连接校园网或零信任（aTrust） · 旧记录还在"
        "error" -> {
            val last = syncedAgo(state.lastSuccessAt, now)?.let { " · 上次成功 $it" }.orEmpty()
            val reason = state.error?.takeIf { it.isNotBlank() }?.let { "：$it" }.orEmpty()
            "同步失败 · 旧记录还在$last$reason"
        }
        "ok" -> "同步成功 · 本次读到 ${state.count ?: 0} 条"
        else -> if (item.loggedIn) "已登录 · 还没同步过" else "未登录"
    }
}

fun clockText(value: String?): String {
    val millis = BeijingTime.parse(value) ?: return value?.trim()?.takeIf { it.isNotEmpty() } ?: "无"
    val date = Instant.ofEpochMilli(millis).atOffset(BeijingTime.ZONE)
    return "%02d-%02d %02d:%02d".format(date.monthValue, date.dayOfMonth, date.hour, date.minute)
}

fun openLinkLabel(kind: String?): String = when (kind) {
    "course" -> "打开课程页"
    "notice" -> "打开通知"
    else -> "打开平台详情"
}
