import json
import math
import subprocess
from pathlib import Path
from .postprocess import export_frd_temperature_json


def _write_hex_bar_inp(
    inp_path: Path,
    length: float,
    width: float,
    height: float,
    nx: int,
    ny: int,
    nz: int,
    analysis_type: str,
    E: float = 210e9,
    nu: float = 0.3,
    force_n: float = -1000.0,
    k_cond: float = 200.0,
    t_base: float = 373.15,
    h_conv: float = 50.0,
    t_inf: float = 293.15,
):
    """Write a complete CalculiX .inp file for a structured C3D8/DC3D8 rectangular bar."""
    def nid(i, j, k):
        return 1 + i + j * (nx + 1) + k * (nx + 1) * (ny + 1)

    lines = ["*HEADING", f"simosim_project {analysis_type} benchmark", "*NODE"]
    for k in range(nz + 1):
        z = height * k / nz
        for j in range(ny + 1):
            y = width * j / ny
            for i in range(nx + 1):
                x = length * i / nx
                lines.append(f"{nid(i, j, k)}, {x:.6f}, {y:.6f}, {z:.6f}")

    elem_type = "C3D8I" if analysis_type == "fea" else "DC3D8"
    lines.append(f"*ELEMENT, TYPE={elem_type}, ELSET=EALL")
    eid = 1
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                n1 = nid(i, j, k)
                n2 = nid(i + 1, j, k)
                n3 = nid(i + 1, j + 1, k)
                n4 = nid(i, j + 1, k)
                n5 = nid(i, j, k + 1)
                n6 = nid(i + 1, j, k + 1)
                n7 = nid(i + 1, j + 1, k + 1)
                n8 = nid(i, j + 1, k + 1)
                lines.append(f"{eid}, {n1}, {n2}, {n3}, {n4}, {n5}, {n6}, {n7}, {n8}")
                eid += 1

    # Node sets for fixed/base (x=0) and tip (x=L)
    base_nodes = [nid(0, j, k) for k in range(nz + 1) for j in range(ny + 1)]
    tip_nodes = [nid(nx, j, k) for k in range(nz + 1) for j in range(ny + 1)]

    lines.append("*NSET, NSET=BASE")
    for idx in range(0, len(base_nodes), 10):
        lines.append(", ".join(map(str, base_nodes[idx : idx + 10])))

    lines.append("*NSET, NSET=TIP")
    for idx in range(0, len(tip_nodes), 10):
        lines.append(", ".join(map(str, tip_nodes[idx : idx + 10])))

    lines.append("*MATERIAL, NAME=MAT1")
    if analysis_type == "fea":
        lines.append("*ELASTIC")
        lines.append(f"{E:.6e}, {nu:.4f}")
        lines.append("*SOLID SECTION, ELSET=EALL, MATERIAL=MAT1")
        lines.append("*BOUNDARY")
        lines.append("BASE, 1, 3, 0.0")
        lines.append("*STEP")
        lines.append("*STATIC")
        lines.append("*CLOAD")
        f_per_node = force_n / len(tip_nodes)
        lines.append(f"TIP, 3, {f_per_node:.6f}")
        lines.append("*NODE PRINT, NSET=TIP")
        lines.append("U")
        lines.append("*EL PRINT, ELSET=EALL")
        lines.append("S")
        lines.append("*NODE FILE")
        lines.append("U")
        lines.append("*EL FILE")
        lines.append("S")
        lines.append("*END STEP")
    else:
        lines.append("*CONDUCTIVITY")
        lines.append(f"{k_cond:.4f}")
        lines.append("*SOLID SECTION, ELSET=EALL, MATERIAL=MAT1")
        lines.append("*BOUNDARY")
        lines.append(f"BASE, 11, 11, {t_base:.2f}")
        # Convection on tip face (x = L -> face S4 in standard brick numbering)
        tip_elems = [
            1 + (nx - 1) + j * nx + k * nx * ny
            for k in range(nz)
            for j in range(ny)
        ]
        lines.append("*ELSET, ELSET=TIP_ELEMS")
        for idx in range(0, len(tip_elems), 10):
            lines.append(", ".join(map(str, tip_elems[idx : idx + 10])))
        lines.append("*STEP")
        lines.append("*HEAT TRANSFER, STEADY STATE")
        lines.append("*FILM")
        lines.append(f"TIP_ELEMS, F4, {t_inf:.2f}, {h_conv:.4f}")
        lines.append("*NODE PRINT, NSET=TIP")
        lines.append("NT")
        lines.append("*NODE FILE")
        lines.append("NT")
        lines.append("*END STEP")

    inp_path.write_text("\n".join(lines) + "\n")


