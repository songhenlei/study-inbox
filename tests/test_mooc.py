"""中国大学 MOOC（adapters/mooc.py）离线单元测试与同步/API 往返测试。"""

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from adapters import login, mooc, registry
from core.store import Store


def _sample_term_dto_mixed():
    return {
        "code": 0,
        "result": {
            "mocTermDto": {
                "id": 1488478444,
                "courseName": "中国近现代史纲要",
                "chapters": [
                    {
                        "id": 200,
                        "position": 2,
                        "name": "第二章 辛亥革命",
                        "lessons": [
                            {
                                "id": 2001,
                                "position": 1,
                                "name": "2.1 辛亥革命爆发",
                                "units": [
                                    {"id": 20011, "position": 1, "name": "2.1.1 历史背景", "contentType": 1, "viewStatus": 5},
                                    {"id": 20012, "position": 2, "name": "2.1.2 扩展阅读.pdf", "contentType": 3, "viewStatus": 0},
                                    {"id": 20013, "position": 3, "name": "2.1.3 革命过程", "contentType": 1, "learnProgress": 35},
                                    {"id": 20014, "position": 4, "name": "讨论题", "contentType": 6},
                                ],
                            }
                        ],
                        "quizs": [
                            {"id": 9201, "name": "第二章单元测验", "testStatus": 0},
                        ],
                    },
                    {
                        "id": 100,
                        "position": 1,
                        "name": "第一章 反对外国侵略的斗争",
                        "lessons": [
                            {
                                "id": 1001,
                                "position": 1,
                                "name": "1.1 鸦片战争",
                                "units": [
                                    {"id": 10011, "position": 1, "name": "1.1.1 战争起因", "contentType": 1, "finished": True},
                                    {"id": 10012, "position": 2, "name": "1.1.2 随堂测验", "contentType": 5, "submitted": True},
                                ],
                            }
                        ],
                    },
                ],
            }
        },
    }


def _sample_term_dto_all_done():
    return {
        "code": 0,
        "result": {
            "mocTermDto": {
                "id": 1488478444,
                "courseName": "中国近现代史纲要",
                "chapters": [
                    {
                        "id": 100,
                        "position": 1,
                        "name": "第一章",
                        "lessons": [
                            {
                                "id": 1001,
                                "position": 1,
                                "name": "1.1",
                                "units": [
                                    {"id": 10011, "position": 1, "name": "视频一", "contentType": 1, "viewStatus": 5},
                                    {"id": 10012, "position": 2, "name": "视频二", "contentType": 1, "learnProgress": 100},
                                ],
                            }
                        ],
                        "quizs": [
                            {"id": 9101, "name": "第一章单元测验", "userScore": 10.0},
                        ],
                    }
                ],
            }
        },
    }


def test_registry_and_login_config_include_mooc():
    assert "mooc" in registry.ADAPTERS
    cfg = registry.ADAPTERS["mooc"]
    assert cfg["label"] == "中国大学MOOC"
    assert cfg["script"] == "adapters/mooc.py"
    assert cfg["cookies"] == ".cache/mooc-cookies.json"

    lcfg = login.PLATFORMS["mooc"]
    assert "STUDY_SESS" in lcfg["cookies"]
    # home 不能是登录页 URL 的前缀，否则未扫码就会误判已登录
    assert not (lcfg["home"] and lcfg["url"].startswith(lcfg["home"].split("?")[0]))


def test_parse_term_dto_chapter_order_types_and_next():
    oc = mooc.parse_term_dto("ZSTU-1002603073", "中国近现代史纲要", _sample_term_dto_mixed())
    assert oc is not None
    assert oc["source"] == "mooc"
    assert oc["course_id"] == "ZSTU-1002603073"
    assert oc["clazz_id"] == "1488478444"
    assert oc["open_url"] == "https://www.icourse163.org/learn/ZSTU-1002603073?tid=1488478444#/learn/content"
    assert oc["chapter_count"] == 2
    # 文档 (contentType=3) 与讨论 (contentType=6) 被忽略：1章2项(done) + 2章3项(1 done, 2 todo) = 5项
    assert oc["items_total"] == 5
    assert oc["items_done"] == 3
    assert [c["no"] for c in oc["chapters"]] == [1, 2]

    nxt = oc["next"]
    assert nxt is not None
    assert nxt["chapter_no"] == 2
    assert nxt["kind"] == "video"
    assert nxt["title"] == "2.1.3 革命过程"
    assert nxt["status"] == "todo"
    assert (
        nxt["url"]
        == "https://www.icourse163.org/mooc/learn/ZSTU-1002603073/content/2001?tid=1488478444&unitId=20013&chapterId=200"
    )
    quiz_items = [it for it in oc["chapters"][1]["items"] if it["kind"] == "quiz"]
    assert len(quiz_items) == 1
    assert quiz_items[0]["url"] == "https://www.icourse163.org/mooc/learn/ZSTU-1002603073/assessments?tid=1488478444"


