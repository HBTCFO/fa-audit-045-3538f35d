from __future__ import annotations

import json
from pathlib import Path

import pytest

from kuper_browser_catalog.family_role_policy import (
    ProviderFamilyRole,
    classify_provider_family_role,
)
from kuper_browser_catalog.variant_family_policy import (
    candidate_variant_code,
)
from scripts.cucumber_semantic_audit import (
    ARTIFACT_DIR,
    COMPOSITE_NAMES,
    INGREDIENT_NAMES,
    PROCESSED_NAMES,
    STANDALONE_NAMES,
    UNKNOWN_NAMES,
    build_invariants_artifact,
    build_matrix_artifact,
    generated_coordination_names,
)


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


@pytest.mark.parametrize("name", STANDALONE_NAMES)
def test_broad_audit_positive_standalone_recall(name: str) -> None:
    assert classify_provider_family_role(
        family="огурцы",
        name=name,
    ) is ProviderFamilyRole.STANDALONE


@pytest.mark.parametrize("name", COMPOSITE_NAMES)
def test_broad_audit_coordination_is_composite(name: str) -> None:
    assert classify_provider_family_role(
        family="огурцы",
        name=name,
    ) is ProviderFamilyRole.COMPOSITE


@pytest.mark.parametrize("name", INGREDIENT_NAMES)
def test_broad_audit_ingredient_mentions_are_not_products(
    name: str,
) -> None:
    assert classify_provider_family_role(
        family="огурцы",
        name=name,
    ) is ProviderFamilyRole.INGREDIENT_MENTION


@pytest.mark.parametrize("name", PROCESSED_NAMES)
def test_broad_audit_processed_titles_have_separate_role(
    name: str,
) -> None:
    assert classify_provider_family_role(
        family="огурцы",
        name=name,
    ) is ProviderFamilyRole.PROCESSED


@pytest.mark.parametrize("name", UNKNOWN_NAMES)
def test_broad_audit_unbounded_titles_fail_closed(name: str) -> None:
    assert classify_provider_family_role(
        family="огурцы",
        name=name,
    ) is ProviderFamilyRole.UNKNOWN


def test_generated_coordination_never_becomes_fresh_standalone() -> None:
    names = generated_coordination_names()

    assert len(names) == 80
    for name in names:
        assert classify_provider_family_role(
            family="огурцы",
            name=name,
        ) is not ProviderFamilyRole.STANDALONE
        assert candidate_variant_code("огурцы", name) != "fresh"


def test_broad_matrix_runs_every_dimension_through_basket_and_pwa() -> None:
    artifact = build_matrix_artifact()

    assert artifact["counts"] == {
        "matrixCases": 360,
        "generatedNameCases": 80,
        "passed": 440,
        "failed": 0,
        "failedClosedCases": 60,
    }
    assert len(artifact["records"]) == 360
    assert all(record["pass"] for record in artifact["records"])
    assert all(
        record["pass"] for record in artifact["generatedNameResults"]
    )
    for record in artifact["records"]:
        observation = record["observation"]
        if (
            record["dimensions"]["role"] != "standalone"
            and record["dimensions"]["semanticSource"]
            != "no_evidence"
        ):
            for field in (
                "primaryPoolOfferIds",
                "fallbackPoolOfferIds",
                "substitutionPoolOfferIds",
                "basketOfferIds",
                "pwaOfferIds",
            ):
                assert "1000888888" not in observation[field]
            assert observation["winnerOfferId"] != "1000888888"


def test_direct_and_reverse_order_have_same_semantic_outcome() -> None:
    records = build_matrix_artifact()["records"]
    paired: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for record in records:
        dimensions = record["dimensions"]
        key = (
            dimensions["role"],
            dimensions["matcherClassification"],
            dimensions["semanticSource"],
            dimensions["economicState"],
        )
        observation = record["observation"]
        normalized = {
            "effectiveRole": observation["effectiveRole"],
            "effectiveVariant": observation["effectiveVariant"],
            "matcherClassification": observation[
                "matcherClassification"
            ],
            "outcome": observation["outcome"],
            "selectedSemanticOfferIds": sorted(
                observation["selectedSemanticOfferIds"]
            ),
            "primaryPoolOfferIds": sorted(
                observation["primaryPoolOfferIds"]
            ),
            "fallbackPoolOfferIds": sorted(
                observation["fallbackPoolOfferIds"]
            ),
            "substitutionPoolOfferIds": sorted(
                observation["substitutionPoolOfferIds"]
            ),
            "winnerOfferId": observation["winnerOfferId"],
            "basketOfferIds": sorted(observation["basketOfferIds"]),
            "pwaOfferIds": sorted(observation["pwaOfferIds"]),
        }
        if key in paired:
            assert paired.pop(key) == normalized
        else:
            paired[key] = normalized
    assert paired == {}


def test_committed_broad_audit_artifacts_are_reproducible() -> None:
    matrix_path = ARTIFACT_DIR / "cucumber-semantic-matrix-v1.json"
    invariants_path = (
        ARTIFACT_DIR / "cucumber-semantic-invariants-v1.json"
    )

    assert matrix_path.read_bytes() == _canonical(
        build_matrix_artifact()
    )
    assert invariants_path.read_bytes() == _canonical(
        build_invariants_artifact()
    )


def test_every_required_invariant_has_owner_test_and_stage_map() -> None:
    artifact = build_invariants_artifact()
    invariants = artifact["invariants"]

    assert [item["id"] for item in invariants] == [
        f"INV-{index:02d}" for index in range(1, 21)
    ]
    for invariant in invariants:
        assert invariant["owningCode"]
        assert invariant["testIds"]
        assert invariant["result"] == "PASS"
        assert {"basket", "pwa"} <= set(invariant["stagesChecked"])


def test_audit_artifacts_do_not_contain_local_absolute_paths() -> None:
    for path in (
        ARTIFACT_DIR / "cucumber-semantic-matrix-v1.json",
        ARTIFACT_DIR / "cucumber-semantic-invariants-v1.json",
    ):
        payload = path.read_text(encoding="utf-8")
        assert "/Users/" not in payload
        assert "CloudDocs" not in payload
        assert "cookie" not in payload.casefold()
        assert "authorization" not in payload.casefold()
