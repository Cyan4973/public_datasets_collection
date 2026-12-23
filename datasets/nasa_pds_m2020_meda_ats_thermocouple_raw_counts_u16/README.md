# Mars 2020 MEDA ATS1: raw thermocouple counts (ATS_ATS1), uint16

These are raw level-0 ADC counts from the thermocouple of MEDA Air
Temperature Sensor unit 1 on NASA's Perseverance rover (Jezero crater). ATS1
sits on a small boom of the Remote Sensing Mast, at the 50-degree azimuth.
The data come from the NASA PDS Atmospheres Node bundle
`urn:nasa:pds:mars2020_meda`, collection `data_raw_env`.

Each sol's air-temperature EDR table,
`WE__<sol>___________ESD_ATS_________________J<nn>.CSV`, is one natural
record. The recipe keeps only the `ATS_ATS1` column, which the PDS4 label
describes as "Thermocouple counts of the unit mounted on the RSM at 50
degrees" (ASCII_Integer, max length 5). The column is logged once per second
during the sol's MEDA sessions, at about 31k–52k counts. It follows the
near-surface air temperature:

- Quiet nights give lag-1 delta standard deviations of about 60–85 counts.
- Convective daytime turbulence gives about 400–560 counts.

So every sample alternates between two very different local-variance regimes.

## Scope

- 1,861 sols carry exactly one ESD_ATS product each (J01/J02/J03, version
  1.0/2.0/3.0).
- Selection is fixed in `discover.sh` and `scripts/select_files.py`, from the
  labels only. A sol qualifies when its label has:
  - the standard 13-field schema
  - a 126-byte header
  - an ATS_ATS1 field declared exactly as above
  - a label sol equal to the folder sol
  - at least 1,000 records

  1,859 sols qualify; sols 2 and 14 are too short. They are sorted by sol and
  every 6th one is taken (positions 0, 6, 12, …). This gives **310 files**,
  1,681,432,520 bytes, sols 1–1975, from all 17 sol-range folders.
- `files.tsv` pins the folder, file name, sol, label size, label MD5, record
  count and version of each file.
- The stride only keeps the download under about 1.7 GB, which is about 60:1
  against the kept data. It is not a value-based choice.

## Cadence regime

The early-mission sols are logged at **2 Hz** (0.5 s SCLK steps). Probes
confirmed this on sols 18, 71 and 150. These are selected sols 18–150, 22
files. From sol 156 on, the cadence is 1 Hz; probes checked
sols 168, 500, 704, 903, 1202, 1499 and 1975.

A different cadence changes the delta statistics, so build keeps only the
1 Hz regime. It counts intra-session steps: positive SCLK steps of at most
10 s. A sol is skipped, with its counts logged, if it has no intra-session
step or if more than 1% of these steps fall outside 1.0 ± 0.1 s. The 2 Hz
files are still downloaded because the selection rule is label-based and
fixed in advance.

Realized result: 22 sols (18–150, all 100% off-cadence) skipped,
**288 samples**, 13,827,091 values, 27,654,182 bytes. Values per sample
1,795–88,774 (median 48,520); stored values 26,427–54,173. 1,468 empty
`ATS_ATS1` fields were dropped across the kept files; there were no
non-integer fields, no out-of-range integers and no non-monotonic SCLK steps.

## Output

There is one series, `meda_ats1_rsm50_thermocouple_counts_u16`. Each file,
`samples/<id>/meda_ats1_rsm50_thermocouple_counts_u16/sol_<SOL>_J<nn>.u16`,
holds one sol as raw little-endian uint16 in stored SCLK row order. Session
gaps are left unfilled and nothing is reordered.

## Policy (same in build and verify)

- Rows are dropped and counted, never filled, when `ATS_ATS1` is:
  - empty (`empty_ats1_rows`)
  - not an integer (`nonint_ats1_rows`)
- A whole sol is skipped, and its reason recorded in `ingest_stats.json`, if
  any of these holds:
  - any integer lies outside 0..65535. Values are never clipped.
  - it fails the 1 Hz cadence rule.
  - fewer than 1,000 values remain.
  - one value fills 80% or more of the sample.
- The following are fatal: a wrong header, field count or record count, a
  non-numeric SCLK, a non-CRLF record, or a size or MD5 mismatch.

## Exclusions

These columns are not collected:

| Column | Reason |
| --- | --- |
| `ATS_ATS2`, `ATS_ATS3` | The other two mast units. They are statistically identical siblings. |
| `ATS_ATS4`, `ATS_ATS5` | Rover-deck units. They are siblings too. |
| `ATS_ATS*_PRT` | PT1000 reference-junction counts, a smooth and different regime. |
| Timestamps | SCLK is used only for the cadence rule. |

Other MEDA sensors are not collected either. The PS Barocap counts are
already a separate accepted recipe,
`nasa_pds_m2020_meda_ps_rsp2m_barocap_raw_counts_u32`. No calibration to
kelvin is applied.

## Scripts

- `download.sh` runs a synthetic self-test and a liveness probe. It then
  fetches the files into resumable `.part` files (`curl -C -`, stall-based
  abort, no `--max-time`, 4 in parallel) and promotes each one at its pinned
  size. Last, it checks the label MD5s and runs a full semantic parse that
  reports the sols build would skip.
- `build.sh` writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`. Each index row carries min, max and
  distinct counts taken from the stored uint16, plus the sample SHA-256.
- `verify.sh` runs an independent parser: the csv module with header lookup
  and Decimal SCLK steps. It re-applies the policy, rebuilds the samples with
  `array('H')` and compares them byte for byte. It also re-checks the index,
  the stats and the manifest totals, and rejects constant or degenerate
  samples.
- `discover.sh <scratch>` re-runs the resolution. It walks the listings,
  fetches every ESD_ATS label, and writes `files.tsv` to the scratch
  directory.

## Early breadth check

A Strict v2 gate was run before the download on 7 probe sols (168, 500, 704,
903, 1202, 1499, 1975) built with this parser. The verdict was **OK**, not
redundant:

- best depth-3 ratio 1.63 (`zl.delta_int`), production gap +0.13%
- nearest family `tr_ood:nclt_velodyne_sync_xyz_u16` at fdist 0.337 (d_bf
  0.004, c_top3 0.036). This is not a clone, because fdist is at least 0.15.
- next nearest: the ECMWF vo500 packed codes at 0.387 and SHERLOC Raman
  region 2 at 0.410

## License

The NASA science data license (https://science.data.nasa.gov/about/license)
puts data from NASA-led missions under CC0 unless a file is marked with a
restrictive notice; these labels carry none. MEDA is a contributed instrument
(CAB, INTA-CSIC) on the NASA/JPL Mars 2020 mission. Cite the PDS MEDA bundle
and Rodriguez-Manfredi et al. (2021), Space Sci Rev 217:48.
