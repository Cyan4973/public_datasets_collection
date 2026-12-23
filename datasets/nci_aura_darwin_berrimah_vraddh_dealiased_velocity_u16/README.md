# AURA (NCI rq0) Darwin-Berrimah AU63 — dealiased radial velocity VRADDH, native uint16

Native ODIM uint16 codes of the **dealiased Doppler radial velocity (`VRADDH`)** of all
13 sweeps of Bureau of Meteorology Darwin-Berrimah (AU63, C-band Doppler) polar volume
scans from the Australian Unified Radar Archive (AURA), NCI project `rq0`, Level 1.
Each sample is one volume scan. Only the round-era ODIM writer variant
(2023-12-07 02:45 UTC onward, 2023-24 wet season) is kept.

## Source and licence

- Collection: NCI THREDDS `rq0`, "Level 1: Radar Volumes"
  (<https://thredds.nci.org.au/thredds/catalog/rq0/catalog.html>, NCI catalogue
  <https://dx.doi.org/10.25914/508X-9A12>).
- Licence: the catalog summary says *"Data usage is under a CCBY 4.0 licence."* Its
  rights link `/thredds/fileServer/licenses/rq0_level1_license-cc4.pdf` is the full
  CC BY 4.0 International text.
  - Each file also carries a root `how/copyright` attribute
    ("Australian Bureau of Meteorology. Please refer http://www.bom.gov.au/other/copyright.shtml").
    The collection-level CC BY 4.0 grant from the publishers is the licence this recipe relies on.
- Attribution (from `rq0_level1_readme.pdf`):
  - Soderholm J., A. Protat, C. Jakob, 2019: Australian Operational Weather Radar
    Dataset. Electronic dataset, National Computing Infrastructure,
    doi:10.25914/5cb686a8d9450.
  - Acknowledge resources and services from Monash University, the National
    Computational Infrastructure (NCI) and the Australian Bureau of Meteorology.
- Archive layout: `rq0/63/<year>/vol/63_<YYYYMMDD>.pvol.zip` is one zip per UTC day,
  with 288 deflate-compressed `63_<YYYYMMDD>_<HHMMSS>.pvol.h5` members. Each zip is
  0.7–1.4 GB. `rq0/63/<year>/list/63_<YYYYMMDD>_tarlist.txt` holds per-volume
  statistics.

## Material

- Quantity: `VRADDH` = per-gate mean radial velocity after dealiasing.
  - velocity (m/s) = 0.1 × code − 300 for codes ≥ 2.
  - Code 1 = undetect, code 0 = nodata.
  - Valid codes cluster around 3000 (0 m/s). Kept volumes span about 2030–4400
    (−97 to +140 m/s at the extremes, which are isolated dealiasing outliers).
- **Effective resolution is about 8 bits, not 0.1 m/s.** The codes are the rapic
  160-level velocity (`VRADH`, uint8, `rapic_VIDRES` 160) re-expressed on the 0.1 m/s
  grid of the uint16 storage:
  - `VRADH` code c means gain·c + offset m/s, with gain ≈ 2·NI/159 (160 levels across ±NI):
    - 0.334306·c − 26.744502 in dataset1–10 (NI 26.6 m/s);
    - 0.501459·c − 40.116756 in dataset11 (1.4°, NI 39.9);
    - 0.401168·c − 32.093407 in dataset12 (0.8°, NI 31.9);
    - 0.310905·c − 24.872388 in dataset13 (0.5°, NI 24.7).
  - VRADDH codes therefore sit on a stride of 3–5 codes (0.31–0.50 m/s) inside the
    Nyquist interval. Gates that dealiasing unfolds land at ± multiples of the
    interval on the same stride.
  - Each sweep of the kept volumes has only 63–429 distinct valid codes
    (whole volumes: 414–750).
- **What dealiasing changes.** Measured over the 32 volumes kept by the repair-cycle trial build (all 34 kept except 20231215_162000 and 20240130_034000), against `VRADH`
  re-encoded as round(10·v) + 3000:
  - VRADDH differs from the re-encoded value at 0.00–0.38% of VRADH-valid gates
    (2.05% in one volume, 20240116_194000).
  - It sets 2.5–16.1% of VRADH-valid gates to nodata (0), i.e. 1.0–5.9% of all gates.
  - It maps VRADH code 0 to undetect (1), except 0.07–0.74% of those gates, which
    become nodata.

  So this series is mostly the 8-bit velocity in the producer's native 16-bit ODIM
  container, plus a dealiasing/QC mask and a few unfolded gates.
- Provenance of the dealiasing:
  - VRADDH is produced by the Bureau's operational processing chain (`rapic`). The
    per-moment `how` attributes record `rapic_LAPLACIAN_DEALIAS=3`,
    `rapic_LAPLACIAN_ITERATIONS=10`, `rapic_LAPLACIAN_FILL=7` and
    `rapic_LAPLACIAN_ZERO=2`.
  - The dual-PRF raw velocity uses unfolding ratios 2:3 (dataset1–10, Nyquist 26.6 m/s)
    and 3:4 (dataset11–13, Nyquist 39.9 / 31.9 / 24.7 m/s).
  - The AURA readme does not describe the algorithm further.
  - VRADDH is a processed moment of measured Doppler data, not a model product.
- Width: VRADDH is the only uint16 moment in these files. `VRADH`, `DBZH`, `WRADH`,
  `TH` and `QCFLAGS` are uint8 and are never emitted. The moment is selected by
  `what/quantity == 'VRADDH'`, never by `data<k>` index.

## Pinned regime (homogeneity)

The archive's AU63 volumes fall into distinct regimes. The probes found:

| period (probed) | rapic sw | 2.4°/1.4°/0.8° nbins | ODIM writer variant | VRADDH offset |
|---|---|---|---|---|
| 2015-01, 2020-02 (tarlists) | — | 14-tilt task, ~10-min irregular times | — | (not used) |
| ≤ 2023-12-07 02:40 UTC | 20.31 | 796 / 996 / 1284 | no `how/monitoring_*`; VRADDH = **floor**(10·v) + 3000 | −300 |
| **2023-12-07 02:45 – 2024-03-31** | 20.31 | 796 / 996 / 1284 | root `how/monitoring_az_error`, `monitoring_calibration`, `monitoring_el_error`; VRADDH = **round**(10·v) + 3000 | −300 |
| Dec 2024 – Jan 2025 | 20.32 | 596 / 796 / 996 | — | −300 |
| Dec 2025 – 2026 | 20.32 (`Wur2502C-14`) | 596 / 796 / 996 | — | **−1000** |

**The writer change of 2023-12-07.** sw_version (20.31), NI, PRF and all
VRADH/VRADDH coding attributes are identical on both sides. Two things change:
- the root `how` group gains the `monitoring_*` attributes;
- the uint8→uint16 re-encoding of the velocity switches from floor to
  round-to-nearest.

The two variants occupy different code sets. Within 2734..3266, the floor and round
lattices share only 79 of their 159 codes (e.g. 2996/2999 vs 2997/3000).

The switch was located by range-fetching single members (author time, repair cycle 1):
- `63_20231207_024000` is the last file without the attributes and with floor codes;
- `63_20231207_024500` is the first file with the attributes and round codes.

The previous build mixed both variants. This recipe pins **only the round-era
variant**.

Every kept volume must have:

- exactly 13 sweeps with (elangle, nrays, nbins, rscale) =
  32.0/23.0/17.0/13.0/10.0/7.8/6.0/4.7/3.5 deg × 360 rays × 596 gates, then
  2.4 × 796, 1.4 × 996, 0.8 × 1284 and 0.5 × 1284, all at 250 m;
- VRADDH coded with gain 0.1 (float32), offset −300, nodata 0, undetect 1, as
  deflate-chunked uint16 LE;
- root `how/monitoring_calibration` present;
- every VRADDH code of dataset1..9 in 2734..3266 on the round lattice
  {round(10·(0.334306·c − 26.744502)) + 3000 : c = 1..255}.

`build.sh` (in `scripts/vraddh.py`) and `verify.sh` (in `scripts/verify_vraddh.py`)
each check these conditions with their own code. A failing volume is dropped as
`regime` and logged, never mixed in.

## Selection

Selection happens in two stages. `discover.sh` picks and pins candidates at author
time, and `build.sh` filters the downloaded volumes; `verify.sh` re-applies the same
filter.

1. `discover.sh` (author time, documented; produces `volumes.tsv`):
   - Walk the days of the pinned era (2023-12-07 02:45 – 2024-03-31) that have a
     daily zip, in chronological order, and read each day's AURA tarlist.
   - Among that day's pinned 13-tilt volumes, consider those that:
     - are inside the era;
     - have `file_sz_kb` ≥ 6000 (an echo-coverage proxy);
     - start at least **3 h after the previously picked volume**.
   - Pick the largest by `file_sz_kb` (ties go to the earliest), at most one per day.
     This gives 39 candidates.
   - For each candidate, HEAD the zip (pinning content-length and Last-Modified),
     range-GET the zip tail, parse the central directory (pinning offset, sizes and
     CRC32), and range-GET the member's local header (pinning the data offset).
2. `build.sh` drops a volume, in chronological order, that:
   - fails the pinned regime and writer variant (`regime`);
   - has an undetect share above **0.70** (`fill`);
   - has fewer than 200 distinct codes (`degenerate`);
   - starts less than 3 h after the previously *kept* volume (`adjacent`). This is a
     guard; discover already spaces its picks, so it does not fire.

   `verify.sh` re-derives every volume and requires the same decisions.

Lowering the 6000 KB threshold would not add usable volumes. In the previous build,
about half of the 6000–6500 KB volumes already exceeded the 0.70 undetect limit.

**Deviation from the scout/screener plan.** The candidate card proposed a fixed
04:00 UTC slot. Only 19 of 222 days with a 04:00 13-tilt volume have one ≥ 6500 KB,
and the probed 04:00 volumes of 4.8 MB and 6.3 MB had undetect shares of 0.81 and
0.73, so a fixed slot would leave only a handful of usable volumes. Picking the
largest volume per day keeps the same radar, task, coding, writer and season. Only
the time of day varies, and the 3 h spacing prevents near-duplicate scenes across
midnight.

The fill limit of 0.70 is set below the gate's 0.80 mode-share warning.

## Sample layout

- One file per kept volume: `samples/<id>/au63_pvol_vraddh_codes_u16/au63_<YYYYMMDD>_<HHMMSS>_vraddh.u16`.
- Contents: the 13 sweeps in `dataset1..13` order (32.0° first, 0.5° last). Each
  sweep is 360 rays × nbins gates, row-major, in the stored ray order (row 0 = first
  stored ray; `where/a1gate` gives the first-acquired ray). Each sample is 3,500,640
  values (7,001,280 bytes).
- `index/<id>/samples.jsonl` carries the standard fields plus source URL/member,
  writer variant, per-sweep signature and moment, undetect/nodata counts, distinct
  codes, min/max and sha256.

## Scripts

- `discover.sh` / `scripts/discover.py`: resolve `volumes.tsv` (not needed afterwards).
- `download.sh`: explicit `start-end` byte ranges of the pinned members only, about
  6–9 MB each. The full zips are never downloaded. Each member is validated with
  `scripts/validate_download.py`: zip/CRC checks plus a structural VRADDH decode.
  Member files of earlier pins that are no longer in `volumes.tsv` are removed.
- `build.sh`: self-test (`scripts/selftest.py`: synthetic zips and ODIM files,
  including floor-lattice and missing-`monitoring_calibration` rejections), then
  `scripts/build_vraddh.py`.
- `verify.sh`: self-test, then `scripts/verify_vraddh.py`. It uses an independent
  inflate, chunk-placement and lattice path. It re-applies the selection (including
  the spacing rule) and checks bytes, index statistics and manifest totals.
- `scripts/odim_h5.py` is the stdlib HDF5 reader of the accepted
  `fmi_opendata_fikor_pvol_phidp_u16` recipe. Its one change is that array-valued
  attributes are skipped instead of rejected.

## Novelty

- New source: NCI rq0 / AURA (BoM rapic ODIM volumes) is used by no local recipe,
  registry entry or downstream family.
- What is 16-bit about it: the uint16 codes are the producer's **native ODIM
  storage** of dealiased velocity. The information content is about 8-bit (the
  160-level rapic velocity plus a dealiasing mask; see Material). This is not a
  new high-resolution velocity measurement.
- The only `weather_radar_velocity` member is `fmi_radar_ppi_vrad_u8` (8-bit raw
  VRAD). Existing 16-bit radar families are different quantities: FMI PHIDP, NEXRAD
  ZDR, MRMS echo tops and NAM REFC.
- Pre-gate check (author time, 5 probe volumes, Strict v2): verdict STRONG. The
  nearest family is `umich_nclt_hokuyo_utm30lx_range_scans_u16` at fdist 0.447; FMI
  PHIDP u16 and NEXRAD ZDR u16 are not among the nearest neighbours.
- `novelty.py --url` crashes on this URL with `ValueError: Invalid IPv6 URL`, a tool
  issue. A manual grep of manifests finds the THREDDS host only in
  `nci_ga_wa_radiometric_line_eu_k_f32` (collection iv65, unrelated).

## Caveats

- Realized build: 39 pinned candidates, 34 kept, 5 dropped for `fill` (undetect
  share 0.704–0.736: 20231221_085500, 20231225_170000, 20240107_064000,
  20240115_041000, 20240224_062000), none for `regime`, `degenerate` or `adjacent`.
  That is 238,043,520 bytes (119,021,760 values). By month: Dec 2023 3, Jan 2024 15,
  Feb 2024 5, Mar 2024 11. Volume times cover 17 of the 24 UTC hours, and the minimum
  spacing between kept volumes is 3 h 45 min (20240129_235500 → 20240130_034000).
  Kept undetect shares run from 0.484 to 0.696, with 414–750 distinct codes per
  volume and 63–429 distinct valid codes per sweep. The dealiasing-change figures
  below were measured on the 32 volumes of the repair-cycle trial build and not
  re-measured on the two members added since then (20231215_162000, 20240130_034000).
- Undetect dominates many gates: per-volume undetect shares in the kept set are at
  most 0.70 by rule.
- One wet season (Dec 2023 – Mar 2024) only. Earlier data use the floor-era writer
  variant, and later seasons use other sweep signatures or another offset (see the
  table). All are deliberately excluded.
- About 8-bit effective resolution in a 16-bit container (see Material).
