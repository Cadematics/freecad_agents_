import json
import math
import re
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple


# Map UI face_id (1-6) to OpenFOAM blockMesh hex vertex quads and inward unit normals
FACE_DEFS = {
    1: {"quad": "(0 4 7 3)", "inward_normal": (1.0, 0.0, 0.0)},   # -X
    2: {"quad": "(1 2 6 5)", "inward_normal": (-1.0, 0.0, 0.0)},  # +X
    3: {"quad": "(0 1 5 4)", "inward_normal": (0.0, 1.0, 0.0)},   # -Y
    4: {"quad": "(3 7 6 2)", "inward_normal": (0.0, -1.0, 0.0)},  # +Y
    5: {"quad": "(0 3 2 1)", "inward_normal": (0.0, 0.0, 1.0)},   # -Z
    6: {"quad": "(4 5 6 7)", "inward_normal": (0.0, 0.0, -1.0)},  # +Z
}

MAX_ALL_EDGES = 60000


def _pick_location_in_mesh(
    lx: float,
    ly: float,
    lz: float,
    cx: float,
    cy: float,
    cz: float,
    radius: float,
) -> Tuple[float, float, float]:
    """
    Pick a point strictly inside the background blockMesh domain and guaranteed
    outside the sphere, even if the sphere is positioned close to the inlet or a wall.
    Asymmetric inset ratios ensure the point avoids landing on cell faces/edges.
    """
    candidates: List[Tuple[float, float, float]] = []

    # 1. All 8 interior corners (asymmetric insets avoid landing on blockMesh planes)
    for fx in (0.053, 0.947):
        for fy in (0.073, 0.927):
            for fz in (0.079, 0.921):
                candidates.append((fx * lx, fy * ly, fz * lz))

    # 2. Midpoints between domain walls and the sphere surface along X, Y, Z
    if cx - radius > 1e-6:
        candidates.append((0.5 * (cx - radius), 0.517 * ly, 0.523 * lz))
    if lx - (cx + radius) > 1e-6:
        candidates.append((cx + radius + 0.5 * (lx - (cx + radius)), 0.517 * ly, 0.523 * lz))
    if cy - radius > 1e-6:
        candidates.append((0.513 * lx, 0.5 * (cy - radius), 0.523 * lz))
    if ly - (cy + radius) > 1e-6:
        candidates.append((0.513 * lx, cy + radius + 0.5 * (ly - (cy + radius)), 0.523 * lz))
    if cz - radius > 1e-6:
        candidates.append((0.513 * lx, 0.517 * ly, 0.5 * (cz - radius)))
    if lz - (cz + radius) > 1e-6:
        candidates.append((0.513 * lx, 0.517 * ly, cz + radius + 0.5 * (lz - (cz + radius))))

    margin_x = lx * 0.01
    margin_y = ly * 0.01
    margin_z = lz * 0.01

    best_pt: Tuple[float, float, float] | None = None
    best_clearance = -float("inf")

    for px, py, pz in candidates:
        if not (
            margin_x < px < lx - margin_x
            and margin_y < py < ly - margin_y
            and margin_z < pz < lz - margin_z
        ):
            continue
        dist = math.sqrt((px - cx) ** 2 + (py - cy) ** 2 + (pz - cz) ** 2)
        clearance = dist - radius
        if clearance > best_clearance:
            best_clearance = clearance
            best_pt = (px, py, pz)

    min_required = max(radius * 0.05, 1e-5)
    if best_pt is None or best_clearance <= min_required:
        raise ValueError(
            f"Cannot place locationInMesh outside sphere center=({cx}, {cy}, {cz}), "
            f"r={radius} inside domain ({lx}, {ly}, {lz}). Reduce sphere radius."
        )

    return (round(best_pt[0], 6), round(best_pt[1], 6), round(best_pt[2], 6))


def _write_openfoam_case(
    case_dir: Path,
    u_in: float,
    p_out: float,
    inlet_face_id: int,
    outlet_face_id: int,
    lx: float,
    ly: float,
    lz: float,
    nx: int,
    ny: int,
    nz: int,
    cx: float,
    cy: float,
    cz: float,
    radius: float,
    loc_in_mesh: Tuple[float, float, float],
    refinement_level_min: int = 1,
    refinement_level_max: int = 2,
    n_cells_between_levels: int = 2,
) -> None:
    """Write a laminar steady-state OpenFOAM wind tunnel + sphere case (snappyHexMesh + simpleFoam)."""
    for sub in ("0", "constant", "system"):
        (case_dir / sub).mkdir(parents=True, exist_ok=True)

    if inlet_face_id not in FACE_DEFS:
        inlet_face_id = 1
    if outlet_face_id not in FACE_DEFS or outlet_face_id == inlet_face_id:
        outlet_face_id = 2 if inlet_face_id != 2 else 1

    inlet_quad = FACE_DEFS[inlet_face_id]["quad"]
    outlet_quad = FACE_DEFS[outlet_face_id]["quad"]
    wall_quads = "\n            ".join(
        FACE_DEFS[fid]["quad"]
        for fid in FACE_DEFS
        if fid not in (inlet_face_id, outlet_face_id)
    )

    nx_dir, ny_dir, nz_dir = FACE_DEFS[inlet_face_id]["inward_normal"]
    ux_in = round(nx_dir * u_in, 6)
    uy_in = round(ny_dir * u_in, 6)
    uz_in = round(nz_dir * u_in, 6)

    loc_x, loc_y, loc_z = loc_in_mesh

    # system/blockMeshDict
    (case_dir / "system" / "blockMeshDict").write_text(f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}}

