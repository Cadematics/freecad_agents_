"""Unified FreeCAD job executor (MCP primary + Flatpak headless fallback)."""

from __future__ import annotations

import ast
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from backend.core.config import settings
from backend.core.schemas import ArtifactRef, BoundingBox, PartSpec, RunManifest
from backend.mcp_bridge.client import FreeCADMCPClient
from backend.mcp_bridge.headless_fallback import prepare_job_workspace, run_headless_job

BLOCKED_MODULES = frozenset(
    {
        "subprocess",
        "socket",
        "ctypes",
        "multiprocessing",
        "pty",
        "fcntl",
        "signal",
        "http",
        "urllib",
        "requests",
        "httpx",
        "ftplib",
        "smtplib",
        "telnetlib",
        "webbrowser",
    }
)

BLOCKED_BUILTINS = frozenset({"eval", "exec", "compile", "__import__"})

BLOCKED_ATTR_CALLS = frozenset(
    {
        ("shutil", "rmtree"),
        ("os", "system"),
        ("os", "popen"),
        ("os", "remove"),
        ("os", "unlink"),
        ("os", "rmdir"),
        ("os", "removedirs"),
        ("os", "fork"),
        ("os", "kill"),
        ("os", "execl"),
        ("os", "execle"),
        ("os", "execlp"),
        ("os", "execv"),
        ("os", "execve"),
        ("os", "execvp"),
        ("os", "spawnl"),
        ("os", "spawnv"),
    }
)


def validate_script_safety(script_code: str) -> list[str]:
    """Static AST guard blocking destructive OS calls and forbidden imports in CAD scripts."""
    try:
        tree = ast.parse(script_code)
    except SyntaxError:
        # Let execution/verifier surface syntax errors normally
        return []

    violations: list[str] = []
    aliases: dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                local_name = alias.asname or root_mod
                aliases[local_name] = root_mod
                if root_mod in BLOCKED_MODULES:
                    violations.append(f"Blocked import of module '{alias.name}'.")
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".", 1)[0]
            if root_mod in BLOCKED_MODULES:
                violations.append(f"Blocked import from module '{node.module}'.")
            for alias in node.names:
                local_name = alias.asname or alias.name
                if (root_mod, alias.name) in BLOCKED_ATTR_CALLS:
                    violations.append(f"Blocked import of dangerous callable '{root_mod}.{alias.name}'.")
                aliases[local_name] = f"{root_mod}.{alias.name}" if root_mod else alias.name
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
                if fn_name in BLOCKED_BUILTINS:
                    violations.append(f"Blocked call to builtin '{fn_name}()'.")
                resolved = aliases.get(fn_name, "")
                if resolved and "." in resolved:
                    mod, attr = resolved.split(".", 1)
                    if (mod, attr) in BLOCKED_ATTR_CALLS:
                        violations.append(f"Blocked call to '{mod}.{attr}()'.")
            elif isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr in ("rmtree", "unlink", "rmdir") and isinstance(node.func.value, ast.Name):
                    owner = aliases.get(node.func.value.id, node.func.value.id)
                    if (owner, attr) in BLOCKED_ATTR_CALLS or attr == "rmtree":
                        violations.append(f"Blocked destructive filesystem call '{owner}.{attr}()'.")
                elif isinstance(node.func.value, ast.Name):
                    owner = aliases.get(node.func.value.id, node.func.value.id)
                    if (owner, attr) in BLOCKED_ATTR_CALLS:
                        violations.append(f"Blocked OS execution call '{owner}.{attr}()'.")

    return list(dict.fromkeys(violations))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _convert_stl_to_glb(stl_path: Path, glb_path: Path) -> tuple[bool, str]:
    try:
        import trimesh

        mesh = trimesh.load(str(stl_path))
        glb_path.parent.mkdir(parents=True, exist_ok=True)
        mesh.export(str(glb_path))
        return True, ""
    except Exception as exc:
        return False, f"STL->GLB conversion failed: {exc}"


def _build_artifact_refs(run_id: str, exported: dict[str, str]) -> list[ArtifactRef]:
    refs: list[ArtifactRef] = []
    for kind, path_str in sorted(exported.items()):
        p = Path(path_str)
        if p.exists() and p.is_file():
            refs.append(
                ArtifactRef(
                    kind=kind,
                    path=str(p.resolve()),
                    run_id=run_id,
                    sha256=_sha256_file(p),
                    size_bytes=p.stat().st_size,
                )
            )
    return refs


