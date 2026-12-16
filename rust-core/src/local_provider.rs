//! Read a user-selected saved provider listing into the native JSON import
//! contract. This executable path never opens a browser or contacts a provider.
use crate::{Result, local_write, mooc_parse, task_batch, yiban_parse};
use serde_json::{Value, json};
use std::{
    ffi::OsString,
    fs::File,
    io::{Read, Write},
    path::{Path, PathBuf},
};

const LIMIT: usize = 2 * 1024 * 1024;
const USAGE: &str = "用法：--prepare-provider <yiban|mooc> <输入文件> <新输出.json> <课程名> <群组ID或课程标识> [MOOC期次ID]";

fn limited_file(path: &Path) -> Result<Vec<u8>> {
    if !std::fs::metadata(path)?.is_file() {
        return Err("请选择普通本地文件".into());
    }
    let input = File::open(path)?;
    if !input.metadata()?.is_file() {
        return Err("请选择普通本地文件".into());
    }
    let mut bytes = Vec::new();
    input.take((LIMIT + 1) as u64).read_to_end(&mut bytes)?;
    if bytes.len() > LIMIT {
        return Err("输入文件不能超过 2 MB".into());
    }
    Ok(bytes)
}

fn clean_text(arg: &std::ffi::OsStr, max: usize) -> Result<&str> {
    let t = arg.to_str().ok_or("课程名或标识不是有效文本")?;
    if t.trim().is_empty() || t.len() > max || t.chars().any(char::is_control) {
        return Err("课程名或标识为空、过长或含控制字符".into());
    }
    Ok(t)
}

fn prepare(
    source: &str,
    raw: &[u8],
    course: &str,
    identifier: &str,
    term_id: Option<&str>,
) -> Result<Value> {
    let rows = match source {
        "yiban" if term_id.is_none() => {
            let html = std::str::from_utf8(raw).map_err(|_| "易班列表需保存为 UTF-8 HTML")?;
            yiban_parse::parse(html, course, identifier).map_err(|_| "没有识别到有效的易班列表")?
        }
        "mooc" => {
            let payload: Value =
                serde_json::from_slice(raw).map_err(|_| "MOOC 考试列表需为有效 JSON")?;
            let term = term_id.map(|id| json!(id));
            mooc_parse::parse_exam_list(
                identifier,
                course,
                term.as_ref(),
                &payload,
                &local_write::now(),
            )
        }
        _ => return Err(USAGE.into()),
    };
    if rows.is_empty() {
        return Err("没有识别到事项；空结果不能当作同步成功或覆盖旧数据".into());
    }
    if rows.len() > 1000 {
        return Err("事项超出单批上限，请拆分文件".into());
    }
    let mut clean = Vec::with_capacity(rows.len());
    for row in rows {
        if row["source"].as_str() != Some(source) {
            return Err("数据来源不一致，未生成导入文件".into());
        }
        let mut output = serde_json::Map::new();
        // A prepared local export is not evidence of live status or an authorized
        // navigation target. Preserve only metadata consumed by the local importer.
        for key in [
            "source",
            "native_id",
            "type",
            "title",
            "course",
            "start_at",
            "due_at",
            "due_date_hint",
        ] {
            if let Some(v) = row.get(key) {
                output.insert(key.into(), v.clone());
            }
        }
        let item = Value::Object(output);
        task_batch::validate_one(&item)
            .map_err(|reason| format!("第 {} 条：{reason}", clean.len() + 1))?;
        clean.push(item);
    }
    Ok(json!({"tasks": clean}))
}

pub(crate) fn run(args: impl Iterator<Item = OsString>) -> Result<()> {
    let args: Vec<_> = args.take(7).collect();
    if !(5..=6).contains(&args.len()) {
        return Err(USAGE.into());
    }
    let source = clean_text(&args[0], 16)?;
    if !matches!(source, "yiban" | "mooc") || (source == "yiban" && args.len() == 6) {
        return Err(USAGE.into());
    }
    let input = PathBuf::from(&args[1]);
    let output = std::path::absolute(&args[2])?;
    let course = clean_text(&args[3], 2048)?;
    let identifier = clean_text(&args[4], 256)?;
    let term_id = args.get(5).map(|arg| clean_text(arg, 128)).transpose()?;
    if output.extension().and_then(|e| e.to_str()) != Some("json") {
        return Err("输出必须是新的 .json 文件".into());
    }
    if output.symlink_metadata().is_ok() {
        return Err("输出文件已存在，未覆盖".into());
    }
    let prepared = prepare(source, &limited_file(&input)?, course, identifier, term_id)?;
    let mut payload = serde_json::to_vec_pretty(&prepared)?;
    payload.push(b'\n');
    if payload.len() > LIMIT {
        return Err("导入文件超过 2 MB，请拆分输入".into());
    }
    let parent = output.parent().ok_or("输出路径无效")?;
    let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
    tmp.write_all(&payload)?;
    tmp.as_file().sync_all()?;
    tmp.persist_noclobber(&output)?;
    Ok(())
}
