from enum import Enum
from typing import Dict, List, Optional, Literal
from pydantic import BaseModel, Field, model_validator


class PhysicsType(str, Enum):
    CFD = "CFD"
    FEA = "FEA"
    CHT = "CHT"


class GeometrySpec(BaseModel):
    uri: str = Field(..., description="Artifact URI, e.g. file:///artifacts/part.step")
    format: Literal["step", "iges", "stl", "parametric"] = "step"
    units: Literal["mm", "m"] = "mm"


class MaterialSpec(BaseModel):
    name: str
    density: float = Field(..., gt=0, description="kg/m^3")
    # Fluid properties (required for CFD/CHT)
    dynamic_viscosity: Optional[float] = Field(None, gt=0, description="Pa*s")
    # Solid properties (required for FEA/CHT)
    youngs_modulus: Optional[float] = Field(None, gt=0, description="Pa")
    poissons_ratio: Optional[float] = Field(None, gt=-1.0, lt=0.5)
    # Thermal properties
    thermal_conductivity: Optional[float] = Field(None, gt=0, description="W/(m*K)")
    specific_heat: Optional[float] = Field(None, gt=0, description="J/(kg*K)")


class BoundaryCondition(BaseModel):
    patch_name: str
    face_ids: List[int] = Field(..., min_length=1)
    bc_type: Literal[
        "velocity_inlet",
        "pressure_outlet",
        "wall",
        "fixed_support",
        "force",
        "heat_flux",
        "temperature",
    ]
    parameters: Dict[str, float] = Field(default_factory=dict)


class MeshSpec(BaseModel):
    max_element_size: float = Field(..., gt=0)
    min_element_size: Optional[float] = Field(None, gt=0)
    refinement_level: int = Field(default=1, ge=0, le=5)
    boundary_layers: int = Field(default=0, ge=0, le=20)

    @model_validator(mode="after")
    def check_sizes(self):
        if self.min_element_size is not None and self.min_element_size > self.max_element_size:
            raise ValueError("min_element_size cannot be greater than max_element_size")
        return self


class SolverSettings(BaseModel):
    steady_state: bool = True
    max_iterations: int = Field(default=500, gt=0, le=100000)
    convergence_tolerance: float = Field(default=1e-5, gt=0)
    turbulence_model: Optional[Literal["laminar", "kOmegaSST", "kEpsilon"]] = None


class CaseSpec(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    name: str = Field(..., min_length=1, max_length=120)
    physics_type: PhysicsType
    geometry: GeometrySpec
    materials: Dict[str, MaterialSpec] = Field(..., min_length=1)
    boundary_conditions: List[BoundaryCondition] = Field(..., min_length=1)
    mesh: MeshSpec
    solver: SolverSettings

    @model_validator(mode="after")
    def validate_physics_requirements(self):
        # Ensure at least one material has required properties for the chosen physics
        if self.physics_type in (PhysicsType.CFD, PhysicsType.CHT):
            if not any(m.dynamic_viscosity is not None for m in self.materials.values()):
                raise ValueError("CFD/CHT cases require dynamic_viscosity on at least one material.")
        if self.physics_type in (PhysicsType.FEA, PhysicsType.CHT):
            if not any(m.youngs_modulus is not None for m in self.materials.values()):
                raise ValueError("FEA/CHT cases require youngs_modulus on at least one material.")
        return self