scale   1;

vertices
(
    (0 0 0)
    ({lx} 0 0)
    ({lx} {ly} 0)
    (0 {ly} 0)
    (0 0 {lz})
    ({lx} 0 {lz})
    ({lx} {ly} {lz})
    (0 {ly} {lz})
);

blocks
(
    hex (0 1 2 3 4 5 6 7) ({nx} {ny} {nz}) simpleGrading (1 1 1)
);

edges
(
);

boundary
(
    inlet
    {{
        type patch;
        faces
        (
            {inlet_quad}
        );
    }}
    outlet
    {{
        type patch;
        faces
        (
            {outlet_quad}
        );
    }}
    walls
    {{
        type wall;
        faces
        (
            {wall_quads}
        );
    }}
);

mergePatchPairs
(
);
""")

    # system/snappyHexMeshDict (built-in searchableSphere, no STL required)
    # resolveFeatureAngle=8 ensures smooth sphere curvature triggers refinement up to refinement_level_max
    (case_dir / "system" / "snappyHexMeshDict").write_text(f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      snappyHexMeshDict;
}}

castellatedMesh true;
snap            true;
addLayers       false;

geometry
{{
    sphere
    {{
        type searchableSphere;
        centre ({cx} {cy} {cz});
        radius {radius};
    }}
}};

castellatedMeshControls
{{
    maxLocalCells       250000;
    maxGlobalCells      1000000;
    minRefinementCells  0;
    maxLoadUnbalance    0.10;
    nCellsBetweenLevels {n_cells_between_levels};

    features
    (
    );

    refinementSurfaces
    {{
        sphere
        {{
            level ({refinement_level_min} {refinement_level_max});
            patchInfo
            {{
                type wall;
            }}
        }}
    }}

    resolveFeatureAngle 8;

    refinementRegions
    {{
    }}

    locationInMesh ({loc_x} {loc_y} {loc_z});

    allowFreeStandingZoneFaces true;
}}

snapControls
{{
    nSmoothPatch        3;
    tolerance           2.0;
    nSolveIter          30;
    nRelaxIter          5;
    nFeatureSnapIter    0;
    implicitFeatureSnap false;
    explicitFeatureSnap false;
    multiRegionFeatureSnap false;
}}

addLayersControls
{{
    relativeSizes       true;
    layers
    {{
    }}
    expansionRatio      1.2;
    finalLayerThickness 0.3;
    minThickness        0.1;
    nGrow               0;
    featureAngle        60;
    slipFeatureAngle    30;
    nRelaxIter          3;
    nSmoothSurfaceNormals 1;
    nSmoothNormals      3;
    nSmoothThickness    10;
    maxFaceThicknessRatio 0.5;
    maxThicknessToMedialRatio 0.3;
    minMedialAxisAngle  90;
    nBufferCellsNoExtrude 0;
    nLayerIter          50;
}}

meshQualityControls
{{
    maxNonOrtho         65;
    maxBoundarySkewness 20;
    maxInternalSkewness 4;
    maxConcave          80;
    minVol              1e-16;
    minTetQuality       1e-15;
    minArea             -1;
    minTwist            0.02;
    minDeterminant      0.001;
    minFaceWeight       0.02;
    minVolRatio         0.01;
    minTriangleTwist    -1;

    nSmoothScale        4;
    errorReduction      0.75;
}}

writeFlags
(
    scalarLevels
    layerSets
    layerFields
);

mergeTolerance 1e-6;
""")

    # system/controlDict
    (case_dir / "system" / "controlDict").write_text("""FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      controlDict;
}

application     simpleFoam;
startFrom       latestTime;
startTime       0;
stopAt          endTime;
endTime         600;
deltaT          1;
writeControl    timeStep;
writeInterval   600;
purgeWrite      1;
writeFormat     ascii;
writePrecision  6;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;
""")

    # system/fvSchemes (limited non-orthogonal correction for snapped curved cells)
    (case_dir / "system" / "fvSchemes").write_text("""FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      fvSchemes;
}

ddtSchemes
{
    default         steadyState;
}
gradSchemes
{
    default         Gauss linear;
    grad(U)         cellLimited Gauss linear 1;
}
divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes
{
    default         Gauss linear limited corrected 0.5;
}
interpolationSchemes
{
    default         linear;
}
snGradSchemes
{
    default         limited 0.5;
}
""")

    # system/fvSolution
    (case_dir / "system" / "fvSolution").write_text("""FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      fvSolution;
}

solvers
{
    p
    {
        solver          GAMG;
        tolerance       1e-6;
        relTol          0.1;
        smoother        GaussSeidel;
    }
    U
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-6;
        relTol          0.1;
    }
}

SIMPLE
{
    nNonOrthogonalCorrectors 1;
    consistent      yes;
    residualControl
    {
        p               1e-4;
        U               1e-4;
    }
}

relaxationFactors
{
    fields
    {
        p               0.3;
    }
    equations
    {
        U               0.7;
    }
}
""")

    # constant/transportProperties (air at ~20 C)
    (case_dir / "constant" / "transportProperties").write_text("""FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant";
    object      transportProperties;
}

transportModel  Newtonian;
nu              [0 2 -1 0 0 0 0] 1.5e-05;
""")

    # constant/turbulenceProperties
    (case_dir / "constant" / "turbulenceProperties").write_text("""FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant";
    object      turbulenceProperties;
}

simulationType  laminar;
""")

    # 0/U (includes snapped sphere wall patch)
    (case_dir / "0" / "U").write_text(f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volVectorField;
    location    "0";
    object      U;
}}

