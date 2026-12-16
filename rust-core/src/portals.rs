//! Public browser entry points only. No credentials, deep links or requests.
//! Hosts correspond to the five providers in the compatibility registry.
use serde_json::{Value, json};

const ENTRIES: [(&str, &str, &str); 5] = [
    ("chaoxing", "学习通", "https://i.chaoxing.com/"),
    ("yiban", "易班", "https://www.yiban.cn/"),
    ("yuketang", "雨课堂", "https://www.yuketang.cn/"),
    ("jw", "学校教务", "https://jwglxt.zstu.edu.cn/"),
    ("mooc", "中国大学 MOOC", "https://www.icourse163.org/"),
];

pub(crate) fn list(demo: bool) -> Value {
    if demo {
        return json!([]);
    }
    Value::Array(ENTRIES.into_iter().map(|(source, label, url)| {
        json!({"source":source, "label":label, "url":url})
    }).collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn list_contains_only_public_https_roots_and_disappears_in_demo() {
        assert_eq!(list(true), json!([]));
        let entries = list(false);
        assert_eq!(entries.as_array().unwrap().len(), 5);
        for entry in entries.as_array().unwrap() {
            let url = entry["url"].as_str().unwrap();
            let host = url.strip_prefix("https://").unwrap().strip_suffix('/').unwrap();
            assert!(!host.contains(['/', '@', '?', '#', ':']));
        }
    }
}
