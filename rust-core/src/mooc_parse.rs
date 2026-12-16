//! Pure normalization of previously obtained MOOC course and exam metadata.
//! This module never fetches a page, handles a session, or opens a link.

use chrono::{FixedOffset, TimeZone};
use serde_json::{Value, json};

const BASE: &str = "https://www.icourse163.org";

fn valid_slug(slug: &str) -> bool {
    let Some((school, id)) = slug.rsplit_once('-') else {
        return false;
    };
    !school.is_empty()
        && !id.is_empty()
        && slug.len() <= 160
        && school
            .bytes()
            .all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, b'_' | b'-'))
        && id.bytes().all(|ch| ch.is_ascii_digit())
}

fn optional_id(value: &Value) -> Option<String> {
    let id = match value {
        Value::String(id) => id.clone(),
        Value::Number(n) if n.is_u64() => n.to_string(),
        _ => return None,
    };
    (id.len() <= 32 && id.bytes().all(|ch| ch.is_ascii_digit()) && id.bytes().any(|ch| ch != b'0'))
        .then_some(id)
}

fn metadata_id(value: &Value) -> Option<String> {
    match value {
        Value::Number(n) if n.as_f64().is_some_and(|n| n != 0.0) => Some(n.to_string()),
        Value::String(s) if !s.is_empty() => Some(s.to_owned()),
        _ => None,
    }
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|n| n != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn pick<'a>(values: impl IntoIterator<Item = &'a Value>) -> Option<&'a Value> {
    values.into_iter().find(|v| truthy(v))
}

fn text(value: &Value) -> String {
    match value {
        Value::String(s) => s.trim().to_owned(),
        Value::Number(n) => n.to_string(),
        _ => String::new(),
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        Value::Number(n) => n.as_f64(),
        _ => None,
    }
}

#[cfg(test)]
fn integer(value: &Value) -> Option<i64> {
    match value {
        Value::Bool(b) => Some(i64::from(*b)),
        Value::Number(n) => n.as_i64(),
        _ => None,
    }
}

#[cfg(test)]
fn sortable_int(value: &Value) -> i64 {
    integer(value)
        .or_else(|| number(value).filter(|n| n.is_finite()).map(|n| n as i64))
        .or_else(|| value.as_str().and_then(|s| s.trim().parse().ok()))
        .unwrap_or(0)
}

#[cfg(test)]
fn sorted_objects(value: &Value) -> Vec<&Value> {
    let mut values: Vec<_> = arr(value).filter(|v| v.is_object()).collect();
    values.sort_by_key(|v| (sortable_int(&v["position"]), sortable_int(&v["id"])));
    values
}

fn arr(value: &Value) -> impl Iterator<Item = &Value> {
    value.as_array().into_iter().flatten()
}

fn true_field(v: &Value) -> bool {
    v.as_bool() == Some(true)
}
fn false_field(v: &Value) -> bool {
    v.as_bool() == Some(false)
}

#[cfg(test)]
fn flag_status(v: &Value) -> Option<&'static str> {
    match integer(v)? {
        5.. => Some("done"),
        0..=4 => Some("todo"),
        _ => None,
    }
}

#[cfg(test)]
fn quiz_score(v: &Value) -> bool {
    !v["userScore"].is_null() || !v["score"].is_null()
}

#[cfg(test)]
fn test_status(v: &Value) -> Option<&'static str> {
    match number(v) {
        Some(1.0 | 2.0) => Some("done"),
        Some(0.0) => Some("todo"),
        _ => None,
    }
}

#[cfg(test)]
fn unit_status(v: &Value, kind: &str) -> &'static str {
    if true_field(&v["finished"]) || true_field(&v["isLearned"]) {
        return "done";
    }
    if let Some(status) = flag_status(&v["viewStatus"]) {
        return status;
    }
    match number(&v["learnStatus"]) {
        Some(1.0) => return "done",
        Some(0.0) => return "todo",
        _ => {}
    }
    if let Some(progress) = number(&v["learnProgress"]) {
        if progress >= 100.0 {
            return "done";
        }
        if progress >= 0.0 {
            return "todo";
        }
    }
    if kind == "quiz" {
        if true_field(&v["submitted"]) || quiz_score(v) {
            return "done";
        }
        if let Some(status) = test_status(&v["testStatus"]) {
            return status;
        }
        if false_field(&v["submitted"]) {
            return "todo";
        }
    }
    if false_field(&v["finished"]) || false_field(&v["isLearned"]) {
        "todo"
    } else {
        "unknown"
    }
}

