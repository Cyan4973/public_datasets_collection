# IMAP IDEX L1A high-gain TOF waveform uint16 development

## Outcome

Accepted `imap_idex_l1a_tof_high_waveform_u16`: the raw high-gain time-of-flight channel of the Interstellar Dust Experiment (IDEX) on NASA's IMAP. Each sample is one triggered science event: 8,189 native 10-bit ADC codes (dN) sampled at 260 MS/s.

This is the first IDEX material in the corpus. The only other IMAP recipe, `imap_codice_hi_direct_event_ssd_energy_u16`, holds solid-state-detector energy codes from a different instrument. The dust-impact TOF modality exists locally only at 8 bits (`nasa_pds_stardust_cida_dust_tof_spectra_u8`, Stardust CIDA). This recipe is a new instrument and source in the 16-bit bucket, not a new modality.

## Source and rights

- Source: IMAP Science Data Center query/download API, product `imap_idex_l1a_sci-10days`. It uses all 18 released 10-day files (2026-02-09..2026-08-07), taking the highest version per window (v002.0003..v002.0011).
- Download: 48,178,964 bytes. Each file is pinned in `sources.tsv` by size and S3 single-part MD5 ETag. The sources.tsv SHA-256 is `447c4b74d895f2e871de12e4774b5804f717072a2da6f03c47779bf8c327e0e9`.
- Access: anonymous. `/download/<file_path>` returns a 302 to a presigned public S3 URL, and only GET is used.
- License: CC0-1.0, from the NASA Science Data license page: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero."
  - IMAP is a NASA Solar Terrestrial Probes mission (in-file `Project`).
  - The in-file `Rules_of_use` ("publicly released and citable") is not a restrictive notice and is pinned by the validator.
  - This is the same evidence chain as the accepted CoDICE recipe.

## Shape and conversion

- Natural record: one L1A record, which is one triggered event.
- Selection: a record is kept iff `science_event_flag == 1`, `pulser_flag == 0` and `noise_capture_flag == 0`.
- Decoding: the zVariable `TOF_High` (CDF_INT8 [8189], GZIP CVVRs) is decoded with the pure-stdlib CDF v3 reader. That reader is identical to the accepted CoDICE one apart from its docstring.
- Range check: every kept value is asserted to lie in 0..1023 with no FILLVAL. Values are then written unchanged as `<H`. This is lossless narrowing to the smallest standard width for the documented 10-bit ADC.
- Not emitted:
  - `TOF_Mid` and `TOF_Low`, the same impact at lower gain (sibling clones);
  - the 512-sample 12-bit `Target_High`, `Target_Low` and `Ion_Grid` channels.
- Metadata: epoch, `dust_hit_flag` and `tof_high_saturation_flag` go into the index only.

## Accepted output

- Files: 18 of 18. Records: 1,222 (997 science, 117 pulser, 108 noise capture). Drops: 0.
- Primary samples: 997, each 8,189 values (16,378 bytes).
- Primary values: 8,164,433. Primary bytes: 16,328,866.
- Value range: 0..1023, all 1024 codes present. Mode is 511 (12.0%).
- Events with saturation: 217 contain 1023. SDC dust hits: 75.
- Per-event distinct values: 19–934 (median 37). Per-event mode share: at most 0.277.
- Volume skew: 20260331 (294 events) and 20260729 (404 events) hold 70% of the total. The other 16 files hold 7–57 events each.
- Aggregate decoded SHA-256 (index order): `4b85c6d801da7ad77a6cab27acb654295c08bf4eeead2c044d510c41623e330b`
- Strict v2: OK.
  - best_bf 4.42, top op `zl.range_pack`, gap −0.31%.
  - Nearest family is `arxiv_cs_lg_author_count_u16` (fdist 0.240, d_bf 0.107, c_top3 0.109).
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** `verify.sh` was re-run by the judge. All 18 files were re-derived by an independent MiniCDF walker with no shared code; byte equality, counts, epoch uniqueness, index fields, floors and manifest totals all passed.
  - The build and verify TT2000 window formulas differ in form but are algebraically identical.
- **Bytes** (judge read samples with `struct`):
  - High bytes are only 1, 2 and 3, so every value is a genuine 10-bit code.
  - The baseline sits at 510–511.
  - The trigger pulse appears at about sample 3900 across events.
  - Saturated events show exponential decay tails.
  - Zeros appear in only 5 dust-hit events, as contiguous bottom-rail clipping runs.
  - No duplicate payloads among the 997 samples.
  - Even/odd and mod-4/8/16 mean offsets are about 0.1 dN, so there is no ADC interleave. The higher autocorrelation at lag 4 points to periodic noise pickup, not multiple components.
  - Burst-window events spread over 8–10 days, not a single test burst.
- **Rights:** the judge read the fetched NASA license HTML and confirmed the CC0 sentence. No credentials or network code appear in the build or verify scripts.
- **Novelty:**
  - `novelty.py --url` crashes on an IPv6-parse bug, which the judge reproduced. A manual grep for `imap-mission.com` found only CoDICE.
  - `--terms` and `--type` found only Stardust CIDA (8-bit). `zenodo_lecroy_oscilloscope_i16` is RF-antenna/PMT impact traces, a different quantity, and is not a Strict v2 clone.
  - Nothing was found downstream.
- **Caveat:** about 75% of events are baseline-noise triggers with small pulses. This is the unselected natural population and is documented in the README.
