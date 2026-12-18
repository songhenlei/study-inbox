import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from adapters import chaoxing, yuketang
from core.store import Store, pick_next_online_item


SAMPLE_CHAPTER_HTML = """
<input type="hidden" id="enc" value="enc123abc">
<div class="chapter_head">
  <h2>已完成任务点: <span style="color:#00B368">1</span>/4</h2>
</div>
<div class="chapter_unit">
  <div class="chapter_item"><div class="catalog_name">线性方程组的解法</div></div>
  <ul>
    <li>
      <div class="chapter_item" id="cur100" title="线性方程组的消元法">
        <span class="catalog_sbar">1.1</span>
        <span class="icon_yiwanc">已完成</span>
      </div>
      <ul>
        <li>
          <div class="chapter_item" id="cur101" title="线性方程组的概念">
            <span class="catalog_sbar">1.1.1</span>
            <span class="icon_yiwanc">已完成</span>
          </div>
        </li>
        <li>
          <div class="chapter_item" id="cur102" title="线性方程组的消元法">
            <span class="catalog_sbar">1.1.2</span>
            <input type="hidden" value="1" class="knowledgeJobCount">
          </div>
        </li>
      </ul>
    </li>
    <li>
      <div class="chapter_item" id="cur103" title="第一章测验">
        <span class="catalog_sbar">1.2</span>
        <input type="hidden" value="1" class="knowledgeJobCount">
      </div>
    </li>
  </ul>
</div>
<div class="chapter_unit">
  <div class="chapter_item"><div class="catalog_name">行列式</div></div>
  <ul>
    <li>
      <div class="chapter_item" id="cur201" title="二阶与三阶行列式">
        <span class="catalog_sbar">2.1</span>
        <input type="hidden" value="1" class="knowledgeJobCount">
      </div>
    </li>
  </ul>
</div>
"""


def test_parse_chapter_tree_html_nested_sections():
    tree = chaoxing.parse_chapter_tree_html(SAMPLE_CHAPTER_HTML)
    assert tree["enc"] == "enc123abc"
    assert tree["stat_done"] == 1
    assert tree["stat_total"] == 4
    assert len(tree["chapters"]) == 2
    ch1 = tree["chapters"][0]
    assert ch1["no"] == 1
    assert ch1["title"] == "线性方程组的解法"
    kids = [s["knowledge_id"] for s in ch1["sections"]]
    assert kids == ["100", "101", "102", "103"]
    assert ch1["sections"][1]["is_done"] is True
    assert ch1["sections"][2]["todo_jobs"] == 1
    assert ch1["sections"][2]["section_no"] == "1.1.2"


def test_parse_cards_m_arg_filters_video_and_quiz_only():
    cards_html = (
        "<script>try { mArg = "
        + json.dumps(
            {
                "attachments": [
                    {
                        "type": "document",
                        "job": None,
                        "property": {"module": "insertdoc", "name": "讲义.pdf"},
                    },
                    {
                        "type": None,
                        "job": None,
                        "property": {"module": "insertimage"},
                    },
                    {
                        "type": "video",
                        "job": True,
                        "isPassed": None,
                        "jobid": "v1",
                        "property": {"module": "insertvideo", "name": "函数的有界性.mp4"},
                    },
                    {
                        "type": "video",
                        "job": None,
                        "isPassed": True,
                        "jobid": "v2",
                        "property": {"module": "insertvideo", "name": "已完成视频.mov"},
                    },
                    {
                        "type": "workid",
                        "job": True,
                        "isPassed": None,
                        "jobid": "work-abc",
                        "property": {"module": "work", "title": "第一章测验"},
                    },
                ]
            },
            ensure_ascii=False,
        )
        + "; } catch(e) {}</script>"
    )
    items = chaoxing.parse_cards_m_arg(
        cards_html,
        section_no="2.1.2",
        section_title="具有某种特性的函数",
        url="https://mooc1.chaoxing.com/mycourse/studentstudy?chapterId=999",
    )
    assert len(items) == 3
    assert items[0]["kind"] == "video"
    assert items[0]["title"] == "函数的有界性"
    assert items[0]["status"] == "todo"
    assert items[0]["url"].endswith("chapterId=999")
    assert items[1]["kind"] == "video"
    assert items[1]["title"] == "已完成视频"
    assert items[1]["status"] == "done"
    assert items[2]["kind"] == "quiz"
    assert items[2]["title"] == "第一章测验"
    assert items[2]["status"] == "todo"


