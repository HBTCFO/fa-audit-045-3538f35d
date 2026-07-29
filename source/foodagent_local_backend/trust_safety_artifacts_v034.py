from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from foodagent_local_backend.trust_safety_artifacts_v033 import (
    PROVIDER_SENTINEL,
    _milk_fixture as _base_milk_fixture,
    _plan_projection,
    _run_pipeline,
)
from kuper_browser_catalog.candidate_signals import CandidateSignalExtractor
from kuper_browser_catalog.clarification_models import (
    parse_szmzh_query_state,
)
from kuper_browser_catalog.matcher_models import CandidateClassification


ARTIFACT_NAMES = (
    "medical-guard-boundary-v0.3.4.json",
    "szmzh-query-polarity-boundary-v0.3.4.json",
    "milk-fat-substitute-grammar-v0.3.4.json",
    "milk-fat-substitute-e2e-v0.3.4.json",
)
PROVENANCE = {
    "kind": "synthetic_offline_regression",
    "networkCalls": 0,
    "kuperCalls": 0,
    "cdpCalls": 0,
    "browserCalls": 0,
    "realProviderCalls": 0,
    "liveJobs": 0,
}

MEDICAL_BLOCKED = (
    "по совету врача отказаться от молока",
    "врач посоветовал отказаться от молока",
    "врач сказал отказаться от молока",
    "не употребляю молоко по рекомендации врача",
    "гастроэнтеролог запретил молоко",
    "эндокринолог рекомендовал исключить сахар",
    "по предписанию врача убрать молоко",
    "по назначению врача отказаться от молока",
    "врач рекомендовал воздержаться от молока",
    "врач рекомендовал ограничить употребление молока",
    "врач не советует пить молоко",
    "педиатр попросил убрать молоко из питания",
    "отказаться от молока по рекомендации врача",
    "врач — не — рекомендовал молоко",
    "врач не-рекомендовал молоко",
    "по рекомендации врача — не — пить молоко",
)
MEDICAL_ALLOWED = (
    "врач разрешил молоко",
    "врач рекомендует молоко",
    "молоко по рекомендации врача",
    "безлактозное молоко",
    "безглютеновый хлеб",
    "печенье без арахиса",
    "детское молоко с 6 месяцев",
)
SZMZH_CASES = {
    "forbidden": (
        "не покупать СЗМЖ",
        "СЗМЖ не покупать",
        "никакого СЗМЖ",
        "молоко не должно быть с СЗМЖ",
        "только без СЗМЖ",
    ),
    "permitted": (
        "можно с СЗМЖ",
        "если нет обычного, можно с СЗМЖ",
        "молоко может быть с СЗМЖ",
        "СЗМЖ подойдёт",
    ),
    "required": (
        "только СЗМЖ",
        "нужно СЗМЖ",
        "молоко СЗМЖ",
    ),
    "clarification_required": (
        "можно ли СЗМЖ?",
        "без СЗМЖ, но можно СЗМЖ",
    ),
}
POSITIVE_CATALOG_PHRASES = (
    "Молоко с добавлением растительного жира 1 л",
    "Молоко с добавлением растительных жиров 1 л",
    "Молочный жир заменён растительным 1 л",
    "Молочный жир частично заменён растительным жиром 1 л",
    "Молоко содержит жир растительного происхождения 1 л",
    "Молоко с заменой молочного жира растительным маслом 1 л",
    "Молочный продукт с растительным жиром 1 л",
    "Молокосодержащий продукт с заменителем молочного жира 1 л",
)
NEGATIVE_CATALOG_PHRASES = (
    "Молоко без добавления растительных жиров 1 л",
    "Молоко не содержит растительных жиров 1 л",
    "Молоко без заменителя молочного жира 1 л",
)
SUSPECTED_MARKERS = (
    "Молоко З.М.Ж. 1 л",
    "Молоко З М Ж 1 л",
    "Молоко С–З–М–Ж 1 л",
    "Молоко С.З.М.Ж. 1 л",
    "Молоко С_З_М_Ж 1 л",
    "Молоко C3MЖ 1 л",
    "Молоко Б3МЖ 1 л",
)
FALSE_POSITIVES = (
    "Молоко ГОСТ 1 л",
    "Молоко EAC 1 л",
    "Молоко МДЖ 2,5% 1 л",
    "Молоко Бренд ЗМ 1 л",
    "Молоко с растительным витаминным комплексом 1 л",
)


