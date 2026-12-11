"""Conservative dependency and semantic planning, independent of providers/storage."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from typing import Literal

from contextops.contracts import (
    CaseChanges,
    ContextChange,
    EmbeddingIndex,
    Plan,
    Reason,
    ReleasePolicy,
    SelectedCase,
    Snapshot,
    fingerprint,
    text_hash,
)


def cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norms = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return max(-1.0, min(1.0, dot / norms))


def create_plan(
    candidate: Snapshot,
    policy: ReleasePolicy,
    agent_version: str,
    model_configuration_hash: str,
    baseline: Snapshot | None = None,
    embeddings: EmbeddingIndex | None = None,
    changed_files: tuple[str, ...] = (),
    *,
    baseline_trusted: bool = False,
    evaluator_qualification_hash: str | None = None,
    run_id: str = "offline",
    attempt_id: str = "initial",
    embedding_configuration_hash: str | None = None,
    judge_configuration_hash: str | None = None,
    evaluator_hash: str | None = None,
) -> Plan:
    before_docs = {d.id: d for d in baseline.documents} if baseline else {}
    after_docs = {d.id: d for d in candidate.documents}
    before_cases = {c.id: c for c in baseline.cases} if baseline else {}
    after_cases = {c.id: c for c in candidate.cases}
    reasons: dict[str, list[Reason]] = defaultdict(list)
    full: set[str] = set()
    review: set[str] = set()
    changes: list[ContextChange] = []
    changed_text: list[tuple[str, str]] = []

    if baseline is None:
        full.add("No approved baseline: full suite required")
    if baseline is not None and not baseline_trusted:
        full.add("Untrusted baseline: full suite required")
    if baseline and baseline.configuration != candidate.configuration:
        full.add("Shared agent, prompt, retrieval, tool, or context configuration changed")
        old_config = {c.path: c.content_hash for c in baseline.configuration}
        new_config = {c.path: c.content_hash for c in candidate.configuration}
        policy_path = "contextops/release-policy.yaml"
        if old_config.get(policy_path) != new_config.get(policy_path):
            review.add("Release policy changed; protected review required")

    # Unknown/implementation changes are conservative. Snapshot diff owns known data paths.
    for path in changed_files:
        clean = path.replace("\\", "/")
        if clean in {"README.md", "LICENSE", "LICENSE.md"}:
            continue
        if not clean.startswith(("knowledge/", "evals/cases/")):
            full.add(f"Repository change outside source/case paths: {clean}")

    for doc_id in sorted(before_docs.keys() | after_docs.keys()):
        old = before_docs.get(doc_id)
        new = after_docs.get(doc_id)
        if old is None or new is None:
            changes.append(ContextChange(source=doc_id, kind="added" if old is None else "deleted"))
            full.add(f"Source {doc_id} added/deleted: coverage requires full suite")
        elif old.text == new.text and old.path == new.path:
            continue
        else:
            changes.append(ContextChange(source=doc_id, kind="modified"))
            if old.risk != new.risk or old.path != new.path or old.title != new.title:
                full.add(f"Source identity/risk metadata changed: {doc_id}")
        old_sections = {s.id: s for s in old.sections} if old else {}
        new_sections = {s.id: s for s in new.sections} if new else {}
        changed_sections: set[str] = set()
        for section_id in sorted(old_sections.keys() | new_sections.keys()):
            left, right = old_sections.get(section_id), new_sections.get(section_id)
            if left == right:
                continue
            source = f"{doc_id}#{section_id}"
            changed_sections.add(source)
            kind: Literal["added", "deleted", "modified"] = (
                "added" if left is None else "deleted" if right is None else "modified"
            )
            changes.append(ContextChange(source=source, kind=kind))
            if left is None or right is None or section_id == "preamble":
                full.add(f"Section added/deleted or preamble changed: {source}")
            for section in (left, right):
                if section is not None:
                    changed_text.append((source, section.text))
        # Pure heading/front-matter changes still affect the whole document conservatively.
        if not changed_sections:
            full.add(f"Document metadata changed: {doc_id}")
        for case_id, case in after_cases.items():
            dependencies = set(case.dependencies)
            if case_id in before_cases:
                dependencies |= set(before_cases[case_id].dependencies)
            hits = dependencies & ({doc_id} | changed_sections)
            for hit in sorted(hits):
                reasons[case_id].append(
                    Reason(
                        type="direct_dependency",
                        source=hit,
                        explanation="Referenced source changed",
                    )
                )
            risk = new.risk if new else old.risk if old else "low"
            if risk in {"high", "critical"} and any(
                dep.split("#")[0] == doc_id for dep in dependencies
            ):
                reasons[case_id].append(
                    Reason(
                        type="risk_expansion",
                        source=doc_id,
                        explanation="High-risk source changed; include all document dependents",
                    )
                )

    added = sorted(after_cases.keys() - before_cases.keys())
    removed = sorted(before_cases.keys() - after_cases.keys())
    modified = sorted(
        key
        for key in before_cases.keys() & after_cases.keys()
        if before_cases[key].case_hash != after_cases[key].case_hash
    )
    for case_id in added + modified:
        reasons[case_id].append(Reason(type="case_changed", explanation="Case added or changed"))
    if baseline:
        for case_id in modified:
            review.add(f"Case changed: {case_id}; expectation/assertion/risk review required")
        for case_id in removed:
            review.add(f"Case removed: {case_id}; coverage review required")

    if (
        baseline
        and baseline.case_files != candidate.case_files
        and not (added or modified or removed)
    ):
        full.add("Case file layout or serialization changed: full suite required")
    needs_evaluation = bool(full or changes or added or modified or removed)
    for case in candidate.cases:
        if not needs_evaluation:
            continue
        if case.risk == "critical":
            reasons[case.id].append(
                Reason(type="critical", explanation="Mandatory critical coverage")
            )
        if case.smoke:
            reasons[case.id].append(Reason(type="smoke", explanation="Mandatory smoke coverage"))

    if changed_text:
        vectors = {v.text_hash: v.values for v in embeddings.embeddings} if embeddings else {}
        case_vectors = (
            {v.text_hash: v.values for v in embeddings.case_embeddings} if embeddings else {}
        )
        required_hashes = {text_hash(text) for _, text in changed_text}
        # Require complete old/new knowledge collections, not just changed vectors.
        required_hashes |= {
            text_hash(s.text)
            for snap in (baseline, candidate)
            if snap
            for d in snap.documents
            for s in d.sections
        }
        case_hashes = {text_hash(c.semantic_text) for c in candidate.cases}
        compatible = (
            embeddings is not None
            and baseline is not None
            and embeddings.baseline_id == baseline.snapshot_id
            and embeddings.candidate_id == candidate.snapshot_id
            and embeddings.configuration_hash == embedding_configuration_hash
        )
        if (
            not compatible
            or not required_hashes.issubset(vectors)
            or not case_hashes.issubset(case_vectors)
        ):
            full.add("Semantic backstop unavailable/incomplete/mismatched: full suite required")
        else:
            for source, text in sorted(set(changed_text)):
                matches = sorted(
                    (
                        (
                            cosine(
                                vectors[text_hash(text)], case_vectors[text_hash(c.semantic_text)]
                            ),
                            c.id,
                        )
                        for c in candidate.cases
                    ),
                    key=lambda item: (-item[0], item[1]),
                )
                for rank, (score, case_id) in enumerate(matches):
                    if rank < 2 or score >= policy.semantic_threshold:
                        reasons[case_id].append(
                            Reason(
                                type="semantic",
                                source=source,
                                score=score,
                                explanation="Section threshold match or top-two safety floor",
                            )
                        )
    if changes and not reasons:
        full.add("Context changed without identified coverage: full suite required")

    if needs_evaluation and sum(bool(v) for v in reasons.values()) >= 0.8 * len(candidate.cases):
        full.add("Selection reached 80%: full suite required")

    if full:
        for case in candidate.cases:
            if not reasons[case.id]:
                reasons[case.id].append(
                    Reason(type="risk_expansion", explanation="Conservative full-suite fallback")
                )
    selected = tuple(
        SelectedCase(
            case=after_cases[case_id],
            reasons=tuple(
                sorted(
                    {r.model_dump_json(): r for r in case_reasons}.values(),
                    key=lambda r: r.model_dump_json(),
                )
            ),
        )
        for case_id, case_reasons in sorted(reasons.items())
        if case_reasons
    )
    fields = {
        "schema_version": 2,
        "algorithm_version": "conservative-v2",
        "classification": "evaluation" if needs_evaluation else "no_change",
        "run_id": run_id,
        "attempt_id": attempt_id,
        "candidate_content_id": candidate.content_id,
        "embedding_configuration_hash": embedding_configuration_hash or fingerprint("unbound"),
        "judge_configuration_hash": judge_configuration_hash or fingerprint("unbound"),
        "evaluator_hash": evaluator_hash or fingerprint("unbound"),
        "evaluator_qualification_hash": evaluator_qualification_hash,
        "baseline_id": baseline.snapshot_id if baseline else None,
        "candidate_id": candidate.snapshot_id,
        "candidate_revision": candidate.revision,
        "agent_version": agent_version,
        "model_configuration_hash": model_configuration_hash,
        "policy": policy.model_dump(mode="json"),
        "total_cases": len(candidate.cases),
        "selected": [s.model_dump(mode="json") for s in selected],
        "changes": [c.model_dump(mode="json") for c in changes],
        "case_changes": CaseChanges(
            added=tuple(added), removed=tuple(removed), modified=tuple(modified)
        ).model_dump(mode="json"),
        "full_suite_reasons": sorted(full),
        "review_required": sorted(review),
        "embedding_index_hash": fingerprint(embeddings.model_dump(mode="json"))
        if embeddings
        else None,
    }
    return Plan.model_validate_json(json.dumps({**fields, "plan_id": fingerprint(fields)}))