def run_cantilever_benchmark(job_dir: Path, params: dict) -> dict:
    """Run cantilever beam benchmark in CalculiX and compare to Euler-Bernoulli theory."""
    job_dir.mkdir(parents=True, exist_ok=True)
    L = float(params.get("length_m", 1.0))
    b = float(params.get("width_m", 0.05))
    h = float(params.get("height_m", 0.1))
    E = float(params.get("youngs_modulus_pa", 210e9))
    nu = float(params.get("poissons_ratio", 0.3))
    F = float(params.get("tip_force_n", -1000.0))
    yield_pa = float(params.get("yield_strength_pa", 250e6))

    inp_path = job_dir / "cantilever.inp"
    _write_hex_bar_inp(inp_path, L, b, h, nx=20, ny=2, nz=4, analysis_type="fea", E=E, nu=nu, force_n=F)

    proc = subprocess.run(
        ["ccx", "cantilever"],
        cwd=job_dir,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"CalculiX failed:\n{proc.stderr}\n{proc.stdout}")

    # Parse tip deflection (u_z) and peak von Mises stress from .dat
    dat_text = (job_dir / "cantilever.dat").read_text()
    uz_vals = []
    von_mises_vals = []
    mode = None
    for line in dat_text.splitlines():
        s = line.strip()
        if "displacements (vx,vy,vz)" in s:
            mode = "u"
            continue
        if "stresses (elem, integ.pnt." in s:
            mode = "s"
            continue
        if not s:
            continue
        parts = s.split()
        if mode == "u" and len(parts) == 4 and parts[0].isdigit():
            uz_vals.append(float(parts[3]))
        elif mode == "s" and len(parts) >= 8 and parts[0].isdigit():
            sxx, syy, szz, sxy, sxz, syz = map(float, parts[2:8])
            vm = math.sqrt(
                0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                + 3.0 * (sxy**2 + sxz**2 + syz**2)
            )
            von_mises_vals.append(vm)

    tip_deflection_sim = sum(uz_vals) / len(uz_vals)
    max_vm_sim = max(von_mises_vals)

    # Analytical Euler-Bernoulli
    I = (b * h**3) / 12.0
    tip_deflection_theory = (F * L**3) / (3.0 * E * I)
    max_stress_theory = abs(F) * L * (h / 2.0) / I

    defl_err_pct = abs(tip_deflection_sim - tip_deflection_theory) / abs(tip_deflection_theory) * 100.0
    stress_err_pct = abs(max_vm_sim - max_stress_theory) / max_stress_theory * 100.0

    metrics = {
        "benchmark": "cantilever_beam",
        "solver": "calculix_ccx",
        "converged": True,
        "passed_verification": defl_err_pct < 5.0 and stress_err_pct < 15.0,
        "tip_deflection_m": round(tip_deflection_sim, 6),
        "tip_deflection_theory_m": round(tip_deflection_theory, 6),
        "deflection_error_pct": round(defl_err_pct, 2),
        "max_von_mises_pa": round(max_vm_sim, 2),
        "max_bending_stress_theory_pa": round(max_stress_theory, 2),
        "stress_error_pct": round(stress_err_pct, 2),
        "safety_factor": round(yield_pa / max_vm_sim, 3) if max_vm_sim > 0 else None,
        "frd_file": "cantilever.frd",
    }
    (job_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics


def run_fin_conduction_benchmark(job_dir: Path, params: dict | None = None) -> dict:
    """Run 1D steady conduction benchmark in CalculiX and compare to analytical thermal resistance."""
    job_dir.mkdir(parents=True, exist_ok=True)
    params = params or {}

    bcs = params.get("boundary_conditions", [])
    temp_bcs = [bc for bc in bcs if bc.get("type") == "temperature"]
    conv_bcs = [bc for bc in bcs if bc.get("type") == "convection"]

    L = float(params.get("length_m", 0.1))
    b = float(params.get("width_m", 0.02))
    h = float(params.get("height_m", 0.02))
    k = float(params.get("thermal_conductivity", 200.0))

    t_base = float(params.get("t_base_k", temp_bcs[0]["value"] if temp_bcs else 373.15))
    t_inf = float(
        params.get(
            "t_ambient_k",
            params.get("t_inf_k", temp_bcs[1]["value"] if len(temp_bcs) > 1 else 293.15),
        )
    )
    h_conv = float(
        params.get(
            "h_w_m2k",
            params.get("h_conv", conv_bcs[0]["value"] if conv_bcs else 50.0),
        )
    )

    inp_path = job_dir / "fin_heat.inp"
    _write_hex_bar_inp(
        inp_path, L, b, h, nx=15, ny=2, nz=2,
        analysis_type="heat", k_cond=k, t_base=t_base, h_conv=h_conv, t_inf=t_inf,
    )

    proc = subprocess.run(
        ["ccx", "fin_heat"],
        cwd=job_dir,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"CalculiX heat transfer failed:\n{proc.stderr}\n{proc.stdout}")

    dat_text = (job_dir / "fin_heat.dat").read_text()
    t_tip_vals = []
    for line in dat_text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[0].isdigit():
            t_tip_vals.append(float(parts[1]))

    t_tip_sim = sum(t_tip_vals) / len(t_tip_vals)
    A = b * h
    q_sim = h_conv * A * (t_tip_sim - t_inf)
    r_th_sim = (t_base - t_inf) / q_sim if q_sim > 0 else float("inf")

    # Analytical 1D series resistance: conduction + tip convection
    r_th_theory = (L / (k * A)) + (1.0 / (h_conv * A))
    q_theory = (t_base - t_inf) / r_th_theory
    t_tip_theory = t_inf + q_theory / (h_conv * A)
    err_pct = abs(r_th_sim - r_th_theory) / r_th_theory * 100.0

    # Export real solved temperature field for the React Three Fiber viewer
    frd_file = job_dir / "fin_heat.frd"
    field_json = job_dir / "field_result.json"
    field_summary = export_frd_temperature_json(frd_file, field_json)

    metrics = {
        "benchmark": "fin_conduction_1d",
        "solver": "calculix_ccx",
        "converged": True,
        "passed_verification": err_pct < 5.0,
        "t_base_k": round(t_base, 3),
        "t_ambient_k": round(t_inf, 3),
        "h_w_m2k": round(h_conv, 3),
        "t_min_k": field_summary["min"],
        "t_max_k": field_summary["max"],
        "peak_temperature_k": round(t_base, 3),
        "tip_temperature_k": round(t_tip_sim, 3),
        "tip_temperature_theory_k": round(t_tip_theory, 3),
        "thermal_resistance_k_per_w": round(r_th_sim, 4),
        "thermal_resistance_theory_k_per_w": round(r_th_theory, 4),
        "resistance_error_pct": round(err_pct, 2),
        "frd_file": "fin_heat.frd",
    }
    (job_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics