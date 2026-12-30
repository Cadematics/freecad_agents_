import * as THREE from 'three';

export interface DomainTransform {
  lx: number;
  ly: number;
  lz: number;
  cx: number;
  cy: number;
  cz: number;
  scale: number; // viewport units per meter
}

export interface SphereMeters {
  cx: number;
  cy: number;
  cz: number;
  radius: number;
}

export interface SlicePlaneTransform {
  centerVp: [number, number, number];
  quaternion: [number, number, number, number]; // [x, y, z, w]
  widthVp: number;
  heightVp: number;
}

export type StreamlineSeedMode = 'rake' | 'grid';
export type StreamlineColorMode = 'velocity' | 'solid';

export interface StreamlineOptions {
  enabled: boolean;
  seedCount: number;
  seedMode: StreamlineSeedMode;
  stepSizeM: number;
  maxSteps: number;
  colorMode: StreamlineColorMode;
}

export interface IdwSampleOut {
  valid: boolean;
  value: number;
  vx: number;
  vy: number;
  vz: number;
}

/**
 * Compute the canonical meters <-> viewport transform for a wind tunnel domain.
 */
export function buildDomainTransform(lx: number, ly: number, lz: number): DomainTransform {
  const safeLx = Math.max(0.001, lx);
  const safeLy = Math.max(0.001, ly);
  const safeLz = Math.max(0.001, lz);
  const scale = 3.5 / Math.max(safeLx, safeLy, safeLz);
  return {
    lx: safeLx,
    ly: safeLy,
    lz: safeLz,
    cx: safeLx * 0.5,
    cy: safeLy * 0.5,
    cz: safeLz * 0.5,
    scale,
  };
}

/**
 * Map a scalar value to RGB using the existing SimoSim blue -> red HSL rainbow colormap.
 */
export function sampleRainbowColor(val: number, fMin: number, fSpan: number, out: THREE.Color) {
  const tNorm = 1 - Math.max(0, Math.min(1, (val - fMin) / (fSpan || 1)));
  out.setHSL(tNorm * 0.66, 0.85, 0.52);
}

/**
 * Compact CSR uniform 3D spatial hash over CFD cell centers (in physical meters)
 * for fast real-time inverse-distance weighting (IDW) interpolation on arbitrary slice planes.
 */
export class SpatialFieldIndex {
  readonly count: number;
  readonly posM: Float32Array;
  readonly values: Float32Array;
  readonly vectors: Float32Array | null;

  readonly minX: number;
  readonly minY: number;
  readonly minZ: number;
  readonly maxX: number;
  readonly maxY: number;
  readonly maxZ: number;

  private readonly gx: number;
  private readonly gy: number;
  private readonly gz: number;
  private readonly invDx: number;
  private readonly invDy: number;
  private readonly invDz: number;
  private readonly maxCellSize: number;
  private readonly offsets: Int32Array;
  private readonly indices: Int32Array;

  // Scratch buffers for zero-allocation top-K IDW queries
  private readonly topD2 = new Float64Array(8);
  private readonly topIdx = new Int32Array(8);

