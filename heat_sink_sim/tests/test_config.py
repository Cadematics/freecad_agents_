"""Unit tests for HeatsinkConfig Pydantic v2 schema."""

import pytest
from pydantic import ValidationError

from config import HeatsinkConfig


def test_default_config_is_valid():
    cfg = HeatsinkConfig()

    # Heatsink defaults
    assert cfg.base_len_mm == 100.0
    assert cfg.base_wid_mm == 80.0
    assert cfg.base_thick_mm == 5.0
    assert 15.0 <= cfg.fin_height_mm <= 50.0
    assert 1.5 <= cfg.fin_spacing_mm <= 6.0
    assert 0.8 <= cfg.fin_thickness_mm <= 3.0

    # Enclosure defaults
    assert cfg.enc_height_mm == 65.0
    assert cfg.enc_len_mm == 140.0
    assert cfg.enc_wid_mm == 100.0

    # Fan & airflow defaults
    assert cfg.fan_diameter_mm == 60.0
    assert -25.0 <= cfg.fan_offset_x_mm <= 25.0
    assert 0.8 <= cfg.inlet_velocity_ms <= 5.0
    assert cfg.ambient_temp_k == 298.15
    assert cfg.heat_power_w == 50.0

    # Derived properties
    assert cfg.num_fins >= 2
    assert cfg.top_clearance_mm > 2.0


def test_valid_lower_and_upper_bounds():
    low_cfg = HeatsinkConfig(
        fin_height_mm=15.0,
        fin_spacing_mm=1.5,
        fin_thickness_mm=0.8,
        fan_offset_x_mm=-25.0,
        inlet_velocity_ms=0.8,
    )
    assert low_cfg.fin_height_mm == 15.0
    assert low_cfg.fan_offset_x_mm == -25.0
    assert low_cfg.num_fins >= 2

    high_cfg = HeatsinkConfig(
        fin_height_mm=50.0,
        fin_spacing_mm=6.0,
        fin_thickness_mm=3.0,
        fan_offset_x_mm=25.0,
        inlet_velocity_ms=5.0,
    )
    assert high_cfg.fin_height_mm == 50.0
    assert high_cfg.fan_offset_x_mm == 25.0
    assert high_cfg.num_fins >= 2
    assert high_cfg.top_clearance_mm == pytest.approx(10.0)


def test_exact_minimum_width_for_two_fins_is_valid():
    # 2 * fin_thickness_mm + fin_spacing_mm = 2 * 3.0 + 6.0 = 12.0 mm
    cfg = HeatsinkConfig(
        base_wid_mm=12.0,
        fin_thickness_mm=3.0,
        fin_spacing_mm=6.0,
    )
    assert cfg.num_fins == 2


def test_height_clearance_just_valid():
    # fin_height_mm + base_thick_mm = 55.0 < 57.01 - 2.0 = 55.01
    cfg = HeatsinkConfig(
        fin_height_mm=50.0,
        base_thick_mm=5.0,
        enc_height_mm=57.01,
    )
    assert cfg.top_clearance_mm == pytest.approx(2.01)


@pytest.mark.parametrize(
    "overrides",
    [
        {"fin_height_mm": 14.9},
        {"fin_height_mm": 50.1},
        {"fin_spacing_mm": 1.4},
        {"fin_spacing_mm": 6.1},
        {"fin_thickness_mm": 0.7},
        {"fin_thickness_mm": 3.1},
        {"fan_offset_x_mm": -25.1},
        {"fan_offset_x_mm": 25.1},
        {"inlet_velocity_ms": 0.79},
        {"inlet_velocity_ms": 5.01},
        {"base_len_mm": 0.0},
        {"base_wid_mm": -10.0},
        {"base_thick_mm": 0.0},
        {"enc_height_mm": 0.0},
        {"enc_len_mm": -5.0},
        {"enc_wid_mm": 0.0},
        {"fan_diameter_mm": 0.0},
        {"ambient_temp_k": 0.0},
        {"heat_power_w": -1.0},
    ],
)
def test_out_of_range_field_values_fail(overrides):
    with pytest.raises(ValidationError):
        HeatsinkConfig(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        # Exactly equal to enc_height_mm - 2.0 (must be strictly less)
        {"fin_height_mm": 50.0, "base_thick_mm": 5.0, "enc_height_mm": 57.0},
        # Exceeds enc_height_mm - 2.0 by thick baseplate
        {"fin_height_mm": 45.0, "base_thick_mm": 19.0, "enc_height_mm": 65.0},
        # Exceeds enclosure height altogether
        {"fin_height_mm": 50.0, "base_thick_mm": 20.0, "enc_height_mm": 65.0},
    ],
)
def test_invalid_height_clearance_fails(overrides):
    with pytest.raises(ValidationError, match="Heatsink total height"):
        HeatsinkConfig(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        # Requires 2 * 3.0 + 6.0 = 12.0 mm
        {"base_wid_mm": 11.99, "fin_thickness_mm": 3.0, "fin_spacing_mm": 6.0},
        # Requires 2 * 1.5 + 3.0 = 6.0 mm
        {"base_wid_mm": 5.0, "fin_thickness_mm": 1.5, "fin_spacing_mm": 3.0},
        # Requires 2 * 0.8 + 1.5 = 3.1 mm
        {"base_wid_mm": 3.0, "fin_thickness_mm": 0.8, "fin_spacing_mm": 1.5},
    ],
)
def test_insufficient_width_for_two_fins_fails(overrides):
    with pytest.raises(ValidationError, match="at least 2 fins"):
        HeatsinkConfig(**overrides)


def test_assignment_revalidates_geometry():
    cfg = HeatsinkConfig()
    with pytest.raises(ValidationError, match="Heatsink total height"):
        cfg.enc_height_mm = 37.0  # 30 + 5 == 37 - 2, violates strict '<'
