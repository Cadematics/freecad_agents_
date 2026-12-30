"""
poc_test.py
Minimal CPU Proof-of-Concept:
LHS DoE -> Heatsink+Enclosure+Fan Proxy -> GP Surrogates -> Validation -> Pareto Optimization
"""

import numpy as np
import pandas as pd
from scipy.stats import qmc
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

# ---------------------------------------------------------------------------
# 1. Parameter Space (Heatsink + Enclosure + Fan)
# ---------------------------------------------------------------------------
PARAM_BOUNDS = {
    "fin_height_mm": (15.0, 50.0),      # H_f
    "fin_spacing_mm": (1.5, 6.0),       # s
    "fin_thickness_mm": (0.8, 3.0),     # t_f
    "inlet_velocity_ms": (0.8, 5.0),    # U_in
    "fan_offset_x_mm": (-25.0, 25.0),   # Fan center offset from heatsink center
}
PARAM_NAMES = list(PARAM_BOUNDS.keys())
LOWER = np.array([b[0] for b in PARAM_BOUNDS.values()])
UPPER = np.array([b[1] for b in PARAM_BOUNDS.values()])

# Fixed enclosure & baseplate geometry for PoC
BASE_LEN_MM = 100.0
BASE_WID_MM = 80.0
BASE_THICK_MM = 5.0
ENC_HEIGHT_MM = 65.0
K_AL = 205.0  # Aluminum thermal conductivity (W/m*K)
K_AIR = 0.026
RHO_AIR = 1.18
MU_AIR = 1.85e-5


# ---------------------------------------------------------------------------
# 2. Ground-Truth Physics Proxy (Replace later with OpenFOAM CHT)
# ---------------------------------------------------------------------------
def evaluate_physics(params: np.ndarray) -> tuple[float, float]:
    """
    Returns (R_th [C/W], dP [Pa]) for a single parameter vector:
    [fin_height_mm, fin_spacing_mm, fin_thickness_mm, inlet_velocity_ms, fan_offset_x_mm]
    """
    H_f, s, t_f, U_in, fan_off_x = params

    # Convert to meters
    H = H_f * 1e-3
    s_m = s * 1e-3
    t_m = t_f * 1e-3
    L = BASE_LEN_MM * 1e-3
    W = BASE_WID_MM * 1e-3
    t_b = BASE_THICK_MM * 1e-3
    H_enc = ENC_HEIGHT_MM * 1e-3

    # Number of fins & channel velocity (accounting for bypass above fins)
    pitch = s_m + t_m
    N_fins = max(2, int(W / pitch))
    A_channel = (N_fins - 1) * s_m * H
    A_bypass = max(1e-5, W * max(0.002, H_enc - t_b - H))
    # Simple flow split approximation (more spacing -> less bypass)
    flow_frac = A_channel / (A_channel + 1.35 * A_bypass)
    U_ch = max(0.15, U_in * flow_frac * (W * H_enc) / max(1e-5, A_channel))

    # Misalignment penalty from fan offset (reduces effective impingement)
    align_factor = np.exp(-0.5 * (fan_off_x / 30.0) ** 2)
    U_eff = U_ch * (0.65 + 0.35 * align_factor)

    # Hydraulic diameter & Reynolds number
    D_h = (2.0 * s_m * H) / (s_m + H)
    Re = RHO_AIR * U_eff * D_h / MU_AIR

    # Nusselt correlation (developing laminar / transitional blend)
    Pr = 0.71
    Nu_lam = 3.66 + (0.0668 * (D_h / L) * Re * Pr) / (
        1.0 + 0.04 * ((D_h / L) * Re * Pr) ** (2.0 / 3.0)
    )
    Nu_turb = 0.023 * (max(Re, 1.0) ** 0.8) * (Pr ** 0.4)
    w_turb = np.clip((Re - 2300.0) / 1500.0, 0.0, 1.0)
    Nu = (1.0 - w_turb) * Nu_lam + w_turb * Nu_turb
    h_conv = Nu * K_AIR / D_h

    # Fin efficiency & total thermal resistance
    m_fin = np.sqrt(2.0 * h_conv / (K_AL * t_m))
    eta_f = np.tanh(m_fin * H) / max(1e-6, m_fin * H)
    A_fins = 2.0 * N_fins * H * L
    A_base_exp = max(0.0, W - N_fins * t_m) * L
    A_eff = A_base_exp + eta_f * A_fins

    R_conv = 1.0 / (h_conv * A_eff)
    R_cond = t_b / (K_AL * W * L)
    R_spread = 0.04 * (1.0 - align_factor)  # Extra penalty if fan misses center
    R_th = R_cond + R_conv + R_spread

    # Pressure drop (channel friction + minor entry/exit + offset loss)
    f_fric = (96.0 / max(Re, 10.0)) if Re < 2300 else (0.316 / (Re ** 0.25))
    dP_ch = (f_fric * (L / D_h) + 1.1) * 0.5 * RHO_AIR * (U_eff ** 2)
    dP_offset = 0.35 * (abs(fan_off_x) / 25.0) * 0.5 * RHO_AIR * (U_in ** 2)
    dP = dP_ch + dP_offset

    return float(R_th), float(dP)


# ---------------------------------------------------------------------------
# 3. Generate LHS Dataset
# ---------------------------------------------------------------------------
def generate_dataset(n_samples: int = 30, seed: int = 42) -> pd.DataFrame:
    sampler = qmc.LatinHypercube(d=len(PARAM_NAMES), seed=seed)
    unit_samples = sampler.random(n=n_samples)
    scaled_samples = qmc.scale(unit_samples, LOWER, UPPER)

    rows = []
    for x in scaled_samples:
        r_th, dp = evaluate_physics(x)
        row = {name: float(val) for name, val in zip(PARAM_NAMES, x)}
        row["R_th_C_W"] = r_th
        row["dP_Pa"] = dp
        rows.append(row)

    df = pd.DataFrame(rows)
    df.to_csv("poc_dataset.csv", index=False)
    return df