def test_parse_term_dto_real_mooc_deep_links_and_nested_quiz_status():
    """验证真实 getLastLearnedMocTermDto 结构（unit.lessonId/chapterId 与 quiz.test.userScore/viewStatus）。"""
    payload = {
        "code": 0,
        "result": {
            "mocTermDto": {
                "id": 1488478444,
                "courseName": "中国近现代史纲要",
                "chapters": [
                    {
                        "id": 1252987070,
                        "position": 5,
                        "name": "第五讲",
                        "lessons": [
                            {
                                "id": 1279352441,
                                "position": 3,
                                "name": "三、毛泽东领袖地位的形成",
                                "units": [
                                    {
                                        "id": 1322144020,
                                        "lessonId": 1279352441,
                                        "chapterId": 1252987070,
                                        "position": 1,
                                        "name": "毛泽东领袖地位的形成",
                                        "contentType": 1,
                                        "viewStatus": 5,
                                    }
                                ],
                            }
                        ],
                        "quizs": [
                            {
                                "id": 1279352443,
                                "contentId": 1258874880,
                                "chapterId": 1252987070,
                                "name": "第五章 单元测验",
                                "viewStatus": 5,
                                "test": {"id": 1258874880, "usedTryCount": 1, "userScore": 21.0, "totalScore": 23.0},
                            }
                        ],
                    },
                    {
                        "id": 1252987071,
                        "position": 6,
                        "name": "第六讲",
                        "lessons": [
                            {
                                "id": 1279352444,
                                "position": 1,
                                "name": "一、从局部抗战到全国性抗战",
                                "units": [
                                    {
                                        "id": 1322144027,
                                        "lessonId": 1279352444,
                                        "chapterId": 1252987071,
                                        "position": 3,
                                        "name": "千人坑累累白骨—侵华日军罪行滔滔",
                                        "contentType": 1,
                                        "viewStatus": 0,
                                    }
                                ],
                            }
                        ],
                        "quizs": [
                            {
                                "id": 1279352448,
                                "contentId": 1258871899,
                                "chapterId": 1252987071,
                                "name": "第六章 单元测验",
                                "viewStatus": 0,
                                "test": {"id": 1258871899, "usedTryCount": 0, "userScore": None, "totalScore": 23.0},
                            }
                        ],
                    },
                ],
            }
        },
    }
    oc = mooc.parse_term_dto("ZSTU-1002603073", "中国近现代史纲要", payload)
    assert oc is not None
    assert oc["items_total"] == 4
    assert oc["items_done"] == 2
    assert oc["chapters"][0]["items"][0]["url"] == (
        "https://www.icourse163.org/mooc/learn/ZSTU-1002603073/content/1279352441"
        "?tid=1488478444&unitId=1322144020&chapterId=1252987070"
    )
    assert oc["chapters"][0]["items"][1]["status"] == "done"
    assert oc["chapters"][1]["items"][1]["status"] == "todo"
    assert oc["chapters"][1]["items"][1]["url"] == (
        "https://www.icourse163.org/mooc/learn/ZSTU-1002603073/assessments?tid=1488478444"
    )
    assert oc["next"] is not None
    assert oc["next"]["title"] == "千人坑累累白骨—侵华日军罪行滔滔"
    assert oc["next"]["url"] == (
        "https://www.icourse163.org/mooc/learn/ZSTU-1002603073/content/1279352444"
        "?tid=1488478444&unitId=1322144027&chapterId=1252987071"
    )


def test_parse_term_dto_retains_fully_completed_course():
    oc = mooc.parse_term_dto("ZSTU-1002603073", "中国近现代史纲要", _sample_term_dto_all_done())
    assert oc is not None
    assert oc["items_total"] == 3
    assert oc["items_done"] == 3
    assert oc["next"] is None


