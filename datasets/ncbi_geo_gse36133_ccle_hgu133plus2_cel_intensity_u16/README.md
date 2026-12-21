# GEO GSE36133 CCLE HG-U133 Plus 2.0 CEL v4 intensities (uint16)

Per-feature scanner intensities from 80 Cancer Cell Line Encyclopedia (CCLE)
Affymetrix GeneChip HG-U133 Plus 2.0 arrays in NCBI GEO series GSE36133. Each
array is one cell line's hybridization. The recipe emits its CEL `MEAN` field
for all 1164 x 1164 = 1,354,896 features, in native CEL row-major order, as
little-endian uint16.

## Source

- Series: https://ftp.ncbi.nlm.nih.gov/geo/series/GSE36nnn/GSE36133/ (917
  per-GSM `GSMxxxxxx.CEL.gz`, 4.4-5.8 MB each, uploaded 2012-03-06, plus a
  4.6 GB `GSE36133_RAW.tar` that is **not** downloaded).
- Per-sample URL: `https://ftp.ncbi.nlm.nih.gov/geo/samples/<GSMnnn>nnn/<GSM>/suppl/<GSM>.CEL.gz`.
- GEO lists the samples under the custom-CDF platform GPL15308 (Brainarray
  ENTREZG summarization of HG-U133_Plus_2). The CEL files themselves are plain
  HG-U133_Plus_2 chips (`HG-U133_Plus_2.1sq` in the DatHeader), and this recipe
  uses only those raw CELs, not the summarized values.
- License: NCBI public data. README.ftp on the same host says "ALL DATA HERE IS
  PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC
  COMMUNITIES". This is the same basis as the accepted
  `ncbi_geo_mm285_methylation_idat_mean_u16` and
  `ncbi_geo_gpl5423_scanarray_cdna_scan_u16`. Cite GSE36133 and Barretina et
  al., Nature 2012 (PubMed 22460905).

## Format homogeneity and selection

The series mixes two CEL encodings. A 4 KB range probe of every CEL.gz,
followed by a gzip-prefix decode (`scripts/discover.sh`,
`scripts/make_pins.py`, result in `scripts/header_probe.tsv`), found:

- 559 GCOS CEL v4 binary files (magic 64, version 4). All are 1164x1164 and
  HG-U133_Plus_2, with identical parameters: algorithm `Percentile`,
  `Percentile:75;CellMargin:2;...;AlgVersion:6.0`, cell margin 2, 0 masked
  cells and 0 subgrids.
- 358 Calvin/AGCC "command console" files (first byte `;`). These are
  **excluded**: they are a different container and software generation.

From the 559 v4 files, sorted by numeric GSM, the recipe keeps the 80 at
indices `floor(i*559/80)`, i = 0..79 (GSM886835..GSM887734). That is
409,290,763 downloaded bytes. Names and sizes are pinned in
`scripts/pinned_files.tsv`. The sha256 column was recorded from the first
download (2026-12-21; GSM886835 matched its author-time probe hash) and is
enforced by download, build and verify; a missing pin is fatal.

## Conversion

A CEL v4 cell record is `<ffh>`: float32 MEAN, float32 STDV, int16 NPIXELS.
With the Percentile:75 algorithm, MEAN is an order statistic of 16-bit scanner
pixels, so it is always an exact integer in 0..65535. Both the build and the
verifier assert this for every cell; any violation is fatal. The float32 ->
uint16 narrowing is lossless.

STDV, NPIXELS and the outlier/masked lists are not emitted. Per-sample outlier
counts and NPIXELS != 25 counts go into the index. Values are not reordered by
probe set, and no background correction or normalization is applied.

Single probed file (GSM886835): min 46, median 155, p99 9,078, max 51,601,
17,898 distinct values, 29.0% of values above 255, none saturated at 65535.
The build writes the realized share above 255 and the saturation count to
`filtered/<id>/ingest_stats.json`, and per sample to the index.

## Output

- `samples/<id>/hgu133plus2_cel_mean_u16/<GSM>.bin`: 80 files of 1,354,896
  uint16 values (2,709,792 bytes each), 216,783,360 bytes in total.
- `index/<id>/samples.jsonl`: one row per array, with cell line, primary
  site, histology, scan time, DAT dynamic range, outlier count, source sha256
  and value statistics.

## Scripts

- `download.sh`: README.ftp license sentence, filelist sizes, a 1 MiB range
  prefix of the series matrix (header only), the 80 resumable CEL.gz
  fetches, then full structural and value validation (`cel_v4.py check-cels`).
- `build.sh`: local-only decode (`cel_v4.py build`).
- `verify.sh`: independent strided decoder (`verify_cel.py`). Requires byte
  identity, recomputes statistics and degenerate thresholds, and checks the
  index and manifest totals.

## Caveats

- The nearest local family is `ncbi_geo_mm285_methylation_idat_mean_u16`, also
  16-bit integer scanner intensities. Here the platform, scanner and
  layout are different: photolithographic 25-mer GeneChip, GeneChip Scanner
  3000, spatial 1164-stride grid with PM/MM row pairing, versus Illumina bead
  types in IlluminaID order.
- 80 of the 559 v4 arrays are taken, to keep the download near 400 MB. This
  is a bounded, evenly spaced subset, not the full series.
