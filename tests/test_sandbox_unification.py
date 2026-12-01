"""اختبارات انحدار: توحيد مسار اختبارات المشاريع على المسار الآمن."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from zyko.coder.precheck import run_project_tests
from zyko.sandbox import jail
from zyko.sandbox.contracts import PermissionContract
from zyko.sandbox.jail import write_roots


def _env_fingerprint(env: dict[str, str]) -> str:
    payload = json.dumps(env, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _fake_run(captured: dict, returncode: int = 0, stdout: str = "1 passed in 0.1s\n"):
    def fake(argv, **kwargs):
        captured["argv"] = list(argv)
        captured["env"] = dict(kwargs.get("env") or {})
        captured["cwd"] = kwargs.get("cwd")
        captured["preexec_fn"] = kwargs.get("preexec_fn")
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    return fake


def test_child_env_is_sanitized_fingerprint(monkeypatch, tmp_path) -> None:
    """بصمة SHA-256 لبيئة الابن = بيئة العقد المصفّاة، بلا أي مفتاح دخيل."""
    probe_name = "ZYVO_PROBE_MARKER"
    monkeypatch.setenv(probe_name, "probe-value")
    captured: dict = {}
    monkeypatch.setattr("zyko.sandbox.runner.subprocess.run", _fake_run(captured))

    report = run_project_tests(tmp_path)

    assert report.ok
    assert probe_name not in captured["env"]
    py_name = Path(sys.executable).name.removesuffix(".exe") or "python"
    contract = PermissionContract.for_roots(
        tmp_path,
        allow_run_tests=True,
        allowed_commands=(py_name, "python", "python3", "pytest"),
        timeout_s=180,
    )
    assert _env_fingerprint(captured["env"]) == _env_fingerprint(contract.sanitized_env())
    if jail.jail_level() != "none":
        assert captured["preexec_fn"] is not None


def test_shadow_pytest_py_is_rejected_before_execution(tmp_path) -> None:
    """ملف pytest.py في جذر التشغيل يرفض قبل أي عملية، ولا ينفّذ كوده."""
    marker = tmp_path.parent / "shadow-marker.txt"
    (tmp_path / "pytest.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n",
        encoding="utf-8",
    )

    report = run_project_tests(tmp_path)

    assert not report.ok
    assert "pytest.py" in " ".join(report.problems)
    assert not marker.exists()


def test_write_scope_and_jail_level_are_honest(tmp_path) -> None:
    """جذور الكتابة محدودة، ومستوى الحبس في التقرير هو المستوى الفعلي."""
    contract = PermissionContract.for_roots(
        tmp_path, allow_run_tests=True, allowed_commands=("python3",), timeout_s=180
    )
    roots = write_roots(contract.roots)
    assert str(tmp_path.resolve()) in roots
    assert str(Path(tempfile.gettempdir()).resolve()) in roots
    assert "" not in roots and "/" not in roots

    report = run_project_tests(tmp_path)

    assert report.jail_level == jail.jail_level()
    assert report.jail_level in {"none", "landlock", "bwrap"}
    if jail.jail_level() == "none":
        # صدق موثق: لا ادعاء حبس حين لا حبس في هذه البيئة
        assert report.jail_level == "none"
    else:
        outside = Path(tempfile.gettempdir()).parent / "zyko-unification-outside.txt"
        (tmp_path / "test_outside.py").write_text(
            "from pathlib import Path\n"
            f"Path({str(outside)!r}).write_text('x')\n"
            "def test_outside():\n    assert True\n",
            encoding="utf-8",
        )
        report2 = run_project_tests(tmp_path)
        assert not outside.exists()
        assert report2.jail_level == jail.jail_level()


def test_no_tests_collected_is_rejected(monkeypatch, tmp_path) -> None:
    """خروج pytest بـ 5 = لا اختبارات مجمّعة؛ يُرفض صراحةً لا يُحسب نجاحًا."""
    captured: dict = {}
    monkeypatch.setattr(
        "zyko.sandbox.runner.subprocess.run",
        _fake_run(captured, returncode=5, stdout="no tests ran\n"),
    )

    report = run_project_tests(tmp_path)

    assert not report.ok
    assert "لم تُجمَع أي اختبارات" in " ".join(report.problems)