def test_parse_cards_m_arg_done_via_section_flag():
    cards_html = (
        "<script>mArg = "
        + json.dumps(
            {
                "attachments": [
                    {
                        "type": "video",
                        "job": None,
                        "isPassed": None,
                        "jobid": "v99",
                        "property": {"module": "insertvideo", "name": "导论.mov"},
                    }
                ]
            },
            ensure_ascii=False,
        )
        + ";</script>"
    )
    items = chaoxing.parse_cards_m_arg(cards_html, section_done=True)
    assert len(items) == 1
    assert items[0]["status"] == "done"


def test_pick_next_online_item_orders_by_chapter_then_position():
    chapters = [
        {
            "no": 3,
            "title": "第三章",
            "items": [
                {"kind": "video", "title": "3.1 视频", "status": "todo", "url": "https://mooc1.chaoxing.com/c3"},
            ],
        },
        {
            "no": 1,
            "title": "第一章",
            "items": [
                {"kind": "video", "title": "1.1 视频", "status": "done", "url": "https://mooc1.chaoxing.com/c1a"},
                {"kind": "quiz", "title": "1.2 测验", "status": "done", "url": "https://mooc1.chaoxing.com/c1b"},
            ],
        },
        {
            "no": 2,
            "title": "第二章",
            "items": [
                {"kind": "video", "title": "2.1 视频", "status": "done", "url": "https://mooc1.chaoxing.com/c2a"},
                {"kind": "video", "title": "2.2 视频", "status": "todo", "url": "https://mooc1.chaoxing.com/c2b"},
                {"kind": "quiz", "title": "2.3 测验", "status": "todo", "url": "https://mooc1.chaoxing.com/c2c"},
            ],
        },
    ]
    nxt = pick_next_online_item(chapters)
    assert nxt is not None
    assert nxt["chapter_no"] == 2
    assert nxt["chapter_title"] == "第二章"
    assert nxt["kind"] == "video"
    assert nxt["title"] == "2.2 视频"
    assert nxt["status"] == "todo"
    assert nxt["url"] == "https://mooc1.chaoxing.com/c2b"


def test_pick_next_online_item_all_done_returns_none():
    chapters = [
        {"no": 1, "title": "第一章", "items": [{"kind": "video", "title": "v1", "status": "done", "url": "https://x"}]},
        {"no": 2, "title": "第二章", "items": [{"kind": "quiz", "title": "q1", "status": "done", "url": "https://y"}]},
    ]
    assert pick_next_online_item(chapters) is None


def test_build_online_course_excludes_empty_or_doc_only():
    course = {"courseid": 1001, "clazzid": 2002, "cpi": "3003", "name": "离散数学B"}
    assert chaoxing.build_online_course(course, "enc", []) is None
    assert (
        chaoxing.build_online_course(
            course,
            "enc",
            [{"no": 1, "title": "课件", "items": [{"kind": "document", "title": "a.pdf", "status": "unknown"}]}],
        )
        is None
    )


def test_yuketang_parse_online_course_filters_classroom_ppt_and_keeps_video_quiz():
    # 仅课堂 PPT (leaf_type=8) -> 返回 None
    ppt_only = {
        "course_chapter": [
            {"name": "第一章", "section_leaf_list": [{"id": 10, "name": "PPT", "leaf_type": 8}]}
        ]
    }
    assert yuketang.parse_online_course("31681295", "思想道德与法治", ppt_only, {"leaf_schedules": {"10": 0}}) is None

    # 含视频 (leaf_type=0) 和测验 (leaf_type=4)
    mixed = {
        "course_chapter": [
            {
                "name": "第一章",
                "section_leaf_list": [
                    {"id": 101, "name": "1.1 视频", "leaf_type": 0},
                    {"id": 102, "name": "1.2 课堂PPT", "leaf_type": 8},
                ],
            },
            {
                "name": "第二章",
                "section_leaf_list": [
                    {"id": 201, "name": "2.1 章节测验", "leaf_type": 4},
                    {"id": 202, "name": "2.2 视频", "leaf_type": 0},
                ],
            },
        ]
    }
    sched = {"leaf_schedules": {"101": 1, "201": 0, "202": 0}}
    oc = yuketang.parse_online_course("31681295", "思想道德与法治", mixed, sched)
    assert oc is not None
    assert oc["source"] == "yuketang"
    assert oc["items_total"] == 3
    assert oc["items_done"] == 1
    assert oc["next"]["chapter_no"] == 2
    assert oc["next"]["kind"] == "quiz"
    assert oc["next"]["title"] == "2.1 章节测验"
    # 视频 URL 指向 video-student，测验 URL 指向课程页（不直接开考）
    assert "/xcloud/video-student/31681295/101" in oc["chapters"][0]["items"][0]["url"]
    assert "/v2/web/studentLog/31681295" in oc["next"]["url"]


