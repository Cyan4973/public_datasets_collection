# Cassini RSS X-band Saturn ring occultation profiles (CORSS_8001 TAU_01KM), float64

Diffraction-reconstructed radio occultation profiles of Saturn's rings from
Cassini Radio Science (RSS), X band (3.5574 cm), 1 km resolution, sampled
every 0.25 km of ring radius. The source is the NASA PDS Rings Node volume
`CORSS_8001` (data set `CO-SR-RSS-4/5-OCC-V2.0`, version 2, 2018). Each
`*_TAU_01KM.TAB` file is one occultation (one Rev, one direction, one DSN
station) covering up to 72,000-145,000 km.

## Output

One sample per selected table and primary series, as raw little-endian IEEE-754
float64 values in ring-radius order:

| series | source column | unit | samples | bytes |
| --- | --- | --- | --- | --- |
| `phase_shift_deg_f64` | 8 `PHASE SHIFT` (F12.6) | degree | 50 | 102,196,544 |
| `normal_optical_depth_f64` | 7 `NORMAL OPTICAL DEPTH` (E14.6) | none | 50 | 102,196,544 |

That is 12,774,568 rows per series and 204,393,088 primary bytes. Samples hold
101,725 to 291,999 values each (median 284,666). Index rows record the
product, Rev, direction, DSN station, ring event start time, `radius_start_km`
and `radius_step_km = 0.25` (element i lies at radius_start + 0.25 i), the
min/max of the stored values, and a SHA-256.

The other columns are not emitted. Ring radius is a fixed 0.25 km grid, the
radius corrections, longitude, azimuth and elevation are geometry, and the
three event times are bookkeeping. `NORMALIZED SIGNAL POWER` is omitted
because tau = -ln(power) x sin|elevation|, a deterministic transform. The
threshold column is used only to compute statistics.

## Selection (one station per occultation event)

`index/index.tab` lists 100 X-band TAU_01KM products, but several DSN
stations usually record the same event at the same time (e.g. DSS-34 and
DSS-43 on Rev007 egress). These profiles share their ring structure and differ
only in noise, so the recipe keeps one product per event:

- **event**: same `REVOLUTION_NUMBER` and `RING_PROFILE_DIRECTION`, with
  `[RING_EVENT_START_TIME, RING_EVENT_STOP_TIME]` intervals that overlap
  (transitively);
- **pick**: highest `HIGHEST_DETECTABLE_OPACITY` (best SNR), then more rows,
  then the lower station number.

This gives 50 events: 25 ingress and 25 egress over 29 Revs, from Rev007
(2005-123) to Rev137 (2010-245). Stations kept: DSS-63 x19, 43 x18, 14 x10,
and 55, 34, 25 once each. Two edge cases:

- Rev011 egress: the Canberra (X34/X43) and Madrid (X55/X63) tables start 13
  minutes apart but overlap in time and radius, so they form one event and
  DSS-43 is kept.
- Rev028 ingress: the 2006-258 and 2006-259 segments do not overlap, so they
  are two events.

`scripts/discover.py` produced the pinned `sources.tsv`. `download.sh`
re-applies the rule to a freshly fetched index and labels and fails on any
difference. `verify.py` re-checks the rule with its own code against all 100
labels.

The download is about 2.30 GB: 50 tables plus 100 labels and evidence. The
tables are ASCII at 180 bytes per row, so the primary output is about 9% of
the download. No leaner source exists. The volume tarball is 6.1 GB, the
server does not compress, and there is no binary copy. The 10 km products
are cheaper but are a different, smoothed product.

## Value characteristics (keep, report)

