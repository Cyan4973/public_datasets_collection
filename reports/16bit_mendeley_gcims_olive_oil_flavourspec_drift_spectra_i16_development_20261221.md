# GC-IMS olive-oil drift spectra int16 development

## Outcome

Accepted `mendeley_gcims_olive_oil_flavourspec_drift_spectra_i16`. This is the first ambient-pressure drift-tube ion-mobility spectrometry (GC x IMS) material in the corpus, local or downstream. Each sample is one complete gas-chromatography / ion-mobility run from a G.A.S. Dortmund drift-tube IMS coupled to an Agilent 6890N GC. Its int16 drift-spectrum matrix is written in native order. The nearest existing material is the GC-MS abundance matrices, the MSL SAM GC-TCD chromatogram and the IDEX TOF waveforms: comparable GC-coupled or ion-arrival-time material, but a different quantity and instrument. Novelty is therefore labelled `new_quantity`. Strict v2 verdict: OK.

## Source and rights

- Source: Mendeley Data `fr9t5fkkvz` version 3, *Olive oil geography by GC-IMS analysis* (Christmann, Rohn, Weller; Hochschule Mannheim; published 2022-10-20; data article Data in Brief 45:108730).
- Access: the anonymous public-api bulk-zip endpoint `https://data.mendeley.com/public-api/zip/fr9t5fkkvz/download/3`, which 302-redirects to a fresh presigned S3 object per request. Only byte ranges are fetched:
  - the central directory plus EOCD (21,736 bytes, sha256 `f45857f551a22123b7200df3859ae2daef977f2b8c9258badcb1eb36fff81e50`)
  - 21 member spans (447,274,106 bytes)

  The full zip is 3,339,745,846 bytes. Offsets, spans, sizes and CRC-32 values are pinned.
- License: CC BY 4.0. The public-API dataset record gives `data_licence.short_name = "CC BY 4.0"` and url `http://creativecommons.org/licenses/by/4.0`. It applies to the deposit, whose files are exactly the 157 `.mea` runs. download.sh re-validates id, version, DOI, name and licence on every run. The manifest carries attribution and states the changes made.

## Shape and conversion

- Natural record: one `.mea` file, i.e. one headspace injection of one oil. Each file holds a cp1252 text header of 13 `key = value` lines, a NUL byte, then 6,939 x 3,150 little-endian int16 values:
  - each row is one averaged drift spectrum (6 triggers x 21 ms = 126 ms of retention)
  - each column is one drift-time sample at 150 kHz
- Selection is fixed and re-derived from the central directory by download, build and verify. Per country, the recipe takes 7 evenly spaced lexically sorted oil folders, `floor(k*(N-1)/6 + 1/2)` with N = 13, 20, 20, and the earliest-timestamp run in each folder. Replicates are excluded.
- Conversion:
  1. Inflate with raw deflate, then check CRC-32 and the data descriptor.
  2. Split at the first NUL and validate the header: 13 pinned keys, geometry, 150 kHz, 6 averages, 10 V, serial OEM-100005, timestamp within 10 s of the file name.
  3. Write the 43,715,700-byte payload unchanged.

  There is no rescaling, baseline correction, alignment or transposition. The header goes to index metadata only.
- Fatal checks in both build and verify: a constant run, fewer than 1,000 distinct values, a mode share above 25%, an RIP-in-window row share below 95%, a median row maximum below 1,500, or duplicate payloads.

## Accepted output

- Series: `gcims_drift_spectra_i16` (primary, int, 16-bit, little-endian, `native_numeric`)
- Samples: 21 (7 Greece, 7 Italy, 7 Spain). Every sample has shape [6939, 3150] and 21,857,850 values, so minimum = median = maximum.
- Primary values: 459,014,850
- Primary bytes: 918,029,700
- Download: 447,274,106 member-span bytes plus the 21,736-byte central-directory tail
- Value range: -1171..3166. Excluding the 23 isolated spikes in Greece O-046, every run's minimum is -175 to -192. Each run has 3,156-3,258 distinct values, a mode of 23-28 and a mode share of 2.7-3.3%.
- |v| > 255: 0.738% of values overall (0.71-0.80% per run). Negative: 2.180% overall (1.32-3.55% per run).
- RIP-in-window row share: 0.9945-1.0. Median row maximum: 2,848-2,959.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it exits 0. The self-test passes with 24 rejections. Reader B (stdlib zipfile on a sparse view of the zip) plus decoder B (regex header parse) byte-match all 21 samples. Every index and ingest statistic and the manifest totals are recomputed.
- **build.sh inputs:** it reads only `.data/downloads/<id>/`. The download log shows all 21 members validated.
- **Bytes (stdlib array/struct, run under `/tmp/autocollect/<id>/`):**
  - The RIP sits at a fixed drift index per run (1046, 1043 or 1038), with a baseline of about 25 and undershoot down to about -150.
  - Sparse analyte product-ion peaks (for example drift index 1244 in Spain O-112, row 1000) and RIP depletion in 2-10% of rows show real GC elution.
  - Runs are distinct: cross-run MAD is 17.5 versus a within-run row-to-row MAD of 13.0, and all sha256 hashes differ.
  - The O-046 spikes are isolated single samples with normal neighbours on all four sides. They are kept as source glitches.
- **Width:** honest. int16 is native, and 13 signed bits are needed in every spectrum. There are 13-14 distinct high bytes per run. Nothing is widened or hollow.
- **Rights:** confirmed from the local copy of the API record (`dataset_v3.json`). No credentials and no stored presigned URL in any script. No personal data.
- **Novelty:**
  - The `novelty.py` term search has no registry or downstream hits; the only recipe hits are this staging recipe, its ledger row, and two timsTOF mass-spectrometry recipes on the generic term 'ion-mobility'.
  - `--type`/`--instrument` return 0, and `--archive mendeley_data` returns 5 unrelated recipes.
  - `--url` crashes on an existing recipe URL (tool bug), so I grepped the manifests by hand.
- **Strict v2 (driver):** OK. Nearest is the Cassini CIRS FP1 interferogram i16 at fdist 0.3545 (not a clone). There are no redundant series, sibling clones, fill warnings or interleave warnings.
- **Volume:** 21 runs is the most that fits the 1 GB cap with the three countries balanced (each record is 43.7 MB, no tiling). The kept signal is large relative to the download.
