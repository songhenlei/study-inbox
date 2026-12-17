use std::cell::RefCell;
use std::sync::Arc;
use std::thread;

use base64::{Engine, engine::general_purpose::STANDARD};
use tiny_http::{Response, Server};

use super::*;

const KEY: &str = "synthetic-test-key";

fn config_at(base_url: &str) -> Value {
    json!({"base_url":base_url,"model":"synthetic-model","key":KEY})
}

#[test]
fn config_roundtrip_preserves_key_without_exposing_it() {
    let dir = tempfile::tempdir().unwrap();
    let assistant = Assistant::new(dir.path().join(".cache"));
    assert_eq!(assistant.load_config().unwrap().public()["configured"], false);
    let saved = assistant.save_config(&config_at("https://example.invalid/v1/")).unwrap();
    assert_eq!(saved, json!({"configured":true,"base_url":"https://example.invalid/v1",
        "model":"synthetic-model","key_saved":true}));
    assert!(!saved.to_string().contains(KEY));
    for update in [
        json!({"base_url":"https://example.invalid/v1/chat/completions", "model":"changed"}),
        json!({"base_url":"https://example.invalid/v1/chat/completions", "model":"changed", "key":" "}),
    ] {
        assistant.save_config(&update).unwrap();
        let loaded = assistant.load_config().unwrap();
        assert_eq!(loaded.key, KEY);
        assert_eq!(loaded.endpoint().unwrap().path(), "/v1/chat/completions");
    }
    assert!(assistant.save_config(&config_at("file:///settings")).is_err());
    assert_eq!(assistant.load_config().unwrap().model, "changed");
}

#[test]
fn attachments_extract_text_and_pdf_from_bytes_only() {
    let pdf = crate::pdf_import::tests::sample_pdf(0, 1, false);
    let files = json!([
        {"name":"../missing.TXT","content_base64":STANDARD.encode("示例文本")},
        {"name":"sample.pdf","content_base64":STANDARD.encode(pdf)},
        {"name":"large.md","content_base64":STANDARD.encode("甲".repeat(200_001))},
        {"name":"second.txt","content_base64":STANDARD.encode("乙".repeat(200_001))}
    ]);
    let values = input::attachments(Some(&files)).unwrap();
    assert_eq!(values[0]["text"], "示例文本");
    assert!(values[1]["text"].as_str().unwrap().contains("Data Science"));
    assert_eq!(values[2]["text"].as_str().unwrap().chars().count(), 200_000);
    assert_eq!(values[3]["truncated"], true);
    assert_eq!(values.iter().map(|v| v["text"].as_str().unwrap().chars().count()).sum::<usize>(), 400_000);
    for (name, data) in [("a.exe", "YWJj"), ("a.txt", "***"), ("a.pdf", "YWJj")] {
        assert_eq!(input::attachments(Some(&json!([{"name":name,"content_base64":data}])))
            .unwrap_err().0, 422);
    }
    let large = STANDARD.encode(vec![0; 8 * 1024 * 1024 + 1]);
    assert_eq!(input::attachments(Some(&json!([{"name":"a.txt","content_base64":large}])))
        .unwrap_err().0, 413);
}

#[test]
fn links_are_limited_and_nonpublic_targets_rejected_before_fetch() {
    assert_eq!(
        input::urls("见 (https://example.com/a(b))，https://[2606:4700::1111] 和 https://example.net。 https://example.org")
            .collect::<Vec<_>>(),
        ["https://example.com/a(b)", "https://[2606:4700::1111]", "https://example.net"]
    );
    assert_eq!(input::urls("file:///etc/hosts").count(), 0);
    for blocked in ["http://localhost.", "http://metadata.google.internal", "http://10.0.0.1",
        "http://172.16.0.1", "http://192.168.1.1", "http://169.254.169.254",
        "http://100.100.100.200", "http://127.1", "http://2130706433", "http://[::1]",
        "http://[::ffff:192.168.0.1]", "http://[fe80::1]", "http://[fd00:ec2::254]",
        "http://[2002:7f00:0001::1]"] {
        assert!(!input::public_host(&input::http_url(blocked).unwrap()), "{blocked}");
    }
    assert!(input::http_url("https://user:password@example.com").is_none());
    let public = "8.8.8.8:443".parse().unwrap();
    let private = "[::1]:443".parse().unwrap();
    assert!(input::public_addresses(&[public]));
    assert!(!input::public_addresses(&[public, private]));
    assert!(!input::public_addresses(&[]));
    assert!(input::links("http://127.0.0.1:65535", &[])[0]["error"]
        .as_str().unwrap().contains("粘贴正文"));
}

