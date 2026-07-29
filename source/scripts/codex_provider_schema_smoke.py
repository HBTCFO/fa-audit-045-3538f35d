#!/usr/bin/env python3
"""One-shot sanitized smoke for the 0.3.7 minimal matcher contract."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Any, Sequence


EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class OneExecLimitError(RuntimeError):
    pass


@dataclass
class Observation:
    exec_attempts: int = 0
    exec_started: int = 0
    process_started: bool = False
    exit_code: int | None = None
    elapsed_milliseconds: int = 0
    timed_out: bool = False
    output_file_created: bool = False
    output_file_non_empty: bool = False
    json_parsed: bool = False
    stdout_length: int = 0
    stderr_length: int = 0
    stdout_hash: str = EMPTY_SHA256
    stderr_hash: str = EMPTY_SHA256
    stderr_reason: str = "unknown_provider_failure"
    shell_used: bool = False
    _output_path: Path | None = field(default=None, repr=False)


class OneExecGate:
    def __init__(self) -> None:
        self.attempts = 0
        self.started = 0

    def authorize(self) -> None:
        self.attempts += 1
        if self.attempts > 1:
            raise OneExecLimitError("second_exec_blocked")


def _hash_buffer(value: str | bytes | None) -> tuple[int, str]:
    if value is None:
        return 0, EMPTY_SHA256
    raw = bytearray(
        value.encode("utf-8", errors="replace")
        if isinstance(value, str)
        else value
    )
    try:
        return len(raw), hashlib.sha256(raw).hexdigest()
    finally:
        for index in range(len(raw)):
            raw[index] = 0
        del raw


def _safe_reason(value: str | bytes | None) -> str:
    if value is None:
        return "unknown_provider_failure"
    text = (
        value.decode("utf-8", errors="replace")
        if isinstance(value, bytes)
        else value
    )
    normalized = " ".join(text.casefold().split())
    text = ""
    if any(
        marker in normalized
        for marker in (
            "not logged in",
            "login required",
            "authentication failed",
            "unauthorized",
        )
    ):
        return "authentication_unavailable"
    if "model" in normalized and any(
        marker in normalized
        for marker in ("unavailable", "not found", "unsupported")
    ):
        return "default_model_unavailable"
    if any(
        marker in normalized
        for marker in (
            "rate limit",
            "quota exceeded",
            "too many requests",
            "429",
        )
    ):
        return "rate_limited_or_quota"
    if any(
        marker in normalized
        for marker in (
            "service unavailable",
            "temporarily unavailable",
            "503",
        )
    ):
        return "service_unavailable"
    if any(
        marker in normalized
        for marker in (
            "network is unreachable",
            "connection failed",
            "failed to connect",
            "name resolution",
        )
    ):
        return "network_unavailable"
    if any(
        marker in normalized
        for marker in (
            "invalid schema",
            "schema is invalid",
            "unsupported schema",
            "structured outputs",
        )
    ):
        return "transport_schema_rejected"
    if any(
        marker in normalized
        for marker in (
            "unexpected argument",
            "unknown option",
            "unsupported flag",
        )
    ):
        return "unsupported_flag"
    return "process_exit_nonzero"


def _project_buffers(
    observation: Observation,
    stdout: str | bytes | None,
    stderr: str | bytes | None,
) -> None:
    observation.stdout_length, observation.stdout_hash = _hash_buffer(
        stdout
    )
    observation.stderr_length, observation.stderr_hash = _hash_buffer(
        stderr
    )
    observation.stderr_reason = _safe_reason(stderr)


def _inspect_output(observation: Observation, output_path: Path) -> None:
    observation.output_file_created = output_path.is_file()
    observation.output_file_non_empty = (
        output_path.is_file() and output_path.stat().st_size > 0
    )
    if not observation.output_file_non_empty:
        return
    raw = bytearray(output_path.read_bytes())
    try:
        json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError, ValueError):
        observation.json_parsed = False
    else:
        observation.json_parsed = True
    finally:
        for index in range(len(raw)):
            raw[index] = 0
        del raw


class _ObservedProcess:
    def __init__(
        self,
        inner: subprocess.Popen[str],
        observation: Observation,
        output_path: Path | None,
        started: float,
    ) -> None:
        self._inner = inner
        self._observation = observation
        self._output_path = output_path
        self._started = started

    @property
    def pid(self) -> int:
        return self._inner.pid

    @property
    def returncode(self) -> int | None:
        return self._inner.returncode

    def poll(self) -> int | None:
        return self._inner.poll()

    def communicate(self, *args, **kwargs) -> tuple[str, str]:
        try:
            stdout, stderr = self._inner.communicate(*args, **kwargs)
        except subprocess.TimeoutExpired as exc:
            self._observation.timed_out = True
            _project_buffers(
                self._observation,
                getattr(exc, "stdout", None),
                getattr(exc, "stderr", None),
            )
            raise subprocess.TimeoutExpired(
                cmd="[redacted]",
                timeout=exc.timeout,
            ) from None
        _project_buffers(self._observation, stdout, stderr)
        self._observation.exit_code = self._inner.returncode
        self._observation.elapsed_milliseconds = round(
            (monotonic() - self._started) * 1000
        )
        if self._output_path is not None:
            _inspect_output(self._observation, self._output_path)
        return "", ""


class SubprocessProxy:
    PIPE = subprocess.PIPE
    DEVNULL = subprocess.DEVNULL
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(
        self,
        gate: OneExecGate,
        observation: Observation,
    ) -> None:
        self.gate = gate
        self.observation = observation

    @staticmethod
    def run(*args, **kwargs):
        return subprocess.run(*args, **kwargs)

    def Popen(self, command: Sequence[str], **kwargs):
        is_exec = len(command) >= 2 and command[1] == "exec"
        if not is_exec:
            return subprocess.Popen(command, **kwargs)
        self.gate.authorize()
        self.observation.exec_attempts = self.gate.attempts
        if kwargs.get("shell", False):
            raise OneExecLimitError("shell_true_blocked")
        self.observation.shell_used = False
        output_path: Path | None = None
        try:
            index = list(command).index("--output-last-message") + 1
            output_path = Path(command[index])
            self.observation._output_path = output_path
        except (ValueError, IndexError, TypeError):
            pass
        started = monotonic()
        inner = subprocess.Popen(command, shell=False, **kwargs)
        self.gate.started += 1
        self.observation.exec_started = self.gate.started
        self.observation.process_started = True
        return _ObservedProcess(
            inner,
            self.observation,
            output_path,
            started,
        )


def _install_backend(root: Path) -> dict[str, Any]:
    resolved = root.resolve(strict=True)
    if str(resolved) not in sys.path:
        sys.path.insert(0, str(resolved))
    from kuper_browser_catalog.candidate_matcher import (
        NeuralCandidateMatcher,
    )
    from kuper_browser_catalog.candidate_signals import (
        CandidateSignalExtractor,
    )
    from kuper_browser_catalog.codex_transport_schema import (
        codex_semantic_decision_schema_v2,
        validate_codex_transport_schema,
    )
    from kuper_browser_catalog.matcher_errors import (
        CodexTransportSchemaError,
        MatcherProviderInfrastructureError,
        MatcherProviderTimeoutError,
        MatcherValidationError,
    )
    from kuper_browser_catalog.matcher_models import MatcherCandidate
    from kuper_browser_catalog.matcher_provider import (
        CodexCliMatcherProvider,
    )
    from kuper_browser_catalog.models import NormalizedUnit
    import kuper_browser_catalog.matcher_provider as provider_module

    return {
        "NeuralCandidateMatcher": NeuralCandidateMatcher,
        "CandidateSignalExtractor": CandidateSignalExtractor,
        "codexSemanticDecisionSchemaV2": (
            codex_semantic_decision_schema_v2
        ),
        "validateCodexTransportSchema": (
            validate_codex_transport_schema
        ),
        "CodexTransportSchemaError": CodexTransportSchemaError,
        "MatcherProviderInfrastructureError": (
            MatcherProviderInfrastructureError
        ),
        "MatcherProviderTimeoutError": MatcherProviderTimeoutError,
        "MatcherValidationError": MatcherValidationError,
        "MatcherCandidate": MatcherCandidate,
        "CodexCliMatcherProvider": CodexCliMatcherProvider,
        "NormalizedUnit": NormalizedUnit,
        "providerModule": provider_module,
    }


def _candidates(api: dict[str, Any]) -> tuple[Any, ...]:
    extractor = api["CandidateSignalExtractor"]()
    candidate_type = api["MatcherCandidate"]
    return tuple(
        candidate_type(
            offer_id=offer_id,
            name=name,
            volume_raw="930 мл",
            volume_from_name_raw="930 мл",
            brand_candidate=None,
            candidate_signals=extractor.extract(name),
            normalized_quantity=Decimal("0.93"),
            normalized_unit=api["NormalizedUnit"].LITER,
        )
        for offer_id, name in (
            (
                "synthetic-offer-1",
                "Молоко пастеризованное 2,5% 930 мл",
            ),
            (
                "synthetic-offer-2",
                "Кефир 2,5% 930 мл",
            ),
        )
    )


def run_smoke(
    backend_root: Path,
    *,
    executable: str = "codex",
    timeout_seconds: float = 180.0,
) -> dict[str, Any]:
    api = _install_backend(backend_root)
    candidates = _candidates(api)
    schema = api["codexSemanticDecisionSchemaV2"](candidates)
    transport_validated = False
    try:
        api["validateCodexTransportSchema"](schema)
        transport_validated = True
    except api["CodexTransportSchemaError"]:
        pass
    result: dict[str, Any] = {
        "artifactSchema": "foodagent-codex-provider-minimal-smoke-v1",
        "backendVersion": "0.3.7",
        "providerName": "codex_cli",
        "cliVersion": None,
        "defaultModelUsed": True,
        "providerCallCount": 0,
        "processStarted": False,
        "exitCode": None,
        "elapsedMilliseconds": 0,
        "timedOut": False,
        "outputFileCreated": False,
        "outputFileNonEmpty": False,
        "jsonParsed": False,
        "transportSchemaValidated": transport_validated,
        "applicationValidationPassed": False,
        "matcherRunCreated": False,
        "resultCount": 0,
        "returnedOfferIds": [],
        "classifications": {},
        "safeStage": "transport_schema_validation",
        "safeReasonCode": (
            "pending" if transport_validated else "transport_schema_invalid"
        ),
        "issueCodes": [],
        "issueCount": 0,
        "safeExceptionType": None,
        "stdoutLength": 0,
        "stderrLength": 0,
        "stdoutHash": EMPTY_SHA256,
        "stderrHash": EMPTY_SHA256,
        "retries": 0,
        "remainingTemporaryDirectories": None,
        "externalActivity": {
            "catalogCalls": 0,
            "kuperCalls": 0,
            "cdpCalls": 0,
            "chromeCalls": 0,
            "liveJobCalls": 0,
        },
    }
    if not transport_validated:
        return result
    observation = Observation()
    gate = OneExecGate()
    provider_module = api["providerModule"]
    original_subprocess = provider_module.subprocess
    provider = None
    started = monotonic()
    try:
        provider_module.subprocess = SubprocessProxy(gate, observation)
        provider = api["CodexCliMatcherProvider"](
            executable=executable,
            timeout_seconds=timeout_seconds,
        )
        result["cliVersion"] = provider.version
        matcher = api["NeuralCandidateMatcher"](provider)
        run = matcher.analyze(
            original_query="молоко 2,5%",
            candidates=candidates,
        )
        result.update(
            {
                "jsonParsed": True,
                "applicationValidationPassed": True,
                "matcherRunCreated": True,
                "resultCount": len(run.matches),
                "returnedOfferIds": [
                    match.offer_id for match in run.matches
                ],
                "classifications": {
                    match.offer_id: match.classification.value
                    for match in run.matches
                },
                "safeStage": "completed",
                "safeReasonCode": "passed",
            }
        )
    except Exception as exc:
        result["safeExceptionType"] = type(exc).__name__
        if isinstance(exc, api["MatcherProviderTimeoutError"]):
            result["safeStage"] = "subprocess_timeout"
            result["safeReasonCode"] = "timeout"
        elif isinstance(
            exc,
            api["MatcherProviderInfrastructureError"],
        ):
            result["safeStage"] = exc.stage
            result["safeReasonCode"] = (
                observation.stderr_reason
                if observation.stderr_reason
                != "unknown_provider_failure"
                else "provider_infrastructure_unavailable"
            )
        elif isinstance(exc, api["MatcherValidationError"]):
            result["jsonParsed"] = observation.json_parsed
            result["safeStage"] = exc.stage
            result["safeReasonCode"] = (
                "application_validation_failed"
                if observation.json_parsed
                else "json_invalid"
            )
            result["issueCodes"] = list(exc.issue_codes)
            result["issueCount"] = exc.issue_count
        elif isinstance(exc, OneExecLimitError):
            result["safeStage"] = "exec_gate"
            result["safeReasonCode"] = str(exc)
        else:
            result["safeStage"] = "provider_adapter"
            result["safeReasonCode"] = "unknown_provider_failure"
    finally:
        provider_module.subprocess = original_subprocess
        result["providerCallCount"] = (
            provider.call_count if provider is not None else 0
        )
        if not observation.elapsed_milliseconds:
            observation.elapsed_milliseconds = round(
                (monotonic() - started) * 1000
            )
        result.update(
            {
                "processStarted": observation.process_started,
                "exitCode": observation.exit_code,
                "elapsedMilliseconds": (
                    observation.elapsed_milliseconds
                ),
                "timedOut": observation.timed_out,
                "outputFileCreated": (
                    observation.output_file_created
                ),
                "outputFileNonEmpty": (
                    observation.output_file_non_empty
                ),
                "stdoutLength": observation.stdout_length,
                "stderrLength": observation.stderr_length,
                "stdoutHash": observation.stdout_hash,
                "stderrHash": observation.stderr_hash,
            }
        )
        if observation._output_path is not None:
            raw_removed = not observation._output_path.exists()
            temporary_removed = (
                not observation._output_path.parent.exists()
            )
        else:
            raw_removed = True
            temporary_removed = True
        result["rawOutputRemoved"] = raw_removed
        result["temporaryDirectoryRemoved"] = temporary_removed
        temp_root = Path(tempfile.gettempdir())
        result["remainingTemporaryDirectories"] = sum(
            1
            for path in temp_root.glob(
                "foodagent-candidate-matcher-*"
            )
            if path.is_dir()
        )
    return result


def _fake_payload(*, invalid: bool = False) -> dict[str, Any]:
    first_id = "invented-offer" if invalid else "synthetic-offer-1"
    return {
        "matches": [
            {
                "offerId": first_id,
                "classification": "exact_match",
                "semanticScore": 99,
                "confidence": 0.99,
            },
            {
                "offerId": "synthetic-offer-2",
                "classification": "irrelevant",
                "semanticScore": 1,
                "confidence": 0.99,
            },
        ],
        "variantDecision": {
            "groups": [
                {
                    "memberOfferIds": ["synthetic-offer-1"],
                },
                {
                    "memberOfferIds": ["synthetic-offer-2"],
                },
            ],
            "status": "resolved",
            "confidence": 0.99,
        },
    }


def _write_fake_executable(
    directory: Path,
    *,
    invalid: bool = False,
) -> Path:
    executable = directory / "fake-codex"
    response = repr(
        json.dumps(
            _fake_payload(invalid=invalid),
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib,sys\n"
        "args=sys.argv[1:]\n"
        "if args==['--version']:\n"
        " print('codex-cli fake-v1')\n"
        " raise SystemExit(0)\n"
        "if args and args[0]=='exec':\n"
        " output=pathlib.Path(args[args.index('--output-last-message')+1])\n"
        f" output.write_text({response},encoding='utf-8')\n"
        " print('synthetic process detail',file=sys.stderr)\n"
        " raise SystemExit(0)\n"
        "raise SystemExit(2)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    return executable


def run_fake_verification(backend_root: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
        prefix="foodagent-schema-smoke-fake-"
    ) as temporary:
        valid = _write_fake_executable(Path(temporary))
        valid_result = run_smoke(
            backend_root,
            executable=str(valid),
            timeout_seconds=2,
        )
    with tempfile.TemporaryDirectory(
        prefix="foodagent-schema-smoke-invalid-"
    ) as temporary:
        invalid = _write_fake_executable(
            Path(temporary),
            invalid=True,
        )
        invalid_result = run_smoke(
            backend_root,
            executable=str(invalid),
            timeout_seconds=2,
        )
    checks = {
        "productionPromptFormed": (
            valid_result["processStarted"] is True
        ),
        "transportSchemaAccepted": (
            valid_result["transportSchemaValidated"] is True
        ),
        "validJsonCreatedMatcherRun": (
            valid_result["matcherRunCreated"] is True
            and valid_result["resultCount"] == 2
        ),
        "invalidJsonBlockedByApplication": (
            invalid_result["safeStage"] == "matches_validation"
            and invalid_result["applicationValidationPassed"] is False
            and "match_offer_bijection_invalid"
            in invalid_result["issueCodes"]
            and invalid_result["issueCount"] > 0
        ),
        "oneExecPerRun": (
            valid_result["providerCallCount"] == 1
            and invalid_result["providerCallCount"] == 1
        ),
        "temporaryFilesRemoved": (
            valid_result["rawOutputRemoved"]
            and valid_result["temporaryDirectoryRemoved"]
            and invalid_result["rawOutputRemoved"]
            and invalid_result["temporaryDirectoryRemoved"]
        ),
    }
    return {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
    }


def _write_atomic(path: Path, payload: object) -> None:
    rendered = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-root", required=True, type=Path)
    parser.add_argument(
        "--mode",
        choices=("fake-test", "live"),
        required=True,
    )
    parser.add_argument("--artifact", type=Path)
    args = parser.parse_args()
    if args.mode == "fake-test":
        result = run_fake_verification(args.backend_root)
    else:
        result = run_smoke(args.backend_root)
    if args.artifact is not None:
        _write_atomic(args.artifact, result)
    print(
        json.dumps(
            result,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
