use rusqlite::Connection;
use serde_json::{Value, json};

use crate::Result;

pub fn list(db: &Connection) -> Result<Value> {
    let mut stmt = db.prepare("
        WITH hidden AS (
            SELECT ref FROM ignored WHERE kind='course'
            UNION SELECT ref FROM deleted WHERE kind='course'
        )
        SELECT source, data, updated_at FROM online_courses c
        WHERE NOT EXISTS (SELECT 1 FROM hidden WHERE ref=c.source || '|' || c.name)")?;
    let mut rows = stmt.query([])?;
    let mut courses = Vec::new();
    let mut latest: Option<String> = None;
    while let Some(row) = rows.next()? {
        let Ok(data) = serde_json::from_str::<Value>(row.get_ref(1)?.as_str()?) else {
            continue;
        };
        let Some(course) = normalize(row.get_ref(0)?.as_str()?, &data) else {
            continue;
        };
        courses.push(course);
        let stamp: String = row.get(2)?;
        if !stamp.is_empty() && latest.as_ref().is_none_or(|old| &stamp > old) {
            latest = Some(stamp);
        }
    }
    courses.sort_by(|a, b| {
        let rank = |c: &Value| (c["next"].is_null(), c["next"]["chapter_no"].as_i64());
        rank(a)
            .cmp(&rank(b))
            .then_with(|| a["name"].as_str().cmp(&b["name"].as_str()))
    });
    Ok(json!({"courses": courses, "generated_at": latest}))
}

// The Python normalizer accepts numeric platform IDs and chapter numbers.
fn text(v: &Value) -> Option<String> {
    match v {
        Value::String(s) if !s.is_empty() => Some(s.trim().to_owned()),
        Value::Number(n) if n.as_f64() != Some(0.0) => Some(n.to_string()),
        Value::Bool(true) => Some("True".to_owned()),
        _ => None,
    }
}

fn nonempty(v: &Value) -> Option<String> {
    text(v).filter(|s| !s.is_empty())
}

fn integer(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => n.as_i64().or_else(|| n.as_f64().map(|f| f as i64)),
        Value::String(s) => s.trim().parse().ok(),
        Value::Bool(b) => Some(i64::from(*b)),
        _ => None,
    }
}

fn item(raw: &Value) -> Option<Value> {
    let fallback = match raw["kind"].as_str()? {
        "video" => "视频",
        "quiz" => "章节测验",
        _ => return None,
    };
    let status = match raw["status"].as_str() {
        Some(s @ ("todo" | "done")) => s,
        _ => "unknown",
    };
    let mut item = json!({
        "kind": raw["kind"], "title": nonempty(&raw["title"]).as_deref().unwrap_or(fallback),
        "status": status, "url": nonempty(&raw["url"]),
    });
    for key in ["section_no", "section_title"] {
        if let Some(value) = text(&raw[key]) {
            item[key] = Value::String(value);
        }
    }
    Some(item)
}

fn next_item(chapters: &[Value]) -> Option<Value> {
    // Even an earlier unknown does not take precedence over a definite todo.
    for status in ["todo", "unknown"] {
        for ch in chapters {
            let items = ch["items"].as_array()?;
            if let Some(item) = items.iter().find(|i| i["status"] == status) {
                let mut next = item.clone();
                next["chapter_no"] = ch["no"].clone();
                next["chapter_title"] = ch["title"].clone();
                for key in ["section_no", "section_title"] {
                    if next[key] == "" {
                        next.as_object_mut()?.remove(key);
                    }
                }
                return Some(next);
            }
        }
    }
    None
}

fn normalize(source: &str, raw: &Value) -> Option<Value> {
    let id = nonempty(&raw["course_id"])?;
    let name = nonempty(&raw["name"])?;
    let mut chapters = Vec::new();
    let (mut total, mut done) = (0, 0);
    for (index, ch) in raw["chapters"].as_array()?.iter().enumerate() {
        let Some(items) = ch["items"].as_array() else {
            continue;
        };
        let items: Vec<_> = items.iter().filter_map(item).collect();
        if items.is_empty() {
            continue;
        }
        let no = integer(&ch["no"]).unwrap_or(index as i64 + 1);
        let title = nonempty(&ch["title"]).unwrap_or_else(|| format!("第 {no} 章"));
        total += items.len() as i64;
        done += items.iter().filter(|i| i["status"] == "done").count() as i64;
        chapters.push(json!({"no": no, "title": title, "items": items}));
    }
    if chapters.is_empty() {
        return None;
    }
    chapters.sort_by_key(|ch| ch["no"].as_i64());
    // Valid platform totals may describe more tasks than the visible chapters.
    if let (Some(t), Some(d)) = (integer(&raw["items_total"]), integer(&raw["items_done"]))
        && t > 0
        && (0..=t).contains(&d)
    {
        (total, done) = (t, d);
    }
    let count = integer(&raw["chapter_count"])
        .unwrap_or(0)
        .max(chapters.len() as i64);
    Some(json!({
        "source": source, "course_id": id, "name": name,
        "clazz_id": nonempty(&raw["clazz_id"]), "enc": nonempty(&raw["enc"]),
        "open_url": nonempty(&raw["open_url"]), "chapter_count": count,
        "items_total": total, "items_done": done, "next": next_item(&chapters),
        "chapters": chapters,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn todo_precedes_unknown_and_only_valid_totals_override_counts() {
        let mut course = json!({
            "course_id": 42, "name": " 数学 ", "items_total": 10, "items_done": 5,
            "chapters": [
                {"no": "2", "items": [{"kind": "quiz", "status": "todo", "section_no": 3}]},
                {"no": 1, "items": [{"kind": "document"}, {"kind": "video"}]}
            ]
        });
        let first = normalize("mooc", &course).unwrap();
        assert_eq!(first["chapters"][0]["no"], 1);
        assert_eq!(first["next"]["chapter_no"], 2);
        assert_eq!(first["next"]["section_no"], "3");
        assert_eq!(first["items_total"], 10);
        course["items_done"] = json!(11);
        course["chapters"][0]["items"][0]["status"] = json!("done");
        let second = normalize("mooc", &course).unwrap();
        assert_eq!(second["items_total"], 2);
        assert_eq!(second["items_done"], 1);
        assert_eq!(second["next"]["status"], "unknown");
        assert_eq!(second["next"]["chapter_title"], "第 1 章");
    }
}
