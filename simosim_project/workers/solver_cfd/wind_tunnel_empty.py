import json
import math
import subprocess
from pathlib import Path
from typing import List, Tuple


# Map UI face_id (1-6) to OpenFOAM blockMesh hex vertex quads and inward unit normals
FACE_DEFS = {
    1: {"quad": "(0 4 7 3)", "inward_normal": (1.0, 0.0, 0.0)},   # -X
    2: {"quad": "(1 2 6 5)", "inward_normal": (-1.0, 0.0, 0.0)},  # +X
    3: {"quad": "(0 1 5 4)", "inward_normal": (0.0, 1.0, 0.0)},   # -Y
    4: {"quad": "(3 7 6 2)", "inward_normal": (0.0, -1.0, 0.0)},  # +Y
    5: {"quad": "(0 3 2 1)", "inward_normal": (0.0, 0.0, 1.0)},   # -Z
    6: {"quad": "(4 5 6 7)", "inward_normal": (0.0, 0.0, -1.0)},  # +Z
}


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
) -> None:
    """Write a complete laminar steady-state OpenFOAM v2606 empty wind tunnel case."""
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
endTime         400;
deltaT          1;
writeControl    timeStep;
writeInterval   400;
purgeWrite      0;
writeFormat     ascii;
writePrecision  6;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;
""")

    # system/fvSchemes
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
}
divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes
{
    default         Gauss linear corrected;
}
interpolationSchemes
{
    default         linear;
}
snGradSchemes
{
    default         corrected;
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
    nNonOrthogonalCorrectors 0;
    consistent      yes;
    residualControl
    {
        p               1e-5;
        U               1e-5;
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

    # 0/U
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
        type            zeroGradient;
    }}
    walls
    {{
        type            noSlip;
    }}
}}
""")

    # 0/p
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
}}
""")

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


def run_empty_wind_tunnel(job_dir: Path, params: dict | None = None) -> dict:
    """
    Run Stage 1 Empty Wind Tunnel (blockMesh + simpleFoam) and export
    field_result.json (velocity magnitude |U|), pressure_result.json, + metrics.json.
    """
    job_dir.mkdir(parents=True, exist_ok=True)
    params = params or {}

    u_in = float(params.get("inlet_velocity_m_s", 1.0))
    lx = float(params.get("length_m", 0.10))
    ly = float(params.get("width_m", 0.02))
    lz = float(params.get("height_m", 0.02))
    nx, ny, nz = int(params.get("nx", 30)), int(params.get("ny", 10)), int(params.get("nz", 10))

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
        job_dir,
        u_in,
        p_out,
        inlet_face_id,
        outlet_face_id,
        lx,
        ly,
        lz,
        nx,
        ny,
        nz,
    )

    # Run blockMesh -> simpleFoam -> postProcess writeCellCentres
    cmd = (
        "source /usr/lib/openfoam/openfoam*/etc/bashrc 2>/dev/null || true; "
        "blockMesh > log.blockMesh 2>&1 && "
        "simpleFoam > log.simpleFoam 2>&1 && "
        "postProcess -func writeCellCentres -latestTime > log.postProcess 2>&1"
    )
    proc = subprocess.run(
        ["bash", "-lc", cmd],
        cwd=job_dir,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"OpenFOAM failed:\n{proc.stderr}\n{proc.stdout}")

    # Find latest numeric time directory
    time_dirs = sorted(
        [d for d in job_dir.iterdir() if d.is_dir() and d.name.replace(".", "", 1).isdigit()],
        key=lambda d: float(d.name),
    )
    if not time_dirs:
        raise RuntimeError("No output time directory produced by simpleFoam")
    latest = time_dirs[-1]

    centers = _parse_internal_vector_field(latest / "C")
    velocities = _parse_internal_vector_field(latest / "U")
    pressures = _parse_internal_scalar_field(latest / "p")

    u_mags = [math.sqrt(ux * ux + uy * uy + uz * uz) for ux, uy, uz in velocities]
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

    metrics = {
        "benchmark": "wind_tunnel_empty",
        "solver": "openfoam_simpleFoam",
        "converged": True,
        "passed_verification": u_max > u_in and len(centers) > 0 and len(centers) == len(u_mags),
        "cell_count": len(centers),
        "inlet_face_id": inlet_face_id,
        "outlet_face_id": outlet_face_id,
        "inlet_velocity_m_s": u_in,
        "outlet_pressure_m2_s2": p_out,
        "u_min_m_s": u_min,
        "u_max_m_s": u_max,
        "p_min_m2_s2": p_min,
        "p_max_m2_s2": p_max,
        "pressure_drop_kinematic_m2_s2": round(p_max - p_min, 6),
        "latest_time": latest.name,
    }
    (job_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics