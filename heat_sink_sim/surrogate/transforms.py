"""Target transforms for Gaussian Process surrogate training and inference."""

from __future__ import annotations

import numpy as np

SUPPORTED_TRANSFORMS: tuple[str, ...] = ("none", "log", "signed_log1p")


def forward_transform(y: np.ndarray, transform: str) -> np.ndarray:
    """Apply a named monotonic target transform."""
    arr = np.asarray(y, dtype=float)
    if transform == "none":
        return arr.copy()
    if transform == "log":
        if np.any(arr <= 0.0):
            raise ValueError(
                f"Cannot apply 'log' transform to non-positive values (min={float(np.min(arr)):.6g})."
            )
        return np.log(arr)
    if transform == "signed_log1p":
        return np.sign(arr) * np.log1p(np.abs(arr))
    raise ValueError(
        f"Unsupported transform {transform!r}; expected one of {SUPPORTED_TRANSFORMS}."
    )


def inverse_transform(z: np.ndarray, transform: str) -> np.ndarray:
    """Invert a named monotonic target transform."""
    arr = np.asarray(z, dtype=float)
    if transform == "none":
        return arr.copy()
    if transform == "log":
        return np.exp(arr)
    if transform == "signed_log1p":
        return np.sign(arr) * np.expm1(np.abs(arr))
    raise ValueError(
        f"Unsupported transform {transform!r}; expected one of {SUPPORTED_TRANSFORMS}."
    )