dimensions      [0 1 -1 0 0 0 0];
internalField   uniform ({ux_in} {uy_in} {uz_in});

boundaryField
{{
    inlet
    {{
        type            fixedValue;
        value           uniform ({ux_in} {uy_in} {uz_in});
    }}
    outlet
    {{
        type            inletOutlet;
        inletValue      uniform (0 0 0);
        value           uniform ({ux_in} {uy_in} {uz_in});
    }}
    walls
    {{
        type            noSlip;
    }}
    sphere
    {{
        type            noSlip;
    }}
}}
""")

    # 0/p (includes snapped sphere wall patch)
    (case_dir / "0" / "p").write_text(f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volScalarField;
    location    "0";
    object      p;
}}

dimensions      [0 2 -2 0 0 0 0];
internalField   uniform {p_out};

boundaryField
{{
    inlet
    {{
        type            zeroGradient;
    }}
    outlet
    {{
        type            fixedValue;
        value           uniform {p_out};
    }}
    walls
    {{
        type            zeroGradient;
    }}
    sphere
    {{
        type            zeroGradient;
    }}
}}
""")


# ---------------------------------------------------------------------------
# OpenFOAM ASCII polyMesh & field parsers
# ---------------------------------------------------------------------------

def _strip_foam_header(text: str) -> str:
    """Remove C/C++ comments and the leading FoamFile { ... } header block."""
    # Remove /* ... */ block comments and // line comments
    cleaned = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"//[^\n]*", "", cleaned)
    ff_idx = cleaned.find("FoamFile")
    if ff_idx != -1:
        brace_open = cleaned.find("{", ff_idx)
        if brace_open != -1:
            depth = 0
            for i in range(brace_open, len(cleaned)):
                ch = cleaned[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return cleaned[i + 1 :]
    return cleaned


def _extract_outer_list_body(body_after_header: str) -> str:
    """Extract content between the outermost '(' and ')' of an OpenFOAM List."""
    start = body_after_header.find("(")
    end = body_after_header.rfind(")")
    if start == -1 or end == -1 or end <= start:
        return ""
    return body_after_header[start + 1 : end]


def _parse_polymesh_points(path: Path) -> List[Tuple[float, float, float]]:
    """Parse ASCII constant/polyMesh/points into a list of (x, y, z) tuples (meters)."""
    body = _extract_outer_list_body(_strip_foam_header(path.read_text(encoding="utf-8", errors="ignore")))
    points: List[Tuple[float, float, float]] = []
    for m in re.finditer(r"\(\s*([0-9eE.+\-]+)\s+([0-9eE.+\-]+)\s+([0-9eE.+\-]+)\s*\)", body):
        points.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))
    return points


def _parse_polymesh_faces(path: Path) -> List[Tuple[int, ...]]:
    """Parse ASCII constant/polyMesh/faces into a list of vertex-index tuples."""
    body = _extract_outer_list_body(_strip_foam_header(path.read_text(encoding="utf-8", errors="ignore")))
    faces: List[Tuple[int, ...]] = []
    for m in re.finditer(r"\d+\s*\(([^)]+)\)", body):
        verts = tuple(int(tok) for tok in m.group(1).split())
        if len(verts) >= 3:
            faces.append(verts)
    return faces


def _parse_polymesh_label_list(path: Path) -> List[int]:
    """Parse ASCII constant/polyMesh/owner or neighbour into a list of ints."""
    body = _extract_outer_list_body(_strip_foam_header(path.read_text(encoding="utf-8", errors="ignore")))
    if not body.strip():
        return []
    return [int(tok) for tok in body.split()]


def _parse_polymesh_boundary(path: Path) -> Dict[str, Dict[str, int | str]]:
    """Parse ASCII constant/polyMesh/boundary into patch metadata dicts."""
    body = _extract_outer_list_body(_strip_foam_header(path.read_text(encoding="utf-8", errors="ignore")))
    patches: Dict[str, Dict[str, int | str]] = {}
    for m in re.finditer(r"(\w+)\s*\{([^}]*)\}", body, flags=re.DOTALL):
        name = m.group(1)
        block = m.group(2)
        type_m = re.search(r"\btype\s+(\w+)\s*;", block)
        nfaces_m = re.search(r"\bnFaces\s+(\d+)\s*;", block)
        start_m = re.search(r"\bstartFace\s+(\d+)\s*;", block)
        if nfaces_m and start_m:
            patches[name] = {
                "type": type_m.group(1) if type_m else "patch",
                "nFaces": int(nfaces_m.group(1)),
                "startFace": int(start_m.group(1)),
            }
    return patches


def _faces_to_flat_edges(
    face_indices: Iterable[int],
    faces: List[Tuple[int, ...]],
    points: List[Tuple[float, float, float]],
    max_edges: int | None = None,
) -> Tuple[List[float], bool]:
    """
    Collect deduplicated edge segments from the given face indices and return
    a flat [x1, y1, z1, x2, y2, z2, ...] list (in meters) plus a truncated flag.
    """
    seen: Set[Tuple[int, int]] = set()
    flat: List[float] = []
    truncated = False

    for fi in face_indices:
        verts = faces[fi]
        nv = len(verts)
        for i in range(nv):
            u = verts[i]
            v = verts[(i + 1) % nv]
            edge = (u, v) if u < v else (v, u)
            if edge in seen:
                continue
            if max_edges is not None and len(seen) >= max_edges:
                truncated = True
                return flat, truncated
            seen.add(edge)
            p1 = points[u]
            p2 = points[v]
            flat.extend((
                round(p1[0], 6), round(p1[1], 6), round(p1[2], 6),
                round(p2[0], 6), round(p2[1], 6), round(p2[2], 6),
            ))
    return flat, truncated


def _parse_checkmesh_log(log_path: Path) -> bool:
    """Return True if checkMesh reported 'Mesh OK.'."""
    if not log_path.is_file():
        return False
    text = log_path.read_text(encoding="utf-8", errors="ignore")
    return "Mesh OK." in text


def build_mesh_preview(
    case_dir: Path,
    lx: float,
    ly: float,
    lz: float,
    cx: float,
    cy: float,
    cz: float,
    radius: float,
    refinement_level_min: int,
    refinement_level_max: int,
    n_cells_between_levels: int,
) -> dict:
    """
    Parse constant/polyMesh after snappyHexMesh -overwrite and write mesh_preview.json
    containing outer_edges, sphere_edges, slice_edges_y, slice_edges_z, all_edges, and stats.
    """
    poly_dir = case_dir / "constant" / "polyMesh"
    points = _parse_polymesh_points(poly_dir / "points")
    faces = _parse_polymesh_faces(poly_dir / "faces")
    owner = _parse_polymesh_label_list(poly_dir / "owner")
    neighbour = _parse_polymesh_label_list(poly_dir / "neighbour")
    patches = _parse_polymesh_boundary(poly_dir / "boundary")

    if not points or not faces or not owner:
        raise RuntimeError("Failed to parse constant/polyMesh files after snappyHexMesh")

    n_cells = max(owner) + 1
    if neighbour:
        n_cells = max(n_cells, max(neighbour) + 1)

    # Patch face ranges
    sphere_patch = patches.get("sphere")
    sphere_face_indices: List[int] = []
    if sphere_patch:
        s0 = int(sphere_patch["startFace"])
        sn = int(sphere_patch["nFaces"])
        sphere_face_indices = list(range(s0, min(len(faces), s0 + sn)))

    outer_face_indices: List[int] = []
    for pname, pinfo in patches.items():
        if pname == "sphere":
            continue
        p0 = int(pinfo["startFace"])
        pn = int(pinfo["nFaces"])
        outer_face_indices.extend(range(p0, min(len(faces), p0 + pn)))

    # Compute per-cell Y and Z bounding spans to find cells intersected by y=cy and z=cz
    cell_ymin = [float("inf")] * n_cells
    cell_ymax = [-float("inf")] * n_cells
    cell_zmin = [float("inf")] * n_cells
    cell_zmax = [-float("inf")] * n_cells

    n_internal = len(neighbour)
    for fi, verts in enumerate(faces):
        f_ymin = float("inf")
        f_ymax = -float("inf")
        f_zmin = float("inf")
        f_zmax = -float("inf")
        for vi in verts:
            _, py, pz = points[vi]
            if py < f_ymin:
                f_ymin = py
            if py > f_ymax:
                f_ymax = py
            if pz < f_zmin:
                f_zmin = pz
            if pz > f_zmax:
                f_zmax = pz

        oc = owner[fi]
        if f_ymin < cell_ymin[oc]:
            cell_ymin[oc] = f_ymin
        if f_ymax > cell_ymax[oc]:
            cell_ymax[oc] = f_ymax
        if f_zmin < cell_zmin[oc]:
            cell_zmin[oc] = f_zmin
        if f_zmax > cell_zmax[oc]:
            cell_zmax[oc] = f_zmax

        if fi < n_internal:
            nc = neighbour[fi]
            if f_ymin < cell_ymin[nc]:
                cell_ymin[nc] = f_ymin
            if f_ymax > cell_ymax[nc]:
                cell_ymax[nc] = f_ymax
            if f_zmin < cell_zmin[nc]:
                cell_zmin[nc] = f_zmin
            if f_zmax > cell_zmax[nc]:
                cell_zmax[nc] = f_zmax

    # Tiny offset avoids double-selecting two adjacent cell rows when cy/cz sits exactly on a grid plane
    cy_probe = cy + (1e-6 * ly if cy < ly * 0.99 else -1e-6 * ly)
    cz_probe = cz + (1e-6 * lz if cz < lz * 0.99 else -1e-6 * lz)

    y_slice_cells = {c for c in range(n_cells) if cell_ymin[c] <= cy_probe <= cell_ymax[c]}
    z_slice_cells = {c for c in range(n_cells) if cell_zmin[c] <= cz_probe <= cell_zmax[c]}

    y_slice_faces: List[int] = []
    z_slice_faces: List[int] = []
    for fi in range(len(faces)):
        oc = owner[fi]
        nc = neighbour[fi] if fi < n_internal else -1
        if oc in y_slice_cells or (nc != -1 and nc in y_slice_cells):
            y_slice_faces.append(fi)
        if oc in z_slice_cells or (nc != -1 and nc in z_slice_cells):
            z_slice_faces.append(fi)

    outer_edges, _ = _faces_to_flat_edges(outer_face_indices, faces, points)
    sphere_edges, _ = _faces_to_flat_edges(sphere_face_indices, faces, points)
    slice_edges_y, _ = _faces_to_flat_edges(y_slice_faces, faces, points)
    slice_edges_z, _ = _faces_to_flat_edges(z_slice_faces, faces, points)
    all_edges, all_truncated = _faces_to_flat_edges(
        range(len(faces)), faces, points, max_edges=MAX_ALL_EDGES
    )

    mesh_ok = _parse_checkmesh_log(case_dir / "log.checkMesh")

    stats = {
        "cell_count": n_cells,
        "face_count": len(faces),
        "point_count": len(points),
        "sphere_patch_faces": len(sphere_face_indices),
        "refinement_level_min": refinement_level_min,
        "refinement_level_max": refinement_level_max,
        "n_cells_between_levels": n_cells_between_levels,
        "mesh_ok": mesh_ok,
        "all_edges_truncated": all_truncated,
    }

    preview = {
        "units": "m",
        "bounds_m": {
            "min": [0.0, 0.0, 0.0],
            "max": [round(lx, 6), round(ly, 6), round(lz, 6)],
        },
        "sphere_m": {
            "cx": round(cx, 6),
            "cy": round(cy, 6),
            "cz": round(cz, 6),
            "radius": round(radius, 6),
        },
        "stats": stats,
        "truncated": all_truncated,
        "outer_edges": outer_edges,
        "sphere_edges": sphere_edges,
        "slice_edges_y": slice_edges_y,
        "slice_edges_z": slice_edges_z,
        "all_edges": all_edges,
    }
    (case_dir / "mesh_preview.json").write_text(json.dumps(preview))
    return stats


