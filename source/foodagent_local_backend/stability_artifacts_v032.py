from __future__ import annotations

import json
from pathlib import Path

from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.clarification_models import parse_szmzh_query_state
from kuper_browser_catalog.trusted_attributes import (
    requires_manual_safety_check,
)


ARTIFACT_NAME = "stability-regressions-v032.json"

MEDICAL_CASES = (
    "врач\tзапретил молоко",
    "врач\u200bзапретил молоко",
    "мне нельзя молоко по\tздоровью",
    "молоко запретил врач",
    "молоко запретила врач",
    "молоко запрещено врачом",
)
CATALOG_MARKER_CASES = (
    "Молоко содержит растительный заменитель молочного жира 1 л",
    "Молоко CЗМЖ 1 л",
    (
        "Молоко содержит растительный пищевой заменитель "
        "натурального молочного жира 1 л"
    ),
)
FORBIDDEN_QUERY_CASES = (
    "не разрешён СЗМЖ",
    "не разрешен СЗМЖ",
    "исключить СЗМЖ",
    "не брать СЗМЖ",
    "СЗМЖ не нужен",
)


def build_artifact() -> dict[str, object]:
    extractor = CandidateSignalExtractor()
    return {
        "schemaVersion": "foodagent-offline-stability-v032",
        "provenance": {
            "kind": "synthetic_offline_regression",
            "networkCalls": 0,
            "cdpCalls": 0,
            "browserCalls": 0,
            "aiCalls": 0,
            "liveJobs": 0,
        },
        "medicalBoundary": [
            {
                "caseId": f"medical-{index}",
                "blockedBeforeCatalog": requires_manual_safety_check(query),
            }
            for index, query in enumerate(MEDICAL_CASES, start=1)
        ],
        "catalogMilkFatBoundary": [
            {
                "caseId": f"catalog-marker-{index}",
                "milkFatSubstitute": (
                    extractor.extract(name).milk_fat_substitute.value
                ),
                "consentPolicy": "verified_material_difference",
            }
            for index, name in enumerate(CATALOG_MARKER_CASES, start=1)
        ],
        "queryMilkFatBoundary": [
            {
                "caseId": f"query-marker-{index}",
                "state": parse_szmzh_query_state(query).value,
            }
            for index, query in enumerate(FORBIDDEN_QUERY_CASES, start=1)
        ],
        "jobLaunchBoundary": {
            "strategy": "durable_terminal_tombstone_before_submit",
            "submitFailureLeavesActiveQueuedJob": False,
            "combinedRollbackFailureBlocksNextJob": False,
            "clientRequestIdRemainsIdempotent": True,
            "temporaryFilesRemain": False,
        },
    }


def render_artifact() -> bytes:
    return (
        json.dumps(
            build_artifact(),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def check_artifact(directory: Path) -> tuple[str, ...]:
    path = directory / ARTIFACT_NAME
    if not path.is_file():
        return (f"missing:{ARTIFACT_NAME}",)
    return () if path.read_bytes() == render_artifact() else (
        f"mismatch:{ARTIFACT_NAME}",
    )
