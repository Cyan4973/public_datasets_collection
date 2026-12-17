# RHESSI Observing Summary Compressed Count-Rate Codes (UInt8)

Native 8-bit, on-board-compressed count-rate codes from the RHESSI
observing summary (NASA SMEX, 2002-2018): the detector-averaged count rate of the
nine germanium spectrometer detectors per 4-s interval. There is one UT day
(21,600 intervals) per sample, and two representative energy bands are emitted
as separate homogeneous series.

| series | FITS column | regime |
|---|---|---|
| `rhessi_obssumm_rate_code_6_12kev_u8` | `COUNTRATE[:,1]` (6-12 keV) | thermal/flare band: orbital plateaus, flare climbs, attenuator steps |
| `rhessi_obssumm_rate_code_50_100kev_u8` | `COUNTRATE[:,4]` (50-100 keV) | non-thermal band: orbit-modulated background, rare flare spikes |

## Source and license

- Archive: <https://hesperia.gsfc.nasa.gov/hessidata/metadata/catalog/>, NASA GSFC
  HESPERIA. The catalog holds 6,031 daily `hsi_obssumm_YYYYMMDD_NNN.fits` files from
  2002-02-12 to 2018-08-05. They were reprocessed in November 2019 and carry
  Last-Modified 2020-01-03.