def _parse_internal_vector_field(path: Path) -> List[Tuple[float, float, float]]:
    """Parse an ASCII OpenFOAM volVectorField internalField list."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    marker = "internalField"
    idx = text.find(marker)
    if idx == -1:
        raise ValueError(f"internalField not found in {path}")
    paren_open = text.find("(", idx)
    paren_close = text.find("\n)", paren_open)
    if paren_close == -1:
        paren_close = text.find(");", paren_open)
    body = text[paren_open + 1 : paren_close]
    vectors: List[Tuple[float, float, float]] = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("(") and line.endswith(")"):
            parts = line[1:-1].split()
            if len(parts) == 3:
                vectors.append((float(parts[0]), float(parts[1]), float(parts[2])))
    return vectors


def _parse_internal_scalar_field(path: Path) -> List[float]:
    """Parse an ASCII OpenFOAM volScalarField internalField list."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    marker = "internalField"
    idx = text.find(marker)
    if idx == -1:
        raise ValueError(f"internalField not found in {path}")
    paren_open = text.find("(", idx)
    paren_close = text.find("\n)", paren_open)
    if paren_close == -1:
        paren_close = text.find(");", paren_open)
    body = text[paren_open + 1 : paren_close]
    values: List[float] = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s in ("(", ")", ";", ");"):
            continue
        values.append(float(s))
    return values


