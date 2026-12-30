"""Agent 6: Verifier / Critic Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import AIMessage

from backend.core.schemas import VerificationReport
from backend.graph.state import CADOrchestratorState
from backend.mcp_bridge.verifier import verify_run


def make_verifier_node() -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the Verifier / Critic LangGraph node."""

    def verifier_node(state: CADOrchestratorState) -> dict[str, Any]:
        errors = list(state.validation_errors)
        warnings: list[str] = []
        checks: dict[str, bool] = {}

        if state.latest_manifest is None:
            errors.append("No RunManifest produced by specialist agent.")
            checks["manifest_present"] = False
            report = VerificationReport(
                passed=False,
                errors=errors,
                warnings=warnings,
                checks=checks,
            )
        else:
            tolerance = 1e-2
            if state.active_spec and "tolerance_mm" in state.active_spec.constraints:
                try:
                    tolerance = float(state.active_spec.constraints["tolerance_mm"])
                except (TypeError, ValueError):
                    pass

            report = verify_run(
                manifest=state.latest_manifest,
                artifacts=state.artifacts if state.artifacts else None,
                spec=state.active_spec,
                tolerance=tolerance,
            )

            # Additional checks for active specialist stage
            active_task = next((t for t in state.plan if t.status == "in_progress"), None)
            if active_task is not None and active_task.agent == "cam_export" and state.cam_spec:
                for fmt in state.cam_spec.exports:
                    key = fmt.lower().lstrip(".")
                    ok = key in state.latest_manifest.exported and Path(
                        state.latest_manifest.exported[key]
                    ).exists()
                    report.checks[f"cam_export_{key}"] = ok
                    if not ok:
                        report.errors.append(f"CAM/Export missing requested format '{key}'.")
                report.passed = len(report.errors) == 0

            if errors:
                report.errors.extend(errors)
                report.passed = False

        if not report.passed:
            return {
                "verification": report,
                "validation_errors": report.errors,
                "next_route": "repair",
                "messages": [
                    AIMessage(
                        content=f"Verifier: FAILED ({len(report.errors)} error(s)): {'; '.join(report.errors)}"
                    )
                ],
            }

        # Mark currently executing task as done
        updated_plan = [
            t.model_copy(update={"status": "done"}) if t.status == "in_progress" else t
            for t in state.plan
        ]
        has_pending = any(t.status == "pending" for t in updated_plan)
        next_route = "planner" if has_pending else "done"

        return {
            "plan": updated_plan,
            "verification": report,
            "validation_errors": [],
            "next_route": next_route,
            "messages": [
                AIMessage(
                    content=(
                        f"Verifier: PASSED ({sum(report.checks.values())}/{len(report.checks)} checks). "
                        f"Next route: '{next_route}'."
                    )
                )
            ],
        }

    return verifier_node