def _run_via_mcp(
    client: FreeCADMCPClient,
    run_id: str,
    run_dir: Path,
    spec: PartSpec,
    script_code: str,
    artifact_stem: str = "model",
) -> RunManifest:
    paths = prepare_job_workspace(
        run_id=run_id,
        run_dir=run_dir,
        spec=spec,
        script_code=script_code,
        artifact_stem=artifact_stem,
    )

    bootstrap_code = paths["bootstrap_path"].read_text(encoding="utf-8")
    exec_res = client.execute_python(bootstrap_code)

    worker_data: dict = {}
    if paths["result_path"].exists():
        try:
            worker_data = json.loads(paths["result_path"].read_text(encoding="utf-8"))
        except Exception as exc:
            worker_data = {"status": "error", "stderr": f"Failed to parse worker_result.json: {exc}"}

    worker_stderr = str(worker_data.get("stderr", "") or "")
    rpc_stderr = str(exec_res.get("stderr", "") or exec_res.get("error", "") or "")
    combined_stderr = "\n".join(part for part in (worker_stderr, rpc_stderr) if part.strip())

    timed_out = "timeout" in rpc_stderr.lower()
    bbox_raw = worker_data.get("bbox")
    bbox = BoundingBox.model_validate(bbox_raw) if isinstance(bbox_raw, dict) else None

    if timed_out:
        status = "timeout"
        returncode = -1
    elif exec_res["ok"] and worker_data.get("status") == "ok":
        status = "ok"
        returncode = 0
    else:
        status = "error"
        returncode = 1

    return RunManifest(
        run_id=run_id,
        run_dir=str(paths["run_dir"]),
        status=status,
        backend="mcp",
        bbox=bbox,
        exported=dict(worker_data.get("exported", {})),
        metrics=dict(worker_data.get("metrics", {})),
        stderr=combined_stderr,
        returncode=returncode,
        timed_out=timed_out,
    )


def run_freecad_job(
    spec: PartSpec,
    script_code: str,
    prefer_mcp: bool = True,
    runs_root: Path | None = None,
    timeout_s: int | None = None,
    run_id: str | None = None,
    mcp_client: FreeCADMCPClient | None = None,
) -> tuple[RunManifest, list[ArtifactRef]]:
    """Execute a FreeCAD script with MCP primary transport and headless Flatpak fallback."""
    root = Path(runs_root) if runs_root is not None else settings.RUNS_ROOT
    root.mkdir(parents=True, exist_ok=True)

    resolved_run_id = run_id or f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}"
    run_dir = (root / resolved_run_id).resolve()
    timeout = int(timeout_s if timeout_s is not None else settings.FREECAD_MCP_TIMEOUT_S)

    safety_violations = validate_script_safety(script_code)
    if safety_violations:
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest = RunManifest(
            run_id=resolved_run_id,
            run_dir=str(run_dir),
            status="error",
            backend="mcp" if prefer_mcp else "flatpak_headless",
            bbox=None,
            exported={},
            metrics={"safety_blocked": True},
            stderr="Security AST guard blocked script execution:\n- " + "\n- ".join(safety_violations),
            returncode=1,
            timed_out=False,
        )
        (run_dir / "manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        return manifest, []

    use_mcp = False
    client = mcp_client
    if prefer_mcp:
        if client is None:
            client = FreeCADMCPClient(
                host=settings.FREECAD_MCP_HOST,
                port=settings.FREECAD_MCP_PORT,
                timeout=timeout,
            )
        ping_res = client.ping()
        use_mcp = bool(ping_res.get("ok"))

    if use_mcp and client is not None:
        manifest = _run_via_mcp(
            client=client,
            run_id=resolved_run_id,
            run_dir=run_dir,
            spec=spec,
            script_code=script_code,
        )
    else:
        manifest = run_headless_job(
            run_id=resolved_run_id,
            run_dir=run_dir,
            spec=spec,
            script_code=script_code,
            timeout_s=timeout,
        )

    # Convert STL -> GLB on host when GLB is requested and STL was exported.
    requested_formats = [str(fmt).lower().lstrip(".") for fmt in spec.exports]
    if manifest.status == "ok" and "glb" in requested_formats and "glb" not in manifest.exported:
        stl_path_str = manifest.exported.get("stl")
        if stl_path_str and Path(stl_path_str).exists():
            glb_path = Path(stl_path_str).with_suffix(".glb")
            ok_glb, glb_err = _convert_stl_to_glb(Path(stl_path_str), glb_path)
            if ok_glb:
                exported = dict(manifest.exported)
                exported["glb"] = str(glb_path.resolve())
                manifest.exported = exported
            elif glb_err:
                manifest.stderr = "\n".join(p for p in (manifest.stderr, glb_err) if p).strip()

    artifacts = _build_artifact_refs(resolved_run_id, manifest.exported)

    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    return manifest, artifacts