def _parse_simplefoam_log(log_path: Path) -> dict:
    """
    Parse real convergence status, iteration count, and final initial residuals
    from log.simpleFoam.
    """
    if not log_path.is_file():
        return {
            "converged": False,
            "simple_converged": False,
            "iterations": 0,
            "final_residuals": {},
            "max_final_residual": None,
        }

    text = log_path.read_text(encoding="utf-8", errors="ignore")

    simple_converged = False
    iterations = 0

    conv_match = re.search(r"SIMPLE solution converged in\s+(\d+)\s+iterations", text)
    if conv_match:
        simple_converged = True
        iterations = int(conv_match.group(1))
    else:
        time_matches = re.findall(r"^Time\s*=\s*(\d+(?:\.\d+)?)", text, flags=re.MULTILINE)
        if time_matches:
            iterations = int(float(time_matches[-1]))

    # Track the last reported Initial residual for each solved variable (Ux, Uy, Uz, p)
    res_pattern = re.compile(
        r"Solving for (\w+),\s*Initial residual\s*=\s*([0-9eE.+\-]+)"
    )
    final_residuals: Dict[str, float] = {}
    for field_name, val_str in res_pattern.findall(text):
        try:
            val = float(val_str)
            if math.isfinite(val):
                final_residuals[field_name] = val
        except ValueError:
            continue

    max_final_residual = max(final_residuals.values()) if final_residuals else None
    has_required_fields = all(k in final_residuals for k in ("Ux", "Uy", "Uz", "p"))

    # Consider converged if OpenFOAM declared SIMPLE convergence or all residuals <= 1e-4
    converged = bool(
        simple_converged
        or (
            has_required_fields
            and max_final_residual is not None
            and max_final_residual <= 1e-4
        )
    )

    return {
        "converged": converged,
        "simple_converged": simple_converged,
        "iterations": iterations,
        "final_residuals": {k: float(f"{v:.6g}") for k, v in final_residuals.items()},
        "max_final_residual": (
            float(f"{max_final_residual:.6g}") if max_final_residual is not None else None
        ),
    }


def _parse_patch_face_count(boundary_path: Path, patch_name: str) -> int:
    """Return nFaces for a given patch from constant/polyMesh/boundary, or 0 if absent."""
    if not boundary_path.is_file():
        return 0
    text = boundary_path.read_text(encoding="utf-8", errors="ignore")
    m = re.search(
        rf"\b{re.escape(patch_name)}\s*\{{[^}}]*\bnFaces\s+(\d+)\s*;",
        text,
        flags=re.DOTALL,
    )
    return int(m.group(1)) if m else 0


def _prepare_sphere_case(job_dir: Path, params: dict | None) -> dict:
    """Parse & validate sphere wind tunnel params and write all OpenFOAM dictionaries."""
    job_dir.mkdir(parents=True, exist_ok=True)
    params = params or {}

    u_in = float(params.get("inlet_velocity_m_s", 1.0))
    lx = float(params.get("length_m", 0.10))
    ly = float(params.get("width_m", 0.02))
    lz = float(params.get("height_m", 0.02))
    nx = max(4, int(params.get("nx", 30)))
    ny = max(4, int(params.get("ny", 10)))
    nz = max(4, int(params.get("nz", 10)))

    # Support flat sphere_* keys and nested sphere dict ({cx_m/cx, cy_m/cy, cz_m/cz, radius_m/r})
    sphere_cfg = params.get("sphere") if isinstance(params.get("sphere"), dict) else {}
    cx = float(
        params.get(
            "sphere_cx_m",
            sphere_cfg.get("cx_m", sphere_cfg.get("cx", round(0.35 * lx, 6))),
        )
    )
    cy = float(
        params.get(
            "sphere_cy_m",
            sphere_cfg.get("cy_m", sphere_cfg.get("cy", round(0.50 * ly, 6))),
        )
    )
    cz = float(
        params.get(
            "sphere_cz_m",
            sphere_cfg.get("cz_m", sphere_cfg.get("cz", round(0.50 * lz, 6))),
        )
    )
    radius = float(
        params.get(
            "sphere_radius_m",
            sphere_cfg.get("radius_m", sphere_cfg.get("r", round(0.20 * min(ly, lz), 6))),
        )
    )

    # Refinement controls (backward-compatible with legacy sphere_refinement_level)
    legacy_lvl = params.get("sphere_refinement_level")
    ref_min = int(params.get("refinement_level_min", 1 if legacy_lvl is None else legacy_lvl))
    ref_max = int(params.get("refinement_level_max", 2 if legacy_lvl is None else legacy_lvl))
    ref_min = max(0, min(4, ref_min))
    ref_max = max(ref_min, min(4, ref_max))
    n_cells_between = max(1, min(6, int(params.get("n_cells_between_levels", 2))))

    if radius <= 0.0:
        raise ValueError(f"Sphere radius must be positive, got {radius}")
    if not (0.0 < cx < lx and 0.0 < cy < ly and 0.0 < cz < lz):
        raise ValueError(
            f"Sphere center ({cx}, {cy}, {cz}) must lie inside tunnel domain "
            f"(0..{lx}, 0..{ly}, 0..{lz})"
        )

    loc_in_mesh = _pick_location_in_mesh(lx, ly, lz, cx, cy, cz, radius)

    # Extract assigned inlet/outlet faces from UI boundary conditions (default: -X -> +X)
    bcs = params.get("boundary_conditions") or []
    inlet_face_id = 1   # -X
    outlet_face_id = 2  # +X
    p_out = 0.0

    for bc in bcs:
        fid = int(bc.get("face_id", 0))
        if fid not in FACE_DEFS:
            continue
        if bc.get("type") == "inlet_velocity":
            inlet_face_id = fid
            if float(bc.get("value", 0.0)) > 0:
                u_in = float(bc["value"])
        elif bc.get("type") == "outlet_pressure":
            outlet_face_id = fid
            p_out = float(bc.get("value", 0.0))

    if outlet_face_id == inlet_face_id:
        outlet_face_id = 2 if inlet_face_id != 2 else 1

    _write_openfoam_case(
        case_dir=job_dir,
        u_in=u_in,
        p_out=p_out,
        inlet_face_id=inlet_face_id,
        outlet_face_id=outlet_face_id,
        lx=lx,
        ly=ly,
        lz=lz,
        nx=nx,
        ny=ny,
        nz=nz,
        cx=cx,
        cy=cy,
        cz=cz,
        radius=radius,
        loc_in_mesh=loc_in_mesh,
        refinement_level_min=ref_min,
        refinement_level_max=ref_max,
        n_cells_between_levels=n_cells_between,
    )

    return {
        "u_in": u_in,
        "p_out": p_out,
        "inlet_face_id": inlet_face_id,
        "outlet_face_id": outlet_face_id,
        "lx": lx,
        "ly": ly,
        "lz": lz,
        "nx": nx,
        "ny": ny,
        "nz": nz,
        "cx": cx,
        "cy": cy,
        "cz": cz,
        "radius": radius,
        "loc_in_mesh": loc_in_mesh,
        "refinement_level_min": ref_min,
        "refinement_level_max": ref_max,
        "n_cells_between_levels": n_cells_between,
    }