  constructor(
    positionsMm: [number, number, number][],
    values: number[],
    vectors?: [number, number, number][]
  ) {
    const n = positionsMm.length;
    this.count = n;
    this.posM = new Float32Array(n * 3);
    this.values = new Float32Array(n);
    this.vectors = vectors && vectors.length === n ? new Float32Array(n * 3) : null;

    let minX = Infinity, minY = Infinity, minZ = Infinity;
    let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;

    for (let i = 0; i < n; i++) {
      const x = positionsMm[i][0] * 0.001;
      const y = positionsMm[i][1] * 0.001;
      const z = positionsMm[i][2] * 0.001;
      this.posM[i * 3] = x;
      this.posM[i * 3 + 1] = y;
      this.posM[i * 3 + 2] = z;
      this.values[i] = values[i];

      if (this.vectors && vectors) {
        this.vectors[i * 3] = vectors[i][0];
        this.vectors[i * 3 + 1] = vectors[i][1];
        this.vectors[i * 3 + 2] = vectors[i][2];
      }

      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
      if (z < minZ) minZ = z;
      if (z > maxZ) maxZ = z;
    }

    if (n === 0) {
      minX = minY = minZ = 0;
      maxX = maxY = maxZ = 1;
    }

    this.minX = minX;
    this.minY = minY;
    this.minZ = minZ;
    this.maxX = maxX;
    this.maxY = maxY;
    this.maxZ = maxZ;

    const spanX = Math.max(1e-6, maxX - minX);
    const spanY = Math.max(1e-6, maxY - minY);
    const spanZ = Math.max(1e-6, maxZ - minZ);
    const vol = spanX * spanY * spanZ;
    const idealH = Math.cbrt((vol / Math.max(1, n)) * 8);

    const clampDim = (span: number) => Math.max(2, Math.min(48, Math.round(span / Math.max(1e-6, idealH))));
    this.gx = clampDim(spanX);
    this.gy = clampDim(spanY);
    this.gz = clampDim(spanZ);

    const dx = spanX / this.gx;
    const dy = spanY / this.gy;
    const dz = spanZ / this.gz;
    this.invDx = 1.0 / dx;
    this.invDy = 1.0 / dy;
    this.invDz = 1.0 / dz;
    this.maxCellSize = Math.max(dx, dy, dz);

    const totalCells = this.gx * this.gy * this.gz;
    const counts = new Int32Array(totalCells);

    for (let i = 0; i < n; i++) {
      const cid = this.cellIndex(this.posM[i * 3], this.posM[i * 3 + 1], this.posM[i * 3 + 2]);
      counts[cid]++;
    }

    const offsets = new Int32Array(totalCells + 1);
    for (let c = 0; c < totalCells; c++) {
      offsets[c + 1] = offsets[c] + counts[c];
    }

    const cursor = offsets.slice(0, totalCells);
    const indices = new Int32Array(n);
    for (let i = 0; i < n; i++) {
      const cid = this.cellIndex(this.posM[i * 3], this.posM[i * 3 + 1], this.posM[i * 3 + 2]);
      indices[cursor[cid]++] = i;
    }

    this.offsets = offsets;
    this.indices = indices;
  }

  private cellIndex(x: number, y: number, z: number): number {
    const ix = Math.max(0, Math.min(this.gx - 1, Math.floor((x - this.minX) * this.invDx)));
    const iy = Math.max(0, Math.min(this.gy - 1, Math.floor((y - this.minY) * this.invDy)));
    const iz = Math.max(0, Math.min(this.gz - 1, Math.floor((z - this.minZ) * this.invDz)));
    return (ix * this.gy + iy) * this.gz + iz;
  }