def test_parse_term_dto_filters_course_without_video_or_quiz():
    doc_only = {
        "result": {
            "mocTermDto": {
                "id": 999,
                "courseName": "纯资料课",
                "chapters": [
                    {
                        "id": 1,
                        "position": 1,
                        "name": "资料",
                        "lessons": [
                            {
                                "id": 10,
                                "position": 1,
                                "name": "阅读",
                                "units": [
                                    {"id": 101, "position": 1, "name": "课件.pdf", "contentType": 3},
                                    {"id": 102, "position": 2, "name": "说明", "contentType": 4},
                                    {"id": 103, "position": 3, "name": "讨论", "contentType": 6},
                                ],
                            }
                        ],
                    }
                ],
            }
        }
    }
    assert mooc.parse_term_dto("ZJU-999", "纯资料课", doc_only) is None


def test_parse_term_dto_unknown_status_when_fields_missing():
    minimal = {
        "result": {
            "mocTermDto": {
                "id": 9001,
                "courseName": "C语言程序设计",
                "chapters": [
                    {
                        "id": 1,
                        "position": 1,
                        "name": "第一周",
                        "lessons": [
                            {"id": 11, "position": 1, "name": "简介", "units": [{"id": 111, "position": 1, "name": "什么是C语言", "contentType": 1}]}
                        ],
                    }
                ],
            }
        }
    }
    oc = mooc.parse_term_dto("ZJU-9001", "C语言程序设计", minimal)
    assert oc is not None
    assert oc["chapters"][0]["items"][0]["status"] == "unknown"
    assert oc["next"]["status"] == "unknown"


def test_extract_home_courses_deduplicates():
    rows = mooc.extract_home_courses(
        [
            {"text": "中国近现代史纲要", "href": "https://www.icourse163.org/course/ZSTU-1002603073?tid=1488478444"},
            {"text": "中国近现代史纲要", "href": "https://www.icourse163.org/learn/ZSTU-1002603073"},
            {"text": "C语言程序设计", "href": "https://www.icourse163.org/course/ZJU-9001"},
            {"text": "无关链接", "href": "https://www.icourse163.org/category/computer"},
        ]
    )
    assert rows == [
        {"slug": "ZSTU-1002603073", "name": "中国近现代史纲要", "tid": "1488478444"},
        {"slug": "ZJU-9001", "name": "C语言程序设计", "tid": None},
    ]


def test_mooc_main_reports_needs_reauth_when_missing_or_unauthenticated(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "missing.json"
    monkeypatch.setattr(mooc.sys, "argv", ["mooc.py", "--cookies", str(missing)])
    assert mooc.main() == 2
    assert "NEEDS_REAUTH" in capsys.readouterr().err

    anon = tmp_path / "anon.json"
    anon.write_text(json.dumps([{"name": "NTESSTUDYSI", "value": "x", "domain": ".icourse163.org"}]), encoding="utf-8")
    monkeypatch.setattr(mooc.sys, "argv", ["mooc.py", "--cookies", str(anon)])
    assert mooc.main() == 2
    assert "NEEDS_REAUTH" in capsys.readouterr().err


def test_sync_mooc_api_roundtrip_and_keeps_completed_course(tmp_path, monkeypatch):
    import server.app as app_module

    test_store = Store(tmp_path / "mooc.sqlite3")
    monkeypatch.setattr(app_module, "store", test_store)
    monkeypatch.setattr(app_module, "DEMO_MODE", False)
    cookie_file = tmp_path / "mooc-cookies.json"
    cookie_file.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("STUDY_INBOX_COOKIES", str(cookie_file))

    completed_course = mooc.parse_term_dto("ZSTU-1002603073", "中国近现代史纲要", _sample_term_dto_all_done())
    exam_task = mooc.parse_exam_list(
        "ZSTU-1002603073",
        "中国近现代史纲要",
        1488478444,
        {"result": [{"id": 77, "name": "期末考试", "finished": True}]},
        "2026-12-16T09:40",
    )

    def fake_run(cmd, **kwargs):
        out_path = cmd[cmd.index("--out") + 1]
        payload = {
            "tasks": exam_task,
            "scores": [],
            "online_courses": [completed_course],
            "online_courses_complete": True,
        }
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(app_module.subprocess, "run", fake_run)
    client = TestClient(app_module.app, base_url="http://127.0.0.1:8789", client=("127.0.0.1", 50000))
    r = client.post("/api/sync/mooc", headers={"Origin": "http://127.0.0.1:8789"})
    assert r.status_code == 200
    assert r.json() == {"synced": 1, "platform": "mooc"}

    oc_resp = client.get("/api/online-courses").json()
    assert len(oc_resp["courses"]) == 1
    c = oc_resp["courses"][0]
    assert c["source"] == "mooc"
    assert c["name"] == "中国近现代史纲要"
    assert c["items_done"] == 3 and c["items_total"] == 3
    assert c["next"] is None
