# Utah FORGE 16B(78)-32 Neubrex RFS-DSS strain-change scans (float32)

Distributed strain sensing (DSS) of a geothermal well, collected from DOE
Geothermal Data Repository submission 1721 (DOI 10.15121/2531108, CC BY 4.0).
Neubrex Energy Services interrogated a single-mode fiber cemented behind the
casing of Utah FORGE well 16B(78)-32 with Rayleigh frequency-shift optical
frequency-domain reflectometry (RFS-DSS) during the August 2024 dual-well
circulation test. Each acquisition is one full-wellbore profile of cumulative
**strain change** (micro-strain) at 37,427 depth points, 0.0098 to 12,471.4 ft
MD RKB, spaced 0.33319 ft (about 10.2 cm) apart.

One sample = one scan = one row of the HDF5 `/data` waterfall, written
unchanged as 37,427 little-endian float32 values (149,708 bytes).

## Source

| file | scans | chunks | time span (UTC) | bytes |
|---|---|---|---|---|
| `... strain change - smf 2 - evo 4 - part 1.h5` | 3,164 | (50, 585) | 2024-08-09 20:00 to 08-11 15:00 | 233,501,617 |
| `... strain change - smf 2 - evo 4 - part 2.h5` | 6,743 | (53, 585) | 2024-08-12 18:37 to 08-16 14:12 | 288,035,762 |

Both files are HDF5 superblock v0 with a symbol-table root group:
`/data` float32 LE `[scan, depth]` (deflate level 1), `/depth` float32 (ft),
`/stamps` (26-byte strings), `/stamps_unix` float64 (microseconds). The
`/data` attributes give `DataType='strain'`, `DataUnitLabel='micro-strain'`,
`WellName='Utah Forge 16B(78)-32'`. The Neubrex transmittal (Table 2) lists the
same scan counts and 37,427 samples per trace. Scans are about 49 s apart.

The submission also holds strain-change-*rate*, Brillouin *absolute* strain and
DTS temperature files. These are different quantities and are not used.

## Selection

- Row 0 of each file is the all-zero reference acquisition. Each part is
  referenced to its own first scan, so part 2 does not continue part 1's
  cumulative values. Row 0 is never emitted; download and build both check
  that it is all zero.
- Neighbouring scans (about 49 s apart) are near-duplicates. The recipe keeps a
  fixed stride of **every 8th scan** in each file: rows `r > 0` with
  `r % 8 == 0`, giving 395 scans from part 1 and 842 from part 2. That is
  **1,237 samples, 46,297,199 values, 185,188,796 bytes**: about one scan
  every 6.5 minutes across the whole test.
- A selected row with a non-finite value, or a constant row, would be dropped
  and recorded in `filtered/<id>/ingest_stats.json`. Probes found none.

## Data character (from authoring probes)

- Values are vendor float32 on a lattice of multiples of 4/61 µε
  (≈ 0.065574 µε, the frequency-shift quantum), up to float rounding.
  Residuals such as 6.8e-17 appear where the true value is zero. The lattice
  index exceeds int16 (|values| reach about 31,000 µε), so float32 is the
  honest width. Build-phase check on two realized scans (part 1 row 808,
  part 2 row 4048): ~66% of values equal the float32-rounded lattice point
  exactly, ~33% are 1 ulp away, ~0.3% 2 ulp, under 0.1% further.
- Realized noise tail (build.py, trailing 100-point blocks with median
  |adjacent diff| > 100 µε): onset at a fixed depth in every emitted scan,
  9,730 ft MD in part 1 and 9,664 ft in part 2. It covers ~22% of the values
  of each scan and is present in all 1,237 samples.
- The earliest scans of each file are mostly exact zeros: about 71% of part 1
  row 8 and 60% of row 16 are zero, because the change since the reference is
  below one quantum. From a few hundred scans in, zeros vanish (0% at part 1
  row 500).
- Down to about 9,200 ft MD the profiles are smooth and physically
  plausible. In part 2 the median adjacent-point step is 1 to 15 µε and
  values stay within tens to hundreds of µε. In part 1 values grow to over
  a thousand µε.
- The deepest ~25% of the depth axis, from roughly 9,200–9,500 ft to
  12,471 ft, is noise-like in **every** probed scan: ±7,000 to ±31,000 µε,
  with median adjacent-point jumps of 2,600 to 7,200 µε that grow over time.
  This fits an uncoupled or decorrelated fiber section that the vendor did
  not mask. It is not NaN-filled.
- Late part 1 scans (around row 3,150) also show large cumulative excursions
  (down to about −18,000 µε) with long flat runs at 3,300–8,300 ft. There,
  63–84% of adjacent points are equal, which looks like frequency-shift
  tracking failure.
- All of these are the published vendor values and are kept unchanged.
  Cropping depth zones would be a data-dependent local transform of the
  natural record. `build.py` quantifies the noise tail instead: a
  per-sample `noise_tail_onset_index` (trailing 100-point blocks whose median
  adjacent |difference| exceeds 100 µε), plus per-file onset depth and
  noise-fraction statistics in `ingest_stats.json`.

## Scripts

```bash
bash staging/gdr_forge_16b_neubrex_rfs_dss_strain_change_f32/download.sh  # ~521.5 MB
bash staging/gdr_forge_16b_neubrex_rfs_dss_strain_change_f32/build.sh
bash staging/gdr_forge_16b_neubrex_rfs_dss_strain_change_f32/verify.sh
```

- `download.sh`: fetches the submission page (license evidence: JSON-LD
  `"license": "https://creativecommons.org/licenses/by/4.0/"`, DOI, file
  listing) and both HDF5 files. The HDF5 files are fetched with resumable curl
  (`-C -`, stall-based abort), size-checked, and checked for the HDF5
  signature. It checks the pinned SHA-256 (a5be6ff4… part 1, cbc1e6f5… part 2), records
  them in `checksums.sha256` and runs
  `scripts/validate_download.py`, which checks root links, shape, dtype,
  chunk shape, the deflate-only filter, a complete chunk grid, attributes,
  depth axis, time-stamp pins and the reference row.
- `build.sh`: runs `scripts/selftest.py` and then `scripts/build.py`.
  - `selftest.py` writes synthetic HDF5 files with the same structure: edge
    chunks in both dimensions (including the real 37,427 × (50|53, 585)
    layout), multi-level B-trees, continuations, shuffle, filter masks,
    vlen/fixed string attributes, and rejection cases.
  - `build.py` decodes `/data` one chunk row at a time with
    `scripts/dss_h5.py`. That reader is adapted from the accepted
    hypersim/bosch readers.
- `verify.sh`: re-derives every selected row with an independent minimal HDF5
  walk inside `scripts/verify.py`, which does not use `dss_h5.py`. It compares
  bytes, sha256, min/max, index fields, drop records, stray files, floors, the
  cap and the manifest scope.

The index lines carry the standard fields plus `source_file`, `source_row`,
`stamp_unix_us`, `min`, `max`, `zero_fraction`, `noise_tail_onset_index` and `sha256`.

## License

CC BY 4.0, from the GDR submission page's license badge and JSON-LD. Cite:
Jurick, D., Khatara, S., Guzik, A. (2024), *Utah FORGE: Well 16B(78)-32 DTS,
RFS DSS Strain, and Absolute Strain Circulation Test Fiber Optic Data - August
2024*, Neubrex Energy Services (US), LLC, GDR submission 1721,
https://doi.org/10.15121/2531108.