  /**
   * Inverse-distance weighted (IDW, power=2) interpolation over up to K nearest neighbors
   * within the local hash neighborhood. Writes results into `out` (zero allocations).
   */
  sampleIDW(x: number, y: number, z: number, out: IdwSampleOut, kMax = 6): boolean {
    if (this.count === 0) {
      out.valid = false;
      return false;
    }

    const pad = this.maxCellSize * 1.5;
    if (
      x < this.minX - pad || x > this.maxX + pad ||
      y < this.minY - pad || y > this.maxY + pad ||
      z < this.minZ - pad || z > this.maxZ + pad
    ) {
      out.valid = false;
      return false;
    }

    const k = Math.min(kMax, 8);
    const cx = Math.max(0, Math.min(this.gx - 1, Math.floor((x - this.minX) * this.invDx)));
    const cy = Math.max(0, Math.min(this.gy - 1, Math.floor((y - this.minY) * this.invDy)));
    const cz = Math.max(0, Math.min(this.gz - 1, Math.floor((z - this.minZ) * this.invDz)));

    const posM = this.posM;
    const offsets = this.offsets;
    const indices = this.indices;
    const topD2 = this.topD2;
    const topIdx = this.topIdx;

    let found = 0;

    for (let radius = 1; radius <= 2; radius++) {
      found = 0;
      const ix0 = Math.max(0, cx - radius);
      const ix1 = Math.min(this.gx - 1, cx + radius);
      const iy0 = Math.max(0, cy - radius);
      const iy1 = Math.min(this.gy - 1, cy + radius);
      const iz0 = Math.max(0, cz - radius);
      const iz1 = Math.min(this.gz - 1, cz + radius);

      for (let ix = ix0; ix <= ix1; ix++) {
        const xOff = ix * this.gy;
        for (let iy = iy0; iy <= iy1; iy++) {
          const xyOff = (xOff + iy) * this.gz;
          for (let iz = iz0; iz <= iz1; iz++) {
            const cid = xyOff + iz;
            const start = offsets[cid];
            const end = offsets[cid + 1];
            for (let p = start; p < end; p++) {
              const idx = indices[p];
              const dx = x - posM[idx * 3];
              const dy = y - posM[idx * 3 + 1];
              const dz = z - posM[idx * 3 + 2];
              const d2 = dx * dx + dy * dy + dz * dz;

              if (found < k) {
                let pos = found++;
                while (pos > 0 && d2 < topD2[pos - 1]) {
                  topD2[pos] = topD2[pos - 1];
                  topIdx[pos] = topIdx[pos - 1];
                  pos--;
                }
                topD2[pos] = d2;
                topIdx[pos] = idx;
              } else if (d2 < topD2[k - 1]) {
                let pos = k - 1;
                while (pos > 0 && d2 < topD2[pos - 1]) {
                  topD2[pos] = topD2[pos - 1];
                  topIdx[pos] = topIdx[pos - 1];
                  pos--;
                }
                topD2[pos] = d2;
                topIdx[pos] = idx;
              }
            }
          }
        }
      }

      if (found > 0) break;
    }

    if (found === 0) {
      out.valid = false;
      return false;
    }

    const maxAllowedD2 = (this.maxCellSize * 2.75) ** 2;
    if (topD2[0] > maxAllowedD2) {
      out.valid = false;
      return false;
    }

    // Exact hit shortcut
    if (topD2[0] < 1e-14) {
      const idx = topIdx[0];
      out.valid = true;
      out.value = this.values[idx];
      if (this.vectors) {
        out.vx = this.vectors[idx * 3];
        out.vy = this.vectors[idx * 3 + 1];
        out.vz = this.vectors[idx * 3 + 2];
      } else {
        out.vx = 0;
        out.vy = 0;
        out.vz = 0;
      }
      return true;
    }

    let wSum = 0;
    let vSum = 0;
    let vxSum = 0;
    let vySum = 0;
    let vzSum = 0;
    const vecs = this.vectors;

    for (let i = 0; i < found; i++) {
      const idx = topIdx[i];
      const w = 1.0 / topD2[i];
      wSum += w;
      vSum += w * this.values[idx];
      if (vecs) {
        vxSum += w * vecs[idx * 3];
        vySum += w * vecs[idx * 3 + 1];
        vzSum += w * vecs[idx * 3 + 2];
      }
    }

    const invW = 1.0 / wSum;
    out.valid = true;
    out.value = vSum * invW;
    out.vx = vxSum * invW;
    out.vy = vySum * invW;
    out.vz = vzSum * invW;
    return true;
  }
}

export interface SliceBuffers {
  geometry: THREE.BufferGeometry;
  resolution: number;
  mask: Uint8Array;
  indexArray: Uint32Array;
}

/**
 * Allocate a reusable unit-square PlaneGeometry ([-0.5, 0.5] x [-0.5, 0.5]) with
 * RGBA vertex colors, scalar attribute, and a preallocated dynamic index buffer.
 */
export function createInteractiveSliceBuffers(resolution: number): SliceBuffers {
  const res = Math.max(8, Math.min(120, Math.round(resolution)));
  const cols = res + 1;
  const rows = res + 1;
  const vCount = cols * rows;

  const positions = new Float32Array(vCount * 3);
  const colors = new Float32Array(vCount * 4);
  const scalars = new Float32Array(vCount);
  const mask = new Uint8Array(vCount);

  let ptr = 0;
  for (let iy = 0; iy < rows; iy++) {
    const v = iy / res - 0.5;
    for (let ix = 0; ix < cols; ix++) {
      const u = ix / res - 0.5;
      positions[ptr * 3] = u;
      positions[ptr * 3 + 1] = v;
      positions[ptr * 3 + 2] = 0;
      ptr++;
    }
  }

  const maxIndices = res * res * 6;
  const indexArray = new Uint32Array(maxIndices);

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute('color', new THREE.BufferAttribute(colors, 4));
  geometry.setAttribute('scalar', new THREE.BufferAttribute(scalars, 1));
  geometry.setIndex(new THREE.BufferAttribute(indexArray, 1));
  geometry.setDrawRange(0, 0);

  return { geometry, resolution: res, mask, indexArray };
}

/**
 * Resample the active scalar field onto the transformed slice plane in real time using IDW,
 * masking out vertices inside the sphere or outside the tunnel domain.
 */
