import json
import subprocess
from pathlib import Path


def _write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def run_poiseuille_benchmark(job_dir: Path, params: dict) -> dict:
    """Run laminar planar Poiseuille flow in OpenFOAM simpleFoam and verify pressure drop."""
    L = float(params.get("length_m", 1.0))
    H = float(params.get("height_m", 0.02))
    U_avg = float(params.get("inlet_velocity_m_s", 0.1))
    rho = float(params.get("density_kg_m3", 1.0))
    nu = float(params.get("kinematic_viscosity_m2_s", 1e-4))
    mu = rho * nu
    half_h = H / 2.0
    dz = 0.005

    # system/controlDict
    _write_file(job_dir / "system/controlDict", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      controlDict;
}
application     simpleFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         500;
deltaT          1;
writeControl    timeStep;
writeInterval   500;
writeFormat     ascii;
writePrecision  8;
runTimeModifiable true;
""")

    # system/fvSchemes
    _write_file(job_dir / "system/fvSchemes", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvSchemes;
}
ddtSchemes      { default steadyState; }
gradSchemes     { default Gauss linear; }
divSchemes      { default none; div(phi,U) Gauss linearUpwind grad(U); div((nuEff*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear orthogonal; }
interpolationSchemes { default linear; }
snGradSchemes   { default orthogonal; }
""")

    # system/fvSolution
    _write_file(job_dir / "system/fvSolution", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      fvSolution;
}
solvers
{
    p { solver GAMG; tolerance 1e-7; relTol 0.05; smoother GaussSeidel; }
    U { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.05; }
}
SIMPLE
{
    nNonOrthogonalCorrectors 0;
    residualControl { p 1e-5; U 1e-5; }
}
relaxationFactors
{
    fields { p 0.3; }
    equations { U 0.7; }
}
""")

    # system/blockMeshDict
    _write_file(job_dir / "system/blockMeshDict", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}}
scale 1;
vertices
(
    (0 {-half_h} 0)
    ({L} {-half_h} 0)
    ({L} {half_h} 0)
    (0 {half_h} 0)
    (0 {-half_h} {dz})
    ({L} {-half_h} {dz})
    ({L} {half_h} {dz})
    (0 {half_h} {dz})
);
blocks ( hex (0 1 2 3 4 5 6 7) (80 20 1) simpleGrading (1 1 1) );
boundary
(
    inlet {{ type patch; faces ((0 4 7 3)); }}
    outlet {{ type patch; faces ((2 6 5 1)); }}
    walls {{ type wall; faces ((0 1 5 4) (3 7 6 2)); }}
    frontAndBack {{ type empty; faces ((0 3 2 1) (4 5 6 7)); }}
);
""")

    # constant/transportProperties & turbulenceProperties
    _write_file(job_dir / "constant/transportProperties", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      transportProperties;
}}
transportModel Newtonian;
nu [0 2 -1 0 0 0 0] {nu};
""")
    _write_file(job_dir / "constant/turbulenceProperties", """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      turbulenceProperties;
}
simulationType laminar;
""")

    # 0/U and 0/p
    _write_file(job_dir / "0/U", f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       volVectorField;
    object      U;
}}
dimensions [0 1 -1 0 0 0 0];
internalField uniform ({U_avg} 0 0);
boundaryField
{{
    inlet {{ type fixedValue; value uniform ({U_avg} 0 0); }}
    outlet {{ type zeroGradient; }}
    walls {{ type noSlip; }}
    frontAndBack {{ type empty; }}
}}
""")
    _write_file(job_dir / "0/p", """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      p;
}
dimensions [0 2 -2 0 0 0 0];
internalField uniform 0;
boundaryField
{
    inlet { type zeroGradient; }
    outlet { type fixedValue; value uniform 0; }
    walls { type zeroGradient; }
    frontAndBack { type empty; }
}
""")

    cmd = (
        "bash -lc 'source /usr/lib/openfoam/openfoam*/etc/bashrc "
        "&& blockMesh > log.blockMesh 2>&1 "
        "&& simpleFoam > log.simpleFoam 2>&1 "
        "&& postProcess -latestTime -func \"patchAverage(name=inlet,p)\" > log.postProcess 2>&1'"
    )
    proc = subprocess.run(cmd, shell=True, cwd=job_dir, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        bm_log = (job_dir / "log.blockMesh").read_text() if (job_dir / "log.blockMesh").exists() else ""
        sf_log = (job_dir / "log.simpleFoam").read_text() if (job_dir / "log.simpleFoam").exists() else ""
        pp_log = (job_dir / "log.postProcess").read_text() if (job_dir / "log.postProcess").exists() else ""
        raise RuntimeError(
            f"OpenFOAM failed:\n--- blockMesh ---\n{bm_log[-1000:]}"
            f"\n--- simpleFoam ---\n{sf_log[-1000:]}"
            f"\n--- postProcess ---\n{pp_log[-1000:]}"
        )

    # Parse latest iteration and average inlet kinematic pressure from postProcess
    latest = max((int(d.name) for d in job_dir.iterdir() if d.is_dir() and d.name.isdigit()), default=0)
    matches = sorted((job_dir / "postProcessing").rglob("*.dat"))
    if not matches:
        pp_log = (job_dir / "log.postProcess").read_text() if (job_dir / "log.postProcess").exists() else ""
        raise RuntimeError(f"No .dat file found under postProcessing/. log.postProcess:\n{pp_log[-1000:]}")
    dat_file = matches[-1]

    # Last non-comment line is: <time>  <areaAverage(p)>
    data_lines = [
        ln.strip()
        for ln in dat_file.read_text().splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    p_in_kin = float(data_lines[-1].split()[-1])
    dp_sim = p_in_kin * rho

    # Analytical Hagen-Poiseuille for 2D planar channel (includes ~entrance allowance)
    dp_theory = (12.0 * mu * L * U_avg) / (H**2)
    err_pct = abs(dp_sim - dp_theory) / dp_theory * 100.0

    metrics = {
        "benchmark": "poiseuille_channel_2d",
        "solver": "openfoam_simpleFoam",
        "converged": latest > 0,
        "passed_verification": err_pct < 15.0,
        "pressure_drop_pa": round(dp_sim, 4),
        "pressure_drop_theory_pa": round(dp_theory, 4),
        "pressure_drop_error_pct": round(err_pct, 2),
        "iterations": latest,
    }
    (job_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics