"""Configuration schema for the heatsink CHT simulation and optimization pipeline."""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field, model_validator


class HeatsinkConfig(BaseModel):
    """Pydantic v2 configuration schema for heatsink, enclosure, and fan/airflow parameters."""

    model_config = ConfigDict(validate_assignment=True)

    # --- Heatsink geometry ---
    base_len_mm: float = Field(
        default=100.0,
        gt=0.0,
        description="Heatsink baseplate length along the airflow axis (mm).",
    )
    base_wid_mm: float = Field(
        default=80.0,
        gt=0.0,
        description="Heatsink baseplate width across the fin array (mm).",
    )
    base_thick_mm: float = Field(
        default=5.0,
        gt=0.0,
        description="Heatsink baseplate thickness (mm).",
    )
    fin_height_mm: float = Field(
        default=30.0,
        ge=15.0,
        le=50.0,
        description="Fin height measured from top of baseplate (mm).",
    )
    fin_spacing_mm: float = Field(
        default=3.0,
        ge=1.5,
        le=6.0,
        description="Channel gap spacing between adjacent fins (mm).",
    )
    fin_thickness_mm: float = Field(
        default=1.5,
        ge=0.8,
        le=3.0,
        description="Thickness of each fin (mm).",
    )

    # --- Enclosure geometry ---
    enc_height_mm: float = Field(
        default=65.0,
        gt=0.0,
        description="Internal enclosure height (mm).",
    )
    enc_len_mm: float = Field(
        default=140.0,
        gt=0.0,
        description="Internal enclosure length (mm).",
    )
    enc_wid_mm: float = Field(
        default=100.0,
        gt=0.0,
        description="Internal enclosure width (mm).",
    )

    # --- Fan, airflow, and thermal boundary conditions ---
    fan_diameter_mm: float = Field(
        default=60.0,
        gt=0.0,
        description="Fan rotor/inlet diameter (mm).",
    )
    fan_offset_x_mm: float = Field(
        default=0.0,
        ge=-25.0,
        le=25.0,
        description="Lateral offset of fan center from heatsink center (mm).",
    )
    inlet_velocity_ms: float = Field(
        default=2.5,
        ge=0.8,
        le=5.0,
        description="Fan inlet air velocity (m/s).",
    )
    ambient_temp_k: float = Field(
        default=298.15,
        gt=0.0,
        description="Ambient inlet air temperature (K).",
    )
    heat_power_w: float = Field(
        default=50.0,
        gt=0.0,
        description="Heat source power dissipated into the baseplate (W).",
    )

    @model_validator(mode="after")
    def validate_geometry(self) -> HeatsinkConfig:
        """Validate cross-field geometric constraints."""
        total_height = self.fin_height_mm + self.base_thick_mm
        max_allowed_height = self.enc_height_mm - 2.0
        if not (total_height < max_allowed_height):
            raise ValueError(
                f"Heatsink total height (fin_height_mm + base_thick_mm = {total_height:.2f} mm) "
                f"must be strictly less than enc_height_mm - 2.0 ({max_allowed_height:.2f} mm)."
            )

        min_width_for_two_fins = 2.0 * self.fin_thickness_mm + self.fin_spacing_mm
        if self.base_wid_mm < min_width_for_two_fins:
            raise ValueError(
                f"base_wid_mm ({self.base_wid_mm:.2f} mm) does not have enough width for at least 2 fins; "
                f"minimum required width is 2 * fin_thickness_mm + fin_spacing_mm = {min_width_for_two_fins:.2f} mm."
            )

        return self

    @property
    def num_fins(self) -> int:
        """Number of full fins that fit within base_wid_mm."""
        pitch = self.fin_thickness_mm + self.fin_spacing_mm
        return math.floor((self.base_wid_mm + self.fin_spacing_mm + 1e-9) / pitch)

    @property
    def top_clearance_mm(self) -> float:
        """Clearance between fin tips and enclosure ceiling (mm)."""
        return self.enc_height_mm - (self.fin_height_mm + self.base_thick_mm)
