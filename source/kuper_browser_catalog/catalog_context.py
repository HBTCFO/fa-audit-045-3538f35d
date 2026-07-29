from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any, Sequence

from .matcher_models import MatcherCandidate
from .models import decimal_to_json


class DesignationType(str, Enum):
    VERIFIED_DOMAIN_MARKER = "verified_domain_marker"
    LIKELY_BRAND_OR_MANUFACTURER = "likely_brand_or_manufacturer"
    CONTEXTUAL_INFERENCE = "contextual_inference"
    UNKNOWN_TOKEN = "unknown_token"


@dataclass(frozen=True)
class CatalogGlossaryEntry:
    token: str
    meaning: str
    designation_type: DesignationType
    verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "meaning": self.meaning,
            "designationType": self.designation_type.value,
            "verified": self.verified,
        }


@dataclass(frozen=True)
class ContextualInference:
    token: str
    candidate_meaning: str
    entity_kind: DesignationType
    confidence: Decimal
    evidence_offer_ids: tuple[str, ...]
    evidence_texts: tuple[str, ...]
    verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "candidateMeaning": self.candidate_meaning,
            "entityKind": self.entity_kind.value,
            "confidence": decimal_to_json(self.confidence),
            "evidenceOfferIds": list(self.evidence_offer_ids),
            "evidenceTexts": list(self.evidence_texts),
            "verified": self.verified,
        }


@dataclass(frozen=True)
class CatalogEntityMention:
    name: str
    entity_kind: DesignationType
    evidence_offer_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "entityKind": self.entity_kind.value,
            "evidenceOfferIds": list(self.evidence_offer_ids),
        }


@dataclass(frozen=True)
class TokenDesignation:
    token: str
    designation_type: DesignationType
    evidence_offer_ids: tuple[str, ...]
    verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "designationType": self.designation_type.value,
            "evidenceOfferIds": list(self.evidence_offer_ids),
            "verified": self.verified,
        }


@dataclass(frozen=True)
class CatalogContext:
    retailer_name: str
    retailer_slug: str
    original_query: str
    product_type: str
    verified_glossary: tuple[CatalogGlossaryEntry, ...]
    contextual_inferences: tuple[ContextualInference, ...]
    brand_manufacturer_names: tuple[CatalogEntityMention, ...]
    token_designations: tuple[TokenDesignation, ...]

    def to_provider_dict(self) -> dict[str, Any]:
        """Return the catalog context allowed across the AI boundary.

        Retailer identity remains available to deterministic application
        layers, but it is deliberately excluded from the provider projection.
        """

        glossary = sorted(
            self.verified_glossary,
            key=lambda value: value.token.casefold(),
        )
        inferences = sorted(
            self.contextual_inferences,
            key=lambda value: (
                value.token.casefold(),
                value.candidate_meaning.casefold(),
            ),
        )
        mentions = sorted(
            self.brand_manufacturer_names,
            key=lambda value: value.name.casefold(),
        )
        designations = sorted(
            self.token_designations,
            key=lambda value: value.token.casefold(),
        )
        return {
            "originalQuery": self.original_query,
            "productType": self.product_type,
            "verifiedGlossary": [
                entry.to_dict() for entry in glossary
            ],
            "contextualInferences": [
                {
                    **inference.to_dict(),
                    "evidenceOfferIds": sorted(
                        inference.evidence_offer_ids
                    ),
                    "evidenceTexts": sorted(
                        inference.evidence_texts,
                        key=str.casefold,
                    ),
                }
                for inference in inferences
            ],
            "brandManufacturerNames": [
                {
                    **mention.to_dict(),
                    "evidenceOfferIds": sorted(
                        mention.evidence_offer_ids
                    ),
                }
                for mention in mentions
            ],
            "tokenDesignations": [
                {
                    **designation.to_dict(),
                    "evidenceOfferIds": sorted(
                        designation.evidence_offer_ids
                    ),
                }
                for designation in designations
            ],
        }


VERIFIED_GLOSSARY = (
    CatalogGlossaryEntry(
        token="БЗМЖ",
        meaning="без заменителя молочного жира",
        designation_type=DesignationType.VERIFIED_DOMAIN_MARKER,
        verified=True,
    ),
    CatalogGlossaryEntry(
        token="СЗМЖ",
        meaning="содержит заменитель молочного жира",
        designation_type=DesignationType.VERIFIED_DOMAIN_MARKER,
        verified=True,
    ),
)

WORD_PATTERN = re.compile(r"[А-ЯЁа-яё]+")