#[cfg(test)]
fn chapter_quiz_status(v: &Value) -> &'static str {
    let test = &v["test"];
    let tries = integer(&test["usedTryCount"]);
    if true_field(&v["finished"])
        || true_field(&v["submitted"])
        || quiz_score(v)
        || quiz_score(test)
        || tries.is_some_and(|tries| tries > 0)
    {
        return "done";
    }
    if let Some(status) = flag_status(&v["viewStatus"]).or_else(|| test_status(&v["testStatus"])) {
        return status;
    }
    if false_field(&v["finished"]) || false_field(&v["submitted"]) || tries == Some(0) {
        "todo"
    } else {
        "unknown"
    }
}

fn iso_timestamp(value: &Value) -> Option<String> {
    let time = number(value).or_else(|| value.as_str()?.trim().parse::<f64>().ok())?;
    if !time.is_finite() || time <= 0.0 {
        return None;
    }
    let secs = if time > 1e11 { time / 1000.0 } else { time };
    let mut whole = secs.trunc() as i64;
    let mut usec = (secs.fract() * 1e6).round_ties_even() as u32;
    if usec == 1_000_000 {
        whole = whole.checked_add(1)?;
        usec = 0;
    }
    let local = FixedOffset::east_opt(8 * 3600)?
        .timestamp_opt(whole, usec * 1000)
        .single()?;
    use chrono::Datelike;
    (1..=9999)
        .contains(&local.year())
        .then(|| local.format("%Y-%m-%dT%H:%M").to_string())
}

fn url_with_tid(path: &str, tid: Option<&str>) -> String {
    match tid {
        Some(tid) => format!("{BASE}{path}?tid={tid}"),
        None => format!("{BASE}{path}"),
    }
}

#[cfg(test)]
fn video_url(
    slug: &str,
    tid: Option<&str>,
    lesson: &str,
    unit: &str,
    chapter: Option<&str>,
) -> String {
    let mut url = url_with_tid(&format!("/mooc/learn/{slug}/content/{lesson}"), tid);
    url.push(if tid.is_some() { '&' } else { '?' });
    url.push_str("unitId=");
    url.push_str(unit);
    if let Some(cid) = chapter {
        url.push_str("&chapterId=");
        url.push_str(cid);
    }
    url
}

/// Convert exam listings only; URL is the course-wide list, never an exam URL.
pub(crate) fn parse_exam_list(
    course_slug: &str,
    course_name: &str,
    term_id: Option<&Value>,
    payload: &Value,
    now_iso: &str,
) -> Vec<Value> {
    if !valid_slug(course_slug) {
        return Vec::new();
    }
    let term = term_id.and_then(optional_id);
    let mut list_url = url_with_tid(&format!("/learn/{course_slug}"), term.as_deref());
    list_url.push_str("#/learn/examlist");
    let result = &payload["result"];
    let rows = if result.is_array() {
        result
    } else {
        &result["list"]
    };
    arr(rows).filter_map(|row| {
        let title = text(pick([&row["name"], &row["title"]])?);
        if title.is_empty() {
            return None;
        }
        let eid = metadata_id(&row["id"]).or_else(|| metadata_id(&row["examId"])).unwrap_or_else(|| title.clone());
        let due = pick([&row["deadline"], &row["endTime"]]).and_then(iso_timestamp);
        let start = pick([&row["startTime"], &row["releaseTime"]]).and_then(iso_timestamp);
        let status = if true_field(&row["finished"]) || true_field(&row["submitted"]) || !row["userScore"].is_null() {
            "done"
        } else if false_field(&row["finished"]) || false_field(&row["submitted"]) {
            "todo"
        } else {
            "unknown"
        };
        Some(json!({
            "source": "mooc", "native_id": format!("exam:{course_slug}:{eid}"),
            "type": "exam", "title": title, "course": course_name, "start_at": start, "due_at": due,
            "status": status, "url": list_url, "url_kind": "notice", "source_state": "ok",
            "last_synced_at": now_iso,
        }))
    }).collect()
}

#[cfg(test)]
fn new_next(no: usize, chapter_title: &str, item: &Value) -> Value {
    let mut next = json!({
        "chapter_no": no, "chapter_title": chapter_title, "kind": item["kind"],
        "title": item["title"], "status": item["status"], "url": item["url"],
    });
    if let Some(title) = item.get("section_title") {
        next["section_title"] = title.clone();
    }
    next
}

