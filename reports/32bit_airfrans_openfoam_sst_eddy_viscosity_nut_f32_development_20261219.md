# AirfRANS OpenFOAM k-omega SST eddy viscosity (nut) float32 development

## Outcome

Accepted `airfrans_openfoam_sst_eddy_viscosity_nut_f32` after one documentation-only repair cycle.

The family holds the turbulent kinematic eddy viscosity `nut` from k-omega SST, a closure coefficient the RANS turbulence model computes. It is not a primitive flow-state variable like pressure or density. The corpus has no comparable quantity at any width. The nearest local family is `ahmedml_cfd_surface_mean_pressure_f32`, which is also OpenFOAM but a different source and quantity (surface time-averaged pressure). Strict v2 measured **STRONG**: nearest family `tr_ood:walking_marker_y_f32` at fdist 0.222, and the production model gap is -15.02%.

## Source and rights

- Source: AirfRANS (Bonnet, Mazari, Cinnella, Gallinari; NeurIPS 2022 Datasets and Benchmarks; Extrality and MLIA, Sorbonne Université).
- Archive: `https://data.isir.upmc.fr/extrality/NeurIPS_2022/Dataset.zip`, a single ZIP64 file:
  - 10,029,067,577 bytes
  - ETag `"62f519b5-255c76d39"`, Last-Modified 2022-08-11
  - 4002 entries: 1000 simulations × (internal.vtu + 2 VTPs), plus `manifest.json`
- License: ODbL v1.0. The official documentation (`https://airfrans.readthedocs.io/en/latest/notes/introduction.html`, section "License") says: "This dataset is under the Open Data Commons Open Database License (ODbL) v1.0 and this library is under the MIT License."
- The documentation's dataset page links the exact `Dataset.zip`.
- `download.sh` re-fetches the license page and requires the sentence.
- Access is anonymous HTTP Range requests, with no credentials. The data is simulated airflow, with no personal data.

## Shape and conversion

- Natural record: one simulation, i.e. the complete `nut` PointData array of one `<sim>_internal.vtu`.
- Publisher processing (documented at `.../notes/dataset.html`): PyVista clip to x∈[-2,4], y∈[-1.5,1.5], z∈[0,1] with `crinkle=True`, then a slice at z=0.5 with `generate_triangles=False`, keeping p, U, nut and implicit_distance.
- Selection: `manifest.json` splits `scarce_train` (200) then `full_test` (200). The splits are disjoint, giving 200 NACA 4-digit and 200 NACA 5-digit airfoils over inlet speeds 31.5-93.2 m/s and AoA -4.94 to 14.84 deg.
- Access: `nut` is the first PointData array, so only a bounded deflate prefix of each member is fetched. It is extended in 512 KiB chunks until `</DataArray>` closes. The total is 324.7 MB, about 8% of the selected members' compressed bytes.
- Decode path: raw deflate, then the VTK XML, then the vtkZLib base64 block header and blocks, then zlib per block. The total must be exactly 4 × NumberOfPoints. The publisher's little-endian float32 bytes are written unchanged.
- Excluded: p, U, implicit_distance, the mesh geometry, and the VTPs.
- FieldData `TimeValue` is recorded as index metadata `time_value`: 20000 for 315 simulations with AoA ≤ 10 deg, and 40000 for 85 with AoA > 10 deg. It is not emitted as a series.

## Accepted output

- Primary samples: 400 (one per simulation)
- Primary values: 71,756,974
- Primary bytes: 287,027,896
- Points per sample: min 158,012, median 180,298, max 202,823
- Positive values: lowest per-simulation minimum 1.515e-20, median per-simulation minimum 4.26e-17
- Per-simulation maxima: 4.123e-3 to 7.679e-2, about 18 decades in total
- Exact zeros: 858-1165 per simulation, 403,262 in total (consistent with no-slip walls, not checked against coordinates)
- Negatives, NaN, subnormals: 0
- `time_value` split: {20000: 315, 40000: 85}
- Aggregate SHA-256 (samples concatenated in seq order): `afe41e64d4fd538ead43623c0051d9753e9a3b6a5e15260be4642e483fb87970`

## Repair history

Cycle 1 (documentation only, bytes unchanged):
- Removed a false claim that the values were float32 casts of 6-significant-digit ASCII; the bytes show full 23-bit mantissas.
- Changed "internal-volume mesh" to "2-D z=0.5 slice of the clipped internal mesh".
- Replaced "written at iteration 20000" with the measured TimeValue split, now machine-checked on both decoder paths.
- Corrected the dynamic-range text to the measured values.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/airfrans_openfoam_sst_eddy_viscosity_nut_f32` passed with no warnings.
- **verify.sh:** ran it myself. It passed in 31 s with the aggregate sha256 above and the 315/85 time_value split.
- **Independent decode:** a third decoder written in `/tmp/autocollect/...` (regex + base64 + zlib, separate from both recipe paths) reproduced seq 0, 1, 123, 305, 338 and 399 byte for byte, and its decoded TimeValue matched the index.
- **Byte inspection** of 10 samples with struct/array:
  - Mantissa trailing-zero fractions are geometric (0.50/0.25/0.125), so these are genuine float32, not decimal casts.
  - Low-16-bit-zero words occur only at the exact zeros, so there is no f16/bf16 widening.
  - About 5k distinct upper-16 patterns per sample; distinct values about 95% of n; zlib ratio about 1.14.
- **No interleave or duplicates:** lag-1 statistics are the same at even and odd offsets. There are 393 distinct point counts and no repeated airfoil geometry.
- **Documented numbers:** I recomputed minimum positive, maxima, zero counts and the AoA span of the 40000 group (10.069-14.837 deg) over all 400 samples. All match the manifest and README.
- **Rights:** fetched the introduction page (ODbL v1.0 sentence present) and the dataset page (exact `Dataset.zip` link and the PyVista clip/slice description). ODbL has precedent in `datasets/`. A grep of the scripts found no credentials.
- **Novelty:** ran `novelty.py --url ... --terms ...` and `--type/--instrument/--archive` (0 matches each), plus `--vocabulary`. The `--url` mode crashed on a malformed URL in another recipe, so I wrapped it in /tmp to skip unparsable URLs. The only hits are this candidate and the unrelated AhmedML pressure recipe. Downstream has none.
- **Tool notes (non-blocking):** `novelty.py` crashes in `normalize_url` when any recipe contains a bracketed or malformed URL. A stale `inspect.py` in this candidate's /tmp scratch directory shadowed the stdlib module when Python ran from that directory.
