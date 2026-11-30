# LCLS MEC shock-compressed titanium: line-VISAR streak records (uint16)

Raw line-VISAR (velocity interferometer) streak-camera frames from the LCLS
Matter-in-Extreme-Conditions experiment behind *High-pressure melt dynamics in
shock-compressed titanium*. Source: Harvard Dataverse
[doi:10.7910/DVN/EDIFTX](https://doi.org/10.7910/DVN/EDIFTX), version 1.0
(released 2026-04-28), license **CC0 1.0** (declared in the dataset version
metadata, which `download.sh` re-checks).

## Material

- 68 records = 34 runs (432-467; 446-447 are not in the deposit) x 2
  interferometer legs (`visar1`, `visar2`).
- Each record is one uncompressed single-strip little-endian TIFF,
  1344 x 1024, 16 bits per sample, raw camera counts. Realized build: the
  per-frame minimum (dark floor) is 964-1648 counts on both legs. Frame maxima
  are 23,670-36,774 for runs 432-435 and 5,100-16,300 for runs 436-467: the
  probe brightness drops about 3x after run 435. There are no zeros or fill
  values, and the global range is 964..36,774.
- Shot or reference: the deposit groups files into directories `r433`,
  `r435`, ..., `r467`. Each one holds the Epix10ka XRD quads of the odd
  (shot) run plus the VISAR records of that run and of the preceding even run.
  The description says the deposit contains "the raw and reference VISAR
  records used to derive the velocity traces". So the odd runs are labeled
  `shot` and the even runs `reference` (pre-shot, undriven target). This
  labeling is inferred from that layout; the deposit has no per-file
  descriptions. The label is metadata only (index field `record_role`, sample
  filename). It does not change the conversion.
- Both legs come from the same MEC line-VISAR system and have the same TIFF
  layout and the same dark offset. Range-GET probes of run 432/433 found the
  same minimum (~1230) on both legs, while visar2 is about 0.65x as bright as
  visar1 (different etalon/beam split). That is one regime, so both legs form
  one series. If the bytes show otherwise, the fallback is `visar1` only.
- Excluded: `Epix10kaQuad0-3` frames (float32 X-ray diffraction, another
  detector) and the `r361-ceo2` calibration directory.

## Conversion

`scripts/visar_tiff.py build` parses IFD0 of every file (no fixed offset). It
asserts ImageWidth 1344, ImageLength 1024, BitsPerSample 16, Compression 1,
SampleFormat 1 or absent, one strip with StripByteCounts 2,752,512, and no
second IFD. It then copies the strip bytes unchanged to
`samples/<id>/lcls_mec_line_visar_streak_u16/run<run>_<leg>_<role>.u16`: a
row-major 1024 x 1344 little-endian uint16 array, 2,752,512 bytes each,
187,170,816 bytes in total.

Each index row also carries `run`, `leg`, `record_role`, `shape`, the source
file id/MD5, the sample SHA-256, `min`/`max` and a `flag`. The flag is set to
`mostly_dark` when more than 90% of pixels are below 2500 counts, which would
suggest a failed or fringe-less record. Flagged frames are reported, not
dropped. Per-frame statistics go to `filtered/<id>/frame_stats.json`.

## Scripts

- `download.sh`: fetches the version-1.0 metadata from the Dataverse native
  API and validates the CC0 license, the released state and each pinned file's
  id, name, directory, size, MD5 and `restricted=false` (from `sources.tsv`).
  It then downloads the 68 files with `curl -L -C -`; the 303 redirect to
  presigned S3 is re-resolved on each attempt. Each file is checked against
  its MD5 and the TIFF layout before the `.part` file is renamed. About 187.3
  MB in total.
- `build.sh`: works from local files only. It runs the parser self-test on a
  synthetic TIFF, then emits the samples and the index.
- `verify.sh`: an independent TIFF tag reader (`scripts/verify_visar.py`). It
  byte-compares every sample against its source strip and rechecks the index
  fields, SHA-256, min/max, manifest totals and uniqueness. It rejects
  constant frames, frames with no signal above the dark offset
  (p99 - p01 < 200), zeros and more than 1% saturation.

## Caveats

- Single experiment, 68 records, about 187 MB: this is the entire natural
  population of this deposit.
- Shot and reference records are the same camera and regime, but shot frames
  show fringe loss and dark regions after shock breakout. Fraction of pixels
  below 2500 counts in the realized build: references 0.6-40%, shots 23-90%
  (the late shots 443-463 are mostly 75-90%; run461 visar2 has the most at
  89.7%, just under the 90% `mostly_dark` threshold). No frame was flagged.
  Even the darkest shot frame keeps fringe structure (p01 1487, p99 3275,
  max 5112).
- visar2 is consistently dimmer than visar1 (mean of frame means 3251 vs
  4132) but has the same dark floor, so both legs stay in one series.