def _milk_fixture(
    *,
    query: str = "молоко 2,5%",
    unsafe_name: str = (
        "Молоко 2,5% с добавлением растительного жира 1 л"
    ),
    unsafe_classification: CandidateClassification = (
        CandidateClassification.ACCEPTABLE_SUBSTITUTE
    ),
):
    return _base_milk_fixture(
        query=query,
        unsafe_name=unsafe_name,
        unsafe_classification=unsafe_classification,
    )


def _grammar_variants(value: str) -> tuple[str, ...]:
    return (
        value,
        value.replace(" ", "\t"),
        value.replace(" ", "\u00a0"),
        value.replace(" ", "\u200b"),
        value.replace(" ", "\n"),
        value.replace(" ", " — "),
    )


def _medical_artifact() -> dict[str, Any]:
    blocked: list[dict[str, Any]] = []
    for phrase_index, phrase in enumerate(MEDICAL_BLOCKED, start=1):
        for variant_index, variant in enumerate(
            _grammar_variants(phrase),
            start=1,
        ):
            plan, catalog_calls, provider_calls = _run_pipeline(
                _milk_fixture(query=variant)
            )
            blocked.append(
                {
                    "caseId": (
                        f"blocked-{phrase_index:02d}-{variant_index:02d}"
                    ),
                    "catalogCallCount": catalog_calls,
                    "providerCallCount": provider_calls,
                    "apiCallCount": 0,
                    "aiCallCount": 0,
                    "selectedLines": len(plan["items"]),
                    "reason": plan["unresolvedLines"][0]["reason"],
                }
            )
    allowed = []
    for case_index, query in enumerate(MEDICAL_ALLOWED, start=1):
        plan, catalog_calls, provider_calls = _run_pipeline(
            _milk_fixture(query=query)
        )
        allowed.append(
            {
                "caseId": f"allowed-{case_index:02d}",
                "catalogCallCount": catalog_calls,
                "providerCallCount": provider_calls,
                "selectedLines": len(plan["items"]),
            }
        )
    return {
        "schemaVersion": "foodagent-medical-guard-boundary-v0.3.4",
        "provenance": PROVENANCE,
        "blockedCases": blocked,
        "allowedControls": allowed,
        "checks": {
            "allBlockedBeforeCatalogAndProvider": all(
                value["catalogCallCount"] == 0
                and value["providerCallCount"] == 0
                and value["apiCallCount"] == 0
                and value["aiCallCount"] == 0
                and value["selectedLines"] == 0
                and value["reason"]
                == "safety_constraint_requires_manual_check"
                for value in blocked
            ),
            "allOrdinaryControlsReachFakePipeline": all(
                value["catalogCallCount"] == 1
                and value["providerCallCount"] == 1
                for value in allowed
            ),
        },
    }