export function updateInteractiveSliceGeometry(
  buffers: SliceBuffers,
  spatialIndex: SpatialFieldIndex,
  domain: DomainTransform,
  plane: SlicePlaneTransform,
  sphere: SphereMeters | null,
  fMin: number,
  fMax: number
): void {
  const { geometry, resolution: res, mask, indexArray } = buffers;
  const cols = res + 1;
  const rows = res + 1;

  const q = new THREE.Quaternion(
    plane.quaternion[0],
    plane.quaternion[1],
    plane.quaternion[2],
    plane.quaternion[3]
  ).normalize();

  const uAxis = new THREE.Vector3(1, 0, 0).applyQuaternion(q);
  const vAxis = new THREE.Vector3(0, 1, 0).applyQuaternion(q);

  const [cxVp, cyVp, czVp] = plane.centerVp;
  const invScale = 1.0 / domain.scale;
  const wVp = Math.max(0.02, plane.widthVp);
  const hVp = Math.max(0.02, plane.heightVp);

  const posAttr = geometry.getAttribute('position') as THREE.BufferAttribute;
  const colorAttr = geometry.getAttribute('color') as THREE.BufferAttribute;
  const scalarAttr = geometry.getAttribute('scalar') as THREE.BufferAttribute;
  const colors = colorAttr.array as Float32Array;
  const scalars = scalarAttr.array as Float32Array;

  const fSpan = fMax - fMin || 1;
  const tmpColor = new THREE.Color();
  const sample: IdwSampleOut = { valid: false, value: 0, vx: 0, vy: 0, vz: 0 };

  // Tight domain bounds so dragging the slice outside the tunnel immediately masks out points
  const epsX = domain.lx * 1e-4;
  const epsY = domain.ly * 1e-4;
  const epsZ = domain.lz * 1e-4;
  const r2 = sphere ? sphere.radius * sphere.radius : -1;

  let vi = 0;
  for (let iy = 0; iy < rows; iy++) {
    const vLocal = (iy / res - 0.5) * hVp;
    const baseVx = cxVp + vLocal * vAxis.x;
    const baseVy = cyVp + vLocal * vAxis.y;
    const baseVz = czVp + vLocal * vAxis.z;

    for (let ix = 0; ix < cols; ix++) {
      const uLocal = (ix / res - 0.5) * wVp;
      const pxM = (baseVx + uLocal * uAxis.x) * invScale + domain.cx;
      const pyM = (baseVy + uLocal * uAxis.y) * invScale + domain.cy;
      const pzM = (baseVz + uLocal * uAxis.z) * invScale + domain.cz;

      let inside =
        pxM >= -epsX && pxM <= domain.lx + epsX &&
        pyM >= -epsY && pyM <= domain.ly + epsY &&
        pzM >= -epsZ && pzM <= domain.lz + epsZ;

      if (inside && sphere) {
        const sdx = pxM - sphere.cx;
        const sdy = pyM - sphere.cy;
        const sdz = pzM - sphere.cz;
        if (sdx * sdx + sdy * sdy + sdz * sdz < r2) {
          inside = false;
        }
      }

      if (inside && spatialIndex.sampleIDW(pxM, pyM, pzM, sample)) {
        mask[vi] = 1;
        scalars[vi] = sample.value;
        sampleRainbowColor(sample.value, fMin, fSpan, tmpColor);
        colors[vi * 4] = tmpColor.r;
        colors[vi * 4 + 1] = tmpColor.g;
        colors[vi * 4 + 2] = tmpColor.b;
        colors[vi * 4 + 3] = 1.0;
      } else {
        mask[vi] = 0;
        scalars[vi] = Number.NaN;
        colors[vi * 4] = 0;
        colors[vi * 4 + 1] = 0;
        colors[vi * 4 + 2] = 0;
        colors[vi * 4 + 3] = 0.0;
      }
      vi++;
    }
  }

  // Emit only fluid triangles (cleanly cutting out sphere & out-of-domain regions)
  let ptr = 0;
  for (let iy = 0; iy < res; iy++) {
    const row0 = iy * cols;
    const row1 = row0 + cols;
    for (let ix = 0; ix < res; ix++) {
      const a = row0 + ix;
      const b = a + 1;
      const c = row1 + ix;
      const d = c + 1;

      if (mask[a] && mask[b] && mask[c]) {
        indexArray[ptr++] = a;
        indexArray[ptr++] = b;
        indexArray[ptr++] = c;
      }
      if (mask[b] && mask[d] && mask[c]) {
        indexArray[ptr++] = b;
        indexArray[ptr++] = d;
        indexArray[ptr++] = c;
      }
    }
  }

  geometry.setDrawRange(0, ptr);
  posAttr.needsUpdate = true;
  colorAttr.needsUpdate = true;
  scalarAttr.needsUpdate = true;
  if (geometry.index) {
    geometry.index.needsUpdate = true;
  }
}