fn tiny() -> Server {
    Server::http("127.0.0.1:0").unwrap()
}

fn operation() -> Value {
    json!({"op":"schedule.delete","id":123})
}

fn tool_call(id: &str, name: &str, args: Value) -> Value {
    json!({"id":id,"type":"function","function":{"name":name,"arguments":args.to_string()}})
}

fn respond(req: Request, status: u16, message: Value) {
    req.respond(Response::from_string(message.to_string()).with_status_code(status)).unwrap();
}

#[test]
fn openai_chat_executes_whitelist_and_keeps_last_successful_dry_run() {
    let server = tiny();
    let endpoint = format!("http://{}/v1", server.server_addr());
    let thread = thread::spawn(move || {
        for round in 0..2 {
            let mut req = server.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
            assert_eq!(req.url(), "/v1/chat/completions");
            assert_eq!(req.method(), &Method::Post);
            assert_eq!(header(&req, "Authorization"), Some("Bearer synthetic-test-key"));
            let data: Value = serde_json::from_reader(req.as_reader()).unwrap();
            assert_eq!(data["tool_choice"], "auto");
            assert_eq!(data["tools"].as_array().unwrap().len(), 6);
            assert!(!data.to_string().contains(KEY));
            let message = if round == 0 {
                json!({"content":null,"tool_calls":[
                    tool_call("call_1","get_tasks",json!({"type":"exam&extra=true"})),
                    tool_call("call_2","propose_schedule_ops",json!({"operations":[operation()]})),
                    tool_call("call_3","propose_schedule_ops",json!({"operations":[{"op":"schedule.delete","id":456}]})),
                    tool_call("call_4","propose_schedule_ops",json!({"operations":[{"op":"timetable.clear"}]})),
                    tool_call("call_5","shell",json!({}))
                ]})
            } else {
                let messages = data["messages"].as_array().unwrap();
                assert_eq!(messages[2]["role"], "assistant");
                assert_eq!(messages[3]["tool_call_id"], "call_1");
                assert!(messages[6]["content"].as_str().unwrap().contains("422"));
                assert!(messages[7]["content"].as_str().unwrap().contains("422"));
                json!({"content":format!("请确认预览 {KEY}")})
            };
            respond(req, 200, json!({"choices":[{"message":message}]}));
        }
    });
    let temp = tempfile::tempdir().unwrap();
    let assistant = Assistant::new(temp.path().to_owned());
    assistant.save_config(&config_at(&endpoint)).unwrap();
    let calls = RefCell::new(Vec::new());
    let mock = |path: &str, body: Option<&Value>| {
        calls.borrow_mut().push(path.to_owned());
        match path {
            "/tasks?type=exam%26extra%3Dtrue" => Ok(json!({"revision":7,"tasks":[]})),
            "/apply" => {
                let body = body.unwrap();
                assert_eq!(body["dry_run"], true);
                assert_eq!(body["expected_revision"], 7);
                Ok(json!({"ok":true,"dry_run":true,"revision":7,"previous_revision":7}))
            }
            _ => panic!("unexpected call"),
        }
    };
    let result = assistant.chat(&json!({"message":"规划日程"}), &mock, "").unwrap();
    assert!(!result["reply"].as_str().unwrap().contains(KEY));
    assert_eq!(result["pending"]["operations"][0]["id"], 456);
    assert_eq!(*calls.borrow(), ["/tasks?type=exam%26extra%3Dtrue", "/apply", "/apply"]);
    thread.join().unwrap();
}

#[test]
fn provider_error_hides_the_entire_upstream_error_body() {
    let server = tiny();
    let config = Config::from_json(&config_at(&format!("http://{}", server.server_addr())), String::new()).unwrap();
    let thread = thread::spawn(move || {
        let req = server.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
        respond(req, 401, json!({"error": KEY}));
    });
    let provider = Provider::new(&config).unwrap();
    let error = provider.complete(&[], &tool_definitions(), true).unwrap_err();
    assert_eq!(error.0, 502);
    assert!(!error.1.to_string().contains(KEY));
    thread.join().unwrap();
}