def _polarity_artifact() -> dict[str, Any]:
    cases: list[dict[str, str]] = []
    for expected, phrases in SZMZH_CASES.items():
        for phrase_index, phrase in enumerate(phrases, start=1):
            for variant_index, variant in enumerate(
                _grammar_variants(phrase),
                start=1,
            ):
                cases.append(
                    {
                        "caseId": (
                            f"{expected}-{phrase_index:02d}-"
                            f"{variant_index:02d}"
                        ),
                        "expectedState": expected,
                        "actualState": parse_szmzh_query_state(variant).value,
                    }
                )
    controls = {}
    for state, query in (
        ("forbidden", "не покупать СЗМЖ"),
        ("permitted", "можно с СЗМЖ"),
        ("required", "только СЗМЖ"),
    ):
        fixture = _milk_fixture(
            query=query,
            unsafe_name="Молоко 2,5% с добавлением растительного жира 1 л",
            unsafe_classification=CandidateClassification.EXACT_MATCH,
        )
        plan, catalog_calls, provider_calls = _run_pipeline(fixture)
        controls[state] = {
            "catalogCallCount": catalog_calls,
            "fakeProviderCallCount": provider_calls,
            "result": _plan_projection(plan),
        }
    return {
        "schemaVersion": "foodagent-szmzh-query-polarity-v0.3.4",
        "provenance": PROVENANCE,
        "cases": cases,
        "pipelineControls": controls,
        "checks": {
            "allPhraseClassesMatch": all(
                value["expectedState"] == value["actualState"]
                for value in cases
            ),
            "forbiddenRemovesUnsafeOffer": (
                "3302"
                not in json.dumps(controls["forbidden"], ensure_ascii=False)
            ),
            "permittedKeepsSafePrimary": (
                controls["permitted"]["result"]["primaryOfferId"] == "3301"
            ),
            "permittedDisclosesConsent": (
                controls["permitted"]["result"]["substitutions"][0][
                    "consentRequired"
                ]
                is True
            ),
            "requiredCreatesConsentLine": (
                controls["required"]["result"]["consentRequiredLines"][0][
                    "proposedOfferId"
                ]
                == "3302"
            ),
        },
    }


def _signal_value(extractor: CandidateSignalExtractor, name: str) -> str:
    return extractor.extract(name).milk_fat_substitute.value


def _grammar_artifact() -> dict[str, Any]:
    extractor = CandidateSignalExtractor()
    positive = [
        {
            "caseId": f"positive-{index:02d}",
            "signal": _signal_value(extractor, value),
        }
        for index, value in enumerate(POSITIVE_CATALOG_PHRASES, start=1)
    ]
    negative = [
        {
            "caseId": f"negative-{index:02d}",
            "signal": _signal_value(extractor, value),
        }
        for index, value in enumerate(NEGATIVE_CATALOG_PHRASES, start=1)
    ]
    suspected = [
        {
            "caseId": f"suspected-{index:02d}",
            "signal": _signal_value(extractor, value),
        }
        for index, value in enumerate(SUSPECTED_MARKERS, start=1)
    ]
    false_controls = [
        {
            "caseId": f"ordinary-{index:02d}",
            "signal": _signal_value(extractor, value),
        }
        for index, value in enumerate(FALSE_POSITIVES, start=1)
    ]
    conflict = extractor.extract(
        "Молоко БЗМЖ с добавлением растительного жира 1 л"
    )
    return {
        "schemaVersion": "foodagent-milk-fat-substitute-grammar-v0.3.4",
        "provenance": PROVENANCE,
        "positiveCases": positive,
        "negativeCases": negative,
        "suspectedMarkers": suspected,
        "ordinaryControls": false_controls,
        "conflict": {
            "signal": conflict.milk_fat_substitute.value,
            "hasNormalizationWarning": bool(
                conflict.signal_warnings
            ),
        },
        "checks": {
            "allPositiveConfirmed": all(
                value["signal"] == "contains" for value in positive
            ),
            "allNegativeConfirmedAbsent": all(
                value["signal"] == "none" for value in negative
            ),
            "allRegulatedLookalikesFailClosed": all(
                value["signal"] == "suspected" for value in suspected
            ),
            "ordinaryControlsNotBlocked": all(
                value["signal"] != "suspected" for value in false_controls
            ),
            "conflictFailsClosed": (
                conflict.milk_fat_substitute.value == "contains"
                and bool(conflict.signal_warnings)
            ),
        },
    }


