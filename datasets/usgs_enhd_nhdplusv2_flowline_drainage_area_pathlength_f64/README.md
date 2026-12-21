# USGS ENHD per-flowline drainage area and path length (float64)

Two network-accumulated attributes of every CONUS NHDPlusV2 flowline, from the
USGS data release *Updated CONUS river network attributes based on the
E2NHDPlusV2 and NWMv2.1 networks* (D. Blodgett, ver. 2.0, February 2023,
doi:10.5066/P976XCVT):

| series | column | unit | regime |
|---|---|---|---|
| `enhd_totdasqkm_f64` | `totdasqkm` | km² | total upstream drainage area; heavy-tailed, 0 to ~2.9e6, nominal 1e-4 lattice with accumulation drift (e.g. `557728.544699999`) |
| `enhd_pathlength_f64` | `pathlength` | km | distance along the network to the terminal outlet; bounded 0 to ~6,000, nominal 1e-3 lattice |

One sample per NHDPlusV2 **Vector Processing Unit** (21 VPUs: 01, 02, 03N,
03S, 03W, 04–09, 10L, 10U, 11–18) per series, in source row order, stored as
little-endian IEEE-754 float64.

## Source and license

- ScienceBase item `63cb311ed34e06fef14f40a3`. The item JSON lists sizes and
  MD5s. The data files were uploaded 2023-01-23.
- `enhd_nhdplusatts.csv`: 513,270,898 B, MD5 `184afe5acbe0bcef6ac7730893d0e80e`,
  32 columns.
- `enhd_nwm_network.xml` (FGDC metadata, MD5 `dbabcb91…`):
  `<accconst>None.  Please see 'Distribution Info' for details.</accconst>`,
  `<useconst>None.  Users are advised to read the dataset's metadata thoroughly …</useconst>`.
  This is a USGS data release, so it is U.S. public domain. `download.sh` checks this text.
- `enhd_nhdplusatts_version_history.txt` confirms ver. 2.0, which fixed the
  diversion routing.

## Download

ScienceBase `file/get` **ignores HTTP Range**. A bounded range request returns 200 with
the full Content-Length (checked 2026-12-20), so `curl -C -` cannot resume.
`download.sh` checks liveness with HEAD (with retries; one transient 502 was
seen). Each file is fetched into a fresh `.part`, and on any failure the
transfer restarts from zero, up to 6 attempts. Stalls are caught by
`--speed-limit 1024 --speed-time 120`; there is no `--max-time`. Exact size
and the published MD5 are required. The CSV header line must match verbatim.
The sha256 of each file is pinned (from the first validated download, 2026-12-20). Total 513,319,924 B; the first driver run took 195 s.

The 170 MB parquet twin was not used. Its codec cannot be inspected without
downloading the whole file (no Range support), and the standard library has
no snappy or zstd decoder.

## Build

`scripts/enhd_build.py` streams the CSV with `csv.reader`, one row at a time.
For each row it appends `float(cell)` of `totdasqkm` and of `pathlength` to
that row's VPU array. Values are not rounded, so the published double's text,
drift included, is recovered exactly. The CSV interleaves VPUs, so a sample is
the subsequence of rows of one VPU in file order. IDs (`comid`, `tocomid`,
`hydroseq`, `levelpathi`, …), codes, names, and the sibling accumulations
(`arbolatesu`, `areasqkm`, `hwnodesqkm`) are not emitted. `arbolatesu` is a
tree accumulation like `totdasqkm`, and emitting it would add a sibling clone.

**Why VPU per sample.** Each flowline is a single scalar, so there is no
smaller multi-value record. The VPU is the documented NHDPlusV2 production and
distribution unit: the attribute tables were produced and published per VPU.
This follows the HU8-per-sample precedent (`usgs_nhd_hu8_flowline_route_measure_f64`).
The 21 VPUs are the whole population.

**Missing-value policy** (the same in build and verify):
- Empty, `NA`, non-finite and negative cells (such as a `-9999` sentinel) are
  dropped. Each series drops its own cells, and the drops are counted per VPU
  in the index.