- **Phase shift** is defined by the label as "the difference between the
  phase of the coherent sinusoid passing directly through the rings (the
  direct signal) and its value had the rings been absent", computed from the
  complex ring transmittance (Eq. 22 of MAROUFETAL1986), with the Cassini
  UltraStable Oscillator (USO) as phase reference. In the realized data:
  - Because the archived phase is USO-referenced, it keeps a slow residual
    drift. It wraps through the full (-180, 180], even in free space beyond
    the A ring and in the thin C ring.
  - Its absolute value is not concentrated near 0. On every 7th row of all
    50 tables, 11.0% of the rows with tau below half the threshold have
    |phase| < 20°, which is what a uniform spread gives.
  - Where the signal is detected it is smooth from sample to sample. The
    median wrapped step between adjacent 0.25 km samples is about
    0.08-0.24° in free space and about 0.5-1° in thin ring regions, and
    0.30° pooled over all rows with tau below half the threshold.
  - Where tau exceeds the `NORMAL OPTICAL DEPTH THRESHOLD` column (opaque
    B-ring core) it is noise: the median adjacent jump is about 21-25°
    (22.6° pooled).

  All of these rows are kept as archived.
- **Optical depth** goes slightly negative in gaps and outside the rings
  (noise around zero). In opaque regions it does not clamp at the threshold.
  It keeps fluctuating above it (e.g. 3.0-3.8 against a threshold of 3.56 on
  Rev007E). `build.py` reports per event the fraction of negative tau and of
  tau above the threshold (`filtered/<id>/ingest_stats.json`).
- No fill or sentinel values exist. `verify.py` rejects any sample with fewer
  than 1,000 distinct values or a single value above 50% of rows.

Realized build (all 50 events, 12,774,568 rows per series):

- tau < 0: 7.7% of rows overall (0.6%-20.8% per event); tau minimum -0.0751.
- tau above the per-row threshold (noise-dominated): 18.8% of rows overall
  (1.7%-53.3% per event; the highest fractions are the 2008 egress events,
  e.g. 53.3% on RSS_2008_254_X63_E); tau maximum 9.24.
  The phase of those rows is the noise described above.
- Degeneracy: the most frequent value in any sample covers at most 0.004% of
  its rows, and every sample has at least 101,172 distinct values.

## Width (float64)

- Phase shift is archived as F12.6 with 9-10 significant digits (e.g.
  `-141.958329`). float32 cannot carry these: across the full build,
  9,672,112 of 12,774,568 rows (75.7%) change their 6-decimal text after a
  float32 round-trip. float64 is the native width.
- Optical depth is E14.6 with 7 significant digits. float32 reproduces almost
  all of these exactly: across the full build only 1,260 of 12,774,568 rows
  (0.0099%) change after a float32 round-trip. So float32 is nearly, but not
  fully, lossless. It is stored as float64 because:
  - the RSS pipeline that produced it is double precision;
  - float64 is lossless for every archived value;
  - it keeps both co-registered columns of the table at one width.

  This is a judgment call. If the series is judged a widening, it can be made
  auxiliary, and phase shift alone still clears every floor.

## Rights

This is NASA PDS mission data under the NASA SMD open-data policy, with the
same host and rights basis as the accepted `nasa_pds_voyager_iss_saturn_raw_u8`.
The MD5-pinned `aareadme.txt` has no copyright notice and imposes no use
restriction. Its section 5 ("CITING THIS DATA SET") gives the recommended
citation, which `license.citation` uses verbatim:

> Marouf, E., CASSINI ORBITER SATURN RSS RING RADIO OCCULTATIONS 2.0,
> CO-SR-RSS-4/5-OCC-V2.0, NASA Planetary Data System, 2018.

The processing reference is Marouf, Tyler and Rosen (1986), Icarus 68,
120-166.

## Scripts

- `download.sh` runs these steps:
  - liveness range GET;
  - MD5 list (pinned), then `aareadme.txt`, `index.tab` and `index.lbl`,
    pinned by that list;
  - all 100 X-band TAU_01KM labels, each MD5-checked;
  - selection re-derivation;
  - the 50 tables, resumable (`curl -C -`, stall detection, no `--max-time`).
    Each table is checked for size = ROWS x 180 and MD5, plus a structural
    probe of 6 records.
- `build.sh` runs `scripts/build.py`, which comma-splits every record and
  writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify.py`. It does not import the shared module:
  it slices each record at the label's fixed byte offsets, re-packs, and
  byte-compares. It also checks the MD5s, the index, the manifest totals,
  bounds and degeneracy.

Pure standard-library Python. All scripts honour `DATA_DIR` and log to
`$DATA_DIR/logs/pds_rings_corss_xband_ring_occultation_profile_f64/`.
