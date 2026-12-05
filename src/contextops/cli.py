"""Real project commands; no synthetic result generation or demo mode."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from contextops.contracts import EmbeddingIndex, Plan, ReleasePolicy, ResultBundle, Snapshot
from contextops.files import load_contract, write_artifact
from contextops.gate import apply_gate
from contextops.selection import create_plan
from contextops.snapshot import build_snapshot


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="contextops", description="Context change and release controls"
    )
    commands = root.add_subparsers(dest="command", required=True)
    validate = commands.add_parser(
        "validate", help="Validate repository sources, cases and references"
    )
    validate.add_argument("--root", type=Path, default=Path.cwd())
    snapshot = commands.add_parser("snapshot", help="Create a complete immutable context snapshot")
    snapshot.add_argument("--root", type=Path, default=Path.cwd())
    snapshot.add_argument("--revision", required=True)
    snapshot.add_argument("--output", type=Path, required=True)
    plan = commands.add_parser("plan", help="Select evaluations against an approved snapshot")
    plan.add_argument("--candidate", type=Path, required=True)
    plan.add_argument("--baseline", type=Path)
    plan.add_argument("--policy", type=Path, required=True, help="Policy from a trusted checkout")
    plan.add_argument("--embeddings", type=Path)
    plan.add_argument("--agent-version", required=True, help="Exact agent build identity")
    plan.add_argument(
        "--model-configuration-hash", required=True, help="SHA-256 of model configuration"
    )
    plan.add_argument(
        "--baseline-trusted",
        action="store_true",
        help="Offline caller trust assertion, not authenticated baseline approval",
    )
    plan.add_argument("--evaluator-qualification-hash")
    plan.add_argument("--run-id", default="offline")
    plan.add_argument("--attempt-id", default="initial")
    plan.add_argument("--embedding-configuration-hash")
    plan.add_argument("--judge-configuration-hash")
    plan.add_argument("--evaluator-hash")
    plan.add_argument("--changed-file", action="append", default=[])
    plan.add_argument("--output", type=Path, required=True)
    gate = commands.add_parser("gate", help="Apply trusted policy to normalized evaluation results")
    gate.add_argument("--plan", type=Path, required=True)
    gate.add_argument("--results", type=Path, required=True)
    gate.add_argument("--policy", type=Path, required=True, help="Policy from a trusted checkout")
    gate.add_argument("--output", type=Path, required=True)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "validate":
            snapshot = build_snapshot(args.root, revision="validation")
            print(json.dumps({"documents": len(snapshot.documents), "cases": len(snapshot.cases)}))
        elif args.command == "snapshot":
            snapshot = build_snapshot(args.root, args.revision)
            write_artifact(args.output, snapshot)
            print(snapshot.snapshot_id)
        elif args.command == "plan":
            plan = create_plan(
                candidate=load_contract(args.candidate, Snapshot),
                baseline=load_contract(args.baseline, Snapshot) if args.baseline else None,
                policy=load_contract(args.policy, ReleasePolicy),
                agent_version=args.agent_version,
                model_configuration_hash=args.model_configuration_hash,
                embeddings=load_contract(args.embeddings, EmbeddingIndex)
                if args.embeddings
                else None,
                changed_files=tuple(args.changed_file),
                baseline_trusted=args.baseline_trusted,
                evaluator_qualification_hash=args.evaluator_qualification_hash,
                run_id=args.run_id,
                attempt_id=args.attempt_id,
                embedding_configuration_hash=args.embedding_configuration_hash,
                judge_configuration_hash=args.judge_configuration_hash,
                evaluator_hash=args.evaluator_hash,
            )
            write_artifact(args.output, plan)
            print(
                json.dumps(
                    {
                        "plan_id": plan.plan_id,
                        "selected": len(plan.selected),
                        "total": plan.total_cases,
                        "full_suite_reasons": plan.full_suite_reasons,
                    }
                )
            )
        elif args.command == "gate":
            report = apply_gate(
                load_contract(args.plan, Plan),
                load_contract(args.results, ResultBundle),
                load_contract(args.policy, ReleasePolicy),
            )
            write_artifact(args.output, report)
            print(report.model_dump_json(indent=2))
            return (
                2 if report.execution_status == "error" else 1 if report.decision != "pass" else 0
            )
    except (ValueError, OSError, ValidationError, yaml.YAMLError, RecursionError) as exc:
        print(f"ContextOps input/execution error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
