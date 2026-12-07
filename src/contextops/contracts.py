"""Versioned contracts. Hashes bind artifacts to their complete canonical payloads."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,79}$")]
Dependency = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,79}(#[a-z][a-z0-9-]{0,79})?$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Risk = Literal["low", "medium", "high", "critical"]
Nonempty = Annotated[str, Field(min_length=1, max_length=20000)]


def fingerprint(value: Any) -> str:
    """Stable UTF-8 JSON hashing; no timestamps, NaNs, or platform newlines."""
    encoded = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def text_hash(text: str) -> str:
    return fingerprint(text)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class Assertion(Contract):
    id: Identifier
    category: Literal["correctness", "citation", "grounding", "format", "safety"]
    description: Nonempty
    evaluator_version: Nonempty


class EvaluationCase(Contract):
    schema_version: Literal[2] = 2
    id: Identifier
    risk: Risk
    prompt: Nonempty
    intent: Nonempty
    dependencies: tuple[Dependency, ...] = Field(min_length=1, max_length=100)
    required_citations: tuple[Dependency, ...] = Field(default=(), max_length=100)
    expected_facts: tuple[Nonempty, ...] = Field(min_length=1, max_length=100)
    assertions: tuple[Assertion, ...] = Field(min_length=1, max_length=32)
    smoke: bool = False

    @model_validator(mode="after")
    def validate_unique_fields(self) -> Self:
        if len(self.prompt.encode("utf-8")) > 2000:
            raise ValueError("question exceeds 2000 bytes")
        if not any(a.category == "format" for a in self.assertions):
            raise ValueError("every case requires a structured-output assertion")
        if len(set(self.required_citations)) != len(self.required_citations):
            raise ValueError("duplicate required citations")
        if len(set(self.dependencies)) != len(self.dependencies):
            raise ValueError(f"duplicate dependencies in {self.id}")
        if len({a.id for a in self.assertions}) != len(self.assertions):
            raise ValueError(f"duplicate assertion IDs in {self.id}")
        return self

    @property
    def case_hash(self) -> str:
        return fingerprint(self.model_dump(mode="json"))

    @property
    def expectation_hash(self) -> str:
        return fingerprint({"facts": self.expected_facts, "citations": self.required_citations})

    @property
    def assertion_hash(self) -> str:
        return fingerprint(
            [a.model_dump(mode="json", exclude={"evaluator_version"}) for a in self.assertions]
        )

    @property
    def evaluator_hash(self) -> str:
        return fingerprint({a.id: a.evaluator_version for a in self.assertions})

    @property
    def semantic_text(self) -> str:
        return f"{self.prompt}\n{self.intent}"


class Section(Contract):
    id: Identifier
    text: str

    @model_validator(mode="after")
    def bounded_text(self) -> Self:
        if len(self.text.encode("utf-8")) > 3000:
            raise ValueError("section exceeds 3000 bytes")
        return self

    @property
    def content_hash(self) -> str:
        return text_hash(self.text)


class Document(Contract):
    id: Identifier
    path: Nonempty
    title: Nonempty
    risk: Risk
    text: Nonempty
    sections: tuple[Section, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_sections(self) -> Self:
        if len({s.id for s in self.sections}) != len(self.sections):
            raise ValueError(f"duplicate sections in {self.id}")
        return self


class ConfigurationFile(Contract):
    path: Nonempty
    content_hash: Digest

    @model_validator(mode="after")
    def relative_path(self) -> Self:
        path = PurePosixPath(self.path)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in self.path
            or ":" in self.path
            or path.as_posix() != self.path
        ):
            raise ValueError("manifest path must be canonical and contained")
        return self


class Snapshot(Contract):
    schema_version: Literal[2] = 2
    parser_version: Literal["markdown-sections-v2"] = "markdown-sections-v2"
    revision: Nonempty
    documents: tuple[Document, ...] = Field(min_length=1, max_length=100)
    cases: tuple[EvaluationCase, ...] = Field(min_length=1, max_length=20)
    configuration: tuple[ConfigurationFile, ...] = ()
    case_files: tuple[ConfigurationFile, ...] = Field(min_length=1, max_length=20)
    content_id: Digest
    snapshot_id: Digest

    @model_validator(mode="after")
    def validate_integrity(self) -> Self:
        for label, values in (
            ("documents", [d.id for d in self.documents]),
            ("cases", [c.id for c in self.cases]),
            ("configuration", [c.path for c in self.configuration]),
            ("case files", [c.path for c in self.case_files]),
        ):
            if len(set(values)) != len(values):
                raise ValueError(f"duplicate {label}")
        if sum(len(d.sections) for d in self.documents) > 100:
            raise ValueError("corpus exceeds 100 sections")
        if sum(len(d.text.encode("utf-8")) for d in self.documents) > 256 * 1024:
            raise ValueError("corpus exceeds 256 KiB")
        if len({d.path for d in self.documents}) != len(self.documents):
            raise ValueError("duplicate document paths")
        for document in self.documents:
            ConfigurationFile(path=document.path, content_hash=text_hash(document.text))
            from contextops.snapshot import parse_document_text

            if parse_document_text(document.text, document.path) != document:
                raise ValueError("document text/metadata/sections are inconsistent")
        if len(self.case_files) != len(self.cases):
            raise ValueError("case file coverage mismatch")
        sources = {d.id for d in self.documents}
        sources |= {f"{d.id}#{s.id}" for d in self.documents for s in d.sections}
        for case in self.cases:
            missing = (set(case.dependencies) | set(case.required_citations)) - sources
            if missing:
                raise ValueError(f"unresolved dependencies in {case.id}: {sorted(missing)}")
        if (
            fingerprint(
                self.model_dump(mode="json", exclude={"snapshot_id", "content_id", "revision"})
            )
            != self.content_id
        ):
            raise ValueError("snapshot_id/content_id integrity mismatch")
        if fingerprint(self.model_dump(mode="json", exclude={"snapshot_id"})) != self.snapshot_id:
            raise ValueError("snapshot content does not match snapshot_id")
        return self


class ReleasePolicy(Contract):
    schema_version: Literal[2] = 2
    id: Identifier
    blocking_risks: tuple[Risk, ...] = ("critical", "high")
    semantic_threshold: float = Field(default=0.75, ge=-1, le=1)

    @model_validator(mode="after")
    def critical_always_blocks(self) -> Self:
        if not {"critical", "high"}.issubset(self.blocking_risks):
            raise ValueError("critical and high risk must block")
        return self

    @property
    def policy_hash(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class Reason(Contract):
    type: Literal[
        "direct_dependency", "semantic", "smoke", "risk_expansion", "case_changed", "critical"
    ]
    source: str | None = None
    explanation: Nonempty
    score: float | None = Field(default=None, ge=-1, le=1)


class SelectedCase(Contract):
    case: EvaluationCase
    reasons: tuple[Reason, ...] = Field(min_length=1)


class ContextChange(Contract):
    source: Nonempty
    kind: Literal["added", "modified", "deleted"]


class CaseChanges(Contract):
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()


class Plan(Contract):
    schema_version: Literal[2] = 2
    algorithm_version: Literal["conservative-v2"] = "conservative-v2"
    classification: Literal["no_change", "evaluation"]
    run_id: Nonempty
    attempt_id: Nonempty
    candidate_content_id: Digest
    embedding_configuration_hash: Digest
    judge_configuration_hash: Digest
    evaluator_hash: Digest
    evaluator_qualification_hash: Digest | None
    baseline_id: Digest | None
    candidate_id: Digest
    candidate_revision: Nonempty
    agent_version: Nonempty
    model_configuration_hash: Digest
    policy: ReleasePolicy
    total_cases: int = Field(ge=1)
    selected: tuple[SelectedCase, ...]
    changes: tuple[ContextChange, ...]
    case_changes: CaseChanges
    full_suite_reasons: tuple[str, ...]
    review_required: tuple[str, ...]
    embedding_index_hash: Digest | None
    plan_id: Digest

    @model_validator(mode="after")
    def validate_integrity(self) -> Self:
        ids = [s.case.id for s in self.selected]
        if len(ids) != len(set(ids)) or len(ids) > self.total_cases:
            raise ValueError("invalid selected case coverage")
        if self.classification == "no_change" and (
            ids
            or self.full_suite_reasons
            or self.changes
            or self.review_required
            or self.case_changes != CaseChanges()
        ):
            raise ValueError("no-change plan cannot require evaluation or review")
        if self.classification == "evaluation" and not ids:
            raise ValueError("evaluation requires selected cases")
        if self.full_suite_reasons and len(ids) != self.total_cases:
            raise ValueError("full suite fallback requires all cases")
        if fingerprint(self.model_dump(mode="json", exclude={"plan_id"})) != self.plan_id:
            raise ValueError("plan content does not match plan_id")
        return self


class Embedding(Contract):
    text_hash: Digest
    values: tuple[float, ...] = Field(min_length=1)


class EmbeddingIndex(Contract):
    schema_version: Literal[2] = 2
    baseline_id: Digest
    candidate_id: Digest
    normalized: Literal[True] = True
    model: Nonempty
    dimensions: int = Field(ge=1, le=8192)
    embeddings: tuple[Embedding, ...]
    case_embeddings: tuple[Embedding, ...]

    @property
    def configuration_hash(self) -> str:
        return fingerprint(
            {"model": self.model, "dimensions": self.dimensions, "normalized": self.normalized}
        )

    @model_validator(mode="after")
    def validate_vectors(self) -> Self:
        if any(
            len({v.text_hash for v in group}) != len(group)
            for group in (self.embeddings, self.case_embeddings)
        ):
            raise ValueError("duplicate embedding keys")
        for vector in (*self.embeddings, *self.case_embeddings):
            norm = math.sqrt(sum(x * x for x in vector.values))
            if (
                len(vector.values) != self.dimensions
                or not math.isfinite(norm)
                or not math.isclose(norm, 1.0, abs_tol=1e-5)
            ):
                raise ValueError("invalid vector dimensions or norm")
        return self


class AssertionResult(Contract):
    id: Identifier
    status: Literal["pass", "fail", "error"]
    reason: Nonempty


class EvidenceArtifacts(Contract):
    answer_hash: Digest
    retrieval_hash: Digest
    judgment_hash: Digest


class Usage(Contract):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    latency_ms: float = Field(ge=0)


class CaseResult(Contract):
    case_id: Identifier
    case_hash: Digest
    expectation_hash: Digest
    assertion_hash: Digest
    evaluator_hash: Digest
    assertions: tuple[AssertionResult, ...] = Field(max_length=32)
    artifacts: EvidenceArtifacts | None = None
    usage: Usage | None = None
    trace_id: Nonempty | None = None


class ResultBundle(Contract):
    evaluator_qualification_hash: Digest | None = None
    run_id: Nonempty
    attempt_id: Nonempty
    candidate_content_id: Digest
    embedding_configuration_hash: Digest
    judge_configuration_hash: Digest
    evaluator_hash: Digest
    schema_version: Literal[2] = 2
    plan_id: Digest
    candidate_id: Digest
    candidate_revision: Nonempty
    agent_version: Nonempty
    model_configuration_hash: Digest
    cases: tuple[CaseResult, ...] = Field(max_length=20)


class ReleaseReport(Contract):
    schema_version: Literal[2] = 2
    plan_id: Digest
    candidate_id: Digest
    candidate_revision: Nonempty
    policy_hash: Digest
    execution_status: Literal["complete", "error"]
    decision: Literal["pass", "warn", "block"]
    selected_cases: int
    total_cases: int
    passed: tuple[str, ...]
    failed: tuple[str, ...]
    errors: tuple[str, ...]
    explanations: tuple[str, ...]
    case_changes: CaseChanges
    comparison: Literal["not_performed"] = "not_performed"
    limitations: tuple[str, ...]