def _collect_log_tails(job_dir: Path, log_names: Iterable[str]) -> str:
    tails = []
    for log_name in log_names:
        lp = job_dir / log_name
        if lp.is_file():
            lines = lp.read_text(encoding="utf-8", errors="ignore").splitlines()
            tail = "\n".join(lines[-20:])
            tails.append(f"--- {log_name} ---\n{tail}")
    return "\n".join(tails[-2:])


def _run_mesh_pipeline(job_dir: Path, cfg: dict) -> dict:
    """Run blockMesh -> snappyHexMesh -overwrite -> checkMesh and export mesh_preview.json."""
    cmd = (
        "source /usr/lib/openfoam/openfoam*/etc/bashrc 2>/dev/null || true; "
        "blockMesh > log.blockMesh 2>&1 && "
        "snappyHexMesh -overwrite > log.snappyHexMesh 2>&1 && "
        "checkMesh > log.checkMesh 2>&1"
    )
    proc = subprocess.run(
        ["bash", "-lc", cmd],
        cwd=job_dir,
        capture_output=True,
        text=True,
        timeout=240,
    )
    if proc.returncode != 0:
        tails = _collect_log_tails(job_dir, ("log.blockMesh", "log.snappyHexMesh", "log.checkMesh"))
        raise RuntimeError(
            f"OpenFOAM meshing failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}\n{tails}"
        )

    return build_mesh_preview(
        case_dir=job_dir,
        lx=cfg["lx"],
        ly=cfg["ly"],
        lz=cfg["lz"],
        cx=cfg["cx"],
        cy=cfg["cy"],
        cz=cfg["cz"],
        radius=cfg["radius"],
        refinement_level_min=cfg["refinement_level_min"],
        refinement_level_max=cfg["refinement_level_max"],
        n_cells_between_levels=cfg["n_cells_between_levels"],
    )