/**
 * Compute RK4 streamlines restricted to the active 3D slice plane by projecting
 * interpolated 3D velocities onto the plane tangent space: v_t = v - dot(v, n) * n.
 * Returns flat LineSegments vertex positions & colors in viewport coordinates,
 * offset by +0.0002 m along the plane normal to prevent z-fighting.
 */
export function computeSliceStreamlines(
  velocityIndex: SpatialFieldIndex,
  domain: DomainTransform,
  plane: SlicePlaneTransform,
  sphere: SphereMeters | null,
  options: StreamlineOptions,
  vMin: number,
  vMax: number
): { positions: Float32Array; colors: Float32Array } {
  if (!options.enabled || !velocityIndex.vectors || velocityIndex.count === 0) {
    return { positions: new Float32Array(0), colors: new Float32Array(0) };
  }

  const invScale = 1.0 / domain.scale;
  const q = new THREE.Quaternion(
    plane.quaternion[0],
    plane.quaternion[1],
    plane.quaternion[2],
    plane.quaternion[3]
  ).normalize();

  const uAxis = new THREE.Vector3(1, 0, 0).applyQuaternion(q).normalize();
  const vAxis = new THREE.Vector3(0, 1, 0).applyQuaternion(q).normalize();
  const nAxis = new THREE.Vector3(0, 0, 1).applyQuaternion(q).normalize();

  const ox = plane.centerVp[0] * invScale + domain.cx;
  const oy = plane.centerVp[1] * invScale + domain.cy;
  const oz = plane.centerVp[2] * invScale + domain.cz;

  const halfW = 0.5 * Math.max(0.02, plane.widthVp) * invScale;
  const halfH = 0.5 * Math.max(0.02, plane.heightVp) * invScale;

  const rStop = sphere ? sphere.radius * 1.02 : -1;
  const rStop2 = sphere ? rStop * rStop : -1;

  const minSpeed = Math.max(1e-4, 0.015 * Math.max(vMax, 0.1));
  const ds = Math.max(1e-5, options.stepSizeM);
  const maxSteps = Math.max(10, Math.min(400, Math.round(options.maxSteps)));
  const seedCount = Math.max(5, Math.min(40, Math.round(options.seedCount)));

  const sample: IdwSampleOut = { valid: false, value: 0, vx: 0, vy: 0, vz: 0 };

  const inBounds = (px: number, py: number, pz: number): boolean => {
    if (
      px < 0 || px > domain.lx ||
      py < 0 || py > domain.ly ||
      pz < 0 || pz > domain.lz
    ) {
      return false;
    }
    const rx = px - ox;
    const ry = py - oy;
    const rz = pz - oz;
    const uCoord = rx * uAxis.x + ry * uAxis.y + rz * uAxis.z;
    const vCoord = rx * vAxis.x + ry * vAxis.y + rz * vAxis.z;
    if (Math.abs(uCoord) > halfW || Math.abs(vCoord) > halfH) {
      return false;
    }
    if (sphere) {
      const sdx = px - sphere.cx;
      const sdy = py - sphere.cy;
      const sdz = pz - sphere.cz;
      if (sdx * sdx + sdy * sdy + sdz * sdz < rStop2) {
        return false;
      }
    }
    return true;
  };

  // Evaluate unit in-plane tangent velocity direction and 3D speed magnitude
  const evalTangent = (
    px: number,
    py: number,
    pz: number,
    outDir: [number, number, number]
  ): number => {
    if (!inBounds(px, py, pz)) return -1;
    if (!velocityIndex.sampleIDW(px, py, pz, sample)) return -1;

    const vn = sample.vx * nAxis.x + sample.vy * nAxis.y + sample.vz * nAxis.z;
    const tx = sample.vx - vn * nAxis.x;
    const ty = sample.vy - vn * nAxis.y;
    const tz = sample.vz - vn * nAxis.z;
    const speedT = Math.hypot(tx, ty, tz);
    if (speedT < minSpeed) return -1;

    outDir[0] = tx / speedT;
    outDir[1] = ty / speedT;
    outDir[2] = tz / speedT;
    return Math.hypot(sample.vx, sample.vy, sample.vz);
  };

  // Generate seeds in local (u, v) plane coordinates (meters)
  const seeds: [number, number][] = [];

  if (options.seedMode === 'rake') {
    // Probe mean in-plane flow direction across a 5x5 grid on the plane
    let meanU = 0;
    let meanV = 0;
    let validProbes = 0;
    for (let iy = 0; iy < 5; iy++) {
      const vc = ((iy + 0.5) / 5 - 0.5) * 2 * halfH * 0.85;
      for (let ix = 0; ix < 5; ix++) {
        const uc = ((ix + 0.5) / 5 - 0.5) * 2 * halfW * 0.85;
        const px = ox + uc * uAxis.x + vc * vAxis.x;
        const py = oy + uc * uAxis.y + vc * vAxis.y;
        const pz = oz + uc * uAxis.z + vc * vAxis.z;
        if (!inBounds(px, py, pz)) continue;
        if (!velocityIndex.sampleIDW(px, py, pz, sample)) continue;
        const vn = sample.vx * nAxis.x + sample.vy * nAxis.y + sample.vz * nAxis.z;
        const tx = sample.vx - vn * nAxis.x;
        const ty = sample.vy - vn * nAxis.y;
        const tz = sample.vz - vn * nAxis.z;
        meanU += tx * uAxis.x + ty * uAxis.y + tz * uAxis.z;
        meanV += tx * vAxis.x + ty * vAxis.y + tz * vAxis.z;
        validProbes++;
      }
    }

    let fu = 1;
    let fv = 0;
    const fMag = Math.hypot(meanU, meanV);
    if (validProbes > 0 && fMag > 1e-6) {
      fu = meanU / fMag;
      fv = meanV / fMag;
    }

    // Perpendicular rake vector in (u, v)
    const pu = -fv;
    const pv = fu;

    const boundU = halfW * 0.94;
    const boundV = halfH * 0.94;
    const maxPerp = Math.abs(pu) * boundU + Math.abs(pv) * boundV;

    for (let i = 0; i < seedCount; i++) {
      const frac = seedCount === 1 ? 0 : (i / (seedCount - 1)) * 2 - 1;
      const pCoord = frac * maxPerp * 0.92;
      const baseU = pCoord * pu;
      const baseV = pCoord * pv;

      // Exact slab intersection of ray (baseU + t*fu, baseV + t*fv) with [-boundU, boundU] x [-boundV, boundV]
      let tMin = -Infinity;
      let tMax = Infinity;
      if (Math.abs(fu) > 1e-8) {
        const t1 = (-boundU - baseU) / fu;
        const t2 = (boundU - baseU) / fu;
        tMin = Math.max(tMin, Math.min(t1, t2));
        tMax = Math.min(tMax, Math.max(t1, t2));
      } else if (Math.abs(baseU) > boundU) {
        continue;
      }

      if (Math.abs(fv) > 1e-8) {
        const t1 = (-boundV - baseV) / fv;
        const t2 = (boundV - baseV) / fv;
        tMin = Math.max(tMin, Math.min(t1, t2));
        tMax = Math.min(tMax, Math.max(t1, t2));
      } else if (Math.abs(baseV) > boundV) {
        continue;
      }

      if (tMax > tMin) {
        const tSeed = tMin + 0.02 * (tMax - tMin);
        seeds.push([baseU + tSeed * fu, baseV + tSeed * fv]);
      }
    }
  } else {
    // Uniform 2D grid across the plane
    const aspect = halfW / Math.max(1e-6, halfH);
    const nv = Math.max(2, Math.round(Math.sqrt(seedCount / Math.max(0.2, aspect))));
    const nu = Math.max(2, Math.round(seedCount / nv));
    for (let iv = 0; iv < nv; iv++) {
      const vc = ((iv + 0.5) / nv - 0.5) * 2 * halfH * 0.88;
      for (let iu = 0; iu < nu; iu++) {
        const uc = ((iu + 0.5) / nu - 0.5) * 2 * halfW * 0.88;
        seeds.push([uc, vc]);
      }
    }
  }

  const segPositions: number[] = [];
  const segColors: number[] = [];
  const k1: [number, number, number] = [0, 0, 0];
  const k2: [number, number, number] = [0, 0, 0];
  const k3: [number, number, number] = [0, 0, 0];
  const k4: [number, number, number] = [0, 0, 0];
  const tmpColor = new THREE.Color();
  const solidColor = new THREE.Color('#e0f2fe');
  const vSpan = Math.max(1e-6, vMax - vMin);

  // Offset streamlines slightly along the plane normal (+0.0002 m) to prevent z-fighting
  const normalOffsetM = 0.0002;
  const offNx = normalOffsetM * nAxis.x;
  const offNy = normalOffsetM * nAxis.y;
  const offNz = normalOffsetM * nAxis.z;

  const pushColor = (speed: number) => {
    if (options.colorMode === 'solid') {
      segColors.push(solidColor.r, solidColor.g, solidColor.b);
    } else {
      sampleRainbowColor(speed, vMin, vSpan, tmpColor);
      segColors.push(tmpColor.r, tmpColor.g, tmpColor.b);
    }
  };

  const traceFromSeed = (sx: number, sy: number, sz: number, sign: number, steps: number) => {
    let px = sx;
    let py = sy;
    let pz = sz;
    const h = sign * ds;

    let spPrev = evalTangent(px, py, pz, k1);
    if (spPrev < 0) return;

    for (let step = 0; step < steps; step++) {
      if (step > 0) {
        spPrev = evalTangent(px, py, pz, k1);
        if (spPrev < 0) break;
      }

      const sp2 = evalTangent(px + 0.5 * h * k1[0], py + 0.5 * h * k1[1], pz + 0.5 * h * k1[2], k2);
      if (sp2 < 0) break;

      const sp3 = evalTangent(px + 0.5 * h * k2[0], py + 0.5 * h * k2[1], pz + 0.5 * h * k2[2], k3);
      if (sp3 < 0) break;

      const sp4 = evalTangent(px + h * k3[0], py + h * k3[1], pz + h * k3[2], k4);
      if (sp4 < 0) break;

      let nx = px + (h / 6) * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]);
      let ny = py + (h / 6) * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]);
      let nz = pz + (h / 6) * (k1[2] + 2 * k2[2] + 2 * k3[2] + k4[2]);

      // Re-project strictly back onto the slice plane to prevent numerical drift
      const drift = (nx - ox) * nAxis.x + (ny - oy) * nAxis.y + (nz - oz) * nAxis.z;
      nx -= drift * nAxis.x;
      ny -= drift * nAxis.y;
      nz -= drift * nAxis.z;

      if (!inBounds(nx, ny, nz)) break;

      // Convert meters -> viewport units with +0.0002 * n offset
      const ax = (px + offNx - domain.cx) * domain.scale;
      const ay = (py + offNy - domain.cy) * domain.scale;
      const az = (pz + offNz - domain.cz) * domain.scale;

      const bx = (nx + offNx - domain.cx) * domain.scale;
      const by = (ny + offNy - domain.cy) * domain.scale;
      const bz = (nz + offNz - domain.cz) * domain.scale;

      segPositions.push(ax, ay, az, bx, by, bz);
      pushColor(spPrev);
      pushColor(sp4);

      px = nx;
      py = ny;
      pz = nz;
    }
  };

  for (let i = 0; i < seeds.length; i++) {
    const [uc, vc] = seeds[i];
    const sx = ox + uc * uAxis.x + vc * vAxis.x;
    const sy = oy + uc * uAxis.y + vc * vAxis.y;
    const sz = oz + uc * uAxis.z + vc * vAxis.z;

    if (!inBounds(sx, sy, sz)) continue;

    if (options.seedMode === 'rake') {
      traceFromSeed(sx, sy, sz, 1, maxSteps);
    } else {
      const fwdSteps = Math.ceil(maxSteps * 0.6);
      const bwdSteps = Math.floor(maxSteps * 0.5);
      traceFromSeed(sx, sy, sz, 1, fwdSteps);
      traceFromSeed(sx, sy, sz, -1, bwdSteps);
    }
  }

  return {
    positions: new Float32Array(segPositions),
    colors: new Float32Array(segColors),
  };
}
