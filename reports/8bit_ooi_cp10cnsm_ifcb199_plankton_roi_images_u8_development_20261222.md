# OOI CP10CNSM moored IFCB199 plankton ROI images uint8 development

## Outcome

Accepted `ooi_cp10cnsm_ifcb199_plankton_roi_images_u8`. Each sample is one native 8-bit grayscale region-of-interest (ROI) image of a single phytoplankton or microzooplankton particle.

- Instrument: McLane Imaging FlowCytobot serial 199, moored at 7 m on the OOI Pioneer Mid-Atlantic Bight Central Surface Mooring (CP10CNSM), deployment CP10CNSM-00001.
- Novelty: this is the first imaging-flow-cytometer ROI family in the local or downstream corpus.
- Precedent: the only earlier IFCB recipe, `zenodo_syke_ifcb_baltic_plankton_images_u8`, was rejected by the old zlsim gate. Under Strict v2 this family measures OK.

## Source and rights

- **Source:** the OOI IFCB Dashboard (`ifcb-data.oceanobservatories.org`), anonymous HTTPS. For each bin the recipe fetches `/data/<pid>.{hdr,adc,roi}`, plus `/api/bin/<pid>` metadata, which is re-checked on every run.
- **Selection:** 36 IFCB199 bins from the `PioneerMABMoored` dataset, chosen at evenly spaced windows over the 1,412 non-skipped bins between 2024-04-03 and 2025-03-29.
  - The last week before recovery is cut off because those runs are degraded (more ROIs than triggers, `qc_*` tags).
  - IFCB200 and IFCB206, and IFCB199's later shipboard bins, are excluded.
- **Download:** 108 files, 375,526,697 bytes. Each file is pinned by size; SHA-256 values are self-computed and recorded in `download_plan.tsv`, because the dashboard publishes no checksums.
- **License:** OOI Data Use Policy 1102-00010 v2-00, with attribution required by User Terms and Conditions 1102-00020.
  - Section 2 defines OOI data as data from any instrument connected to the OOI infrastructure.
  - Section 4.1 grants the right "to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy."
  - The policy PDF's SHA-256 is `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2`, the same copy recorded by the accepted `ooi_*` recipes.
  - The README and manifest give NSF/OOI attribution.

## Shape and conversion

The natural record is one IFCB ROI. For every `.adc` row with RoiWidth > 0, the sample is `roi[StartByte : StartByte + RoiWidth*RoiHeight]`, copied unchanged. Its shape is `[RoiHeight, RoiWidth]`, with RoiWidth fastest.

- **Column lookup:** the RoiWidth, RoiHeight and StartByte columns are found by name from the `.hdr` ADCFileFormat line.
- **Geometry checks:** ROIs must be contiguous with no gaps or overlaps and together cover the `.roi` file exactly. The ROI count must equal both the `.hdr` roiCount and the API num_images.
- **Settings checks:** every bin must match on:
  - cameraGain 6, binarizeThreshold 8, minimumBlobArea 2000, blob grow 20/5, minimum gap 50;
  - FlashlampControlVoltage 3.4, no alternate hardware settings;
  - the same FileComment and ADCFileFormat;
  - API depth 7.0 m and tags exactly `{site_cp10cnsm, targetdepth_7m}`.
- **Auxiliary material:** the `.adc` PMT and trigger records and the `.hdr` settings are used only for slicing and validation. None of them is emitted.

## Accepted output

- Primary series: `ifcb199_roi_pixels_u8`, uint8, `native_numeric`
- Bins: 36 (301 to 4,247 ROIs each)
- Primary samples: 64,895
- Primary values and bytes: 357,576,064
- Minimum sample: 1,904 values
- Median sample: 4,000 values
- Maximum sample: 1,109,208 values, a 1356×818 near-full camera frame
- ROIs above 100k px: 59
- Distinct pixel values: 253
- Most common value: 189, at 5.43% of pixels
- Constant ROIs: 0
- Exact duplicate samples: 0
- Strict v2: OK
  - best_bf 1.8365 (`zl.delta_int`), production gap 0.0%, mode share 0.0966
  - nearest family: `ncei_idd_ionosonde_hourly_critical_frequency_u8:foes_0p1mhz_u8` (fdist 0.2717, d_bf 0.1667, c_top3 0.3148), not a clone
  - redundant, sibling-clone, fill and interleave lists: all empty

**Documentation erratum.** The manifest `semantic_meaning` and the README Notes say the background is "about 160 counts". The measured background is higher:
- border-pixel medians over 2,000 random ROIs: p1 179, median 189, p99 197;
- per-bin modes: 182 to 192.

The data are unaffected. Fix the wording the next time the recipe is touched.

## Judge checks

- **gate.py:** I ran it myself. PASS, no warnings.
- **verify.sh:** I ran it myself. VERIFY OK in 15 s.
  - It is an independent `csv.DictReader` re-implementation.
  - It re-hashes all downloads, re-slices every ROI and compares it byte-for-byte with the sample file and its index min/max.
  - It rejects unindexed files and checks the manifest totals.
- **build.sh:** reads only local files under `.data/downloads` and checks the recorded SHA-256 values. The network is used only in `download.sh` and in the author-time `discover.sh`.
- **Orientation:** on 12 random ROIs the correlation at offset W (0.88 to 0.98) matches the lag-1 correlation, while offset W+7 drops to about 0.1 to 0.4. ASCII renders show cells and chains on a uniform background.
- **Distributions and duplicates:** per-bin pixel histograms are consistent across all 36 bins. An MD5 duplicate scan over all 64,895 samples found none.
- **Rights:** I fetched the policy PDF myself, hashed it, and read sections 2 and 4.1. The OOI 2026-09 announcement presents the IFCB imagery as freely available OOI data. No credentials appear in any script, and there is no personal data.
- **Novelty:**
  - `novelty.py --terms` found no IFCB family accepted locally or downstream.
  - `--url` crashed on a malformed URL in another recipe, a tooling bug. A manual grep found the host in no `datasets/` manifest.
  - `--type/--instrument/--archive` returned 0/0/0.
  - Comparable 8-bit microscopy exists (BBBC030 DIC, Remoscope brightfield blood frames), so the kind is `new_source`, not `new_modality`.