fn draft() -> Draft {
    Draft { operations: json!([operation()]), revision: 7, summary: "合成预览".into() }
}

#[test]
fn confirm_cancel_conflict_and_failed_worker_consume_pending_once() {
    let temp = tempfile::tempdir().unwrap();
    let assistant = Assistant::new(temp.path().to_owned());
    let make_id = || {
        let plan = assistant.plans.lock().unwrap().insert(draft()).unwrap();
        json!({"id":plan["id"]})
    };
    let confirm = |route: &str, body: Option<&Value>| {
        assert_eq!(route, "/apply");
        assert_eq!(body, Some(&json!({"dry_run": false, "expected_revision":7,"operations":[operation()]})));
        Ok(json!({"ok":true,"dry_run":false,"revision":8}))
    };
    let id = make_id();
    assert_eq!(assistant.finish(&id, Some(&confirm)).unwrap()["revision"], 8);
    assert_eq!(assistant.finish(&id, Some(&confirm)).unwrap_err().0, 404);
    let id = make_id();
    assert_eq!(assistant.finish(&id, None).unwrap()["cancelled"], true);
    assert_eq!(assistant.finish(&id, Some(&confirm)).unwrap_err().0, 404);
    for status in [409, 503] {
        let id = make_id();
        let failure = |_: &str, _: Option<&Value>| Err(ApiError(status, json!({"current_revision":9})));
        let error = assistant.finish(&id, Some(&failure)).unwrap_err();
        assert_eq!(error.0, status);
        assert_eq!(error.1["current_revision"], 9);
        assert_eq!(assistant.finish(&id, Some(&confirm)).unwrap_err().0, 404);
    }
}

#[test]
fn pending_evicts_oldest_and_expires_after_ten_minutes() {
    let mut plans = Plans::default();
    let first = plans.insert(draft()).unwrap();
    for _ in 0..MAX_PENDING {
        plans.insert(draft()).unwrap();
    }
    assert_eq!(plans.0.len(), MAX_PENDING);
    assert!(plans.take(first["id"].as_str().unwrap()).is_err());
    let oldest = plans.0.front_mut().unwrap();
    oldest.created -= PLAN_TTL;
    let id = oldest.id.clone();
    assert!(plans.take(&id).is_err());
}

#[test]
fn assistant_routes_enforce_write_protection_and_keep_health_available() {
    let temp = tempfile::tempdir().unwrap();
    let assistant = Assistant::new(temp.path().to_owned());
    fs::write(temp.path().join("agent-token"), "synthetic-worker-token").unwrap();
    let token = assistant.token();
    let gateway = crate::Gateway {
        web: temp.path().to_owned(), db: temp.path().join("unused.sqlite3"),
        store: Mutex::new(None), worker: None, assistant, native: false, demo: false,
        events: Arc::new(crate::events::Events::default()),
    };
    let server = tiny();
    let base = format!("http://{}", server.server_addr());
    let thread = thread::spawn(move || {
        for _ in 0..7 {
            gateway.serve(server.recv_timeout(Duration::from_secs(5)).unwrap().unwrap()).unwrap();
        }
    });
    let client = input::client(Duration::from_secs(5)).build().unwrap();
    let config = format!("{base}/api/assistant/config");
    let get: Value = client.get(&config).send().unwrap().json().unwrap();
    assert_eq!(get["configured"], false);
    let health: Value = client.get(format!("{base}/api/health")).send().unwrap().json().unwrap();
    assert_eq!(health["ok"], true);
    let chat = format!("{base}/api/assistant/chat");
    assert_eq!(client.post(chat).json(&json!({"message":"hi"})).send().unwrap().status(), 422);
    let put = || client.put(&config).json(&config_at("https://example.invalid/v1"));
    assert_eq!(put().header("Origin", "https://example.invalid").send().unwrap().status(), 403);
    assert_eq!(put().header("Host", "example.invalid").send().unwrap().status(), 400);
    assert_eq!(put().header("X-Forwarded-For", "192.0.2.1").send().unwrap().status(), 403);
    let response = put().header("X-Forwarded-For", "192.0.2.1").bearer_auth(token).send().unwrap();
    assert_eq!(response.status(), 200);
    assert!(!response.text().unwrap().contains(KEY));
    thread.join().unwrap();
    assert!(!temp.path().join("unused.sqlite3").exists());
}
