from __future__ import annotations

from pathlib import Path

import foodagent_local

from foodagent_local_backend.config import BackendConfig


def test_entrypoint_binds_only_loopback(monkeypatch, tmp_path: Path):
    pwa = tmp_path / "dist"
    pwa.mkdir()
    (pwa / "index.html").write_text("ok", encoding="utf-8")
    config = BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=pwa,
        cdp_endpoint="http://127.0.0.1:9223",
    )
    monkeypatch.setattr(
        foodagent_local.BackendConfig,
        "from_environment",
        classmethod(lambda _cls, _root: config),
    )
    monkeypatch.setattr(foodagent_local, "create_app", lambda _config: object())
    observed = {}

    def fake_run(_app, **kwargs):
        observed.update(kwargs)

    monkeypatch.setattr(foodagent_local.uvicorn, "run", fake_run)
    assert foodagent_local.main() == 0
    assert observed["host"] == "127.0.0.1"
    assert observed["access_log"] is False


def test_entrypoint_reports_missing_build_without_traceback(
    monkeypatch,
    tmp_path: Path,
    capsys,
):
    config = BackendConfig(
        data_dir=tmp_path / "data",
        pwa_dist=tmp_path / "missing",
        cdp_endpoint="http://127.0.0.1:9223",
    )
    monkeypatch.setattr(
        foodagent_local.BackendConfig,
        "from_environment",
        classmethod(lambda _cls, _root: config),
    )
    assert foodagent_local.main() == 2
    output = capsys.readouterr()
    assert "PWA ещё не собрана" in output.err
    assert "Traceback" not in output.err
