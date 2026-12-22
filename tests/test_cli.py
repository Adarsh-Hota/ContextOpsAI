from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from contextops.cli import main
from contextops.contracts import Plan, ReleasePolicy, ResultBundle, fingerprint
from contextops.files import load_contract, write_artifact


def test_actual_repository_validation() -> None:
    assert main(["validate", "--root", str(Path(__file__).resolve().parents[1])]) == 0


def test_snapshot_to_plan_cli_binds_the_real_inputs(project: Path) -> None:
    snapshot_path = project / "snapshot.json"
    plan_path = project / "plan.json"
    policy_path = project / "policy.json"
    write_artifact(policy_path, ReleasePolicy(id="test-policy"))
    assert (
        main(
            [
                "snapshot",
                "--root",
                str(project),
                "--revision",
                "test-revision",
                "--output",
                str(snapshot_path),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "plan",
                "--candidate",
                str(snapshot_path),
                "--policy",
                str(policy_path),
                "--agent-version",
                "test-agent-build",
                "--model-configuration-hash",
                fingerprint({"provider": "test-only"}),
                "--output",
                str(plan_path),
            ]
        )
        == 0
    )
    plan = load_contract(plan_path, Plan)
    assert plan.candidate_revision == "test-revision"
    assert plan.agent_version == "test-agent-build"
    assert len(plan.selected) == plan.total_cases == 4
    assert plan.full_suite_reasons


def test_gate_writes_error_report_and_returns_nonzero(
    tmp_path: Path,
    planned: tuple[Plan, ReleasePolicy],
    passing_results: Callable[[Plan], ResultBundle],
) -> None:
    plan, policy = planned
    results = passing_results(plan).model_copy(update={"cases": ()})
    for name, value in [("plan", plan), ("results", results), ("policy", policy)]:
        write_artifact(tmp_path / f"{name}.json", value)
    output = tmp_path / "report.json"
    code = main(
        [
            "gate",
            "--plan",
            str(tmp_path / "plan.json"),
            "--results",
            str(tmp_path / "results.json"),
            "--policy",
            str(tmp_path / "policy.json"),
            "--output",
            str(output),
        ]
    )
    assert code == 2
    assert '"execution_status": "error"' in output.read_text()


def test_cli_malformed_input_returns_two(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema_version": 99}')
    assert (
        main(
            [
                "gate",
                "--plan",
                str(bad),
                "--results",
                str(bad),
                "--policy",
                str(bad),
                "--output",
                str(tmp_path / "report.json"),
            ]
        )
        == 2
    )