# ---------------------------------------------------------------------------
# 4. Train & Validate Gaussian Process Surrogates
# ---------------------------------------------------------------------------
def train_gp(X_train: np.ndarray, y_train: np.ndarray) -> GaussianProcessRegressor:
    kernel = (
        ConstantKernel(1.0, (1e-2, 1e3))
        * Matern(length_scale=np.ones(X_train.shape[1]), nu=2.5)
        + WhiteKernel(noise_level=1e-4, noise_level_bounds=(1e-6, 1e-1))
    )
    gp = GaussianProcessRegressor(
        kernel=kernel,
        n_restarts_optimizer=10,
        normalize_y=True,
        random_state=42,
    )
    gp.fit(X_train, y_train)
    return gp


def evaluate_gp(name: str, gp: GaussianProcessRegressor, X_test: np.ndarray, y_test: np.ndarray):
    mu, std = gp.predict(X_test, return_std=True)
    r2 = r2_score(y_test, mu)
    rmse = root_mean_squared_error(y_test, mu)
    rel_err = np.mean(np.abs(y_test - mu) / np.maximum(np.abs(y_test), 1e-8)) * 100.0
    in_2sigma = np.mean(np.abs(y_test - mu) <= 2.0 * std) * 100.0

    print(f"\n[{name} Validation]")
    print(f"  R^2             : {r2:.4f}   (Target > 0.90)")
    print(f"  RMSE            : {rmse:.4f}")
    print(f"  Mean Rel Error  : {rel_err:.2f}%")
    print(f"  Within ±2σ      : {in_2sigma:.1f}%  (Calibrated ~95%)")


# ---------------------------------------------------------------------------
# 5. Fast Pareto Search & Ground-Truth Verification
# ---------------------------------------------------------------------------
def find_pareto_candidates(
    scaler: StandardScaler,
    gp_rth: GaussianProcessRegressor,
    gp_dp: GaussianProcessRegressor,
    n_candidates: int = 5000,
    seed: int = 123,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    X_cand = rng.uniform(LOWER, UPPER, size=(n_candidates, len(PARAM_NAMES)))
    X_cand_s = scaler.transform(X_cand)

    rth_mu, rth_std = gp_rth.predict(X_cand_s, return_std=True)
    dp_mu, dp_std = gp_dp.predict(X_cand_s, return_std=True)

    # Normalize objectives to [0, 1] and score a balanced trade-off (60% thermal, 40% dP)
    rth_norm = (rth_mu - rth_mu.min()) / (rth_mu.max() - rth_mu.min() + 1e-9)
    dp_norm = (dp_mu - dp_mu.min()) / (dp_mu.max() - dp_mu.min() + 1e-9)
    score = 0.6 * rth_norm + 0.4 * dp_norm

    top_idx = np.argsort(score)[:3]
    rows = []
    for idx in top_idx:
        row = {name: float(X_cand[idx, j]) for j, name in enumerate(PARAM_NAMES)}
        row["pred_R_th"] = float(rth_mu[idx])
        row["std_R_th"] = float(rth_std[idx])
        row["pred_dP"] = float(dp_mu[idx])
        row["std_dP"] = float(dp_std[idx])
        row["score"] = float(score[idx])
        rows.append(row)
    return pd.DataFrame(rows)


def main():
    print("=== 1. Generating 30 LHS Samples ===")
    df = generate_dataset(n_samples=30, seed=42)
    print(f"Saved poc_dataset.csv ({len(df)} rows)")

    X = df[PARAM_NAMES].values
    y_rth = df["R_th_C_W"].values
    y_dp = df["dP_Pa"].values

    X_train, X_test, yr_train, yr_test, yp_train, yp_test = train_test_split(
        X, y_rth, y_dp, test_size=0.2, random_state=42
    )

    scaler = StandardScaler()
    X_train_s = scaler.fit_transform(X_train)
    X_test_s = scaler.transform(X_test)

    print("\n=== 2. Training Gaussian Process Surrogates ===")
    gp_rth = train_gp(X_train_s, yr_train)
    gp_dp = train_gp(X_train_s, yp_train)

    evaluate_gp("R_th (C/W)", gp_rth, X_test_s, yr_test)
    evaluate_gp("dP (Pa)", gp_dp, X_test_s, yp_test)

    print("\n=== 3. Running Multi-Objective Search (5,000 candidates) ===")
    top3 = find_pareto_candidates(scaler, gp_rth, gp_dp, n_candidates=5000)
    print(top3.to_string(index=False, float_format=lambda v: f"{v:.3f}"))

    print("\n=== 4. Verifying #1 Candidate Against Ground-Truth Physics ===")
    best = top3.iloc[0]
    best_x = np.array([best[name] for name in PARAM_NAMES])
    true_rth, true_dp = evaluate_physics(best_x)
    print(
        f"  R_th -> Predicted: {best['pred_R_th']:.4f} ± {2*best['std_R_th']:.4f} C/W | "
        f"True: {true_rth:.4f} C/W"
    )
    print(
        f"  dP   -> Predicted: {best['pred_dP']:.4f} ± {2*best['std_dP']:.4f} Pa  | "
        f"True: {true_dp:.4f} Pa"
    )


if __name__ == "__main__":
    main()