/// Normalize only chapter video and quiz metadata. Quiz links target the assessments list.
#[cfg(test)]
pub(crate) fn parse_term_dto(
    course_slug: &str,
    course_name: &str,
    payload: &Value,
    term_id: Option<&Value>,
) -> Option<Value> {
    if !valid_slug(course_slug) {
        return None;
    }
    let result = payload.get("result").unwrap_or(payload);
    let dto = result
        .get("mocTermDto")
        .filter(|v| v.is_object())
        .unwrap_or(result);
    let tid = pick(term_id.into_iter().chain([&dto["id"], &dto["termId"]])).and_then(optional_id);
    let tid_borrow = tid.as_deref();
    let name = if course_name.is_empty() {
        text(&dto["courseName"])
    } else {
        course_name.trim().to_owned()
    };
    if name.is_empty() {
        return None;
    }
    let open_url = format!(
        "{}#/learn/content",
        url_with_tid(&format!("/learn/{course_slug}"), tid_borrow)
    );
    let assessment = url_with_tid(
        &format!("/mooc/learn/{course_slug}/assessments"),
        tid_borrow,
    );
    let sorted = sorted_objects(&dto["chapters"]);
    let total_chapters = sorted.len();
    let mut chapters = Vec::new();
    let (mut total, mut done) = (0, 0);
    let (mut next_todo, mut next_unknown) = (None, None);
    for (idx, chapter) in sorted.into_iter().enumerate() {
        let no = idx + 1;
        let chapter_id = &chapter["id"];
        let mut title = text(&chapter["name"]);
        if title.is_empty() {
            title = format!("第 {no} 章");
        }
        let mut items = Vec::new();
        for lesson in sorted_objects(&chapter["lessons"]) {
            let lesson_name = text(&lesson["name"]);
            for unit in sorted_objects(&lesson["units"]) {
                let (kind, default) = match number(&unit["contentType"]) {
                    Some(1.0) => ("video", "视频"),
                    Some(5.0) => ("quiz", "章节测验"),
                    _ => continue,
                };
                let mut unit_title = text(&unit["name"]);
                if unit_title.is_empty() {
                    unit_title = if lesson_name.is_empty() {
                        default.to_owned()
                    } else {
                        lesson_name.clone()
                    };
                }
                let status = unit_status(unit, kind);
                let eff_lesson_id = pick([&unit["lessonId"], &lesson["id"]]).and_then(optional_id);
                let unit_id = optional_id(&unit["id"]);
                let url = match (kind, eff_lesson_id, unit_id) {
                    ("video", Some(lesson_id), Some(unit_id)) => {
                        let ch = pick([&unit["chapterId"], chapter_id]).and_then(optional_id);
                        video_url(course_slug, tid_borrow, &lesson_id, &unit_id, ch.as_deref())
                    }
                    _ => assessment.clone(),
                };
                let mut item =
                    json!({"kind": kind, "title": unit_title, "status": status, "url": url});
                if !lesson_name.is_empty() && lesson_name != unit_title {
                    item["section_title"] = json!(lesson_name);
                }
                items.push(item);
            }
        }
        for quiz in arr(&chapter["quizs"]).filter(|v| v.is_object()) {
            let mut quiz_title = text(&quiz["name"]);
            if quiz_title.is_empty() {
                quiz_title = format!("{title} 测验");
            }
            items.push(json!({
                "kind": "quiz", "title": quiz_title, "status": chapter_quiz_status(quiz), "url": assessment,
            }));
        }
        if items.is_empty() {
            continue;
        }
        total += items.len();
        for item in &items {
            match item["status"].as_str() {
                Some("done") => done += 1,
                Some("todo") if next_todo.is_none() => next_todo = Some(new_next(no, &title, item)),
                Some("unknown") if next_unknown.is_none() => {
                    next_unknown = Some(new_next(no, &title, item))
                }
                _ => {}
            }
        }
        chapters.push(json!({"no": no, "title": title, "items": items}));
    }
    (total > 0).then(|| {
        json!({
            "source": "mooc", "course_id": course_slug, "name": name, "clazz_id": tid,
            "enc": null, "open_url": open_url, "chapter_count": total_chapters,
            "items_total": total, "items_done": done, "next": next_todo.or(next_unknown),
            "chapters": chapters,
        })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const SLUG: &str = "SYNTHETIC-123";
    const NOW: &str = "2026-12-16T20:00:00";

    #[test]
    fn exam_timestamps_and_statuses_preserve_explicit_metadata() {
        let body = json!({"result": {"list":[
            {"id":1,"name":" 实验考试 ","deadline":1797436800000i64,
                "startTime":"1797433200","finished":false,
                "url":"https://example.invalid/exam-do-not-open"},
            {"examId":2,"title":"补考","deadline":"not-timestamp","userScore":0},
            {"name":"未发布成绩"},
            {"name":"  ","title":"old fallback should not be used"},
            false,
        ]}});
        let exams = parse_exam_list(SLUG, "示例课程", Some(&json!(99)), &body, NOW);
        assert_eq!(exams.len(), 3);
        assert_eq!(
            exams[0],
            json!({
                "source":"mooc","native_id":"exam:SYNTHETIC-123:1","type":"exam",
                "title":"实验考试","course":"示例课程","start_at":"2026-12-16T23:00",
                "due_at":"2026-12-17T00:00","status":"todo",
                "url":"https://www.icourse163.org/learn/SYNTHETIC-123?tid=99#/learn/examlist",
                "url_kind":"notice","source_state":"ok","last_synced_at":NOW,
            })
        );
        assert_eq!(exams[1]["due_at"], Value::Null);
        assert_eq!(exams[1]["status"], "done");
        assert_eq!(exams[2]["status"], "unknown");
        assert_eq!(exams[2]["native_id"], "exam:SYNTHETIC-123:未发布成绩");
    }

    #[test]
    fn exam_allows_both_list_envelopes_and_never_accepts_navigation_payload() {
        let body = json!({"result":[{"name":"考试","startTime":"NaN","deadline":1e300}]});
        assert!(parse_exam_list("SYNTHETIC-123/../../exam", "课", None, &body, NOW).is_empty());
        assert!(
            parse_exam_list(SLUG, "课", None, &json!({"result": {"list": "empty"}}), NOW)
                .is_empty()
        );
        let exams = parse_exam_list(SLUG, "课", Some(&json!("7#/examination")), &body, NOW);
        assert_eq!(
            exams[0]["url"],
            "https://www.icourse163.org/learn/SYNTHETIC-123#/learn/examlist"
        );
        assert_eq!(exams[0]["start_at"], Value::Null);
        assert_eq!(exams[0]["due_at"], Value::Null);
    }

    #[test]
    fn term_orders_chapters_and_clips_to_video_and_quiz_metadata() {
        let dto = json!({"result":{"mocTermDto":{
            "termId":"17","courseName":" 合成课 ",
            "chapters":[
                {"id":20,"position":2,"name":"二章","quizs":[{"name":"第二章测验","test":{"usedTryCount":1}}],
                    "lessons":[{"id":21,"position":9,"name":" 第二节 ","units":[
                        {"id":211,"position":2,"contentType":1,"name":" 弱证据视频 ","learnProgress":15,
                            "lessonId":31,"chapterId":30},
                        {"id":212,"position":1,"contentType":3,"name":"文档"},
                        {"id":213,"position":3,"contentType":5,"name":"随堂测验","submitted":true}
                    ]}]},
                {"id":10,"position":1,"name":"一章","lessons":[{"id":11,"name":"第一节","units":[
                    {"id":111,"contentType":1,"name":"无状态视频"}
                ]}]},
            ]
        }}});
        let term = parse_term_dto(SLUG, "", &dto, None).unwrap();
        assert_eq!(term["name"], "合成课");
        assert_eq!(term["chapter_count"], 2);
        assert_eq!(term["items_total"], 4);
        assert_eq!(term["items_done"], 2);
        assert_eq!(term["chapters"][0]["items"][0]["status"], "unknown");
        assert_eq!(term["chapters"][1]["items"][2]["status"], "done");
        assert_eq!(
            term["chapters"][1]["items"][1]["url"],
            "https://www.icourse163.org/mooc/learn/SYNTHETIC-123/assessments?tid=17"
        );
        assert_eq!(
            term["next"],
            json!({
                "chapter_no":2,"chapter_title":"二章","kind":"video",
                "title":"弱证据视频","status":"todo","section_title":"第二节",
                "url":"https://www.icourse163.org/mooc/learn/SYNTHETIC-123/content/31?tid=17&unitId=211&chapterId=30",
            })
        );
    }

    #[test]
    fn term_keeps_complete_and_unknown_courses_but_not_unsupported_content() {
        let chapter = |units| json!({"lessons":[{"id":1,"units":units}]});
        let dto = |units| json!({"chapters":[chapter(units)]});
        let done = dto(json!([{"id":2,"contentType":1,"viewStatus":5}]));
        let term = parse_term_dto(SLUG, "课", &done, Some(&json!(2))).unwrap();
        assert_eq!(term["clazz_id"], "2");
        assert_eq!(term["next"], Value::Null);
        let unknown = dto(json!([{"id":2,"contentType":1}]));
        let term = parse_term_dto(SLUG, "课", &unknown, None).unwrap();
        assert_eq!(term["next"]["status"], "unknown");
        assert_eq!(
            term["next"]["url"],
            "https://www.icourse163.org/mooc/learn/SYNTHETIC-123/content/1?unitId=2"
        );
        let malformed = dto(json!([{"id":"../exam/2","contentType":1},{"contentType":6}]));
        let term = parse_term_dto(SLUG, "课", &malformed, None).unwrap();
        assert_eq!(
            term["next"]["url"],
            "https://www.icourse163.org/mooc/learn/SYNTHETIC-123/assessments"
        );
        let empty = dto(json!([{"id":2,"contentType":6,"viewStatus":5}]));
        assert!(parse_term_dto(SLUG, "课", &empty, None).is_none());
    }
}