def test_store_and_api_online_courses_sorting_filtering_and_ignore(tmp_path, monkeypatch):
    import server.app as app_module

    test_store = Store(tmp_path / "online.sqlite3")
    monkeypatch.setattr(app_module, "store", test_store)
    monkeypatch.setattr(app_module, "DEMO_MODE", False)
    client = TestClient(app_module.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000))
    headers = {"Origin": "http://127.0.0.1:8788"}

    test_store.replace_online_courses(
        "chaoxing",
        [
            {
                "course_id": "1",
                "name": "国家安全教育",
                "clazz_id": "c1",
                "open_url": "https://mooc1.chaoxing.com/c1",
                "chapter_count": 2,
                "items_total": 2,
                "items_done": 2,
                "chapters": [
                    {"no": 1, "title": "导论", "items": [{"kind": "video", "title": "导论", "status": "done", "url": "https://mooc1.chaoxing.com/1"}]},
                    {"no": 2, "title": "第一章", "items": [{"kind": "quiz", "title": "测验", "status": "done", "url": "https://mooc1.chaoxing.com/2"}]},
                ],
            },
            {
                "course_id": "2",
                "name": "高等数学",
                "clazz_id": "c2",
                "open_url": "https://mooc1.chaoxing.com/c2",
                "chapter_count": 11,
                "items_total": 163,
                "items_done": 19,
                "chapters": [
                    {"no": 2, "title": "第一章 函数与极限", "items": [{"kind": "video", "title": "函数的有界性", "status": "todo", "url": "https://mooc1.chaoxing.com/m2"}]},
                ],
            },
            {
                "course_id": "3",
                "name": "线性代数",
                "clazz_id": "c3",
                "open_url": "https://mooc1.chaoxing.com/c3",
                "chapter_count": 6,
                "items_total": 86,
                "items_done": 0,
                "chapters": [
                    {"no": 1, "title": "线性方程组的解法", "items": [{"kind": "video", "title": "线性方程组的概念", "status": "todo", "url": "https://mooc1.chaoxing.com/l1"}]},
                ],
            },
            # 无视频/测验的空课程应被过滤
            {
                "course_id": "4",
                "name": "离散数学B",
                "clazz_id": "c4",
                "open_url": "https://mooc1.chaoxing.com/c4",
                "chapter_count": 7,
                "chapters": [
                    {"no": 1, "title": "参考资料", "items": [{"kind": "document", "title": "课件.pdf", "status": "unknown", "url": "https://mooc1.chaoxing.com/d1"}]}
                ],
            },
        ],
    )

    resp = client.get("/api/online-courses")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    body = resp.json()
    assert body["generated_at"] is not None
    names = [c["name"] for c in body["courses"]]
    # 离散数学B 被过滤；未完成按 next.chapter_no 升序排在前面，全部完成的排最后
    assert names == ["线性代数", "高等数学", "国家安全教育"]
    assert body["courses"][0]["next"]["chapter_no"] == 1
    assert body["courses"][1]["items_done"] == 19
    assert body["courses"][1]["items_total"] == 163
    assert body["courses"][2]["next"] is None

    # 忽略一门网课后可恢复（不删行）
    assert client.post("/api/ignore", json={"source": "chaoxing", "course": "线性代数"}, headers=headers).status_code == 200
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["高等数学", "国家安全教育"]
    assert client.delete("/api/ignore", params={"source": "chaoxing", "course": "线性代数"}, headers=headers).status_code == 200
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["线性代数", "高等数学", "国家安全教育"]

    # 在已忽略基础上彻底删除一门网课：删行 + 清忽略 + 再次同步不再复活
    assert client.post("/api/ignore", json={"source": "chaoxing", "course": "线性代数"}, headers=headers).status_code == 200
    assert client.post("/api/delete", json={"source": "chaoxing", "course": "线性代数"}, headers=headers).status_code == 200
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["高等数学", "国家安全教育"]
    assert client.get("/api/ignore").json()["items"] == []

    # 模拟下次同步重新推入「线性代数」，应被永久屏蔽不复活
    test_store.replace_online_courses(
        "chaoxing",
        [
            {
                "course_id": "3",
                "name": "线性代数",
                "clazz_id": "c3",
                "open_url": "https://mooc1.chaoxing.com/c3",
                "chapter_count": 6,
                "items_total": 86,
                "items_done": 0,
                "chapters": [
                    {"no": 1, "title": "线性方程组的解法", "items": [{"kind": "video", "title": "线性方程组的概念", "status": "todo", "url": "https://mooc1.chaoxing.com/l1"}]},
                ],
            },
        ],
        complete=False,
    )
    assert [c["name"] for c in client.get("/api/online-courses").json()["courses"]] == ["高等数学", "国家安全教育"]


