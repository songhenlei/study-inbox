use std::collections::{BTreeSet, HashMap};

use rusqlite::Connection;
use serde_json::{Value, json};
use unicode_normalization::UnicodeNormalization;

use crate::{Result, store};

pub fn list(db: &Connection) -> Result<Value> {
    let rows = store::rows(db, "
        SELECT id, day, start, end, name, weeks, room, teacher, kch, credit, note, source, updated_at
        FROM timetable ORDER BY day, start, end, id")?;
    let mut entries: Vec<Value> = Vec::new();
    let mut positions = HashMap::new();
    for mut row in rows {
        let key = ["day", "start", "end", "name", "room", "source", "kch", "credit"]
            .map(|field| row[field].clone());
        let weeks = row["weeks"].as_str().ok_or("missing timetable weeks")?;
        let numbers = week_numbers(weeks).ok_or("invalid timetable weeks")?;
        let pos = *positions.entry(key).or_insert(entries.len());
        if pos == entries.len() {
            row["week_numbers"] = json!(numbers);
            entries.push(row);
        } else {
            let entry = entries[pos].as_object_mut().ok_or("expected timetable entry")?;
            let alternate = json!({
                "weeks": weeks, "teacher": row["teacher"], "week_numbers": numbers, "note": row["note"]
            });
            for (key, value) in [("alternates", alternate), ("alternate_ids", row["id"].clone())] {
                entry
                    .entry(key)
                    .or_insert_with(|| json!([]))
                    .as_array_mut()
                    .ok_or("expected timetable alternates")?
                    .push(value);
            }
        }
    }
    Ok(Value::Array(entries))
}

fn week_numbers(weeks: &str) -> Option<Vec<u8>> {
    let text: String = weeks.nfkc().filter(|c| !c.is_whitespace()).collect();
    let mut numbers = BTreeSet::new();
    for part in text.split([',', '、', ';']) {
        let part = match part {
            "每周" => "1-53",
            "单周" => "1-53单",
            "双周" => "1-53双",
            _ => part,
        };
        let (part, parity) = ["(单周)", "(单)", "单周", "单", "(双周)", "(双)", "双周", "双"]
            .into_iter()
            .find_map(|suffix| {
                let range = part.strip_suffix(suffix)?;
                Some((range, Some(u8::from(suffix.contains('单')))))
            })
            .unwrap_or((part, None));
        let part = part.strip_prefix('第').unwrap_or(part);
        let part = part.strip_suffix('周').unwrap_or(part);
        let (start, end) = part.split_once(['-', '~', '至', '—', '–']).unwrap_or((part, part));
        let number = |s: &str| -> Option<u8> {
            if s.len() > 2 || !s.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            s.parse().ok()
        };
        let (start, end) = (number(start)?, number(end)?);
        if start == 0 || end > 53 || start > end {
            return None;
        }
        numbers.extend((start..=end).filter(|n| parity.is_none_or(|p| n % 2 == p)));
    }
    (!numbers.is_empty()).then(|| numbers.into_iter().collect())
}

#[cfg(test)]
mod tests {
    use super::week_numbers;

    #[test]
    fn mixed_ranges() {
        assert_eq!(
            week_numbers("第２至９周（单周），12周、5 ; ４~６双周"),
            Some(vec![3, 4, 5, 6, 7, 9, 12])
        );
        assert_eq!(week_numbers("每周").unwrap().len(), 53);
        assert_eq!(week_numbers("单周").unwrap().len(), 27);
        assert_eq!(week_numbers("双周").unwrap().len(), 26);
        for bad in ["", "8-3周", "1-54", "1周(双)", "2周,坏数据"] {
            assert_eq!(week_numbers(bad), None);
        }
    }
}