def _candidate_phrases_for_token(
    token: str,
    candidates: Sequence[MatcherCandidate],
) -> tuple[tuple[str, str, str], ...]:
    length = len(token)
    if length < 2:
        return ()
    results: list[tuple[str, str, str]] = []
    for candidate in candidates:
        words = WORD_PATTERN.findall(candidate.name)
        for start in range(0, len(words) - length + 1):
            phrase_words = words[start : start + length]
            acronym = "".join(word[0].upper() for word in phrase_words)
            phrase = " ".join(phrase_words)
            if acronym == token and phrase.upper() != token:
                results.append(
                    (candidate.offer_id, candidate.name, phrase)
                )
    return tuple(results)


class CatalogContextBuilder:
    """Build non-authoritative batch context from the complete candidate set."""

    def build(
        self,
        *,
        retailer_name: str,
        retailer_slug: str,
        original_query: str,
        product_type: str,
        candidates: Sequence[MatcherCandidate],
    ) -> CatalogContext:
        candidate_tuple = tuple(candidates)
        verified_tokens = {entry.token for entry in VERIFIED_GLOSSARY}
        token_evidence: dict[str, list[str]] = {}
        for candidate in candidate_tuple:
            for token in candidate.candidate_signals.raw_markers:
                token_evidence.setdefault(token, []).append(
                    candidate.offer_id
                )

        inferences: list[ContextualInference] = []
        designations: list[TokenDesignation] = []
        for token in sorted(token_evidence):
            evidence_ids = tuple(dict.fromkeys(token_evidence[token]))
            if token in verified_tokens:
                designations.append(
                    TokenDesignation(
                        token=token,
                        designation_type=(
                            DesignationType.VERIFIED_DOMAIN_MARKER
                        ),
                        evidence_offer_ids=evidence_ids,
                        verified=True,
                    )
                )
                continue

            phrase_evidence = _candidate_phrases_for_token(
                token,
                candidate_tuple,
            )
            if phrase_evidence:
                counts: dict[str, int] = {}
                for _, _, phrase in phrase_evidence:
                    counts[phrase] = counts.get(phrase, 0) + 1
                meaning = sorted(
                    counts,
                    key=lambda phrase: (
                        -counts[phrase],
                        -len(phrase),
                        phrase.casefold(),
                    ),
                )[0]
                matching_evidence = [
                    item for item in phrase_evidence if item[2] == meaning
                ]
                all_ids = tuple(
                    dict.fromkeys(
                        [
                            *(item[0] for item in matching_evidence),
                            *evidence_ids,
                        ]
                    )
                )
                all_texts = tuple(
                    dict.fromkeys(
                        [
                            *(item[1] for item in matching_evidence),
                            *(
                                candidate.name
                                for candidate in candidate_tuple
                                if candidate.offer_id in evidence_ids
                            ),
                        ]
                    )
                )
                inference = ContextualInference(
                    token=token,
                    candidate_meaning=meaning,
                    entity_kind=(
                        DesignationType.LIKELY_BRAND_OR_MANUFACTURER
                    ),
                    confidence=Decimal("0.85"),
                    evidence_offer_ids=all_ids,
                    evidence_texts=all_texts,
                    verified=False,
                )
                inferences.append(inference)
                designations.append(
                    TokenDesignation(
                        token=token,
                        designation_type=(
                            DesignationType.CONTEXTUAL_INFERENCE
                        ),
                        evidence_offer_ids=all_ids,
                        verified=False,
                    )
                )
            else:
                designations.append(
                    TokenDesignation(
                        token=token,
                        designation_type=DesignationType.UNKNOWN_TOKEN,
                        evidence_offer_ids=evidence_ids,
                        verified=False,
                    )
                )

        entity_evidence: dict[str, list[str]] = {}
        for candidate in candidate_tuple:
            if candidate.brand_candidate:
                entity_evidence.setdefault(
                    candidate.brand_candidate, []
                ).append(candidate.offer_id)
        for inference in inferences:
            entity_evidence.setdefault(
                inference.candidate_meaning, []
            ).extend(inference.evidence_offer_ids)

        mentions = tuple(
            CatalogEntityMention(
                name=name,
                entity_kind=(
                    DesignationType.LIKELY_BRAND_OR_MANUFACTURER
                ),
                evidence_offer_ids=tuple(dict.fromkeys(offer_ids)),
            )
            for name, offer_ids in sorted(
                entity_evidence.items(),
                key=lambda item: item[0].casefold(),
            )
        )

        return CatalogContext(
            retailer_name=retailer_name,
            retailer_slug=retailer_slug,
            original_query=original_query,
            product_type=product_type,
            verified_glossary=VERIFIED_GLOSSARY,
            contextual_inferences=tuple(inferences),
            brand_manufacturer_names=mentions,
            token_designations=tuple(designations),
        )
