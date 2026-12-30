"""Deterministic verification checks for FreeCAD execution manifests and artifacts."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from backend.core.schemas import ArtifactRef, PartSpec, RunManifest, VerificationReport


def verify_run(
    manifest: RunManifest,
    artifacts: list[ArtifactRef] | None = None,
    spec: PartSpec | None = None,
    expected_size: Sequence[float] | None = None,
    tolerance: float = 1e-2,
) -> VerificationReport:
    """Validate execution status, bounding box dimensions, and artifact integrity."""
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, bool] = {}

    status_ok = manifest.status == "ok" and manifest.returncode == 0 and not manifest.timed_out
    checks["runner_status_ok"] = status_ok
    if not status_ok:
        detail = manifest.stderr.strip().splitlines()[-1] if manifest.stderr.strip() else manifest.status
        errors.append(f"FreeCAD run did not succeed (status={manifest.status}, rc={manifest.returncode}): {detail}")

    bbox_present = manifest.bbox is not None
    checks["bbox_present"] = bbox_present
    if not bbox_present:
        errors.append("BoundingBox is missing from run manifest.")

    bbox_positive = False
    if manifest.bbox is not None:
        bbox_positive = all(dim > 0.0 for dim in manifest.bbox.size)
        if not bbox_positive:
            errors.append(f"BoundingBox dimensions must be strictly positive, got {manifest.bbox.size}.")
    checks["bbox_positive"] = bbox_positive

    # Resolve expected dimensions from explicit argument or PartSpec params
    target_size: list[float] | None = None
    axis_agnostic = False
    effective_tol = tolerance
    if expected_size is not None:
        target_size = [float(v) for v in expected_size]
    elif spec is not None:
        params = spec.params
        shape_type = str(params.get("shape_type", "")).lower()
        is_cylindrical = (
            shape_type in ("cylinder", "hollow_cylinder")
            or ("outer_diameter" in params and not all(k in params for k in ("length", "width", "thickness")))
            or ("radius" in params and "height" in params and "width" not in params)
        )
        if is_cylindrical:
            try:
                od = float(params.get("outer_diameter", float(params.get("radius", 0.0)) * 2.0))
                ln = float(params.get("length", params.get("height", 0.0)))
                if od > 0.0 and ln > 0.0:
                    target_size = [od, od, ln]
                    axis_agnostic = True
                    # OpenCASCADE cylindrical B-rep BoundBox after boolean cuts can vary ~1% on curved axes
                    effective_tol = max(tolerance, od * 0.01)
            except (TypeError, ValueError):
                target_size = None
        elif all(k in params for k in ("length", "width", "thickness")):
            try:
                target_size = [
                    float(params["length"]),
                    float(params["width"]),
                    float(params["thickness"]),
                ]
            except (TypeError, ValueError):
                target_size = None

    if target_size is not None:
        if len(target_size) != 3:
            checks["expected_size_match"] = False
            errors.append(f"expected_size must contain 3 dimensions, got {target_size}.")
        elif manifest.bbox is None:
            checks["expected_size_match"] = False
            errors.append("Cannot check expected_size without a bounding box.")
        else:
            actual = manifest.bbox.size
            if axis_agnostic:
                diffs = [abs(a - e) for a, e in zip(sorted(actual), sorted(target_size))]
            else:
                diffs = [abs(a - e) for a, e in zip(actual, target_size)]
            matched = all(d <= effective_tol for d in diffs)
            checks["expected_size_match"] = matched
            if not matched:
                errors.append(
                    f"BoundingBox size {actual} does not match expected {target_size} "
                    f"within tolerance {effective_tol} (diffs={diffs})."
                )

    # Check exported file existence and non-zero byte size
    all_exist = bool(manifest.exported)
    all_nonempty = bool(manifest.exported)
    if not manifest.exported:
        errors.append("No exported artifacts were recorded in manifest.")
    else:
        for kind, path_str in manifest.exported.items():
            p = Path(path_str)
            if not p.exists() or not p.is_file():
                all_exist = False
                all_nonempty = False
                errors.append(f"Exported artifact '{kind}' does not exist at {path_str}.")
            elif p.stat().st_size <= 0:
                all_nonempty = False
                errors.append(f"Exported artifact '{kind}' is empty (0 bytes) at {path_str}.")
    checks["artifacts_exist"] = all_exist
    checks["artifacts_nonempty"] = all_nonempty

    if spec is not None and spec.exports:
        exported_keys = {k.lower().lstrip(".") for k in manifest.exported}
        missing = [fmt for fmt in spec.exports if fmt.lower().lstrip(".") not in exported_keys]
        checks["requested_exports_present"] = len(missing) == 0
        if missing:
            errors.append(f"Missing requested export formats: {missing}")

    if artifacts is not None:
        hashes_ok = bool(artifacts) and all(
            len(a.sha256) == 64 and a.size_bytes > 0 and Path(a.path).exists() for a in artifacts
        )
        checks["artifact_hashes_valid"] = hashes_ok
        if not hashes_ok:
            errors.append("One or more ArtifactRef entries lack valid SHA-256 hashes or non-zero files.")

    if manifest.stderr.strip() and status_ok:
        warnings.append("FreeCAD emitted stderr output despite succeeding.")

    if manifest.fallback_reason:
        warnings.append(
            f"Live LLM fallback ({manifest.llm_provider or 'unknown'}/"
            f"{manifest.llm_model or 'unknown'}): {manifest.fallback_reason}"
        )

    return VerificationReport(
        passed=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        checks=checks,
    )