def run_sphere_wind_tunnel_mesh(job_dir: Path, params: dict | None = None) -> dict:
    """
    Pre-solve meshing step: run blockMesh -> snappyHexMesh -overwrite -> checkMesh
    (skipping simpleFoam) and export mesh_preview.json + metrics.json.
    """
    cfg = _prepare_sphere_case(job_dir, params)
    mesh_stats = _run_mesh_pipeline(job_dir, cfg)

    passed_verification = bool(
        mesh_stats["cell_count"] > 0
        and mesh_stats["sphere_patch_faces"] > 0
        and mesh_stats["mesh_ok"]
    )

    metrics = {
        "benchmark": "wind_tunnel_sphere_mesh",
        "solver": "openfoam_snappyHexMesh",
        "converged": mesh_stats["mesh_ok"],
        "passed_verification": passed_verification,
        "mesh_ok": mesh_stats["mesh_ok"],
        "cell_count": mesh_stats["cell_count"],
        "face_count": mesh_stats["face_count"],
        "point_count": mesh_stats["point_count"],
        "sphere_patch_faces": mesh_stats["sphere_patch_faces"],
        "refinement_level_min": cfg["refinement_level_min"],
        "refinement_level_max": cfg["refinement_level_max"],
        "n_cells_between_levels": cfg["n_cells_between_levels"],
        "sphere_cx_m": cfg["cx"],
        "sphere_cy_m": cfg["cy"],
        "sphere_cz_m": cfg["cz"],
        "sphere_radius_m": cfg["radius"],
        "location_in_mesh": list(cfg["loc_in_mesh"]),
    }
    (job_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics


def run_sphere_wind_tunnel(job_dir: Path, params: dict | None = None) -> dict:
    """
    Run Stage 2 Wind Tunnel + Sphere (blockMesh + snappyHexMesh + checkMesh + simpleFoam)
    and export mesh_preview.json, field_result.json (velocity magnitude |U| + vectors),
    pressure_result.json, and metrics.json.
    """
    cfg = _prepare_sphere_case(job_dir, params)
    mesh_stats = _run_mesh_pipeline(job_dir, cfg)

    # Run simpleFoam -> postProcess writeCellCentres
    cmd = (
        "source /usr/lib/openfoam/openfoam*/etc/bashrc 2>/dev/null || true; "
        "simpleFoam > log.simpleFoam 2>&1 && "
        "postProcess -func writeCellCentres -latestTime > log.postProcess 2>&1"
    )
    proc = subprocess.run(
        ["bash", "-lc", cmd],
        cwd=job_dir,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0:
        tails = _collect_log_tails(job_dir, ("log.simpleFoam", "log.postProcess"))
        raise RuntimeError(
            f"OpenFOAM solver failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}\n{tails}"
        )

    # Find latest positive numeric time directory produced by simpleFoam
    time_dirs = sorted(
        [
            d
            for d in job_dir.iterdir()
            if d.is_dir()
            and d.name.replace(".", "", 1).isdigit()
            and float(d.name) > 0.0
        ],
        key=lambda d: float(d.name),
    )
    if not time_dirs:
        raise RuntimeError("No output time directory produced by simpleFoam")
    latest = time_dirs[-1]

    centers = _parse_internal_vector_field(latest / "C")
    velocities = _parse_internal_vector_field(latest / "U")
    pressures = _parse_internal_scalar_field(latest / "p")

    if not centers or len(centers) != len(velocities) or len(centers) != len(pressures):
        raise RuntimeError(
            f"Field length mismatch: C={len(centers)}, U={len(velocities)}, p={len(pressures)}"
        )

    u_mags = [math.sqrt(ux * ux + uy * uy + uz * uz) for ux, uy, uz in velocities]
    all_finite = all(math.isfinite(v) for v in u_mags) and all(math.isfinite(p) for p in pressures)

    u_min = round(min(u_mags), 4)
    u_max = round(max(u_mags), 4)
    p_min = round(min(pressures), 6)
    p_max = round(max(pressures), 6)

    # Export field_result.json matching SimoSim's exact R3F schema
    positions_mm = [
        [round(x * 1e3, 3), round(y * 1e3, 3), round(z * 1e3, 3)]
        for x, y, z in centers
    ]

    field_result = {
        "field_name": "velocity_magnitude",
        "unit": "m/s",
        "min": u_min,
        "max": u_max,
        "node_count": len(centers),
        "positions": positions_mm,
        "values": [round(v, 4) for v in u_mags],
        "vectors": [[round(ux, 4), round(uy, 4), round(uz, 4)] for ux, uy, uz in velocities],
    }
    (job_dir / "field_result.json").write_text(json.dumps(field_result))

    # Export pressure_result.json with the same schema for frontend toggling
    pressure_result = {
        "field_name": "kinematic_pressure",
        "unit": "m2/s2",
        "min": p_min,
        "max": p_max,
        "node_count": len(centers),
        "positions": positions_mm,
        "values": [round(p, 6) for p in pressures],
    }
    (job_dir / "pressure_result.json").write_text(json.dumps(pressure_result))

    # Parse real convergence & residuals from log.simpleFoam and verify snapped sphere patch
    conv_info = _parse_simplefoam_log(job_dir / "log.simpleFoam")
    sphere_patch_faces = mesh_stats["sphere_patch_faces"] or _parse_patch_face_count(
        job_dir / "constant" / "polyMesh" / "boundary", "sphere"
    )

    u_in = cfg["u_in"]
    passed_verification = bool(
        conv_info["converged"]
        and all_finite
        and sphere_patch_faces > 0
        and u_max > u_in
        and len(centers) > 0
    )

    metrics = {
        "benchmark": "wind_tunnel_sphere",
        "solver": "openfoam_snappyHexMesh_simpleFoam",
        "converged": conv_info["converged"],
        "simple_solution_converged": conv_info["simple_converged"],
        "iterations": conv_info["iterations"],
        "final_residuals": conv_info["final_residuals"],
        "max_final_residual": conv_info["max_final_residual"],
        "passed_verification": passed_verification,
        "mesh_ok": mesh_stats["mesh_ok"],
        "cell_count": len(centers),
        "face_count": mesh_stats["face_count"],
        "point_count": mesh_stats["point_count"],
        "sphere_patch_faces": sphere_patch_faces,
        "refinement_level_min": cfg["refinement_level_min"],
        "refinement_level_max": cfg["refinement_level_max"],
        "n_cells_between_levels": cfg["n_cells_between_levels"],
        "inlet_face_id": cfg["inlet_face_id"],
        "outlet_face_id": cfg["outlet_face_id"],
        "inlet_velocity_m_s": u_in,
        "outlet_pressure_m2_s2": cfg["p_out"],
        "u_min_m_s": u_min,
        "u_max_m_s": u_max,
        "p_min_m2_s2": p_min,
        "p_max_m2_s2": p_max,
        "pressure_drop_kinematic_m2_s2": round(p_max - p_min, 6),
        "latest_time": latest.name,
        "sphere_cx_m": cfg["cx"],
        "sphere_cy_m": cfg["cy"],
        "sphere_cz_m": cfg["cz"],
        "sphere_radius_m": cfg["radius"],
        "location_in_mesh": list(cfg["loc_in_mesh"]),
    }
    (job_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics
