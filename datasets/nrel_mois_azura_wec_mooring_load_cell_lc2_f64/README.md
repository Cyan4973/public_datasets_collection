# NREL MOIS on the NWEI Azura WEC: mooring line load cell LC2 tension (float64)

Mooring-line tension from load cell LC2 (LCM Systems, S/N 25688) on the
half-scale Northwest Energy Innovations Azura wave energy converter at the US
Navy Wave Energy Test Site (30 m berth, Kaneohe Bay, Oahu). It was logged at
50 Hz by the NREL Modular Ocean Instrumentation System (MOIS, NI CompactRIO +
LabVIEW) as NI TDMS float64. One sample is the complete LC2 column of one
hourly LoadCell TDMS file: 180,000 values, 3,600 s. 130 hours spread over
2015-06-01 .. 2016-03-19 are collected. Values are written exactly as
stored, as little-endian IEEE-754 float64.

- Source: DOE Marine Energy Data Lake, `s3://marine-energy-data/mois/`
  (anonymous HTTPS, `https://marine-energy-data.s3.amazonaws.com/`). It is
  linked from MHKDR submission 146 "NREL MOIS Data for NWEI Azura",
  <https://mhkdr.openei.org/submissions/146>. Documentation is in MHKDR
  submission 52 (DOI 10.15473/1245827).
- License: CC BY 4.0.
  - Submission 146 JSON-LD:
    `"license": "https://creativecommons.org/licenses/by/4.0/"`.
  - Submission 52 has the same license.
  - The AWS Open Data registry entry "NREL MOIS Data for NWEI Azura" says
    "Creative Commons Attribution 4.0 United States License".

## Material

- `mois/<year>/<month>/loadcell/<doy>_<hour>_0_<year>_LoadCell.tdms` holds one
  file per UTC hour. The file name hour matches the first Timestamp
  (LabVIEW 1904 epoch, UTC).
- Each file has two TDMS 4713 segments:
  - ToC 0x06: metadata only.
  - ToC 0x2E: the five channels `/'LoadCell'/'Timestamp','LC1','LC2','LC3','LC4'`,
    all `tdsTypeDoubleFloat`, `NI_ArrayColumn` 0..4. It holds 7,200,000 raw
    bytes, which is 180,000 interleaved rows of 5 float64.
- A full file is exactly `7,200,628 + len(stem)` bytes. The 1-byte size
  differences come from the root `name` property.
- Shorter files have fewer rows (40 bytes per missing row). Hour-00 files are
  often irregular. Files of 720,650 bytes (April–June 2016) begin with zero
  rows. All of these are excluded.
- LC2 values lie exactly on the affine ADC lattice
  `-0.028289670 + k * 0.088928741694`, with residual < 1e-12. This held in
  every healthy hour probed from June 2015 to September 2016.

### Units

The units are lbf. Confidence is high but not certain.

- `LCM Loadcell Calibrations.xlsx` (submission 52) has one sheet per cell. The
  sheet `LC2 #25688` calibrates the cell in "lbs", 0 .. 55,115 lb, with
  output in mV/V. Its BSL slope is 3.3587e-5 mV/V per lb.
- A 24-bit ±25 mV/V bridge ADC (NI 9237 class) has an LSB of 2.980e-6 mV/V.
  That equals 0.08873 lb per count, within 0.2% of the observed lattice step
  of 0.08893.
- The sheet does not give the exact field gain or zero that LabVIEW applied,
  so the affine constants above are measured from the data, not taken from
  the sheet.
- The magnitudes fit a half-scale WEC mooring. In the realized 130 hours the
  hour means are 200–627 lbf, the per-hour sd is 137–442 lbf, and the
  values span [-404.4, 3193.4] lbf. Values below zero (down to about -400
  lbf) appear in troughs. A mooring line cannot push, so these show that the
  logged zero is not exactly zero tension: the tare or zero offset that
  LabVIEW applied is unknown. Treat the absolute level as approximate. The
  dynamics are what this series is for.

### Deployment regimes and what is kept

A survey reads 30 s in the middle of one file every 2 days at 12 UTC. Full
detail is in `discover_20261223.log`.

| period | LC2 state | kept |
| --- | --- | --- |
| 2015-06-01 .. 2015-08-02 | healthy, hour mean ~350–650 lbf, sd 220–450 | yes |
| 2015-08-03 .. 2015-10-14 | failed: constant -746377.0, then 745599.6 | no (off-lattice) |
| 2015-10-15 .. 2015-11-16 | healthy, mean ~220–320, sd 200–430 | yes |
| 2015-11-17 .. 2016-01-09 | calm: sd ~35–60, lag-1 autocorrelation 0.4–0.9, dominated by the ~35 lbf white noise floor | no (noise floor) |
| 2016-01-10 .. 2016-03-19 | healthy, mean ~370–570, sd 120–330 | yes |
| 2016-03-20 .. 2016-09 | baseline drift: hour means fall to -5,400 lbf by late March, then climb back to +2,300 by late September 2016. The dynamic part is unchanged. | no (not a physical tension level) |
| 2016-04 .. 2016-06 | 720,650-byte zero-filled files; no LoadCell files for most of May | no |
| 2018 | separate redeployment | not considered |

