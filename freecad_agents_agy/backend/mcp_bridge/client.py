"""FreeCAD live XML-RPC MCP client wrapper (default 127.0.0.1:9875)."""

from __future__ import annotations

import ast
import http.client
import json
import re
import time
import xmlrpc.client
from pathlib import Path
from typing import Any


class _TimeoutTransport(xmlrpc.client.Transport):
    """XML-RPC transport enforcing an explicit socket timeout."""

    def __init__(self, timeout: float = 60.0) -> None:
        super().__init__()
        self._timeout = float(timeout)

    def make_connection(self, host: str | tuple[str, dict[str, str]]) -> http.client.HTTPConnection:
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn


class FreeCADMCPClient:
    """Client for the FreeCAD MCP XML-RPC bridge running inside FreeCAD."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 9875,
        timeout: float = 60.0,
        retries: int = 2,
        retry_backoff_s: float = 0.25,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.retry_backoff_s = float(retry_backoff_s)
        self.url = f"http://{self.host}:{self.port}"

    def _make_proxy(self) -> xmlrpc.client.ServerProxy:
        transport = _TimeoutTransport(timeout=self.timeout)
        return xmlrpc.client.ServerProxy(self.url, transport=transport, allow_none=True)

    def _call_rpc(self, method_name: str, *args: Any) -> dict[str, Any]:
        last_error = ""
        for attempt in range(self.retries + 1):
            try:
                proxy = self._make_proxy()
                method = getattr(proxy, method_name)
                result = method(*args)
                return {"ok": True, "result": result, "error": ""}
            except TimeoutError as exc:
                last_error = f"RPC timeout after {self.timeout}s calling {method_name}: {exc}"
                break
            except (ConnectionRefusedError, OSError, http.client.HTTPException, xmlrpc.client.ProtocolError) as exc:
                last_error = f"RPC connection error calling {method_name}: {exc}"
                if attempt < self.retries:
                    time.sleep(self.retry_backoff_s * (attempt + 1))
                    continue
                break
            except xmlrpc.client.Fault as exc:
                return {"ok": False, "result": None, "error": f"XML-RPC Fault {exc.faultCode}: {exc.faultString}"}
            except Exception as exc:  # pragma: no cover - defensive
                return {"ok": False, "result": None, "error": f"Unexpected RPC error: {exc}"}
        return {"ok": False, "result": None, "error": last_error}

    @staticmethod
    def _extract_output(message: str) -> str:
        """Extract the Output section from FreeCAD MCP execute_code message."""
        if not message:
            return ""
        marker = "Output:"
        if marker in message:
            return message.split(marker, 1)[1].strip()
        return message.strip()

    def ping(self) -> dict[str, Any]:
        """Verify MCP reachability and return FreeCAD version + RPC status."""
        ping_res = self._call_rpc("ping")
        if not ping_res["ok"] or not ping_res["result"]:
            return {
                "ok": False,
                "version": "",
                "raw_version": [],
                "rpc_status": {},
                "error": ping_res.get("error") or "Ping returned falsy result.",
            }

        status_res = self._call_rpc("get_rpc_status")
        rpc_status = status_res["result"] if status_res["ok"] and isinstance(status_res["result"], dict) else {}

        ver_exec = self.execute_python("import FreeCAD, json\nprint(json.dumps(list(FreeCAD.Version())))")
        raw_version: list[str] = []
        version_str = ""
        if ver_exec["ok"]:
            out = ver_exec["stdout"].strip()
            try:
                raw_version = json.loads(out.splitlines()[-1])
            except Exception:
                try:
                    raw_version = list(ast.literal_eval(out.splitlines()[-1]))
                except Exception:
                    raw_version = [out] if out else []
            if len(raw_version) >= 3:
                version_str = ".".join(str(x) for x in raw_version[:3])
            elif raw_version:
                version_str = str(raw_version[0])

        return {
            "ok": True,
            "version": version_str,
            "raw_version": raw_version,
            "rpc_status": rpc_status,
            "error": "",
        }

    def execute_python(self, code: str) -> dict[str, Any]:
        """Execute Python code inside the live FreeCAD instance."""
        rpc_res = self._call_rpc("execute_code", code)
        if not rpc_res["ok"]:
            return {
                "ok": False,
                "stdout": "",
                "stderr": rpc_res["error"],
                "error": rpc_res["error"],
                "raw": None,
            }

        payload = rpc_res["result"]
        if isinstance(payload, dict):
            success = bool(payload.get("success", False))
            message = str(payload.get("message", ""))
            error = str(payload.get("error", ""))
            stdout = self._extract_output(message) if success else ""
            stderr = error if not success else ""
            return {
                "ok": success,
                "stdout": stdout,
                "stderr": stderr,
                "error": error,
                "raw": payload,
            }

        return {
            "ok": True,
            "stdout": str(payload or ""),
            "stderr": "",
            "error": "",
            "raw": payload,
        }

    def get_document_info(self, doc_name: str | None = None) -> dict[str, Any]:
        """Return metadata about open documents or a specific document."""
        code = f"""