def test_sync_chaoxing_persists_online_courses(tmp_path, monkeypatch):
    import server.app as app_module

    test_store = Store(tmp_path / "sync.sqlite3")
    monkeypatch.setattr(app_module, "store", test_store)
    monkeypatch.setattr(app_module, "DEMO_MODE", False)
    cookie_file = tmp_path / "cx.json"
    cookie_file.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie_file))

    def fake_run(cmd, **kwargs):
        out_path = cmd[cmd.index("--out") + 1]
        payload = {
            "tasks": [],
            "online_courses": [
                {
                    "course_id": "265554981",
                    "name": "高等数学",
                    "clazz_id": "151149918",
                    "enc": "encval",
                    "open_url": "https://mooc1.chaoxing.com/mooc-ans/visit/stucoursemiddle?courseid=265554981",
                    "chapter_count": 11,
                    "items_total": 163,
                    "items_done": 19,
                    "chapters": [
                        {
                            "no": 2,
                            "title": "第一章 函数与极限",
                            "items": [
                                {
                                    "kind": "video",
                                    "title": "函数的有界性",
                                    "section_no": "2.1.2",
                                    "status": "todo",
                                    "url": "https://mooc1.chaoxing.com/mycourse/studentstudy?chapterId=1198273575",
                                }
                            ],
                        }
                    ],
                }
            ],
            "online_courses_complete": True,
        }
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(app_module.subprocess, "run", fake_run)
    client = TestClient(app_module.app, base_url="http://127.0.0.1:8788", client=("127.0.0.1", 50000))
    r = client.post("/api/sync/chaoxing", headers={"Origin": "http://127.0.0.1:8788"})
    assert r.status_code == 200
    assert r.json() == {"synced": 0, "platform": "chaoxing"}
    oc = client.get("/api/online-courses").json()
    assert len(oc["courses"]) == 1
    assert oc["courses"][0]["name"] == "高等数学"
    assert oc["courses"][0]["next"]["title"] == "函数的有界性"


def test_frontend_online_courses_filter_and_next_label():
    """验证前端 web/app.js 的 filterOnlineCourses 与 formatOnlineNextLabel 逻辑。"""
    import shutil
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    # Extract pure functions filterOnlineCourses and formatOnlineNextLabel
    start = app_js.index("function formatOnlineNextLabel(")
    end = app_js.index("async function openExternalUrl(")
    snippet = app_js[start:end]
    script = (
        snippet
        + """
const out = filterOnlineCourses([
  { name: "高等数学", items_total: 163, chapters: [{ no: 2, items: [{ kind: "video" }] }] },
  { name: "离散数学B", items_total: 0, chapters: [{ no: 1, items: [{ kind: "document" }] }] },
  { name: "只统计了课件", items_total: 3, chapters: [{ no: 1, items: [{ kind: "document" }] }] },
  { name: "空课", items_total: 0, chapters: [] },
  { name: "只有测验", items_total: 0, chapters: [{ no: 1, items: [{ kind: "quiz" }] }] },
]);
const label1 = formatOnlineNextLabel({ chapter_no: 2, section_no: "2.1.2", kind: "video", title: "函数的有界性" });
const label2 = formatOnlineNextLabel({ chapter_no: 1, kind: "quiz", title: "第一章测验" });
console.log(JSON.stringify({ names: out.map(c => c.name), label1, label2 }));
"""
    )
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    res = json.loads(proc.stdout.strip())
    assert res["names"] == ["高等数学", "只有测验"]
    assert res["label1"] == "第 2 章 (2.1.2) · 视频 · 函数的有界性"
    assert res["label2"] == "第 1 章 · 章节测验 · 第一章测验"

