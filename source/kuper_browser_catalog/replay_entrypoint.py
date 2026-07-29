from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from .basket_pipeline import FoodAgentBasketPipeline
from .basket_recommendation_engine import BasketRecommendationEngine
from .item_recommendation_engine import SingleItemRecommendationEngine
from .matcher_models import CandidateClassification, SubstitutionPolicy
from .models import NormalizedUnit
from .pipeline_models import (
    PipelineMode,
    ShoppingListLineRequest,
    ShoppingListRequest,
)
from .pwa_exporter import PwaBasketPlanExporter
from .recommendation_models import (
    OptimizationPolicy,
    PurchaseQuantity,
)
from .replay_repository import default_replay_repository


def _purchase_quantity(
    payload: object,
) -> PurchaseQuantity | None:
    if payload is None:
        return None
    if not isinstance(payload, Mapping):
        raise ValueError("policy.requestedQuantity must be an object.")
    return PurchaseQuantity(
        quantity=Decimal(str(payload["quantity"])),
        unit=NormalizedUnit(payload["unit"]),
    )


def _policy(payload: object) -> OptimizationPolicy:
    if payload is None:
        return OptimizationPolicy()
    if not isinstance(payload, Mapping):
        raise ValueError("policy must be an object.")
    allowed = {
        "primaryClassifications",
        "substitutionClassifications",
        "allowMaterialSubstitutions",
        "comparableQuantityTolerancePercent",
        "preferredUnitBasis",
        "requestedQuantity",
        "baselineOfferId",
        "maximumAlternatives",
        "deterministicTieBreaking",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(
            "Unknown policy fields: " + ", ".join(sorted(unknown))
        )
    primary = payload.get(
        "primaryClassifications", ["exact_match"]
    )
    substitutions = payload.get(
        "substitutionClassifications", ["acceptable_substitute"]
    )
    if primary != ["exact_match"]:
        raise ValueError(
            "Replay v1.1 supports exact_match primary only."
        )
    if substitutions != ["acceptable_substitute"]:
        raise ValueError(
            "Replay v1.1 supports acceptable_substitute only."
        )
    preferred = payload.get("preferredUnitBasis")
    return OptimizationPolicy(
        primary_classifications=(
            CandidateClassification.EXACT_MATCH,
        ),
        substitution_classifications=(
            CandidateClassification.ACCEPTABLE_SUBSTITUTE,
        ),
        allow_material_substitutions=bool(
            payload.get("allowMaterialSubstitutions", False)
        ),
        comparable_quantity_tolerance_percent=Decimal(
            str(
                payload.get(
                    "comparableQuantityTolerancePercent", 25
                )
            )
        ),
        preferred_unit_basis=(
            NormalizedUnit(preferred) if preferred else None
        ),
        requested_quantity=_purchase_quantity(
            payload.get("requestedQuantity")
        ),
        baseline_offer_id=payload.get("baselineOfferId"),
        maximum_alternatives=int(
            payload.get("maximumAlternatives", 5)
        ),
        deterministic_tie_breaking=bool(
            payload.get("deterministicTieBreaking", True)
        ),
    )


def shopping_list_request_from_dict(
    payload: Mapping[str, Any],
) -> ShoppingListRequest:
    allowed = {
        "storeId",
        "retailerSlug",
        "lines",
        "policy",
        "createdAt",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(
            "Unknown request fields: " + ", ".join(sorted(unknown))
        )
    raw_lines = payload.get("lines")
    if not isinstance(raw_lines, list):
        raise ValueError("lines must be an array.")
    lines: list[ShoppingListLineRequest] = []
    for index, item in enumerate(raw_lines):
        if not isinstance(item, Mapping):
            raise ValueError(f"lines[{index}] must be an object.")
        if set(item) - {
            "lineId",
            "originalText",
            "requestedPackages",
            "substitutionPolicy",
        }:
            raise ValueError(f"lines[{index}] has unknown fields.")
        lines.append(
            ShoppingListLineRequest(
                line_id=str(item["lineId"]),
                original_text=str(item["originalText"]),
                requested_packages=int(
                    item.get("requestedPackages", 1)
                ),
                substitution_policy=SubstitutionPolicy(
                    item.get(
                        "substitutionPolicy",
                        SubstitutionPolicy.UNSPECIFIED.value,
                    )
                ),
            )
        )
    request = ShoppingListRequest(
        store_id=str(payload["storeId"]),
        retailer_slug=str(payload["retailerSlug"]),
        lines=tuple(lines),
        policy=_policy(payload.get("policy")),
        created_at=str(payload["createdAt"]),
    )
    request.validate()
    return request


def build_replay_pipeline(project_root: Path) -> FoodAgentBasketPipeline:
    return FoodAgentBasketPipeline(
        catalog_client=None,
        candidate_matcher=None,
        item_engine=SingleItemRecommendationEngine(),
        basket_engine=BasketRecommendationEngine(),
        exporter=PwaBasketPlanExporter(),
        replay_repository=default_replay_repository(project_root),
    )


def _write_json(path: Path, payload: object, *, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Refusing to overwrite existing file: {path}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=False,
        )
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build a safe FoodAgent basket and PWA plan from sanitized "
            "local replay artifacts. This command has no live mode."
        )
    )
    parser.add_argument("request", type=Path)
    parser.add_argument("--basket-output", required=True, type=Path)
    parser.add_argument("--pwa-output", required=True, type=Path)
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)

    request_payload = json.loads(
        args.request.read_text(encoding="utf-8")
    )
    if not isinstance(request_payload, Mapping):
        raise ValueError("Request root must be an object.")
    request = shopping_list_request_from_dict(request_payload)
    result = build_replay_pipeline(args.project_root).run(
        request,
        mode=PipelineMode.REPLAY,
    )
    _write_json(
        args.basket_output,
        result.basket.to_dict(),
        overwrite=args.overwrite,
    )
    _write_json(
        args.pwa_output,
        result.pwa_plan,
        overwrite=args.overwrite,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
