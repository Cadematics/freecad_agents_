"""Tests for parametric CAD generation in cad/build_case.py."""

from pathlib import Path
import tempfile

import pytest

from cad.build_case import build_case
from config import HeatsinkConfig

EXPECTED_STLS = (
    "heatsink_solid.stl",
    "enclosure_fluid.stl",
    "fan_inlet.stl",
    "outlet.stl",
)


def test_build_case_default_in_tmp():
    cfg = HeatsinkConfig()
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="heatsink_cad_test_") as tmp_dir:
        out_dir = Path(tmp_dir)
        result = build_case(cfg, out_dir, verbose=False)

        assert result.fin_count == cfg.num_fins
        for filename in EXPECTED_STLS:
            stl_path = out_dir / filename
            assert stl_path.exists(), f"Missing {filename}"
            assert stl_path.stat().st_size > 0, f"Empty {filename}"
            assert result.meshes[filename].watertight is True

        # Check expected bounding box extents for heatsink and enclosure
        hs = result.meshes["heatsink_solid.stl"]
        assert hs.bounds_min_mm[2] == pytest.approx(0.0, abs=1e-2)
        assert hs.bounds_max_mm[2] == pytest.approx(cfg.base_thick_mm + cfg.fin_height_mm, abs=1e-2)
        assert hs.bounds_max_mm[1] - hs.bounds_min_mm[1] == pytest.approx(cfg.base_len_mm, abs=1e-2)

        enc = result.meshes["enclosure_fluid.stl"]
        assert enc.bounds_max_mm[0] - enc.bounds_min_mm[0] == pytest.approx(cfg.enc_wid_mm, abs=1e-2)
        assert enc.bounds_max_mm[1] - enc.bounds_min_mm[1] == pytest.approx(cfg.enc_len_mm, abs=1e-2)
        assert enc.bounds_max_mm[2] - enc.bounds_min_mm[2] == pytest.approx(cfg.enc_height_mm, abs=1e-2)


def test_build_case_extreme_fan_offset_and_flush_fins():
    # Tests clipped fan inlet at max offset (+25 mm) and exact 2-fin flush baseplate
    cfg = HeatsinkConfig(
        base_wid_mm=12.0,
        fin_height_mm=50.0,
        fin_spacing_mm=6.0,
        fin_thickness_mm=3.0,
        fan_offset_x_mm=25.0,
    )
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="heatsink_cad_edge_") as tmp_dir:
        out_dir = Path(tmp_dir)
        result = build_case(cfg, out_dir, verbose=False)

        assert result.fin_count == 2
        for filename in EXPECTED_STLS:
            stl_path = out_dir / filename
            assert stl_path.exists()
            assert stl_path.stat().st_size > 0
            assert result.meshes[filename].watertight is True

        # Fan inlet must stay clipped within enclosure X bounds [-enc_wid/2, +enc_wid/2]
        fan = result.meshes["fan_inlet.stl"]
        assert fan.bounds_max_mm[0] <= cfg.enc_wid_mm / 2.0 + 1e-2
        assert fan.bounds_min_mm[0] >= -cfg.enc_wid_mm / 2.0 - 1e-2