import FreeCAD, json
target = {doc_name!r}
docs = []
for name, doc in FreeCAD.listDocuments().items():
    if target and name != target:
        continue
    objs = []
    for obj in doc.Objects:
        entry = {{"name": obj.Name, "label": obj.Label, "type": obj.TypeId}}
        if hasattr(obj, "Shape") and obj.Shape and not obj.Shape.isNull():
            bb = obj.Shape.BoundBox
            entry["bbox"] = {{
                "min": [float(bb.XMin), float(bb.YMin), float(bb.ZMin)],
                "max": [float(bb.XMax), float(bb.YMax), float(bb.ZMax)],
                "size": [float(bb.XLength), float(bb.YLength), float(bb.ZLength)],
            }}
        objs.append(entry)
    docs.append({{"name": name, "label": doc.Label, "file_name": doc.FileName, "objects": objs}})
active = FreeCAD.ActiveDocument.Name if FreeCAD.ActiveDocument else None
print(json.dumps({{"active_document": active, "documents": docs}}))
"""
        res = self.execute_python(code)
        if not res["ok"]:
            return {"ok": False, "active_document": None, "documents": [], "error": res["error"]}
        try:
            data = json.loads(res["stdout"].splitlines()[-1])
            return {"ok": True, **data, "error": ""}
        except Exception as exc:
            return {"ok": False, "active_document": None, "documents": [], "error": f"Failed to parse doc info: {exc}"}

    def create_document(self, name: str) -> dict[str, Any]:
        """Create (or replace) a FreeCAD document by name."""
        safe_name = re.sub(r"[^A-Za-z0-9_]", "_", name) or "Document"
        code = f"""
import FreeCAD, json
name = {safe_name!r}
if name in FreeCAD.listDocuments():
    FreeCAD.closeDocument(name)
doc = FreeCAD.newDocument(name)
FreeCAD.setActiveDocument(doc.Name)
print(json.dumps({{"name": doc.Name, "label": doc.Label}}))
"""
        res = self.execute_python(code)
        if not res["ok"]:
            return {"ok": False, "name": "", "error": res["error"]}
        try:
            data = json.loads(res["stdout"].splitlines()[-1])
            return {"ok": True, **data, "error": ""}
        except Exception as exc:
            return {"ok": False, "name": safe_name, "error": f"Failed to parse create_document result: {exc}"}

    def save_document(self, path: Path | str, doc_name: str | None = None) -> dict[str, Any]:
        """Save the active or named FreeCAD document to an `.FCStd` file."""
        out_path = Path(path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        code = f"""
import FreeCAD, json
target = {doc_name!r}
doc = FreeCAD.getDocument(target) if target else FreeCAD.ActiveDocument
if doc is None:
    raise RuntimeError("No FreeCAD document available to save.")
doc.recompute()
doc.saveAs({str(out_path)!r})
print(json.dumps({{"path": {str(out_path)!r}, "doc_name": doc.Name}}))
"""
        res = self.execute_python(code)
        if not res["ok"]:
            return {"ok": False, "path": str(out_path), "error": res["error"]}
        return {"ok": True, "path": str(out_path), "error": ""}

    def export_shape(
        self,
        object_names: list[str] | None,
        format: str,
        out_path: Path | str,
        doc_name: str | None = None,
    ) -> dict[str, Any]:
        """Export one or more named shapes from FreeCAD to STEP, STL, FCStd, IGES, OBJ, or GLB."""
        fmt = format.lower().lstrip(".")
        target_path = Path(out_path).resolve()
        target_path.parent.mkdir(parents=True, exist_ok=True)

        if fmt == "fcstd":
            return self.save_document(target_path, doc_name=doc_name)

        if fmt == "glb":
            stl_tmp = target_path.with_suffix(".stl")
            stl_res = self.export_shape(object_names, "stl", stl_tmp, doc_name=doc_name)
            if not stl_res["ok"]:
                return {"ok": False, "path": str(target_path), "error": stl_res["error"]}
            try:
                import trimesh

                mesh = trimesh.load(str(stl_tmp))
                mesh.export(str(target_path))
                return {"ok": True, "path": str(target_path), "error": ""}
            except Exception as exc:
                return {"ok": False, "path": str(target_path), "error": f"STL->GLB conversion failed: {exc}"}

        code = f"""
import FreeCAD, Part, Mesh, json
target_doc = {doc_name!r}
doc = FreeCAD.getDocument(target_doc) if target_doc else FreeCAD.ActiveDocument
if doc is None:
    raise RuntimeError("No active FreeCAD document to export.")
names = {object_names!r}
if names:
    objs = [doc.getObject(n) for n in names if doc.getObject(n) is not None]
else:
    objs = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()]
if not objs:
    raise RuntimeError("No exportable shape objects found in document.")
fmt = {fmt!r}
out_file = {str(target_path)!r}
if fmt in ("step", "stp", "iges", "igs", "brep"):
    Part.export(objs, out_file)
elif fmt in ("stl", "obj", "ply"):
    Mesh.export(objs, out_file)
else:
    Part.export(objs, out_file)
print(json.dumps({{"exported": out_file, "count": len(objs)}}))
"""
        res = self.execute_python(code)
        if not res["ok"]:
            return {"ok": False, "path": str(target_path), "error": res["error"]}
        return {"ok": True, "path": str(target_path), "error": ""}
