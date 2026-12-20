# Harvard Dataverse Aspergillus ABI 3730xl fragment-analysis raw dye traces int16 development

## Outcome

Accepted `dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16` from Harvard Dataverse doi:10.7910/DVN/CXX0TG, "Aspergillus Ethiopia Genetic Fingerprinting" (Renee Arias, USDA-ARS, version 1.0, released 2021-05-24).

The recipe emits two series, both native signed int16:
- the raw capillary-electrophoresis sample-dye channel (ABIF `DATA1`);
- the GS500(-250)ROX size-standard ladder channel (`DATA4`).

The source is every ABI 3730xl fragment-analysis run in the deposit: 184 *Aspergillus* section *Flavi* isolates × 24 aflatoxin-cluster InDel markers.

This family is distinct from the accepted `zenodo_sanger_abif_i16`. That recipe holds *processed* Sanger basecalling traces (DATA9-12): dense, regular peaks. This recipe holds *raw*, unprocessed fragment-sizing traces: a long near-zero baseline with sparse allele and stutter peaks, a primer front, and a ladder motif. Strict v2 rates both series OK. The capillary-electrophoresis dye-trace modality already exists in the corpus, so the novelty is `new_content_same_modality`.

The recipe passed two documentation-only repair rounds before acceptance:
1. Correcting the injection-time claim (the runs used 8, 10 and 12 s, not "10 s for all") and pinning the run-module constants.
2. Correcting the DATA4 saturation description (all saturation is in the front peak, none in the ladder fragments), and documenting the DATA4 negative dips and the per-unit DC offset.

## Source and rights

- Source: Harvard Dataverse native API, version 1.0 JSON plus `/api/access/datafile/{id}` (303 redirect to presigned S3)
- Files: 4,416 `.fsa` ABIF runs, pinned in `sources.tsv` by filename, datafile id, size and Dataverse MD5
- Download bytes: 286,404,972, plus a ~2.7 MB version JSON
- License: CC0 1.0 (`rightsIdentifier` CC0-1.0, SPDX)

The live API and the pinned JSON both carry the CC0 license on the dataset version, `termsOfUse` null, and 0 of 4,417 files restricted. There are no credentials and no personal data. The isolates are fungal. Operator and plate metadata stay in the source files.

## Shape and conversion

Each natural record is one capillary injection: one isolate × one marker, one well of a 384-well plate. ABIF `DATA1` and `DATA4` are elemtype-4 big-endian short arrays whose length equals the `Scan` tag. They are rewritten as little-endian int16 with identical values: no baseline subtraction, spectral correction or clipping. One sample per run per channel.

`DATA2` and `DATA3` (spectral cross-talk in this single-label assay) and `DATA5`-`DATA8` (run telemetry) are not emitted.

Acquisition is homogeneous, and the build enforces it:
- one instrument model (two 3730xl units, MOJO1-1410-020 and MOJO2-1526-004);
- 50 cm array, POP7, Any4Dye-HDR, GS500(-250)ROX;
- RMdX constants: injection 2.0 kV, run 15.0 kV, scale divisor 2.0, down-sample 1, laser 25.0, oven 63, readouts 200/200 ms, data delay 650.

Only two parameters vary:
- injection time: 8 s (3,496 runs), 10 s (552) or 12 s (368). It scales amplitude.
- run time: 1350 s or 1450 s. It gives 6,711/6,712 or 7,211 scans.

Each index row records `instrument_serial`, `run_module`, `scan_count`, `injection_time_s` and `run_time_s`.

## Accepted output

- Source runs validated: 4,416. Excluded: 0.
- Primary series: 2, `abi3730xl_fsa_sample_dye_data1_i16` and `abi3730xl_fsa_rox_ladder_data4_i16`.
- Primary samples: 8,832 (4,416 per series).
- Primary values: 60,197,280 (30,098,640 per series).
- Primary bytes: 120,394,560 (60,197,280 per series).
- Sample length: minimum 6,711, median 6,712, maximum 7,211 values.

| | DATA1 | DATA4 |
|---|---|---|
| Value range | -175..32767 | -3648..32767 |
| Saturated runs | 210 | 4,063 |
| Saturated values (32767) | 650 | 16,933 |
| Distinct values | 18,079 | 25,272 |
| Mode share | 0.0286 | 0.0411 |

DATA4 saturation lies only in the front peak, at scans 330-666.

Aggregate SHA-256 of the sample bytes, concatenated in sample-path order:
- DATA1: `08040a74701e961b77985d5579998724bcfab77ea658f74d29cc0d6beb7070c6`
- DATA4: `0651c4aa8b0e4e16ea6817b9facdb8560542041ff6d37bc92e41649712c9af9c`

Strict v2 (driver):

| series | nearest family | fdist | d_bf | c_top3 | best_bf | gap |
|---|---|---|---|---|---|---|
| DATA1 | `dwwssn_lhz_sprengnether_counts_i16` | 0.3275 | 0.31 | 0.43 | 3.14 | -0.63% |
| DATA4 | `tls_co2_reference_harm_highgain_i16` | 0.3469 | 0.19 | 0.38 | 3.05 | -0.69% |

No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **gate.py:** PASS, no warnings.
- **verify.sh:** I ran it myself; verify ok in 17.7 s, all 4,416 runs kept, histograms match.
- **build.sh:** reads only the MD5-pinned local files and the local JSON.
- **Bytes:**
  - My own `struct` ABIF directory walk on 8 random runs (both units, all three injection times) matched both series value for value.
  - A full scan of all 4,416 runs reproduced every documented figure:
    - DATA4 saturation is confined to scans 330-666, and the front peak is back to baseline by scan 394-716.
    - The post-front ladder maximum is 882 / median 1,605 / 3,173.
    - 149 DATA4 dips below -500, minimum -3648 at `1218__02-AfC_1367-1521_B21` scan 2254. 122 lie within ±3 scans of a saturated DATA1 scan; 27 lie within ±10 scans of DATA1 peaks of 17,141-32,086.
    - Per-unit median baselines: DATA1 -32 vs -2, DATA4 -21 vs 0.
    - DATA1 has 210 saturated runs (650 values) and 18 weak runs.
  - LZMA joint/separate ratio on random sample pairs is 0.97-0.99, so the samples are not near-duplicates.
  - All sha256 values are unique; no constant samples.
- **Homogeneity:** on a 1-in-5 subsample by unit and injection time, DATA1 delta entropy is 4.69/4.74/4.85 bits and zlib 2.38/2.36/2.25; DATA4 is 4.95/4.78/4.86 bits and zlib 2.22/2.34/2.28. One regime; the remaining differences (amplitude, a constant DC offset of about 30 counts) are documented.
- **Rights:** a live Dataverse API probe confirmed CC0 1.0, version 1.0 RELEASED, no terms of use and no restricted files. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --url` crashes on another recipe's malformed URL, so I ran it through a `/tmp` wrapper. No DOI match.
  - Term matches are only the processed-Sanger families (`zenodo_sanger_abif_i16`, downstream `sanger_processed_dye_trace_i16`).
  - `--type` and `--instrument` find 0 families.
- **Not changed:** I did not modify the recipe or any other file in the repository; scratch work is under `/tmp/autocollect/dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16/`.
