import time
import requests

BASE = "http://localhost:8000"

# 1. Health check (API <-> Postgres & Redis)
r = requests.get(f"{BASE}/health", timeout=5)
assert r.status_code == 200, r.text
print("1. Health OK:", r.json())

# 2. Invalid CaseSpec: negative viscosity -> expect 422
bad_spec = {
    "name": "Bad Viscosity Case",
    "physics_type": "CFD",
    "geometry": {"uri": "file:///artifacts/heatsink.step"},
    "materials": {
        "air": {"name": "Air", "density": 1.225, "dynamic_viscosity": -1.8e-5}
    },
    "boundary_conditions": [
        {"patch_name": "inlet", "face_ids": [1], "bc_type": "velocity_inlet"}
    ],
    "mesh": {"max_element_size": 0.005},
    "solver": {"max_iterations": 200},
}
r = requests.post(f"{BASE}/cases", json=bad_spec, timeout=5)
assert r.status_code == 422, f"Expected 422, got {r.status_code}: {r.text}"
print("2. Bad viscosity rejected with 422 ✓")

# 3. Invalid CaseSpec: missing boundary conditions -> expect 422
bad_bc = {
    **bad_spec,
    "materials": {
        "air": {"name": "Air", "density": 1.225, "dynamic_viscosity": 1.8e-5}
    },
    "boundary_conditions": [],
}
r = requests.post(f"{BASE}/cases", json=bad_bc, timeout=5)
assert r.status_code == 422, f"Expected 422, got {r.status_code}: {r.text}"
print("3. Missing BCs rejected with 422 ✓")

# 4. Valid CaseSpec -> expect 201
good_spec = {
    "schema_version": "1.0",
    "name": "Heatsink CFD Baseline",
    "physics_type": "CFD",
    "geometry": {
        "uri": "file:///artifacts/heatsink.step",
        "format": "step",
        "units": "mm",
    },
    "materials": {
        "air": {"name": "Air", "density": 1.225, "dynamic_viscosity": 1.81e-5}
    },
    "boundary_conditions": [
        {
            "patch_name": "inlet",
            "face_ids": [1],
            "bc_type": "velocity_inlet",
            "parameters": {"u_x": 2.0},
        },
        {
            "patch_name": "outlet",
            "face_ids": [2],
            "bc_type": "pressure_outlet",
            "parameters": {"p": 0.0},
        },
    ],
    "mesh": {"max_element_size": 2.0, "min_element_size": 0.5, "refinement_level": 2},
    "solver": {
        "steady_state": True,
        "max_iterations": 500,
        "turbulence_model": "kOmegaSST",
    },
}
r = requests.post(f"{BASE}/cases", json=good_spec, timeout=5)
assert r.status_code == 201, r.text
case_id = r.json()["id"]
print(f"4. Valid case created: {case_id} ✓")

# 5. Submit async job & poll queued -> running -> completed
r = requests.post(f"{BASE}/cases/{case_id}/jobs", timeout=5)
assert r.status_code == 202, r.text
job_id = r.json()["job_id"]
seen_statuses = [r.json()["status"]]

jr = {}
for _ in range(20):
    jr = requests.get(f"{BASE}/jobs/{job_id}", timeout=5).json()
    if jr["status"] != seen_statuses[-1]:
        seen_statuses.append(jr["status"])
    if jr["status"] in ("completed", "failed"):
        break
    time.sleep(0.5)

print("5. Job lifecycle:", " -> ".join(seen_statuses))
print("   Artifact URI:", jr.get("artifact_uri"))
assert jr.get("status") == "completed" and jr.get("artifact_uri"), f"Job failed: {jr}"

# 6. Download artifact via HTTP route
ar = requests.get(f"{BASE}/jobs/{job_id}/artifacts/metrics.json", timeout=5)
assert ar.status_code == 200, ar.text
print("6. Artifact downloaded via HTTP ✓")
print(ar.json())
