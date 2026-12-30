"""Parametric CAD generator for heatsink CHT simulation geometry using CadQuery.

Generates four watertight STL meshes (in millimeters):
1. heatsink_solid.stl  - Baseplate + straight extruded aluminum fins
2. enclosure_fluid.stl - Rectangular internal air domain around the heatsink
3. fan_inlet.stl       - Circular inlet disk/patch at fan_offset_x_mm on inlet face (y = -enc_len/2)
4. outlet.stl          - Exhaust patch on the opposite face (y = +enc_len/2)

Coordinate convention:
- X: Lateral width across the fin array (centered at 0)
- Y: Streamwise / airflow direction (inlet at -enc_len/2, outlet at +enc_len/2)
- Z: Vertical height (baseplate bottom at z = 0, enclosure top at z = enc_height)
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Dict

import cadquery as cq
import trimesh

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import HeatsinkConfig

PATCH_THICKNESS_MM = 1.0
STL_LINEAR_TOLERANCE = 0.05
STL_ANGULAR_TOLERANCE = 0.1


@dataclass
class MeshStats:
    """Verification summary for an exported STL mesh."""

    name: str
    path: Path
    watertight: bool
    num_faces: int
    bounds_min_mm: tuple[float, float, float]
    bounds_max_mm: tuple[float, float, float]


@dataclass
class BuildResult:
    """Result returned by build_case."""

    out_dir: Path
    fin_count: int
    meshes: Dict[str, MeshStats]


def _build_heatsink_solid(cfg: HeatsinkConfig) -> cq.Workplane:
    """Build baseplate + straight extruded fins as a single manifold solid."""
    w = cfg.base_wid_mm
    half_w = w / 2.0
    t_b = cfg.base_thick_mm
    h_total = cfg.base_thick_mm + cfg.fin_height_mm
    t_f = cfg.fin_thickness_mm
    s = cfg.fin_spacing_mm
    n_fins = cfg.num_fins
    pitch = t_f + s

    array_width = n_fins * t_f + (n_fins - 1) * s
    x_start = -array_width / 2.0

    # Fin X-intervals from left to right
    fins = [(x_start + i * pitch, x_start + i * pitch + t_f) for i in range(n_fins)]

    # Build a clean counter-clockwise 2D profile in the XZ plane
    eps = 1e-9
    pts: list[tuple[float, float]] = [
        (-half_w, 0.0),
        (half_w, 0.0),
    ]

    # Rightmost fin edge
    rightmost_fin_x = fins[-1][1]
    if half_w - rightmost_fin_x > eps:
        pts.append((half_w, t_b))
        pts.append((rightmost_fin_x, t_b))

    # Trace fins from right to left
    for idx in range(n_fins - 1, -1, -1):
        x_left, x_right = fins[idx]
        pts.append((x_right, h_total))
        pts.append((x_left, h_total))
        if idx > 0:
            # Drop down to baseplate top for channel gap to next fin
            pts.append((x_left, t_b))
            pts.append((fins[idx - 1][1], t_b))
        else:
            # Leftmost fin edge
            if x_left - (-half_w) > eps:
                pts.append((x_left, t_b))
                pts.append((-half_w, t_b))

    return (
        cq.Workplane("XZ")
        .polyline(pts)
        .close()
        .extrude(cfg.base_len_mm / 2.0, both=True)
    )


def _build_enclosure_fluid(cfg: HeatsinkConfig) -> cq.Workplane:
    """Build the rectangular internal air box around the heatsink."""
    return cq.Workplane("XY").box(
        cfg.enc_wid_mm,
        cfg.enc_len_mm,
        cfg.enc_height_mm,
        centered=(True, True, False),
    )


def _build_fan_inlet(
    cfg: HeatsinkConfig, patch_thickness_mm: float = PATCH_THICKNESS_MM
) -> cq.Workplane:
    """Build a watertight circular inlet disk flush with the inlet face (y = -enc_len/2)."""
    fan_radius = cfg.fan_diameter_mm / 2.0
    z_center = cfg.enc_height_mm / 2.0

    # Workplane("XZ") normal points along -Y, so positive offset moves to y = -enc_len_mm / 2
    disk = (
        cq.Workplane("XZ")
        .workplane(offset=cfg.enc_len_mm / 2.0)
        .center(cfg.fan_offset_x_mm, z_center)
        .circle(fan_radius)
        .extrude(patch_thickness_mm)
    )

    # Clip the disk to the enclosure inlet face footprint so large fan offsets stay on-face
    inlet_mask = (
        cq.Workplane("XZ")
        .workplane(offset=cfg.enc_len_mm / 2.0)
        .center(0.0, z_center)
        .rect(cfg.enc_wid_mm, cfg.enc_height_mm)
        .extrude(patch_thickness_mm)
    )
    return disk.intersect(inlet_mask)


def _build_outlet(
    cfg: HeatsinkConfig, patch_thickness_mm: float = PATCH_THICKNESS_MM
) -> cq.Workplane:
    """Build a watertight exhaust patch flush with the opposite face (y = +enc_len/2)."""
    z_center = cfg.enc_height_mm / 2.0
    # Negative offset moves along +Y to y = +enc_len_mm / 2; negative extrude extends to +enc_len/2 + t
    return (
        cq.Workplane("XZ")
        .workplane(offset=-cfg.enc_len_mm / 2.0)
        .center(0.0, z_center)
        .rect(cfg.enc_wid_mm, cfg.enc_height_mm)
        .extrude(-patch_thickness_mm)
    )


def _export_and_verify(shape: cq.Workplane, stl_path: Path) -> MeshStats:
    """Export a CadQuery shape to STL and verify watertightness using trimesh."""
    cq.exporters.export(
        shape,
        str(stl_path),
        exportType="STL",
        tolerance=STL_LINEAR_TOLERANCE,
        angularTolerance=STL_ANGULAR_TOLERANCE,
    )

    mesh = trimesh.load_mesh(str(stl_path), force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise RuntimeError(f"Exported STL {stl_path} is empty or invalid.")

    watertight = bool(mesh.is_watertight)
    bounds = mesh.bounds
    stats = MeshStats(
        name=stl_path.name,
        path=stl_path,
        watertight=watertight,
        num_faces=int(len(mesh.faces)),
        bounds_min_mm=tuple(float(v) for v in bounds[0]),
        bounds_max_mm=tuple(float(v) for v in bounds[1]),
    )
    if not watertight:
        raise RuntimeError(f"Mesh {stl_path.name} failed watertightness check!")

    return stats


def build_case(
    config: HeatsinkConfig,
    out_dir: str | Path,
    *,
    verbose: bool = True,
) -> BuildResult:
    """Generate and verify all four STL geometries for a HeatsinkConfig."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    parts = {
        "heatsink_solid.stl": _build_heatsink_solid(config),
        "enclosure_fluid.stl": _build_enclosure_fluid(config),
        "fan_inlet.stl": _build_fan_inlet(config),
        "outlet.stl": _build_outlet(config),
    }

    mesh_stats: Dict[str, MeshStats] = {}
    for filename, shape in parts.items():
        mesh_stats[filename] = _export_and_verify(shape, out_path / filename)

    result = BuildResult(
        out_dir=out_path,
        fin_count=config.num_fins,
        meshes=mesh_stats,
    )

    if verbose:
        print(f"CAD backend : CadQuery {cq.__version__} (verified with trimesh {trimesh.__version__})")
        print(f"Output dir  : {out_path.resolve()}")
        print(f"Fin count   : {result.fin_count}")
        for filename, stats in result.meshes.items():
            bmin = stats.bounds_min_mm
            bmax = stats.bounds_max_mm
            print(
                f"  - {filename:20s} | watertight={stats.watertight} | "
                f"faces={stats.num_faces:5d} | "
                f"bbox_mm=[({bmin[0]:.2f}, {bmin[1]:.2f}, {bmin[2]:.2f}) -> "
                f"({bmax[0]:.2f}, {bmax[1]:.2f}, {bmax[2]:.2f})]"
            )

    return result


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build watertight heatsink + enclosure + fan/outlet STL geometries."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("cfd/runs/test_geom"),
        help="Output directory for generated STL files (default: cfd/runs/test_geom).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional path to a JSON file matching HeatsinkConfig fields.",
    )
    parser.add_argument("--fin-height", type=float, default=None, help="Fin height in mm.")
    parser.add_argument("--fin-spacing", type=float, default=None, help="Fin spacing in mm.")
    parser.add_argument("--fin-thickness", type=float, default=None, help="Fin thickness in mm.")
    parser.add_argument("--fan-offset-x", type=float, default=None, help="Fan X-offset in mm.")
    parser.add_argument("--inlet-velocity", type=float, default=None, help="Inlet velocity in m/s.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)

    data: dict = {}
    if args.config is not None:
        data = json.loads(args.config.read_text(encoding="utf-8"))

    overrides = {
        "fin_height_mm": args.fin_height,
        "fin_spacing_mm": args.fin_spacing,
        "fin_thickness_mm": args.fin_thickness,
        "fan_offset_x_mm": args.fan_offset_x,
        "inlet_velocity_ms": args.inlet_velocity,
    }
    for key, val in overrides.items():
        if val is not None:
            data[key] = val

    cfg = HeatsinkConfig(**data)
    build_case(cfg, args.out, verbose=True)


if __name__ == "__main__":
    main()
