# Cremona elliptic-curve minimal Weierstrass coefficients int64 development

## Outcome

Accepted `cremona_ecdata_elliptic_curve_weierstrass_coeff_i64` from John Cremona's elliptic-curve database (`JohnCremona/ecdata`, pinned commit `6fedd3ab463a70e52061ebc0b04832ad19fd2e01`). This repository holds the source data behind the LMFDB elliptic-curve pages (Zenodo doi:10.5281/zenodo.161341).

The family holds the exact integer coefficients a6 and a4 of the global minimal Weierstrass model `y^2 + a1xy + a3y = x^3 + a2x^2 + a4x + a6` for every elliptic curve over Q with conductor below 500,000. It is the first computational number-theory material in the corpus at any width, locally or downstream.

## Source and rights

- Source: the 50 plain-text tables `allcurves/allcurves.00000-09999` … `allcurves.490000-499999` at the pinned commit, fetched from raw.githubusercontent.com.
- Download bytes: 118,184,327 in 50 files. Each file's exact size, git blob SHA-1 and SHA-256 are pinned in `resources.tsv`. A GitHub API listing at the pinned commit gives exactly 50 files and the same total.
- License: Artistic License 2.0. The pinned data-repository README (sha256 `619466f9…`) says: "This is a repository of the data files containing the Cremona Database of all elliptic curves over Q of bounded conductor. The data is available under TheArtistic License 2.0: see the file LICENSE for details." The LICENSE file (sha256 `e7000d15…`) is the OSI-approved Artistic 2.0 text, which permits use for any purpose. The grant sits in the data repository and names the data files.
- No credentials and no personal data.

## Shape and conversion

Each source row is `N class num [a1,a2,a3,a4,a6] r t`. A natural record is one published conductor-range table, the publisher's own file unit. Each sample is that table's a6 (or a4) column in source row order: conductor, then isogeny class, then curve number.

Each decimal token goes through `int()`, a range check against [-2^63, 2^63), then `struct.pack('<q')`. There is no scaling, offset, delta or reordering.

a1, a2 and a3 are excluded because they only take values in {-1,0,1}. Rank, torsion, conductor and class are not emitted. Rows where a6 lies outside int64 are dropped from both series, never clamped or wrapped, which keeps the series row-aligned. a4 never overflows. The dropped labels are recorded in `build_stats.json`, per-file counts are in the index, and the totals are in the manifest. Tables up to conductor 49,999 lose at most 2 rows each. The two top tables lose 63 each, about 0.11%.

## Accepted output

| series | samples | values | bytes | min | max | values outside int32 |
| --- | --- | --- | --- | --- | --- | --- |
| `a6_i64` | 50 | 3,063,485 | 24,507,880 | -9,172,896,798,628,886,758 | 9,210,505,487,218,663,392 | 15.447% |
| `a4_i64` | 50 | 3,063,485 | 24,507,880 | -17,830,265,246,325 | 32,752,632,897,935 | 1.713% |

- Source rows: 3,064,705. Dropped for int64 overflow: 1,220 (0.040%).
- Primary output: 100 samples, 6,126,970 values, 49,015,760 bytes.
- Sample sizes: 57,252 minimum, 60,585.5 median, 67,848 maximum values.
- Strict v2 verdict: STRONG.
  - `a6_i64`: nearest family `tum_rgbd_quaternion_f64`, fdist 0.447, best_bf 2.057, gap_pct -4.03%.
  - `a4_i64`: nearest family `sec_fsd_usd_stockholders_equity_i64`, fdist 0.349, d_bf 0.154, gap_pct -7.38%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings. I re-ran `verify.sh` myself and it passed (`verify_ok`). It re-parses every table with a separate regex code path and compares every sample byte for byte.
- I decoded samples with `struct` across 8 tables per series. The first values of `allcurves.00000-09999` are a6 = -20, -263580, 0 and a4 = -10, -7820, 0, which match curves 11a1, 11a2 and 11a3.
  - a6 is about 50% negative and its median |a6| grows smoothly from 1.3e4 to 3.4e6 with conductor. It reaches 63 bits and uses the full 1–8-byte histogram.
  - a4 reaches 44 bits, so int64 is the smallest standard width that holds it and the width is honest.
  - Median log|a4|/log|a6| is 0.705, consistent with the expected |a4| ~ |a6|^(2/3).
  - No two of the 100 payloads are identical, cross-file overlap of large values is negligible, and no value fills the samples (zero mode ≤0.85%).
- `build.sh` uses only local files. `download.sh` uses curl only, with the commit pinned and size, blob SHA-1 and SHA-256 checked per file plus semantic row validation. The download log shows `validation_ok=1`.
- Rights: I read the downloaded README and LICENSE myself, and both SHA-256 values match the pins.
- Novelty:
  - `novelty.py --terms` and `--type`/`--instrument`/`--archive` return nothing.
  - `--url` crashes on an existing malformed manifest URL (a tool bug). A direct grep of `datasets/`, `attempts/`, `reports/` and `staging/` for JohnCremona/ecdata/allcurves finds only this candidate's ledger row.
  - The downstream le-u64 listing has no comparable family.
- Caveat: the material is the deterministic output of a mathematical enumeration, not a physical measurement. It is native published integer data with magnitude meaning, and nothing is numericized locally.