- License: CC0-1.0 under the NASA Science Data license
  (<https://science.data.nasa.gov/about/license>): "Unless the data file is marked
  with a restrictive notice or license, data that is provided from a NASA-led
  mission including observations, engineering, calibration, and auxiliary data are
  licensed as Creative Commons Zero. There are no restrictions on the usage of these
  data." RHESSI was a NASA-led Small Explorer. The FITS primary headers
  (`TELESCOP='HESSI'`, `OBSERVER='hessiops'`) carry no restrictive notice.

## What the values are

`HSI_OBSSUMMRATEDATA` is a FITS binary table with 21,600 rows and one column,
`COUNTRATE`, of type `9B` (9 unsigned bytes per row, one per energy band). Its
header comment reads "compressed c/s/d, see hsi_obs_summ_decompress". Each byte is
RHESSI's native quasi-logarithmic count-rate compression code. SolarSoft expands
it to counts/s/detector with `hsi_obs_summ_decompress`. **The recipe emits the
codes unchanged and does not decompress them.** The code is the archived,
machine-facing representation.

Code 0 means no data, which covers spacecraft night, SAA passages and gaps. Zeros
stay in place, so every sample keeps the full 4-s UT-day lattice. Band edges come
from `HSI_OBSSUMMRATEINFO.ENERGY_EDGES` = 3, 6, 12, 25, 50, 100, 300, 800, 7000 and
15000 keV. The column indices are resolved from these edges, not assumed.

## Scope

- Every 3rd UT day from 2002-02-12 to 2017-12-31: 1,934 days spanning the
  whole science mission (solar cycles 23 and 24, anneals, detector degradation).
  2018 is excluded because science operations had ended; the probed 2018-03-01 is
  all zeros.
- When a date has several reprocessing versions, the highest `_NNN` version is
  used. 11 dates have duplicates. The lower versions are truncated reprocessings:
  for example, `20020419_111` is 70% zero, while `20020419_121` is 24% zero.
- `files.tsv` pins all 1,934 file names and is itself SHA-256 pinned.
  `scripts/discover.py` regenerates it from the catalog listing.
- A day is dropped from a series when one code covers at least 80% of its
  intervals. This catches all-zero, mostly-off and constant days. Drops are
  per series, and `filtered/<id>/build_stats.json` lists every dropped day.

## Acquisition

`download.sh` does four things:

1. Fetches the catalog listing (about 4.3 MB) and checks that every pinned name
   is still published.
2. Fetches bytes 0-262143 of each pinned file, sequentially, with curl retries,
   per-file re-attempts with backoff, and a 0.5 s polite delay. It requires
   HTTP 206 and `Content-Range: bytes 0-262143/<total>`.
3. Runs the FITS validation, `scripts/rhessi_obssumm.py validate`, on every
   prefix. Invalid prefixes are deleted, so a re-run fetches them again.
4. Writes `ranges.sha256` and checks it against `pinned_ranges.sha256`, which
   was recorded from the first complete run (1,934 entries).

The 256 KiB prefix contains the primary header, the ID and info tables,
`HSI_OBSSUMMRATEINFO` and the full `HSI_OBSSUMMRATEDATA` table, which occupies
data bytes 34,560-228,959 in every probed era. The mod-variance, ephemeris and
flag extensions are never fetched. The expected download is about 507 MB of
prefixes plus the listing.

Mirrors: during the first driver run (2026-12-17), HESPERIA answered more and
more requests with empty replies (curl error 52), and after about 415 files it
answered every request that way, including its root page. The run averaged
about 50 s per file and timed out. `download.sh` now tries the official UC
Berkeley SSL mirror first, at
`http://hessi.ssl.berkeley.edu/hessidata/metadata/catalog/` (plain HTTP,
because its HTTPS endpoint drops TLS through the proxy), and falls back to
HESPERIA. The Berkeley listing has the same 6,031 names, and the prefixes
fetched from it were byte-identical to the ones already fetched from HESPERIA.
The transport does not decide integrity. Every prefix goes through the FITS
validation, and once `pinned_ranges.sha256` exists every prefix must match
it. `range_headers.tsv` records which host served each file.

## Build and verify

`build.sh` runs a synthetic-FITS self-test first. It then walks each prefix's
2880-byte header blocks and asserts the following:

- `TELESCOP='HESSI'`, and `DATE_OBS` equals the file date
- in RATEINFO: `N_TIME_INTV=21600`, `TIME_INTV=4.0`, `N_ENERGY_BANDS=9`, the
  exact `ENERGY_EDGES`, and `UT_REF` equal to the day start in seconds since
  1979-01-01
- in RATEDATA: `NAXIS1=9`, `NAXIS2=21600`, `TFORM1='9B'`, `TTYPE1='COUNTRATE'`,
  and a data extent inside the prefix

If those checks pass, it de-interleaves the table with `data[band::9]` and writes
`samples/<id>/<series>/<YYYYMMDD>.bin` (21,600 bytes each) plus
`index/<id>/samples.jsonl`.

`verify.sh` checks against `pinned_ranges.sha256` when that file is present. It
then re-derives every sample from the downloads with the same drop rule and
byte-compares the files. It also checks that no dropped day was written, no
sample is constant, the index rows are exact, there are no stray files, and the
manifest `sample_count` and `total_size_bytes` match.

## Realized output (build 2026-12-17)

- All 1,934 pinned prefixes passed the FITS validation. Their SHA-256 values are
  pinned in `pinned_ranges.sha256`. 412 prefixes came from HESPERIA in the first
  run; `range_headers.tsv` predates the host column for these, so their host
  field is empty. The other 1,522 came from the Berkeley mirror.
- 6-12 keV: 1,848 days kept and 86 dropped (39,916,800 bytes, codes 0-169).
- 50-100 keV: 1,849 days kept and 85 dropped (39,938,400 bytes, codes 0-162).
- Total: 3,697 samples and 79,855,200 bytes. Each year from 2002 to 2017 keeps
  93-122 days.
- Code-0 (no-data) share per day, p10/p50/p90: 0.15/0.30/0.41 at 6-12 keV and
  0.15/0.16/0.41 at 50-100 keV. Distinct codes per day, median: 71 and 47.
- On the same day, the two bands differ at about 84% of positions (median).

## Breadth check

On the full build, `zlsim gate` (Strict v2) returned verdict `OK`, with no
redundant series, no sibling clones and no fill or interleave warnings.

| series | nearest family | fdist | production gap |
|---|---|---|---|
| 6-12 keV | `household_power_uci:power_hvac` | 0.389 | -1.8% |
| 50-100 keV | `household_power_uci:power_hvac` | 0.347 | +0.5% |

The closest compression match is `gps_l1_cn0_dbhz_u8` for 6-12 keV
(d_bf 0.004). It is not a clone: c_top3 is 0.11 and fdist is 0.42.

Authoring check, for the record:

A Strict v2 `zlsim gate` on 9 probe days, across 2002-2017, returned verdict
`OK`. There was no sibling clone between the two bands and no corpus clone. The
nearest families sit at fdist 0.31-0.37: `household_power_uci:power_hvac` and
gnomAD median coverage. The production gaps are -2.9% (6-12 keV) and -7.0%
(50-100 keV).
