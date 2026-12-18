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
    assert_eq!(assistant.load_config().unwrap().public("")["configured"], false);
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
    const TOKEN: &str = "synthetic-test-key-sync-token";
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
            assert_eq!(data["tools"].as_array().unwrap().len(), 7);
            assert!(data.get("reasoning_effort").is_none());
            assert!(!data.to_string().contains(KEY));
            assert!(!data.to_string().contains("-sync-token"));
            let message = if round == 0 {
                json!({"content":null,"tool_calls":[
                    tool_call("call_1","get_tasks",json!({"type":"exam&extra=true","include_ignored":true})),
                    tool_call("call_2","propose_schedule_ops",json!({"operations":[operation()]})),
                    tool_call("call_3","propose_schedule_ops",json!({"operations":[{"op":"schedule.delete","id":456}]})),
                    tool_call("call_4","propose_schedule_ops",json!({"operations":[{"op":"timetable.clear"}]})),
                    tool_call("call_5","shell",json!({})),
                    tool_call("call_6","propose_schedule_ops",json!({
                        "operations":[{"op":"schedule.add","title":TOKEN}]
                    }))
                ]})
            } else {
                let messages = data["messages"].as_array().unwrap();
                assert_eq!(messages[2]["role"], "assistant");
                assert_eq!(messages[3]["tool_call_id"], "call_1");
                assert!(messages[6]["content"].as_str().unwrap().contains("422"));
                assert!(messages[7]["content"].as_str().unwrap().contains("422"));
                assert!(messages[8]["content"].as_str().unwrap().contains("不得包含凭据"));
                assert!(messages[3]["content"].as_str().unwrap().contains("[已隐藏]"));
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
            "/tasks?type=exam%26extra%3Dtrue&include_ignored=true" => Ok(json!({"revision":7,"tasks":[{"title":TOKEN}]})),
            "/apply" => {
                let body = body.unwrap();
                assert_eq!(body["dry_run"], true);
                assert_eq!(body["expected_revision"], 7);
                Ok(json!({"ok":true,"dry_run":true,"revision":7,"previous_revision":7}))
            }
            _ => panic!("unexpected call"),
        }
    };
    let result = assistant.chat(&json!({"message":"规划日程"}), &mock, TOKEN).unwrap();
    assert!(!result.to_string().contains(KEY));
    assert_eq!(result["pending"]["operations"][0]["id"], 456);
    assert_eq!(*calls.borrow(), ["/tasks?type=exam%26extra%3Dtrue&include_ignored=true", "/apply", "/apply"]);
    thread.join().unwrap();
}

#[test]
fn task_tool_schema_matches_allowed_worker_operations() {
    let tools = tool_definitions();
    let task = tools.as_array().unwrap().iter()
        .find(|tool| tool["function"]["name"] == "propose_task_ops").unwrap();
    let schema = &task["function"]["parameters"];
    assert_eq!(schema["required"], json!(["operations"]));
    let variants = schema["properties"]["operations"]["items"]["oneOf"].as_array().unwrap();
    assert_eq!(variants.len(), 5);
    for (variant, (op, required)) in variants.iter().zip([
        ("task.add", &["op", "entry"][..]),
        ("task.update", &["op", "id", "fields"][..]),
        ("task.delete", &["op", "id"][..]),
        ("task.ignore", &["op", "id"][..]),
        ("task.unignore", &["op", "id"][..]),
    ]) {
        assert_eq!(variant["properties"]["op"]["enum"], json!([op]));
        assert_eq!(variant["required"], json!(required));
        assert_eq!(variant["additionalProperties"], false);
    }
    let entry = &variants[0]["properties"]["entry"];
    assert_eq!(entry["required"], json!(["title", "type"]));
    assert_eq!(entry["properties"]["type"]["enum"], json!(["homework", "exam", "course", "notice"]));
    let writable = ["course", "due_at", "due_date_hint", "start_at", "status", "title", "type", "url", "url_kind"];
    assert_eq!(entry["properties"].as_object().unwrap().keys().collect::<Vec<_>>(), writable);
    assert_eq!(variants[1]["properties"]["fields"]["properties"], entry["properties"]);
}

