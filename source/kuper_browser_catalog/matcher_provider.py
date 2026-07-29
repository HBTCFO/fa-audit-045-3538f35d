from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping, Protocol

from .codex_transport_schema import (
    CODEX_SEMANTIC_DECISION_VERSION,
    validate_codex_transport_schema,
)
from .matcher_errors import (
    MatcherProviderError,
    MatcherProviderInfrastructureError,
    MatcherProviderTimeoutError,
)


class MatcherProvider(Protocol):
    """Replaceable AI provider boundary."""

    name: str
    version: str
    call_count: int

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str: ...


class CodexCliMatcherProvider:
    """Developer-only non-interactive, schema-constrained CLI provider.

    The read-only Codex sandbox blocks writes but is not an operating-system
    confidentiality boundary: it may still read files available to the
    process. Live construction is therefore guarded separately by
    ``FOODAGENT_ALLOW_CODEX_CLI=1`` in the backend composition root.
    """

    name = "codex_cli"
    semantic_contract_version = CODEX_SEMANTIC_DECISION_VERSION

    def __init__(
        self,
        *,
        executable: str = "codex",
        timeout_seconds: float = 180.0,
        version: str | None = None,
    ) -> None:
        resolved = shutil.which(executable)
        if not resolved:
            raise MatcherProviderInfrastructureError("binary_resolution")
        if timeout_seconds <= 0 or timeout_seconds > 600:
            raise MatcherProviderInfrastructureError(
                "provider_configuration"
            )
        self.executable = resolved
        self.timeout_seconds = float(timeout_seconds)
        self.version = version or self._detect_version()
        self.call_count = 0

    def _detect_version(self) -> str:
        try:
            completed = subprocess.run(
                [self.executable, "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise MatcherProviderInfrastructureError(
                "version_check"
            ) from exc
        version = completed.stdout.strip()
        if completed.returncode != 0 or not version:
            raise MatcherProviderInfrastructureError(
                "version_check",
                exit_code=completed.returncode,
            )
        return version

    def _command(
        self,
        *,
        workdir: Path,
        schema_path: Path,
        output_path: Path,
    ) -> list[str]:
        return [
            self.executable,
            "exec",
            "--ignore-user-config",
            "--ignore-rules",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--color",
            "never",
            "--output-schema",
            str(schema_path),
            "--output-last-message",
            str(output_path),
            "--cd",
            str(workdir),
            "-",
        ]

    @staticmethod
    def _minimal_environment(workdir: Path) -> dict[str, str]:
        allowed_names = (
            "PATH",
            "HOME",
            "USER",
            "LOGNAME",
            "TMPDIR",
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
            "CODEX_HOME",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
        )
        environment = {
            name: value
            for name in allowed_names
            if (value := os.environ.get(name))
        }
        environment["PWD"] = str(workdir)
        environment["NO_COLOR"] = "1"
        return environment

    def generate(
        self,
        *,
        prompt: str,
        output_schema: Mapping[str, Any],
    ) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise MatcherProviderError("Provider prompt must not be empty.")

        validate_codex_transport_schema(output_schema)
        self.call_count += 1
        with tempfile.TemporaryDirectory(
            prefix="foodagent-candidate-matcher-"
        ) as temporary:
            workdir = Path(temporary).resolve()
            schema_path = workdir / "output-schema.json"
            output_path = workdir / "last-message.json"
            try:
                schema_path.write_text(
                    json.dumps(
                        output_schema,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    encoding="utf-8",
                )
            except (OSError, TypeError, ValueError) as exc:
                raise MatcherProviderInfrastructureError(
                    "temporary_io"
                ) from exc

            command = self._command(
                workdir=workdir,
                schema_path=schema_path,
                output_path=output_path,
            )
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    cwd=workdir,
                    env=self._minimal_environment(workdir),
                    start_new_session=True,
                )
            except OSError as exc:
                raise MatcherProviderInfrastructureError(
                    "subprocess_start"
                ) from exc

            try:
                process.communicate(
                    input=prompt,
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.communicate()
                raise MatcherProviderTimeoutError() from exc

            if process.returncode != 0:
                raise MatcherProviderInfrastructureError(
                    "subprocess_exit",
                    exit_code=process.returncode,
                )
            if not output_path.is_file():
                raise MatcherProviderInfrastructureError(
                    "output_file"
                )
            if output_path.stat().st_size > 2_000_000:
                raise MatcherProviderError(
                    "Codex CLI output exceeded the safe size limit."
                )
            try:
                return output_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise MatcherProviderInfrastructureError(
                    "output_file"
                ) from exc
