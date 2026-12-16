"""End-to-end native offline provider intake on synthetic fixtures."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check_native import launch

YIBAN = """<ul>
  <li><p class="hw-title">合成作业</p><p class="flow">截止时间：2099.12.28</p>
    <span class="status">进行中</span><textarea>PRIVATE_ANSWER_MARKER</textarea>
    <a href="/group/42/homework/321/detail">进入</a></li>
  <li data-exam-id="123"><p title="合成易班考试"></p>
    <p class="bgc1">2099.12.28 08:00 - 2099.12.28 09:00</p></li>
</ul>"""
MOOC = {"result":{"list":[{"id":77,"name":"合成 MOOC 考试","startTime":4102444800000,
                           "endTime":4102448400000,"submitted":True,
                           "answer":"PRIVATE_ANSWER_MARKER"}]}}

def run(binary: Path, root: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="本地平台合成样本 ") as d:
        scratch = Path(d)
        stage = scratch / "standalone"
        stage.mkdir()
        shutil.copytree(root / "web", stage / "web")
        executable = Path(shutil.copy2(binary, stage / binary.name))
        env = {k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR"}}
        env["PATH"] = str(scratch / "empty-path")
        db = scratch / "native.sqlite3"
        env["STUDY_INBOX_DB"] = str(db)
        y = scratch / "易班.html"
        m = scratch / "MOOC.json"
        y.write_text(YIBAN, encoding="utf-8")
        m.write_text(json.dumps(MOOC), encoding="utf-8")
        y_out = scratch / "yiban-tasks.json"
        m_out = scratch / "mooc-tasks.json"

        def prepare(*args, succeeds=True):
            command = [str(executable), "--prepare-provider", *(str(a) for a in args)]
            result = subprocess.run(command, cwd=stage, env=env, capture_output=True, timeout=8)
            assert (result.returncode == 0) == succeeds, (command, result.returncode, result.stderr)

        prepare("yiban", y, y_out, "合成课程", "42")
        prepare("mooc", m, m_out, "合成课程", "DEMO-2718", "456")
        assert not db.exists(), "parser must not create a database or start a server"
        original = y_out.read_bytes()
        prepare("yiban", y, y_out, "修改", "42", succeeds=False)
        assert y_out.read_bytes() == original
        y.write_text("<html>未登录</html>", encoding="utf-8")
        empty_out = scratch / "empty.json"
        prepare("yiban", y, empty_out, "合成课程", "42", succeeds=False)
        assert not empty_out.exists()
        tasks = []
        for output in (y_out, m_out):
            text = output.read_text(encoding="utf-8")
            assert "PRIVATE_ANSWER_MARKER" not in text and "http" not in text
            values = json.loads(text)["tasks"]
            assert all(set(row) <= {"source","native_id","type","title","course","start_at","due_at","due_date_hint"} for row in values)
            tasks.extend(values)
        assert len(tasks) == 3
        with launch(executable, stage, scratch, db, "--native") as api:
            path = "/api/import/tasks-json"
            assert api.json("POST", path, body={"tasks": tasks})["would_add"] == 3
            assert not api.json("GET", "/api/tasks")
            assert api.json("POST", path, body={"mode": "apply", "tasks": tasks})["added"] == 3
            actual = {row["id"]:row for row in api.json("GET", "/api/tasks")}
            assert set(actual) == {"yiban:hw:42:321", "yiban:exam:42:123", "mooc:exam:DEMO-2718:77"}
            yiban = actual["yiban:hw:42:321"]
            assert yiban["due_at"] is None and yiban["due_date_hint"] == "2099-12-28"
            assert all(row["status"] == "unknown" and row["url"] is None and row["last_synced_at"] is None for row in actual.values())
            replay = api.json("POST", path, body={"mode": "apply", "tasks": tasks})
            assert replay["unchanged"] == 3 and replay["added"] == 0
    print("PASS native 易班/MOOC saved listing → sanitized projection → preview/apply/replay, completely offline")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("binary", type=Path)
    p.add_argument("--root", type=Path, default=Path.cwd())
    args = p.parse_args()
    run(args.binary.resolve(strict=True), args.root.resolve(strict=True))
