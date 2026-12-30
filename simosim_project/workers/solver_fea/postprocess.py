import json
from pathlib import Path
from typing import Dict, Any, List


def export_frd_temperature_json(frd_path: Path, out_json_path: Path) -> Dict[str, Any]:
    """
    Parse a CalculiX ASCII .frd file for node coordinates and steady-state
    temperatures (NDTEMP / NT), then write a lightweight field_result.json
    for React Three Fiber contour rendering.
    """
    nodes: Dict[int, List[float]] = {}
    temps: Dict[int, float] = {}

    section = None
    with open(frd_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith("    2C"):
                section = "nodes"
                continue
            if "NDTEMP" in line or "NT" in line and line.startswith(" -4"):
                section = "temp"
                continue
            if line.startswith(" -3"):
                section = None
                continue

            if section == "nodes" and line.startswith(" -1"):
                try:
                    nid = int(line[3:13].strip())
                    x = float(line[13:25].strip())
                    y = float(line[25:37].strip())
                    z = float(line[37:49].strip())
                    nodes[nid] = [x, y, z]
                except ValueError:
                    continue

            elif section == "temp" and line.startswith(" -1"):
                try:
                    nid = int(line[3:13].strip())
                    t_val = float(line[13:25].strip())
                    temps[nid] = t_val
                except ValueError:
                    continue

    if not nodes or not temps:
        raise ValueError(f"Could not extract nodes/temperatures from {frd_path}")

    common_ids = sorted(set(nodes.keys()) & set(temps.keys()))
    positions = [nodes[i] for i in common_ids]
    values = [temps[i] for i in common_ids]

    t_min = min(values)
    t_max = max(values)

    payload = {
        "field_name": "temperature_k",
        "unit": "K",
        "min": round(t_min, 4),
        "max": round(t_max, 4),
        "node_count": len(common_ids),
        "positions": positions,  # [[x, y, z], ...]
        "values": values,        # [T1, T2, ...]
    }

    out_json_path.write_text(json.dumps(payload), encoding="utf-8")
    return payload