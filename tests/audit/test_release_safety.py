from types import SimpleNamespace
from tools import build_release as release


def test_build_never_terminates_running_user_sessions(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(release, "DIST", tmp_path)
    def record(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="")
    monkeypatch.setattr(release.subprocess, "run", record)
    release.run_pyinstaller("test")
    assert not any("taskkill" in str(cmd[0]).lower() for cmd in calls)
