# NuSTAR mast laser-metrology aspect float64 development

## Outcome

Accepted `heasarc_nustar_mast_aspect_metrology_f64`. It holds 119 complete NuSTAR mast-aspect solutions from the HEASARC archive (`event_cl/nu<obsid>_mast.fits.gz`, table `MAST_ASPECT`). There are three primary float64 series, one sample per observation per series:

- `mast_t_fbob_x_mm_f64`: T_FBOB x, translation from the focal-plane bench to the optics bench, in mm.
- `mast_t_fbob_y_mm_f64`: T_FBOB y, in mm, with a fixed mechanical offset of about 155–164 mm.
- `mast_q_fbob_z_f64`: Q_FBOB z, the informative component of the bench-to-bench rotation quaternion.

This is the corpus's first family measuring the internal structural flexure of a deployable telescope mast. The corpus already has sky-pointing aspect families (Chandra ASOL, Kepler FGS centroids, MRO CK attitude quaternions), but none at this quantity, so it is labelled `new_quantity`.

## Source and rights

- **Source:** HEASARC NuSTAR observation archive, `https://heasarc.gsfc.nasa.gov/FTP/nustar/data/obs/<cycle>/<digit>/<obsid>/event_cl/`.
- **Files:** 119 pinned `.gz` files, 99,240,131 compressed bytes in total. Each file's size, NAXIS2, DATASUM and CHECKSUM are pinned in `sources.tsv`, whose SHA-256 is `0056a193…`. The per-file SHA-256 is recorded in `download_plan.tsv` at download time.
- **Product:** written by `numetrology` 0.1.9/0.1.10 (NuSTARDAS v1.9.2–v2.1.6) from the onboard laser-metrology system: two lasers on position-sensitive detectors (PSDs).
- **License:** CC0-1.0. The NASA SMD data license says that "data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero". The HEASARC data policy adds: "HEASARC materials are all available freely for your use." NuSTAR is a NASA SMEX mission.
- **Personal data:** the files carry no restrictive notice and no observer or PI keyword.

## Shape and conversion

- **Natural record:** one observation's MAST_ASPECT table. Each sample is one column over all rows, in stored order.
- **Decode:** gunzip, walk the FITS headers to `EXTNAME = MAST_ASPECT` (TIME 1D, T_FBOB 3D, Q_FBOB 4D, NAXIS1 = 64, unscaled), unpack each row as `>8d`, keep words 1, 2 and 6, and write them bit-exact as `<d`.
- **Excluded columns** (verify.sh checks the first two on every file):
  - T_FBOB z is the constant 10545.8768 mm.
  - Q_FBOB x and Q_FBOB y are exactly 0.
  - Q_FBOB w = sqrt(1−qz²).
  - TIME is an auxiliary clock.
- **Selection** (`discover.py`, which documents the choice; `download.sh` does not run it):
  - Strata over the sorted obsid list of each cycle: 16 per cycle for cycles 06–12, 3 per cycle for cycles 00–05.
  - In each stratum, take the first obsid that passes a 32 KiB prefix probe: 0.25 s cadence on at least 99% of steps, 10k–200k rows, expected layout, and a target name not already chosen.
  - The 0.0625 s METSTATE 0 files and the 1 s files are excluded, to pin one cadence.
  - The 200k-row cap bounds the total size. It excluded 887 longer eligible files, but it cuts no file.
- **Width:** these are native pipeline doubles. No value survives a float32 round trip, and the low mantissa bits are fully populated.

## Accepted output

| series | samples | values | bytes | range |
|---|---|---|---|---|
| mast_t_fbob_x_mm_f64 | 119 | 9,441,859 | 75,534,872 | −3.969 … 2.967 mm |
| mast_t_fbob_y_mm_f64 | 119 | 9,441,859 | 75,534,872 | 155.228 … 163.578 mm |
| mast_q_fbob_z_f64 | 119 | 9,441,859 | 75,534,872 | 0.000958 … 0.005246 |
| **total** | **357** | **28,325,577** | **226,604,616** | |

- **Sample sizes:** 10,799 to 196,799 values per sample, median 21,599.
- **Coverage:** DATE-OBS 2020–2026; 119 distinct target names; 118 files at METSTATE 6 and 1 at METSTATE 4.
- **Time gaps:** 7 files contain small gaps. They are recorded in the index and kept as stored.
- **Strict v2 verdict: OK.** No redundant series, sibling clones, fill warnings or interleave warnings.

| series | best_bf | top op | gap_pct | nearest family | fdist | d_bf |
|---|---|---|---|---|---|---|
| x | 3.35 | divide_by_gcd | −1.93% | appliances_energy_uci appl_t6 | 0.115 | 0.478 |
| y | 3.92 | range_pack | −1.94% | appl_rh_8 | 0.324 | – |
| qz | 3.41 | field_lz | −0.05% | appl_rh_7 | 0.156 | 0.472 |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself: VERIFY OK on 119 files. verify.py has its own decoder and re-derives every sample byte for byte.
- **Local build:** build.py reads only local files and enforces the SHA-256 of each `.gz` recorded in `download_plan.tsv`.
- **Download log:** the 119 fetches all passed FITS CHECKSUM/DATASUM. The intermittent `curl: (22) 404` lines are transient; each one was retried and succeeded.
- **Independent bit-exactness:** my own minimal decoder reproduced all 3 series byte-exact on obsids 10601005001, 61161002002 and 90702303003.
- **Byte statistics** (6 files examined with `struct`):
  - 0% of values are float32-exact, and mantissa trailing-zero counts are geometric.
  - Distinct fraction is 0.14–0.61, adjacent repeats 0.07–0.23, mode share at most 0.022.
  - x, y and qz share the same equal-value partition: they are projections of one quantized two-spot PSD state. Their compression profiles still differ, and Strict v2 sibling clustering found no clone.
  - No two observations overlap in time.
- **METSTATE:** the HEAsoft 6.27.1 release notes describe METSTATE 4 and 6 as laser-metrology state flags introduced by the 16 March 2020 flight-software upgrade for laser longevity, with no change to science-data quality. So these are measured solutions, not simulated single-laser contingency files. The single METSTATE 4 file (2020-03-18) is statistically in-distribution.
- **Rights:** I re-read both evidence pages from the downloaded HTML, and the FITS headers carry no rights keywords and no observer or PI keyword.
- **Novelty:**
  - `novelty.py --terms` found no NuSTAR, FBOB or numetrology hit outside this candidate.
  - `--url` crashed inside novelty.py on a malformed URL elsewhere in the corpus (a tooling bug), so I grepped by hand: there is no NuSTAR source in `datasets/`, the registry or downstream.
  - The `--type`, `--instrument` and `--archive` lookups returned 0/0/0.
  - I relabelled novelty from the card's `new_modality` to `new_quantity`, because spacecraft-aspect and attitude f64 families already exist.