So the collected material is one sensor with one fixed calibration lattice,
at 50 Hz, in one unit, in its physically plausible operating regime.

## Selection (`discover.sh` → `scripts/discover.py` → `sources.tsv`)

1. Take one candidate per calendar day from 2015-06-01 to 2016-03-19. The
   target hour alternates between 06 UTC (20:00 HST) and 18 UTC (08:00 HST).
   If that hour is missing or not a full file, try +1, -1, +2 and -2 hours.
2. Screen the chosen full file with HTTP range reads of three 1,000-row
   windows, at rows 0, 89,500 and 179,000. Each window must pass all of these:
   - 50 Hz timestamps, with the first one at the file hour;
   - every LC2 value on the lattice;
   - lag-1 autocorrelation ≥ 0.93;
   - window mean in [-250, 1500];
   - values in [-1500, 6000];
   - ≥ 300 distinct values.

   A failing day is skipped.
3. 161 days pass. They are thinned to 130 evenly spaced files:

   | month | files |
   | --- | --- |
   | 2015-06 | 24 |
   | 2015-07 | 25 |
   | 2015-08 | 2 |
   | 2015-10 | 14 |
   | 2015-11 | 12 |
   | 2016-01 | 17 |
   | 2016-02 | 21 |
   | 2016-03 | 15 |

   66 files target 06 UTC and 64 target 18 UTC. The total is 936,084,381
   bytes.

`sources.tsv` pins the key, size, S3 ETag (single-part upload, so ETag = MD5)
and LastModified of each file.

## Conversion

`scripts/mois_lc2.py` is a pure-stdlib TDMS reader. It parses the lead-ins,
object lists, raw-data indices and properties, and enforces the exact layout
described above. The raw region is read as 180,000 rows of 5 little-endian
float64. Element 2 of each row (`LC2`, `NI_ArrayColumn` 2) is written in
time order, bit-for-bit. There is no scaling, no offset removal and no
resampling.

Timestamp is a regular 50 Hz axis and is not emitted. LC1 and LC3 are not
emitted: they are stuck or at garbage offsets for much of the deployment.
LC4 is not emitted either: it is another mooring line with a statistically
similar signal, so LC2 stands as the one representative.

### Quality screen

Build applies the screen to every full file, and a failure is fatal.
`verify.sh` re-checks it. A file must pass all of these:

- the first timestamp is within 1 s of the file hour;
- every timestamp step is 0.02 s ± 1e-4;
- every LC2 value is on the lattice (residual ≤ 1e-8);
- values are in [-1500, 6000];
- the hour mean is in [-250, 1500] lbf;
- there are ≥ 2,000 distinct values;
- the most common value covers ≤ 5% of the hour;
- the lag-1 autocorrelation is ≥ 0.90;
- at least 10 of the 12 five-minute blocks have lag-1 ≥ 0.85.

The last two conditions reject hours where most of the record is the noise
floor (the UNH TDP thrust precedent). If a pinned file fails, build stops and
lists it in `filtered/<id>/rejected.json`; nothing is silently dropped.

Healthy probe hours have lag-1 0.98–0.99, 12/12 good blocks, and
15,000–20,000 distinct values per hour. Raw zlib ratio is about 1.3–1.4.
An early Strict v2 gate on 5 probe hours returned verdict OK:
- nearest family is EMPIAR Euler angles, with fdist 0.278;
- own best depth-3 ratio is 5.53 via `zl.tokenize_numeric_sorted`, because
  the lattice is exploitable;
- production gap is +0.86%.

## Output

- `samples/<id>/lc2_mooring_tension_lbf_f64/<stem>.bin`: 130 files of
  1,440,000 bytes each (180,000 float64), 187,200,000 bytes in total.
- `index/<id>/samples.jsonl`: one row per sample. Besides the standard fields
  it has the hour start, the source key/URL/ETag/SHA-256, the lattice
  constants, the sample SHA-256, and these statistics: min/max/mean/std,
  distinct count, top-value fraction, lag-1 and block lag-1.
- `filtered/<id>/build_stats.json`: aggregate counts.

## Scripts

- `discover.sh`: documents how `sources.tsv` was resolved. It makes
  paginated ListObjectsV2 calls with continuation tokens, skips 0-byte keys
  and `.zip` stubs, and does about 120 KB of range reads per screened file.
  It is not needed to rebuild.
- `download.sh`: runs `curl -C -` per file into `.part`, with
  `--speed-limit 1024 --speed-time 120` and retries. It checks the exact
  size, MD5 = pinned ETag, and the TDMS layout, and records SHA-256 in
  `download_manifest.tsv`. Expected download: 936,084,381 bytes.
- `build.sh`: local only. It re-checks SHA-256, the layout and the screen,
  then writes the samples and the index.
- `verify.sh`: uses `scripts/verify_lc2.py`, which does not import the build
  module.
  - It decodes each file with fixed-layout arithmetic: the raw region is the
    last 7,200,000 bytes, and the lead-in offsets and channel metadata are
    checked by scanning.
  - It checks that the sample bytes equal the LC2 column and that MD5 and
    SHA-256 match.
  - It recomputes every statistic and re-applies the screen.
  - It rejects duplicates, and checks the manifest counts and the 1 GB cap.