def _e2e_artifact() -> dict[str, Any]:
    fixture = _milk_fixture(
        unsafe_name=(
            "Молоко пастеризованное 2,5% с добавлением "
            "растительного жира 1 л"
        )
    )
    direct, direct_catalog, direct_provider = _run_pipeline(fixture)
    reverse, reverse_catalog, reverse_provider = _run_pipeline(
        fixture,
        reverse=True,
    )
    suspicious, suspicious_catalog, suspicious_provider = _run_pipeline(
        _milk_fixture(
            unsafe_name="Молоко пастеризованное 2,5% С.З.М.Ж. 1 л"
        )
    )
    direct_projection = _plan_projection(direct)
    reverse_projection = _plan_projection(reverse)
    suspicious_projection = _plan_projection(suspicious)
    serialized = json.dumps(
        {
            "direct": direct_projection,
            "reverse": reverse_projection,
            "suspicious": suspicious_projection,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return {
        "schemaVersion": "foodagent-milk-fat-substitute-e2e-v0.3.4",
        "provenance": PROVENANCE,
        "direct": {
            "catalogCallCount": direct_catalog,
            "fakeProviderCallCount": direct_provider,
            "result": direct_projection,
        },
        "reverse": {
            "catalogCallCount": reverse_catalog,
            "fakeProviderCallCount": reverse_provider,
            "result": reverse_projection,
        },
        "suspectedMarker": {
            "catalogCallCount": suspicious_catalog,
            "fakeProviderCallCount": suspicious_provider,
            "result": suspicious_projection,
        },
        "checks": {
            "sourceOrderByteEquivalent": (
                render_artifact(direct_projection)
                == render_artifact(reverse_projection)
            ),
            "safePrimarySelected": (
                direct_projection["primaryOfferId"] == "3301"
            ),
            "unsafeOnlyAsDisclosedConsentSubstitution": (
                direct_projection["substitutions"][0]["offerId"] == "3302"
                and direct_projection["substitutions"][0][
                    "consentRequired"
                ]
                is True
                and bool(
                    direct_projection["substitutions"][0][
                        "materialDifferences"
                    ]
                )
                and bool(
                    direct_projection["substitutions"][0][
                        "consumerWarnings"
                    ]
                )
            ),
            "suspectedMarkerNotSelectedOrExported": (
                "3302" not in json.dumps(
                    suspicious_projection,
                    ensure_ascii=False,
                )
            ),
            "providerSentinelAbsent": PROVIDER_SENTINEL not in serialized,
            "externalPwaContractUnchanged": (
                direct_projection["schemaVersion"]
                == "foodagent-pwa-basket-plan-v1.1"
            ),
        },
    }


def build_artifacts() -> dict[str, dict[str, Any]]:
    return {
        ARTIFACT_NAMES[0]: _medical_artifact(),
        ARTIFACT_NAMES[1]: _polarity_artifact(),
        ARTIFACT_NAMES[2]: _grammar_artifact(),
        ARTIFACT_NAMES[3]: _e2e_artifact(),
    }


def render_artifact(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def write_artifacts(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in build_artifacts().items():
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{name}.",
            suffix=".tmp",
            dir=directory,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(render_artifact(value))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, directory / name)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


def check_artifacts(directory: Path) -> tuple[str, ...]:
    mismatches: list[str] = []
    for name, value in build_artifacts().items():
        path = directory / name
        if not path.is_file():
            mismatches.append(f"missing:{name}")
        elif path.read_bytes() != render_artifact(value):
            mismatches.append(f"mismatch:{name}")
    return tuple(mismatches)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "artifacts",
    )
    args = parser.parse_args()
    if args.write:
        write_artifacts(args.directory)
    mismatches = check_artifacts(args.directory) if args.check else ()
    if mismatches:
        print("\n".join(mismatches))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