#[test]
fn deepseek_provider_detection_uses_model_prefix_or_exact_api_host() {
    for (base, model, expected) in [
        ("http://127.0.0.1:1/v1", "DeepSeek-flash", true),
        ("https://api.deepseek.com/v1", "flash-alias", true),
        ("https://example.invalid/api.deepseek.com", "other", false),
        ("https://api.deepseek.com.example.invalid/v1", "other", false),
    ] {
        let mut settings = config_at(base);
        settings["model"] = json!(model);
        let config = bound_test_config(&settings);
        assert_eq!(Provider::new(&config).unwrap().deepseek, expected);
    }
}

#[test]
fn deepseek_task_add_previews_then_confirms_through_worker_v2() {
    let model = tiny();
    let worker = tiny();
    let gateway_server = tiny();
    let temp = tempfile::tempdir().unwrap();
    let assistant = Assistant::new(temp.path().to_owned());
    let mut settings = config_at(&format!("http://{}/v1", model.server_addr()));
    settings["model"] = json!("deepseek-flash");
    assistant.save_config(&settings).unwrap();
    let db = temp.path().join("unused.sqlite3");
    let port = worker.server_addr().to_ip().unwrap().port();
    let gateway = crate::Gateway {
        web: temp.path().to_owned(), db: db.clone(), store: Mutex::new(None),
        worker: Some(Worker::new(temp.path().to_owned(), db.clone(), port, false, false)),
        assistant, native: false, demo: false, events: Arc::new(crate::events::Events::default()),
    };
    let base = format!("http://{}/api/assistant", gateway_server.server_addr());
    let gateway_thread = thread::spawn(move || {
        for _ in 0..3 {
            gateway.serve(gateway_server.recv_timeout(Duration::from_secs(5)).unwrap().unwrap()).unwrap();
        }
    });

    let operations = json!([{"op":"task.add","entry":{"title":"习题 3","type":"homework",
        "course":"高数","due_date_hint":"2026-12-20"}}]);
    let bad_fields = json!([{"op":"task.update","id":"missing","fields":{"status":"invalid"}}]);
    let detail = json!({"code":"validation_error","message":"status 无效","index":0,"field":"status"});
    let worker_ops = operations.clone();
    let worker_bad_fields = bad_fields.clone();
    let worker_detail = detail.clone();
    let worker_thread = thread::spawn(move || {
        for (body, status, result) in [
            (json!({"dry_run":true,"operations":worker_ops,"expected_revision":null}), 200,
                json!({"ok":true,"dry_run":true,"revision":7,"previous_revision":7})),
            (json!({"dry_run":true,"operations":worker_bad_fields,"expected_revision":7}), 422,
                json!({"detail":worker_detail})),
            (json!({"dry_run":false,"operations":worker_ops,"expected_revision":7}), 200,
                json!({"ok":true,"dry_run":false,"revision":8})),
        ] {
            let health = worker.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
            assert_eq!(health.url(), "/api/health");
            health.respond(Response::from_string(r#"{"ok":true}"#)
                .with_header(field("X-Study-Inbox-Worker", "1"))).unwrap();
            let mut req = worker.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
            assert_eq!(req.url(), "/api/agent/v2/apply");
            assert_eq!(req.method(), &Method::Post);
            assert_eq!(serde_json::from_reader::<_, Value>(req.as_reader()).unwrap(), body);
            respond(req, status, result);
        }
    });
    let model_ops = operations.clone();
    let model_thread = thread::spawn(move || {
        for round in 0..2 {
            let mut req = model.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
            assert_eq!(req.url(), "/v1/chat/completions");
            let body: Value = serde_json::from_reader(req.as_reader()).unwrap();
            assert_eq!(body["reasoning_effort"], "low");
            let message = if round == 0 {
                json!({"content":null,"reasoning_content":"选择任务工具","tool_calls":[
                    tool_call("add","propose_task_ops",json!({"operations":model_ops})),
                    tool_call("invalid_fields","propose_task_ops",json!({"operations":bad_fields})),
                    tool_call("foreign_op","propose_task_ops",json!({"operations":[{"op":"schedule.delete","id":1}]}))
                ]})
            } else {
                let messages = body["messages"].as_array().unwrap();
                assert_eq!(messages[2]["reasoning_content"], "选择任务工具");
                let validation: Value = serde_json::from_str(messages[4]["content"].as_str().unwrap()).unwrap();
                assert_eq!(validation, json!({"ok":false,"status":422,"detail":detail}));
                let rejected: Value = serde_json::from_str(messages[5]["content"].as_str().unwrap()).unwrap();
                assert_eq!(rejected["status"], 422);
                assert!(rejected["detail"].as_str().unwrap().contains("白名单"));
                json!({"content":"已预览作业，请确认。"})
            };
            respond(req, 200, json!({"choices":[{"message":message}]}));
        }
    });

    let client = input::client(Duration::from_secs(5)).build().unwrap();
    let result = response_json(client.post(format!("{base}/chat")).json(&json!({"message":"添加高数习题 3"})), 200);
    assert_eq!(result["reply"], "已预览作业，请确认。");
    let pending = &result["pending"];
    assert_eq!(pending["operations"], operations);
    assert_eq!(pending["summary"], "预览 1 条任务操作，需确认后应用");
    assert_eq!(pending["id"].as_str().unwrap().len(), 32);
    let confirm = || client.post(format!("{base}/confirm")).json(&json!({"id":pending["id"]}));
    assert_eq!(response_json(confirm(), 200), json!({"ok":true,"revision":8}));
    response_json(confirm(), 404);
    gateway_thread.join().unwrap();
    worker_thread.join().unwrap();
    model_thread.join().unwrap();
    assert!(!db.exists());
}

#[test]
fn provider_error_hides_the_entire_upstream_error_body() {
    let server = tiny();
    let config = bound_test_config(&config_at(&format!("http://{}", server.server_addr())));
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
        let plan = assistant.plans.lock().unwrap().insert(Pending::new(draft()).unwrap());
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
    let first = plans.insert(Pending::new(draft()).unwrap());
    for _ in 0..MAX_PENDING {
        plans.insert(Pending::new(draft()).unwrap());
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

fn session_gateway(cache: &std::path::Path, requests: usize) -> (String, thread::JoinHandle<()>) {
    let server = tiny();
    let base = format!("http://{}/api/assistant", server.server_addr());
    let gateway = crate::Gateway {
        web: cache.to_owned(),
        db: cache.join("unused.sqlite3"),
        store: Mutex::new(None),
        worker: None,
        assistant: Assistant::new(cache.to_owned()),
        native: false,
        demo: false,
        events: Arc::new(crate::events::Events::default()),
    };
    let thread = thread::spawn(move || {
        for _ in 0..requests {
            gateway.serve(server.recv_timeout(Duration::from_secs(5)).unwrap().unwrap()).unwrap();
        }
    });
    (base, thread)
}

fn response_json(request: reqwest::blocking::RequestBuilder, status: u16) -> Value {
    let response = request.send().unwrap();
    assert_eq!(response.status(), status);
    response.json().unwrap()
}

#[test]
fn sessions_crud_orders_summaries_and_validates_titles() {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("assistant-sessions.json");
    let (base, gateway) = session_gateway(temp.path(), 19);
    let url = format!("{base}/sessions");
    let client = input::client(Duration::from_secs(5)).build().unwrap();
    assert_eq!(response_json(client.get(&url), 200), json!({"sessions":[]}));
    assert!(!path.exists());

    let first = response_json(client.post(&url).json(&json!({})), 201);
    let second = response_json(client.post(&url).json(&json!({"title":"　 "})), 201);
    let title = "甲".repeat(100);
    let third = response_json(client.post(&url).json(&json!({"title":format!(" {title} ")})), 201);
    assert_eq!(first["title"], "新会话");
    assert_eq!(second["title"], "新会话");
    assert_eq!(third["title"], title);
    assert_eq!(third["message_count"], 0);
    assert!(third.get("messages").is_none());
    assert_eq!(third["created_at"], third["updated_at"]);
    for session in [&first, &second, &third] {
        let id = session["id"].as_str().unwrap();
        assert_eq!(id.len(), 32);
        assert!(id.bytes().all(|byte| byte.is_ascii_hexdigit()));
        assert!(session["created_at"].is_u64());
    }
    assert_ne!(first["id"], second["id"]);

    let assistant = Assistant::new(temp.path().to_owned());
    let id = first["id"].as_str().unwrap();
    let item = format!("{url}/{id}");
    assistant.sessions.append(&assistant.cache, id, "以前的提问", "以前的答复").unwrap();
    // Fix timestamps to exercise both sort keys without sleeping until the next second.
    let mut data: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    for (session, (created, updated)) in data["sessions"].as_array_mut().unwrap().iter_mut()
        .zip([(10, 40), (30, 30), (20, 40)])
    {
        session["created_at"] = json!(created);
        session["updated_at"] = json!(updated);
    }
    fs::write(&path, data.to_string()).unwrap();
    let list = response_json(client.get(&url), 200);
    let list = list["sessions"].as_array().unwrap();
    assert_eq!(list.iter().map(|session| &session["id"]).collect::<Vec<_>>(),
        [&third["id"], &first["id"], &second["id"]]);
    assert_eq!(list[1]["message_count"], 2);
    assert_eq!(list[1]["updated_at"], 40);

    let detail = response_json(client.get(&item), 200);
    assert_eq!(detail["messages"], data["sessions"][0]["messages"]);
    assert!(detail.get("message_count").is_none());
    assert_eq!(detail["id"], first["id"]);
    let renamed = response_json(client.patch(&item).json(&json!({"title":" 更新名称 "})), 200);
    assert_eq!(renamed["title"], "更新名称");
    assert_eq!(renamed["created_at"], 10);
    assert!(renamed["updated_at"].as_u64().unwrap() > 40);
    assert_eq!(renamed["message_count"], 2);

    for title in [json!(" "), json!("甲".repeat(101)), Value::Null, json!(123)] {
        assert!(response_json(client.patch(&item).json(&json!({"title":title})), 422)["detail"].is_string());
    }
    response_json(client.patch(&item).json(&json!({})), 422);
    response_json(client.post(&url).json(&json!({"title":"甲".repeat(101)})), 422);
    response_json(client.post(&url).json(&json!({"title":123})), 422);
    assert_eq!(response_json(client.delete(&item), 200), json!({"deleted":true}));
    response_json(client.get(&item), 404);
    response_json(client.patch(&item).json(&json!({"title":"更新"})), 404);
    response_json(client.delete(&item), 404);
    assert_eq!(response_json(client.get(&url), 200)["sessions"].as_array().unwrap().len(), 2);
    gateway.join().unwrap();
}

#[test]
fn session_chat_uses_last_40_saved_messages_and_persists_success_only() {
    let temp = tempfile::tempdir().unwrap();
    let model = tiny();
    let assistant = Assistant::new(temp.path().to_owned());
    assistant.save_config(&config_at(&format!("http://{}", model.server_addr()))).unwrap();
    let id = "0123456789abcdef0123456789abcdef";
    let path = temp.path().join("assistant-sessions.json");
    let history: Vec<_> = (0..42).map(|i| json!({"role":"assistant",
        "content":if i == 41 { "甲".repeat(20_001) } else { format!("历史 {i}") }, "created_at":1})).collect();
    fs::write(&path, json!({"sessions":[{"id":id, "title":"新会话", "created_at":1, "updated_at":1,
        "messages":history}]}).to_string()).unwrap();
    let (base, gateway) = session_gateway(temp.path(), 6);
    let model_thread = thread::spawn(move || {
        for (status, reply) in [(200, "合成答复"), (429, "上游限流"), (503, "上游失败")] {
            let mut req = model.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
            let request: Value = serde_json::from_reader(req.as_reader()).unwrap();
            let messages = request["messages"].as_array().unwrap();
            assert_eq!(messages.len(), 42);
            if status == 200 {
                assert_eq!(messages[1], json!({"role":"assistant","content":"历史 2"}));
                assert_eq!(messages[40]["content"].as_str().unwrap().chars().count(), 20_001);
                assert!(messages[41]["content"].as_str().unwrap().starts_with("  提问"));
            } else {
                assert_eq!(messages[1]["content"], "历史 4");
                assert_eq!(messages[40], json!({"role":"assistant","content":"合成答复"}));
            }
            respond(req, status, json!({"choices":[{"message":{"content":reply}}]}));
        }
    });
    let client = input::client(Duration::from_secs(5)).build().unwrap();
    let url = format!("{base}/chat");
    let message = format!("  {}  ", "提问".repeat(20));
    let result = response_json(client.post(&url).json(&json!({"session_id":id, "message":message,
        "history":{"ignored":true}})), 200);
    assert_eq!(result, json!({"reply":"合成答复","pending":null,"session_id":id,"title":"提问".repeat(15), "user_message":message, "filenames":[]}));

    let detail = response_json(client.get(format!("{base}/sessions/{id}")), 200);
    let messages = detail["messages"].as_array().unwrap();
    assert_eq!(messages.len(), 44);
    let now = detail["updated_at"].as_u64().unwrap();
    assert!(now > 1);
    assert_eq!(messages[42], json!({"role":"user","content":message,"created_at":now}));
    assert_eq!(messages[43], json!({"role":"assistant","content":"合成答复","created_at":now}));
    let before = fs::read(&path).unwrap();
    for status in [429, 502] {
        response_json(client.post(&url).json(&json!({"session_id":id,"message":"再次提问"})), status);
        assert_eq!(fs::read(&path).unwrap(), before);
    }
    response_json(client.post(&url).json(&json!({"session_id":"missing","message":"hi"})), 404);
    response_json(client.post(&url).json(&json!({"session_id":12,"message":"hi"})), 422);
    model_thread.join().unwrap();
    gateway.join().unwrap();
}

#[test]
fn sessionless_chat_preserves_client_history_and_does_not_create_a_store() {
    let temp = tempfile::tempdir().unwrap();
    let model = tiny();
    let assistant = Assistant::new(temp.path().to_owned());
    assistant.save_config(&config_at(&format!("http://{}", model.server_addr()))).unwrap();
    let model_thread = thread::spawn(move || {
        let mut req = model.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
        let request: Value = serde_json::from_reader(req.as_reader()).unwrap();
        assert_eq!(request["messages"][1], json!({"role":"user","content":"旧前端历史"}));
        respond(req, 200, json!({"choices":[{"message":{"content":"旧前端答复"}}]}));
    });
    let no_worker = |_: &str, _: Option<&Value>| panic!("unexpected worker call");
    let result = assistant.chat(&json!({"message":"新消息","history":[{"role":"user","content":"旧前端历史"}]}),
        &no_worker, "").unwrap();
    assert_eq!(result, json!({"reply":"旧前端答复","pending":null}));
    assert_eq!(assistant.chat(&json!({"message":"新消息","history":{}}), &no_worker, "").unwrap_err().0, 422);
    assert!(!temp.path().join("assistant-sessions.json").exists());
    model_thread.join().unwrap();
}

#[test]
fn session_routes_apply_host_origin_fetch_site_and_write_token_guards() {
    let temp = tempfile::tempdir().unwrap();
    fs::write(temp.path().join("agent-token"), "synthetic-session-token").unwrap();
    let token = Assistant::new(temp.path().to_owned()).token();
    let (base, gateway) = session_gateway(temp.path(), 8);
    let url = format!("{base}/sessions");
    let client = input::client(Duration::from_secs(5)).build().unwrap();
    let new = || client.post(&url).json(&json!({}));
    response_json(client.get(&url).header("Host", "example.invalid"), 400);
    response_json(new().header("Origin", "https://example.invalid"), 403);
    response_json(new().header("Sec-Fetch-Site", "cross-site"), 403);
    response_json(new().header("X-Forwarded-For", "192.0.2.3"), 403);
    let session = response_json(new().header("X-Forwarded-For", "192.0.2.3").bearer_auth(token), 201);
    let item = format!("{url}/{}", session["id"].as_str().unwrap());
    response_json(client.patch(&item).header("Origin", "https://example.invalid").json(&json!({"title":"改名"})), 403);
    response_json(client.delete(&item).header("X-Forwarded-For", "192.0.2.3"), 403);
    let get = response_json(client.get(&item).header("X-Forwarded-For", "192.0.2.3"), 200);
    assert_eq!(get["title"], "新会话");
    gateway.join().unwrap();
}

#[test]
fn session_store_serializes_concurrent_writes_and_recovers_after_restart() {
    let temp = tempfile::tempdir().unwrap();
    let assistant = Assistant::new(temp.path().join(".cache"));
    let session = assistant.sessions.create(&assistant.cache, None, &[]).unwrap();
    let id = session["id"].as_str().unwrap();
    let file = assistant.cache.join("assistant-sessions.json");
    let original_snapshot = temp.path().join("original.json");
    fs::hard_link(&file, &original_snapshot).unwrap();
    let barrier = std::sync::Barrier::new(5);
    thread::scope(|scope| {
        for worker in 0..4 {
            let assistant = &assistant;
            let barrier = &barrier;
            scope.spawn(move || {
                barrier.wait();
                for turn in 0..5 {
                    let message = format!("worker {worker}, turn {turn}");
                    assistant.sessions.append(&assistant.cache, id, &message, &message).unwrap();
                }
            });
        }
        barrier.wait();
        for _ in 0..20 {
            let detail = assistant.sessions.get(&assistant.cache, id).unwrap();
            assert_eq!(detail["messages"].as_array().unwrap().len() % 2, 0);
        }
    });
    let reopened = Assistant::new(assistant.cache.clone());
    let detail = reopened.sessions.get(&reopened.cache, id).unwrap();
    let messages = detail["messages"].as_array().unwrap();
    assert_eq!(messages.len(), 40);
    let mut seen = HashSet::new();
    for pair in messages.chunks_exact(2) {
        assert_eq!(pair[0]["role"], "user");
        assert_eq!(pair[1]["role"], "assistant");
        assert_eq!(pair[0]["content"], pair[1]["content"]);
        assert!(seen.insert(pair[0]["content"].as_str().unwrap()));
    }
    let original: Value = serde_json::from_slice(&fs::read(original_snapshot).unwrap()).unwrap();
    assert_eq!(original["sessions"][0]["messages"], json!([]));
    assert_eq!(fs::read_dir(&reopened.cache).unwrap().count(), 1);
    fs::write(&file, "null").unwrap();
    assert_eq!(reopened.sessions.create(&reopened.cache, None, &[]).unwrap_err().0, 500);
    assert_eq!(fs::read_to_string(file).unwrap(), "null");
}

fn bound_test_config(data: &Value) -> Config {
    let mut config = Config::from_json(data).unwrap();
    config.key_origin = Some(config.endpoint().unwrap().origin().ascii_serialization());
    config
}

#[test]
fn switching_provider_requires_new_key_and_checks_binding_before_requests() {
    const NEW_KEY: &str = "synthetic-provider-b-key";
    let temp = tempfile::tempdir().unwrap();
    let model_a = tiny();
    let model_b = tiny();
    let url_a = format!("http://{}", model_a.server_addr());
    let url_b = format!("http://{}", model_b.server_addr());
    let client = input::client(Duration::from_secs(5)).build().unwrap();
    let (base, gateway) = session_gateway(temp.path(), 12);
    let config = format!("{base}/config");
    let put = |data: Value| client.put(&config).json(&data);
    let chat = || client.post(format!("{base}/chat")).json(&json!({"message":"正常对话"}));
    let path = temp.path().join("assistant-config.json");

    let settings_a = config_at(&url_a);
    // A legacy file has no evidence that its key belongs to the current URL.
    fs::write(&path, settings_a.to_string()).unwrap();
    let legacy = response_json(client.get(&config), 200);
    assert_eq!(legacy["key_saved"], false);
    assert_eq!(legacy["configured"], false);
    response_json(chat(), 422);
    assert!(model_a.try_recv().unwrap().is_none());
    response_json(put(settings_a.clone()), 200);
    let before = fs::read(&path).unwrap();
    for (other, key) in [
        (url_b.clone(), json!(" ")),
        (url_a.replace("http:", "https:"), Value::Null),
        (url_a.replace("127.0.0.1", "localhost"), Value::Null),
        (url_b.clone(), json!(KEY)),
    ] {
        let mut data = json!({"base_url":other, "model":"will-not-save"});
        if !key.is_null() {
            data["key"] = key;
        }
        let rejected = response_json(put(data), 422);
        assert!(rejected["detail"].as_str().unwrap().contains("API Key"));
        assert!(!rejected.to_string().contains(KEY));
    }
    assert_eq!(fs::read(&path).unwrap(), before);
    assert!(model_b.try_recv().unwrap().is_none());
    let updated = response_json(put(json!({"base_url":format!("{url_a}/next"),"model":"same-origin"})), 200);
    assert_eq!(updated["key_saved"], true);
    let upstream_a = thread::spawn(move || {
        let req = model_a.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
        assert_eq!(req.url(), "/next/chat/completions");
        assert_eq!(header(&req, "Authorization"), Some(format!("Bearer {KEY}").as_str()));
        respond(req, 200, json!({"choices":[{"message":{"content":"来自 A"}}]}));
    });
    assert_eq!(response_json(chat(), 200)["reply"], "来自 A");
    upstream_a.join().unwrap();

    // Editing only the saved URL must not make an already-bound key usable at B.
    let mut mismatched: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    mismatched["base_url"] = json!(url_b);
    fs::write(&path, mismatched.to_string()).unwrap();
    response_json(chat(), 422);
    assert!(model_b.try_recv().unwrap().is_none());

    let saved = response_json(put(json!({"base_url":url_b,"model":"service-b","key":NEW_KEY})), 200);
    assert_eq!(saved["key_saved"], true);
    assert!(!saved.to_string().contains(NEW_KEY));
    let upstream_b = thread::spawn(move || {
        let req = model_b.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
        assert_eq!(header(&req, "Authorization"), Some(format!("Bearer {NEW_KEY}").as_str()));
        respond(req, 200, json!({"choices":[{"message":{"content":"来自 B"}}]}));
    });
    assert_eq!(response_json(chat(), 200)["reply"], "来自 B");
    upstream_b.join().unwrap();
    gateway.join().unwrap();
}

#[test]
fn credentials_are_scrubbed_from_chat_titles_and_legacy_sessions_across_restart() {
    const CHAT_KEY: &str = "synthetic-chat-credential-longer-than-thirty-characters";
    const TOKEN: &str = "synthetic-sync-token-for-session-check";
    let temp = tempfile::tempdir().unwrap();
    let sessions_file = temp.path().join("assistant-sessions.json");
    fs::write(temp.path().join("agent-token"), TOKEN).unwrap();
    let model = tiny();
    let url = format!("http://{}", model.server_addr());
    let assistant = Assistant::new(temp.path().to_owned());
    assistant.save_config(&json!({"base_url":url,"model":"synthetic-model","key":CHAT_KEY})).unwrap();
    assert!(assistant.token() == TOKEN, "run this test with STUDY_INBOX_AGENT_TOKEN unset");
    let clean = |body: &str| {
        assert!(!body.contains(CHAT_KEY));
        assert!(!body.contains(TOKEN));
    };
    let old_title: String = CHAT_KEY.chars().take(30).collect();
    let legacy = assistant.sessions.create(temp.path(), None, &[]).unwrap();
    let legacy_id = legacy["id"].as_str().unwrap();
    assistant.sessions.append(temp.path(), legacy_id, &format!("{CHAT_KEY} 旧内容"), TOKEN).unwrap();

    let (base, gateway) = session_gateway(temp.path(), 5);
    let client = input::client(Duration::from_secs(5)).build().unwrap();
    let list = response_json(client.get(format!("{base}/sessions")), 200);
    clean(&list.to_string());
    assert_eq!(list["sessions"][0]["title"], "[已隐藏] 旧内容");
    assert!(!fs::read_to_string(&sessions_file).unwrap().contains(&old_title));

    let session = response_json(client.post(format!("{base}/sessions")).json(&json!({})), 201);
    let id = session["id"].as_str().unwrap();
    let item = format!("{base}/sessions/{id}");
    let upstream = thread::spawn(move || {
        let mut req = model.recv_timeout(Duration::from_secs(5)).unwrap().unwrap();
        let body: Value = serde_json::from_reader(req.as_reader()).unwrap();
        assert!(!body.to_string().contains(CHAT_KEY));
        assert!(!body.to_string().contains(TOKEN));
        respond(req, 200, json!({"choices":[{"message":{
            "content":format!("正常答复 {CHAT_KEY} {TOKEN}")
        }}]}));
    });
    let message = format!("{CHAT_KEY} {TOKEN} 正常提问");
    let reply = response_json(client.post(format!("{base}/chat")).json(&json!({
        "session_id":id, "message":message
    })), 200);
    upstream.join().unwrap();
    clean(&reply.to_string());
    assert_eq!(reply["user_message"], "[已隐藏] [已隐藏] 正常提问");
    assert_eq!(reply["title"], "[已隐藏] [已隐藏] 正常提问");
    assert_eq!(reply["reply"], "正常答复 [已隐藏] [已隐藏]");
    let renamed = response_json(client.patch(&item).json(&json!({"title":format!("改名 {CHAT_KEY}")})), 200);
    assert_eq!(renamed["title"], "改名 [已隐藏]");
    let custom = response_json(client.post(format!("{base}/sessions")).json(&json!({"title":format!("新建 {TOKEN}")})), 201);
    assert_eq!(custom["title"], "新建 [已隐藏]");
    clean(&fs::read_to_string(&sessions_file).unwrap());
    gateway.join().unwrap();

    // Reopen the same files after a key rotation and a fresh gateway instance.
    assistant.save_config(&config_at(&url)).unwrap();
    let (base, reopened) = session_gateway(temp.path(), 2);
    let detail = response_json(client.get(format!("{base}/sessions/{id}")), 200);
    clean(&detail.to_string());
    assert_eq!(detail["messages"][0]["content"], reply["user_message"]);
    assert_eq!(detail["messages"][1]["content"], reply["reply"]);
    assert_eq!(detail["title"], renamed["title"]);
    clean(&response_json(client.get(format!("{base}/sessions")), 200).to_string());
    clean(&fs::read_to_string(sessions_file).unwrap());
    reopened.join().unwrap();
}