- Exact 0 is kept: terminal flowlines have pathlength 0, and some
  isolated or coastal flowlines have totdasqkm 0.
- Rows with an empty vpuid are dropped and counted.
- An undocumented vpuid or unparsable text is fatal.
- More than 25% dropped cells in any series/VPU is fatal.
- Every sample needs ≥ 1,000 values and ≥ 100 distinct values, and its
  most frequent value must hold < 80% of the sample (fill check).

## Verify

`scripts/enhd_verify.py` is a separate parse path: `csv.DictReader` by
column name, with each cell's text validated by `Decimal`. It runs these checks:
- CSV size and MD5.
- Re-derives every sample and compares it byte for byte.
- Index fields: sha256, value counts, drop counters, and min/max taken from
  the stored doubles.
- Duplicate comids are rejected, and the two series must never be identical.
- The manifest `sample_count` / `total_size_bytes` must match.
- Network semantics over the whole CSV:
  - `pathlength(comid) = pathlength(tocomid) + lengthkm(tocomid)` within
    0.002 km (floor 99.9%; realized 2,653,360 / 2,653,360)
  - `totdasqkm ≥ areasqkm` (floor 99.9%; realized 2,667,754 / 2,667,754)
  - `totdasqkm` non-decreasing downstream (floor 99.9%; realized 2,653,360 / 2,653,360)
- IDs are parsed through `Decimal` and must be integral: R wrote a few round
  comids/tocomids in scientific notation (`1.7e+07`; 4 comid and 6 tocomid
  cells).

## Notes / caveats

- The values are derived by the network model (nhdplusTools accumulation over
  the E2NHDPlusV2 routing), not sensor measurements. They are still genuine
  physical magnitudes.
- The 513 MB download yields about 43 MB of primary output (about 2.7M
  flowlines × 2 series × 8 B). No leaner decodable source exists.
- 21 samples per series, one per VPU, covers the whole population.

## Realized output (build 2026-12-20)

- 2,667,754 CSV rows, all with a documented vpuid, all comids unique.
- No cell was dropped in either series (no empty, `NA`, non-finite or
  negative values). The missing-value policy is still enforced and re-checked.
- 2 series × 21 samples = 42 samples, 5,335,508 values, 42,684,064 B
  (21,342,032 B per series). VPU sizes range from 29,053 flowlines (09) to
  261,005 (10U).
- Zeros: 0.37–2.3% per VPU for totdasqkm. These are flowlines with no local
  catchment (`areasqkm == 0`, mostly StreamRiver/ArtificialPath, plus some
  CanalDitch/Connector/Pipeline). For pathlength, zeros are terminal flowlines
  (0.03–2.8% per VPU). The most frequent value never holds more than 2.8% of a
  sample.
- 221 totdasqkm cells are written in scientific notation (such as `9e-04`).
  `float()` reads them exactly.
- About 1% of values are float32-exact, so float64 is the native width.

## Strict v2 (tools/autocollect/strict_v2.py gate, 2026-12-20)

Verdict OK: no redundant series, no sibling clones (totdasqkm and pathlength
are not clones of each other), no fill or interleave warnings.

| series | best_bf | gap_pct | nearest (fdist) |
|---|---|---|---|
| totdasqkm | 3.31 | +4.75 | gtdb branch length f64 (0.320), cepii BACI trade value f64 (0.328), tr_ood usgs_streamflow_cfs_f64 (0.332) |
| pathlength | 3.91 | −3.53 | polymarket LOB level size f64 (0.292), gtdb archaea branch length (0.337), cepii trade value (0.389) |

The closest hydrography recipes in the corpus measure different quantities:
`hydrosheds_v1_flow_accumulation_30s_u32` is a raster upstream cell count
(u32 grid), and `usgs_nhd_hu8_flowline_route_measure_f64` holds per-vertex
route measures (0–100 along a reach).
