# SOFIA HAWC+ Level-0 raw SQ1 feedback (int32)

Raw detector readout of HAWC+, the far-infrared camera of the SOFIA airborne
observatory. The camera has transition-edge-sensor (TES) bolometer arrays read out
through a SQUID time-division multiplexer. Each Level-0 RAW FITS file holds one scan.
Its `Timestream` binary table has one row per readout frame (203.25 Hz). The
`SQ1Feedback` column (`5248J`) gives the digital first-stage SQUID feedback value of
every multiplexer channel: 41 rows x 128 columns = 5,248 channels (R0/R1/T0/T1
subarrays, `row0col0, row0col1, ...`).

**The values are raw SQUID feedback DN, not flux.** They follow the detector power
through the flux-locked loop. They jump by a fixed step whenever the SQUID slips a
flux quantum (a "flux jump"). The instrument records those slips in the separate
`FluxJumps` column (`5248I`), which this recipe does **not** emit and does not
apply. No calibration, flat-fielding, jump correction or demodulation is done.

## Scope

- 10 files from 10 flights in 8 observing cycles (OC5N, OC6K, OC7F x2, OC7J, OC8E,
  OC9D x2, OC9R, OC9W; 2017-10 to 2022-09), pinned in `files.tsv`.
- One regime only:
  - observation type IMA
  - `INSTCFG=TOTAL_INTENSITY`
  - `INSTMODE=OTFMAP` (Lissajous scans, `CHOPPING=F`)
  - band A, 53 µm (`SPECTEL1=HAW_A`)
  - half-wave plate open (`SPECTEL2=HAW_HWP_Open`)
  - `SMPLFREQ=203.252` Hz and `TFORM1=5248J` in every file
- Excluded: CAL and POL files, chop-nod (C2N) imaging, other bands, and other HWP
  settings.
- 41,400 frames, 217,267,200 int32 values, 869,068,800 bytes of samples. Download:
  1,331,467,200 bytes. The whole table row is 31,949 bytes, and SQ1Feedback is
  20,992 bytes of it. The columns are interleaved per row, so the whole file is
  fetched.
- Why only 10 samples: typical band-A IMA files are 430-680 MB, which is
  280-450 MB of SQ1Feedback each. So the files were picked among the shorter
  band-A Lissajous scans (1,000-8,000 frames, 4.9-39 s), using at most two per
  flight and as many cycles as possible. The total stays below ~0.9 GB. The files
  are not cut: one sample is one complete scan file.

## Sample layout

`samples/sofia_hawc_plus_raw_sq1_feedback_i32/hawc_band_a_sq1_feedback_i32/<file stem>.bin`:
little-endian int32, frame-major `[NAXIS2, 5248]`, exactly as stored apart from the
byte order. The samples keep:

- the 1,745 unpopulated multiplexer slots, which always read 0 (about 33% of the
  values);
- stuck or railed pixels (for example -5,641,109 and 5,672,769);
- frames whose `Flag` column is non-zero (1 = rewind, 2 = IV, 3 = between scans).

Almost every value lies within about ±5.67e6. A rare few, at most 2e-4 of the
values in 4 of the 10 files, go beyond that: the extremes are 9,633,906 (F656) and
-16,777,216 = -2^24 (F776). So the upper bytes are used. In the realized build,
3,503 channels are live. Over the first 400 frames of each file, about 250-340 of
them are constant (stuck). The median absolute frame-to-frame change on live
channels is 160-280 counts, and the 99th percentile is 1,100-2,000.

## Rights

[science.data.nasa.gov/about/license](https://science.data.nasa.gov/about/license):
"Unless the data file is marked with a restrictive notice or license, data that is
provided from a NASA-led mission including observations, engineering, calibration,
and auxiliary data are licensed as Creative Commons Zero."

SOFIA was NASA-led: it was 80% NASA and 20% DLR. NASA Ames ran science and mission
operations with USRA, and NASA Armstrong operated the aircraft. HAWC+ is a NASA
facility instrument developed at JPL. The IRSA SOFIA directory pages themselves
carry no license text.

To honour the "restrictive notice" clause, `download.sh` and `build.sh` scan every
header card of every file, primary and extension headers alike, for wording such as
proprietary, restricted, copyright, license, embargo or export control. Any hit
aborts the run. None were found at probe time.

## Scripts

- `download.sh`: curl, resumable. Checks for each file:
  - the pinned size and the pinned sha256 (recorded at the first download, 2026-12-16);
  - the FITS HDU chain ends exactly at EOF;
  - the regime keywords;
  - the SQ1Feedback layout;
  - the pinned NAXIS2;
  - the restrictive-notice scan.

  It records the sha256 values in `downloads/<id>/sha256.tsv`.
- `build.sh`: walks the HDUs with `scripts/hawc_raw.py` (2880-byte header blocks;
  the Configuration header is about 0.86 MB). It finds `SQ1Feedback` by `TTYPE`,
  computes the column offset from the TFORMs, then streams the rows and byte-swaps
  the values. It also writes `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_hawc.py` is a second decoder that unpacks
  `>5248i` per row. It byte-compares every frame and checks:
  - the source and sample sha256;
  - index fields, min/max and zero fraction;
  - the fill limit: the most common value must stay under 80% of sampled frames;
  - frame 0 has at least 1,000 distinct values;
  - the first and last frames differ;
  - the floors, the 1 GB cap, and the manifest totals.
- `scripts/discover.py`: records how the file list was resolved (a crawl of all
  17 cycles, followed by header range-GETs of 50 candidates).
