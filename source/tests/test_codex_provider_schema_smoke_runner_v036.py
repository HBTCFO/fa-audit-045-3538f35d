from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_ROOT = ROOT / "scripts"
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from codex_provider_schema_smoke import (  # noqa: E402
    _write_fake_executable,
    run_fake_verification,
    run_smoke,
)


def test_schema_smoke_runner_with_fake_executables() -> None:
    result = run_fake_verification(ROOT)

    assert result["status"] == "passed"
    assert all(result["checks"].values())


def test_schema_smoke_reports_only_safe_v2_validation_metadata() -> None:
    with tempfile.TemporaryDirectory(
        prefix="foodagent-schema-smoke-safe-test-"
    ) as temporary:
        executable = _write_fake_executable(
            Path(temporary),
            invalid=True,
        )
        result = run_smoke(
            ROOT,
            executable=str(executable),
            timeout_seconds=2,
        )

    assert result["safeStage"] == "matches_validation"
    assert result["issueCodes"] == ["match_offer_bijection_invalid"]
    assert result["issueCount"] == 1
    assert result["applicationValidationPassed"] is False
    assert result["providerCallCount"] == 1
    assert result["retries"] == 0
    assert result["rawOutputRemoved"] is True
    assert result["temporaryDirectoryRemoved"] is True

    rendered = json.dumps(result, ensure_ascii=False, sort_keys=True)
    assert "invented-offer" not in rendered
    assert "synthetic process detail" not in rendered
    assert "errors" not in result
