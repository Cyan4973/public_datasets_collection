# UCSC hg38 phyloP100way wiggle-binary conservation codes uint8 development

## Outcome

Accepted `ucsc_hg38_phylop100way_wib_conservation_codes_u8`. The recipe collects the per-base 7-bit phyloP100way evolutionary-conservation codes as stored in the UCSC Genome Browser's wiggle-binary track file. Each sample is one contiguous aligned region of hg38 chr17–chr22.

This is the corpus's first comparative-genomics conservation score at any width (`new_quantity`). The nearest existing genomic signal track is `encode_atac_fold_change_signal_f32`, a chromatin-accessibility fold change at 32 bits, which is a different quantity. zlsim measured breadth `OK`: the nearest family is `ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8` at distance 0.0898, loss 0.0771.

## Source and rights

- Index table: `goldenPath/hg38/database/phyloP100way.txt.gz`
  - 90,318,931 bytes, SHA-256 `a685fe2b7f2470e3e8cf7357682a8f34a6b0d7b7048b5acefc57b8d22c4bf650`.
  - 2,897,730 rows over 356 sequences.
  - Schema `phyloP100way.sql`, SHA-256 pinned.
- Payload: `gbdb/hg38/multiz100way/phyloP100way.wib`
  - 2,944,991,967 bytes, Last-Modified 2015-05-08.
  - The table's per-sequence ranges tile the file exactly.
  - Only the chr17–chr22 ranges are fetched: 340,679,879 bytes in six HTTP Range requests, each pinned by offset and length.
- License: UCSC's own free-use statements. There is no SPDX identifier.
  - `database/README.txt`: "All the files and tables in this directory are freely usable for any purpose."
  - `phyloP100way/README.txt`: "All the files in this directory are freely available for public use."
  - `conditions.html`: annotation data displayed in the Browser is "freely available for any use", with credit to the contributor.
  - The Credits page restrictions are species-assembly first-publication terms. They do not apply to UCSC's derived phyloP annotation on GRCh38.
- Citation: Pollard et al. 2010 (PHAST phyloP) and the UCSC Genome Browser.

## Shape and conversion

- **Encoding.** UCSC `wigEncode` (span 1) stores one byte per base: `code = trunc(127·(v − lowerLimit)/dataRange)`, in 0..127. Each table row covers a block of at most 1024 bases with its own `lowerLimit` and `dataRange`.
- **Representation.** The recipe copies the codes verbatim. This is a pinned derived operational representation (rule 2): the quantization is UCSC's, done in 2015, and the browser serves the track from exactly these bytes. ECMWF GRIB2 simple-packing codes are the precedent for per-record scaled integer codes.
- **Sample definition.** One sample is one maximal run of rows with `chromEnd == next chromStart` and contiguous `.wib` offsets, i.e. one wigFix fixedStep section. Regions under 1,000 bases are dropped: 1,068 fragments, 143,791 bases, 0.04%.
- **Auxiliary series** (do not count toward acceptance): per-block `lowerLimit` (f64), `dataRange` (f64), `chromStart` (u32) and `count` (u16), so scores stay recoverable.
- **Missing values.** `WIG_NO_DATA` (128) never occurs (validCount == count on every row), and any occurrence is fatal.
- **Caveats.**
  - The codes are truncated, so decoded scores run about 0.49 code steps low. The measured per-chromosome mean is 0.4945–0.4958.
  - Exact 3-decimal floats exist in UCSC's bigWig/wigFix. A future float recipe from those files would be the same track at another width, so it would not be new.
  - The chr17–chr22 subset is a byte-budget choice within the 1 GB cap. It is coherent and bounded.

## Accepted output

- Blocks validated in download: 335,488. Blocks in emitted samples: 334,420.
- Regions: 4,429 in total, of which 3,361 are emitted.
- Primary samples: 3,361 (chr17 729, chr18 550, chr19 813, chr20 502, chr21 321, chr22 446).
- Primary values and bytes: 340,536,088.
- Sample size: minimum 1,003, p10 4,185, median 51,425, p90 267,155, maximum 1,350,362 values.
- Code distribution: all 128 codes occur. Mode is code 126 at 3.15%; code 0 is 0.11%.
- Auxiliary bytes: lowerLimit 2,675,360; dataRange 2,675,360; chromStart 1,337,680; count 668,840.
- Aggregate SHA-256 of the primary samples, concatenated in index order: `db2d011e89d26665b86d4a924eb6598f3cd0259dff6c8edcdfedc458b149ea8d`.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: VERIFY OK.
  - The independent csv-based verifier re-derived every region on all six chromosomes and matched every primary and auxiliary sample byte for byte, plus the index fields and the manifest totals.
- `build.sh` and the scripts it calls make no network calls. No credentials appear in any script.
- Bytes, inspected with stdlib Python:
  - 40 random samples: 92–128 distinct codes in most, H0 1.7–6.6 bits, zlib ratio 0.30–0.78.
  - Each of the 334,420 emitted blocks contains code 0, and every block with a non-zero range contains code 127. This is the min-max quantizer.
  - Block scales span lowerLimit −20.0 to 0.651 and upper bound up to 10.003, the documented phyloP100way range.
  - 83 small samples (0.12% of bytes) have a mode share above 0.5. They are near-neutral (≈0.044) poorly aligned regions, which is natural.
- Independent decode check against UCSC's live REST API (`getData/track`, phyloP100way, dataTime 2015-05-08). Decoding `lowerLimit + dataRange·code/127` matched:
  - chr21:9,003,210–9,005,258 on 2,048 of 2,048 bases;
  - chr19:47,955,893–47,958,941 on 3,048 of 3,048 bases;
  - maximum absolute error ≤5e-6, the API's printing precision.
- Rights: I read the three downloaded license documents and the Credits page myself.
- Novelty:
  - `novelty.py --url` for the .wib, table and directory: matches only this staging recipe.
  - `--terms`: no conservation, phyloP or multiz match anywhere, locally or downstream.
  - `--type`, `--instrument`, `--archive`: 0/0/0.
- Note: the pipeline card's title ("chr13–chr22", "One Sample per Chromosome") is stale scouting text. The recipe's manifest and README correctly state chr17–chr22, one sample per contiguous aligned region.
