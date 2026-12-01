# Kepler FGS guide-star centroids (MAST kplr-flc, Q5 + Q10), float64

The Kepler spacecraft had four Fine Guidance Sensor (FGS) CCD modules, in the corners of
the focal plane (modules 01, 05, 21 and 25). Each module tracked 10 guide stars, and every
104 ms frame it computed the flux and the column/row centroid of each star inside the
star's 8x8-pixel Pixel-Of-Interest (POI) block. The attitude control system used these
centroids. Only a subset was saved to telemetry: one value every ~16-60 s, plus a ~1-hour
diagnostic burst at the full 104 ms rate in most data sets. MAST distributes the saved
values as quarterly CSV files.

This recipe takes two whole science quarters, Q5 (2010-03-20 to ~2010-06) and Q10. They
fall in different roll seasons, so the same physical stars sit on different modules.
Each of the 40 (module, star) slots in each quarter becomes one sample: the star's
interleaved `[CENTCOL, CENTROW]` pairs over the whole quarter, little-endian float64.
That gives 80 samples of 4.49-4.70 MB (280,382-294,003 pairs) each, 368,047,920 B in total.

## Source

- Directory: <https://archive.stsci.edu/missions/kepler/fgs/flc/>. `FGS-README.txt` (delivered 5/1/2017).
- `kplr-flc-q05-xx.txt.tar.gz`: 210,120,765 B. `kplr-flc-q10-xx.txt.tar.gz`: 214,212,935 B.
  Each tarball has 4 members, `kplr-flc-qNN-MM.txt` with MM = 01, 05, 21, 25 (the FGS module held), one CSV per module, about
  188 MB uncompressed each.
- `kplr-anc-2017013163000.txt`: the Ancillary FGS Reference catalogue. For each
  (quarter, module, star) it gives the Kepler ID, RA/Dec, Kp, POI reference row/column and
  POI size (8 = the smallest block used that quarter). It is used for index metadata.
- Format documentation: KSCI-19112-001 "Fine Guidance Sensor Data" (Van Cleve & Campbell,
  2017-04-19). The link in the README (`missions/kepler/doc/KSCI-19112.pdf`) returns 404.
  The same document is on NTRS: <https://ntrs.nasa.gov/citations/20170009547>. Section 2.1
  gives the units (FGS pixels relative to the POI (0,0) corner) and the variable save rate.
  Table 1 gives the column naming.

CSV layout, from a probe of the first 2 MB of q05:

```
# Kepler Fine Guidance Sensor Flux and Centroid Data
# SPACECRAFT_DATETIME,FGM01SIGMAG01,FGM01CENTCOL01,FGM01CENTROW01,...,FGM01CENTROW10
#UTC, DN, DN, ...
03/20/10 23:09:33.603,,4.1505817932923E+00,2.9958932238193E+00,,3.0941558441558E+00,...
03/20/10 23:09:34.603,1.4740000000000E+03,,,3.0600000000000E+02,,,...
```

Flux lines and centroid lines mostly alternate. The probe saw 10,867 centroid-only lines,
10,709 flux-only lines and 4 lines with both. The step between centroid lines is mostly
29.5 s, with 8 s stretches. The units line says "DN" for every column, but the manual's
Table 1 gives "Pixel" for centroids.

## License

CC0 1.0, under the NASA science data license (<https://science.data.nasa.gov/about/license>):
"data that is provided from a NASA-led mission including observations, engineering,
calibration, and auxiliary data are licensed as Creative Commons Zero ... There are no
restrictions on the usage of these data." The FLC files carry no restrictive notice.
`download.sh` re-validates the phrases.

## Conversion and policies

- Columns are located by header name (`FGMmmCENTCOLss`, `FGMmmCENTROWss`). Each member
  must contain exactly one module. Each tarball must contain modules 01, 05, 21 and 25,
  once each.
- For every line where both of a star's centroid fields are non-empty, the recipe stores
  `float(col), float(row)` in file order. Values are not rounded, sorted, de-duplicated or
  resampled.
- Empty fields mean "not saved at this timestamp" and are skipped, never filled.
- A line that has only one of the two fields is dropped for that star and counted in the
  index as `partial_pairs_dropped`. The build fails if these exceed 1% of the sample's
  kept pairs.
- Pairs where both values are exactly 0.0 are the onboard "no centroid" sentinel. They
  appear when every SIGMAG of the module reads 0, mainly in two Q5 loss-of-tracking
  intervals (2010-04-22 ~04:50-18:04 and 2010-05-20 ~20:15 to 05-21 ~02:00), plus a few in
  Q10. They are dropped and counted (`zero_sentinel_pairs_dropped`). The build fails if they
  exceed 2% of kept pairs. Realized: 44,347 in total, at most 0.66% of a sample.
- Pairs with a coordinate above 16 fall outside the largest POI block ever used (16x16).
  All of them occur inside those Q5 intervals, with values up to 20.0. They are dropped and
  counted (`out_of_block_pairs_dropped`). The build fails above 1%. Realized: 698 in total,
  at most 0.047% of a sample.
- Everything else is kept verbatim, including values between 8 and 16. KSCI-19112 Table 1
  notes that the POI block switched between 8x8 and 16x16 within a quarter, which shows up
  as simultaneous ~4-px jumps. In Q5 and Q10 this is mostly ~3-minute excursions of stars
  01-05 every ~3 days, matching the momentum dumps. During them, stars 06-10 repeat their
  last value. Samples are not split at these jumps: the AFR assigns one star per slot per
  quarter, so they are not star swaps. The index records `max_abs_step_col/row` per sample.
- The build fails on malformed lines, negative or non-finite values, fewer than 10,000
  pairs, or fewer than 100 distinct values per coordinate.
- Flux (`SIGMAG`, integer DN) and timestamps are not emitted. Timestamps only feed
  per-sample statistics in the index: first/last UTC, largest gap, gaps over 1 h,
  sub-second steps (the 104 ms burst) and backward steps. The index also records the
  largest step per coordinate, so a guide-star or window change within a quarter would
  show up there.
- `verify.sh` re-derives every sample independently and compares bytes, index, stats and
  manifest totals. Its re-derivation uses its own gzip+ustar reader and bytes-level
  splitting.

## Scripts

- `download.sh` fetches the license page, the AFR catalogue (SHA-256 pinned) and both
  tarballs (curl `-C -`, with stall limits). It checks size, pinned SHA-256,
  `gzip -t`, and member names, modules and headers (`scripts/fgs.py check-archive`).
- `build.sh` runs `scripts/fgs.py build`, which writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/fgs.py verify`.

Both tarball SHA-256 values were pinned from the first full download (2026-11-30):
q05 `75bc9a4b…931d2`, q10 `6d5217cd…c10f2`. Build takes ~45 s and verify takes about as
long.
