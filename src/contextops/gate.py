"""Release decisions from complete, version-bound assertion evidence."""

from __future__ import annotations

from typing import Literal

from contextops.contracts import Plan, ReleasePolicy, ReleaseReport, ResultBundle, fingerprint


def apply_gate(plan: Plan, results: ResultBundle, trusted_policy: ReleasePolicy) -> ReleaseReport:
    errors: list[str] = []
    explanations: list[str] = []
    passed: list[str] = []
    failed: list[str] = []
    blocking = False
    if plan.evaluator_qualification_hash is None:
        errors.append("Evaluator qualification is not bound; live calibration is required")
    if plan.classification == "no_change":
        errors.append("No-change is not an evaluated release and cannot pass or promote")
    for field in (
        "model_configuration_hash",
        "embedding_configuration_hash",
        "judge_configuration_hash",
        "evaluator_hash",
    ):
        if getattr(plan, field) == fingerprint("unbound"):
            errors.append(f"Unbound target configuration: {field}")
    for field in (
        "evaluator_qualification_hash",
        "run_id",
        "attempt_id",
        "candidate_content_id",
        "embedding_configuration_hash",
        "judge_configuration_hash",
        "evaluator_hash",
    ):
        if getattr(results, field) != getattr(plan, field):
            errors.append(f"Result identity mismatch: {field}")
    if trusted_policy.policy_hash != plan.policy.policy_hash:
        errors.append("Plan policy differs from trusted gate policy")
    if (
        results.plan_id != plan.plan_id
        or results.candidate_id != plan.candidate_id
        or results.candidate_revision != plan.candidate_revision
        or results.agent_version != plan.agent_version
        or results.model_configuration_hash != plan.model_configuration_hash
    ):
        errors.append("Results do not belong to the planned candidate/revision/agent/model")
    selected = {s.case.id: s.case for s in plan.selected}
    returned = [c.case_id for c in results.cases]
    if len(returned) != len(set(returned)):
        errors.append("Duplicate case results")
    missing = set(selected) - set(returned)
    unexpected = set(returned) - set(selected)
    if missing:
        errors.append(f"Missing case results: {', '.join(sorted(missing))}")
    if unexpected:
        errors.append(f"Unexpected case results: {', '.join(sorted(unexpected))}")
    for result in results.cases:
        if result.case_id not in selected:
            continue
        case = selected[result.case_id]
        if result.case_hash != case.case_hash:
            errors.append(f"Case fingerprint mismatch: {case.id}")
            continue
        if any(
            getattr(result, field) != getattr(case, field)
            for field in ("expectation_hash", "assertion_hash", "evaluator_hash")
        ):
            errors.append(f"Oracle/assertion/evaluator fingerprint mismatch: {case.id}")
            continue
        expected_assertions = {a.id for a in case.assertions}
        got_assertions = [a.id for a in result.assertions]
        if set(got_assertions) != expected_assertions or len(got_assertions) != len(
            set(got_assertions)
        ):
            errors.append(f"Incomplete/duplicate/unexpected assertion coverage: {case.id}")
            continue
        if any(a.status == "error" for a in result.assertions):
            errors.extend(
                f"Execution/evaluator error: {case.id}/{a.id}: {a.reason}"
                for a in result.assertions
                if a.status == "error"
            )
        format_ids = {a.id for a in case.assertions if a.category == "format"}
        if any(a.id in format_ids and a.status == "fail" for a in result.assertions):
            errors.append(f"Malformed structured output: {case.id}")
        if result.artifacts is None or result.usage is None:
            errors.append(f"Missing raw-evidence hashes or usage: {case.id}")
        failures = [a for a in result.assertions if a.status == "fail"]
        if failures:
            failed.append(case.id)
            blocking |= case.risk in trusted_policy.blocking_risks
            explanations.extend(f"{case.id}/{a.id}: {a.reason}" for a in failures)
        elif all(a.status == "pass" for a in result.assertions):
            passed.append(case.id)
    if plan.review_required:
        blocking = True
        explanations.extend(plan.review_required)
        explanations.append(
            "Protected review ingestion is not implemented; these changes cannot pass"
        )
    explanations.extend(plan.full_suite_reasons)
    decision: Literal["pass", "warn", "block"] = (
        "block" if errors or blocking else "warn" if failed else "pass"
    )
    return ReleaseReport(
        plan_id=plan.plan_id,
        candidate_id=plan.candidate_id,
        candidate_revision=plan.candidate_revision,
        policy_hash=trusted_policy.policy_hash,
        execution_status="error" if errors else "complete",
        decision=decision,
        selected_cases=len(plan.selected),
        total_cases=plan.total_cases,
        passed=tuple(sorted(set(passed))),
        failed=tuple(sorted(set(failed))),
        errors=tuple(sorted(set(errors))),
        explanations=tuple(explanations),
        case_changes=plan.case_changes,
        limitations=(
            "Baseline outcome comparison and protected approval/promotion are not implemented",
            "Artifact hashes provide integrity, not evaluator or model authentication",
            "Qualification/artifact references require verification by a trusted live adapter",
            "A selected-suite pass is conditional evidence, not proof of unselected behaviour",
        ),
    )
