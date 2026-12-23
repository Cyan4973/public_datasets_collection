# OOI CP10CNSM moored IFCB199 plankton ROI images (uint8)

Native 8-bit grayscale **region-of-interest (ROI) images** of individual
phytoplankton and microzooplankton particles. They come from the McLane
Imaging FlowCytobot (IFCB) serial **199**, moored at 7 m on the OOI Pioneer
Mid-Atlantic Bight Central Surface Mooring (**CP10CNSM**, about 45 km east of
Nags Head, NC, in about 30 m of water) during deployment `CP10CNSM-00001`
(April 2024 to April 2025).

The IFCB draws 5 ml of seawater per 20-minute sample run (a "bin"). Each
particle that crosses the laser trips a scatter/fluorescence trigger, and a
flash-lit camera frame is cropped by the instrument's blob detector into one
ROI. Each ROI is one sample, copied pixel-for-pixel from the instrument's
`.roi` file.

## Acknowledgement and license

Data from the **Ocean Observatories Initiative (OOI), a major facility funded
by the U.S. National Science Foundation (NSF)**, Pioneer Mid-Atlantic Bight
Array, Central Surface Mooring CP10CNSM, Imaging FlowCytobot IFCB199. Access is
through the OOI IFCB Dashboard <https://ifcb-data.oceanobservatories.org/>
(dataset `PioneerMABMoored`).

The license is OOI Data Use Policy 1102-00010 v2-00, section 4.1: "all OOI data
will be made publicly available, free of charge ... The User is granted the
right to use OOI data and web sites for any legal and non-prohibited purpose
whatsoever ... -- to access, link to and use, create derivative works,
publish, distribute, disseminate, transfer, or copy."

The User Terms and Conditions 1102-00020 require acknowledging NSF/OOI. This is
a broad written grant with mandatory attribution, not an SPDX license. It is
the same basis as the accepted `ooi_*` recipes. The policy PDF has SHA-256
`52dc5db1…990d2`, unchanged between 2026-10-09 and 2026-12-22.

## Source and selection

- `GET /api/list_bins?dataset=PioneerMABMoored` (2026-12-22) lists 2,738 moored
  bins:
  - IFCB199: 1,425 bins, 2024-04-03 to 2025-04-05. This is this deployment.
  - IFCB200: 1,288 bins, 2025-11 to 2026-05. This is the second moored
    deployment, with a different instrument, so it is excluded.
  - IFCB206: 25 bins, 2025-04-02 to 2025-04-05, the turnaround overlap. Excluded.
- IFCB199 bins after 2025-10 sit in `PioneerMABShipboard`. They are underway
  ship samples at 2.13 m, and some carry the `site_cp10cnsm` tag, so the tag
  alone is not enough to pick moored data. Only `PioneerMABMoored` is used.
- **End cut-off at 2025-03-29.** From 2025-03-30 until recovery on 2025-04-05,
  the moored runs degrade. Many runs have 1.2 to 3.8 times more ROIs than
  triggers. Mean ROI size reaches 15-390 kB, against 4-13 kB earlier; two runs
  are 1.6 GB each. `qc_*` tags appear. Probing every 10th bin found a steady
  regime before that point, with ROIs ≤ 1.01 × triggers.
- `discover.sh` resolves the selection at author time, using metadata only:
  1. Candidates are the 1,412 IFCB199 non-skipped bins with
     2024-04-03 ≤ time < 2025-03-29, sorted by time.
  2. 36 windows start at `round(k*1411/35)`. In each window, the first bin
     that passes `check-meta` is kept.
  3. All 36 target bins passed, so none were replaced. Gaps in the record
     (2024-08-06..08-30 and 2024-09-23..10-16) come from the instrument's own
     downtime.
- `sources.tsv` pins each bin's pid, time, ROI and trigger counts, and the
  byte sizes of `.hdr`, `.adc` and `.roi`. Their sum equals the bin API `size`.
- Totals: 64,895 ROIs, 357,576,064 primary bytes, and a 375,526,697-byte download.

### Homogeneity checks (every bin, in `check-meta` and in `check-bin`)

- **Bin API:** instrument `IFCB199`, primary_dataset `PioneerMABMoored`,
  sample_type `moored`, depth 7.0 m, and tags exactly
  `{site_cp10cnsm, targetdepth_7m}`, so any `qc_*` tag rejects the bin.
- **`.hdr`:** the settings must be identical in every bin:
  - `imagerID 199`, `sampleType Normal`, `FileComment "CP10CNSM-00001 deployment"`;
  - `cameraGain 6`, `binarizeThreshold 8`, `minimumBlobArea 2000`,
    `blobXgrowAmount 20`, `blobYgrowAmount 5`,
    `minimumGapBewtweenAdjacentBlobs 50`;
  - `FlashlampControlVoltage 3.4`, no alternate hardware settings;
  - identical `ADCFileFormat`.
- **Regime guard:** ROIs ≤ 1.05 × triggers and mean ROI ≤ 20,000 px.
- **Varying settings:** the PMT trigger thresholds are recorded in
  `sources.tsv` but not required. They are 0.135/0.13 for all bins, except
  0.129 for PMTB in the first bin.

## Decode (pure stdlib)

- `.hdr` is `key: value` text. The `ADCFileFormat` line names the `.adc`
  columns, and `RoiWidth`, `RoiHeight` and `StartByte` (columns 16-18) are
  located by name.
- `.adc` is read with Python `csv`, and every row must have the declared
  column count. Rows with `RoiWidth == 0` are triggers without an image and
  are skipped.
- Each ROI must start exactly where the previous ROI ended (no gap, no
  overlap) and stay inside the file. Together the ROIs must cover the `.roi`
  file exactly. The ROI count must equal `.hdr roiCount` and the API
  `num_images`.
- The sample is `roi[StartByte : StartByte + W*H]`, unchanged. Its shape is
  `[RoiHeight, RoiWidth]`, with RoiWidth fastest as stored, and it is not
  transposed. A synthetic self-test confirmed this orientation.
- Several ROIs can share one trigger. Each is its own sample, named by its
  `.adc` row, which is the standard IFCB ROI id.

## Output

- Samples: `samples/<id>/ifcb199_roi_pixels_u8/<pid>/<pid>_<adcrow:05d>.bin`.
  There is one directory per bin, because about 65k small files are expected.
- Index: `index/<id>/samples.jsonl` has one row per ROI. Besides the standard
  fields it carries `shape`, `bin_pid`, `adc_row`, `roi_width`, `roi_height`,
  `sample_time`, and `min`/`max` computed from the stored bytes.
- `filtered/<id>/ingest_stats.json` holds the median, minimum and maximum ROI
  size, the pixel histogram summary and per-bin counts.
- Realized ROI sizes (build of 2026-12-22): median 4,000 px, mean about
  5,510 px, minimum 1,904 px, maximum 1,109,208 px (a single large particle
  or chain image, kept whole). `minimumBlobArea` 2000 applies to the detected
  blob, not to the cropped box, so a few boxes are slightly below 2,000 px.
  Pixels use 253 distinct values; the most common value (189) is 5.4% of all
  pixels. No ROI is constant.

## Scripts

- `discover.sh` resolves the selection at author time, using metadata only,
  and writes `sources.tsv`.
- `download.sh`:
  - The dashboard **ignores HTTP Range**, so each file is fetched whole into
    `.part` with retries; `curl --retry` restarts from zero. The length must
    equal the pinned size before the rename.
  - It re-fetches the bin JSON and runs `check-bin` on each bin.
  - It records SHA-256 in `download_plan.tsv`.
  - It checks the totals: 36 bins, 64,895 ROIs and 375,526,697 bytes.
- `build.sh` runs `scripts/ifcb.py build`. It re-checks the SHA-256 values and
  `check-bin`, then writes the samples, the index and `ingest_stats.json`.
- `verify.sh` runs `scripts/verify_ifcb.py`, an independent implementation:
  - It re-hashes the downloads.
  - It re-parses `.adc` with `csv.DictReader`, using the `.hdr` field names.
  - It re-slices every ROI and compares it byte-for-byte with the sample file
    and its index row, including `min`/`max`.
  - It rejects unindexed or missing files.
  - It checks the manifest and pinned totals.
  - It rejects degenerate output: median below 1,000, more than 0.1% constant
    ROIs, fewer than 64 distinct pixel values, a single pixel value above 50%
    share, or a bin whose ROIs all have one shape.
- All scripts honour `DATA_DIR` and log to `$DATA_DIR/logs/<id>/`.

## Notes

- Novelty: this is the first OOI IFCB recipe. The only IFCB precedent,
  `zenodo_syke_ifcb_baltic_plankton_images_u8`, comes from Baltic Zenodo PNGs
  from other instruments. The old zlsim gate rejected it, and its retry
  condition asks for a recalibrated gate. Under Strict v2 the scout's local
  probe on 1,458 IFCB199 ROIs returned OK (nearest fdist 0.344).
- Pixel content: the images are mostly near-uniform background (about 160
  counts with noise) around one particle, with no flat-field correction.
