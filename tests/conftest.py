"""首次导入 server.app 时也只允许初始化测试库，避免单独跑用例时清理本机库。"""
import pytest


@pytest.fixture(scope="session", autouse=True)
def isolated_app_db(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        path = tmp_path_factory.mktemp("app") / "startup.sqlite3"
        patch.setenv("STUDY_INBOX_DB", str(path))
        yield
