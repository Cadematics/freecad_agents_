#!/usr/bin/env bash
set -uo pipefail

cd "$(dirname "$0")"

# Source OpenFOAM v2606 environment (OpenFOAM bashrc requires set +e/+u)
set +e
set +u
# shellcheck disable=SC1091
source /usr/lib/openfoam/openfoam2606/etc/bashrc
set -euo pipefail

mkdir -p logs

# Auto-convert millimeter STLs (from cad/build_case.py) to meters for OpenFOAM
HS_STL="constant/triSurface/heatsink_solid.stl"
if [ -f "$HS_STL" ]; then
    HS_XMAX=$(surfaceCheck "$HS_STL" | awk '/Bounding Box/ {gsub(/[()]/, ""); print $7}')
    if awk -v x="$HS_XMAX" 'BEGIN { exit !(x > 1.0) }'; then
        echo "[0/4] Detected millimeter STLs (xmax=${HS_XMAX}); converting to meters..."
        for stl in constant/triSurface/*.stl; do
            base=$(basename "$stl")
            if [ "$base" = "fan_inlet.stl" ]; then
                # Scale mm->m and protrude 3 mm into the inlet plenum so snappyHexMesh cleanly cuts the circular patch
                FAN_YMAX=$(surfaceCheck "$stl" | awk '/Bounding Box/ {gsub(/[()]/, ""); print $8}')
                FAN_DY=$(awk -v y="$FAN_YMAX" 'BEGIN { printf "%.6f", -0.002 * y + 0.003 }')
                surfaceTransformPoints \
                    -read-scale "(0.001 0.003 0.001)" \
                    -translate "(0 ${FAN_DY} 0)" \
                    "$stl" "$stl" > logs/log.surfaceTransformPoints.fan_inlet 2>&1
            else
                surfaceTransformPoints \
                    -read-scale 0.001 \
                    "$stl" "$stl" > "logs/log.surfaceTransformPoints.${base%.stl}" 2>&1
            fi
        done
    fi
fi

echo "[1/4] Running blockMesh..."
blockMesh > logs/log.blockMesh 2>&1

echo "[2/4] Running snappyHexMesh -overwrite..."
snappyHexMesh -overwrite > logs/log.snappyHexMesh 2>&1

echo "[3/4] Running splitMeshRegions -cellZones -overwrite..."
splitMeshRegions -cellZones -overwrite > logs/log.splitMeshRegions 2>&1

echo "[4/4] Running chtMultiRegionSimpleFoam..."
chtMultiRegionSimpleFoam > logs/log.chtMultiRegionSimpleFoam 2>&1

echo "Done. Logs saved in $(pwd)/logs"
