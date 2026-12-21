# Norwegian first-hand sales-note product weight (10 g, uint32) development

## Outcome

Accepted `fiskeridir_landing_notes_product_weight_10g_u32`. The recipe collects `Produktvekt`, the net product weight in kg written on each first-hand sales-note (sluttseddel) line in Norway, from Fiskeridirektoratet's open dataset "fangstdata (seddel) koblet med fartøydata". Values are stored exactly as integer 10 g units (kg × 100) in little-endian uint32. There is one sample per (year, sales organisation).

This is the first Fiskeridirektoratet family in the local corpus. The nearest local families by vocabulary are ICES DATRAS research-survey haul catch weights (grams) and USDA FGIS grain export lot weights. The generation process here is different: commercial weighing by the buyer at first-hand sale. Strict v2 measures the family as novel (OK).

## Source and rights

- Dataset page: https://www.fiskeridir.no/statistikk-tall-og-analyse/data-og-statistikk-om-yrkesfiske/apne-data-fangstdata-seddel-koblet-med-fartoydata
- Files: `https://register.fiskeridir.no/uttrekk/fangstdata_{2018..2023}.csv.zip`. Each zip holds one semicolon-separated UTF-8 CSV (133 columns, decimal comma, about 1.0-1.2 GB inflated).
- Download: 332,723,929 bytes. Each zip is pinned by byte size, member name, member CRC32, uncompressed size and sha256 (`scripts/pins.tsv`). Pinned sha256 values:
  - 2018: `ecd0ff41…313a8`
  - 2019: `b615b6db…6f62e`
  - 2020: `a92db9f6…c164f`
  - 2021: `310a4459…04197`
  - 2022: `3ad3a3c7…474d5`
  - 2023: `71783c32…a0592`
- License: Norwegian Licence for Open Government Data (NLOD) 1.0.
  - The dataset page says: "All bruk av data fra Fiskeridirektoratet er underlagt Norsk lisens for offentlige data (NLOD)."
  - The licence page says the data "kan fritt viderebrukes", links to https://data.norge.no/nlod/no/1.0 and requires the attribution "Kilde: Fiskeridirektoratet".
- Stability: the dataset page states that only the current catch year and the two previous ones are regenerated nightly (2024-2026 on 2026-12-21). Earlier years are updated only "ved eventuelt behov" (as needed). That is why only 2018-2023 are used.

## Shape and conversion

- Each CSV is streamed out of the zip (zipfile, TextIOWrapper utf-8-sig, csv.reader with `;` and strict mode). Columns are located by header name.
- Only sales-note lines (`Dokumenttype` 0) are kept. Landing-note lines (`Dokumenttype` 1) carry the not-yet-sold residual weight, which is almost always 0. They are excluded and counted. Any other document type is fatal.
- Only Salgslag 2 (Skagerakfisk, later Fiskehav), 3 (Rogaland, merged into 2 from 2020), 4 (Vest-Norges) and 6 (Sunnmøre og Romsdal) are kept. These organisations use the 0.01 kg digit (3.1-26.2% of lines per sample).
- Excluded because their streams are on coarser tick lattices: code 7, Norges Råfisklag (0 of 4,228,812 lines use the 0.01 kg digit, a 0.1 kg lattice) and code 8, Norges Sildesalgslag (whole kg; 2 of 132,411 lines use the digit). Build and verify re-check this rationale on every run.
- Values are converted from decimal-comma text to Decimal and multiplied by 100, with an exact-integer check. More than 2 decimals is fatal, except two allow-listed 2022 code 6 wrasse lines, which are dropped rather than rounded.
- Pre-2018 files use a 0.1 kg lattice for every organisation and are excluded.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 20 |
| Primary values | 1,384,481 |
| Primary bytes | 5,537,924 |
| Sample sizes | 32,126 to 142,525 values |
| Median sample | 49,323.5 values |
| Per-sample medians | 9.5 to 56 kg |
| Maximum | 71,051,300 units (710,513 kg) |
| Values > 65,535 | 91,752 (6.6%) |
| Zeros emitted | 0 |
| Top-value fill | 2.4-5.8% per sample |

Lines excluded over the six years:

| Excluded lines | Count |
|---|---|
| Landing-note lines | 560,769 |
| Code 7 | 4,228,812 |
| Code 8 | 132,411 |
| Allow-listed 3-decimal lines | 2 |
| Empty | 0 |
| Negative | 0 |
| Duplicate line keys | 0 |

Strict v2: OK. The nearest family is `hyperliquid_btc_l2book_level_size_price_u32` (fdist 0.2062, d_bf 8.1%, c_top3 17.6%). The best depth-3 bruteforce ratio is 2.885 (top op `zl.tokenize_numeric_sorted`), and the Transformer gap is -1.6%. No redundant series, sibling clones, fill warnings or interleave warnings were reported.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** my own run of `verify.sh` exits 0 in 19 s (6 parallel independent re-derivations), with all 20 samples matching byte for byte.
- **Checksums:** `SHA256SUMS` for the six downloaded zips equals the sha256 column in `pins.tsv`.
- **Bytes:** I unpacked all 20 samples with `struct '<I'` and checked percentiles, upper-16-bit use (2-19%), top fill, consecutive repeats (1-3%) and value entropy (7.5-10.4 bits). Distributions are heavy-tailed, plausible landing weights. Nothing is degenerate or near-duplicate.
- **Raw cross-check:** I decoded the raw CSV rows of 2023 code 6 and 2018 code 4 with my own csv.reader-based script. They match the first 5,000 values of each sample exactly. Inspected rows confirm the field is Produktvekt (net weight), distinct from Rundvekt (factor-derived) and Bruttovekt. The 0.01 kg digit comes mostly from live-wrasse pot lots.
- **Licence:** I fetched the dataset page and the licence page myself. NLOD 1.0 covers the data; the only condition is attribution.
- **Network and credentials:** grep finds no network calls in `build.sh`, `verify.sh` or the Python scripts, and no credentials in any script.
- **Novelty:** the terms, type, instrument and archive checks find nothing comparable in the registry, in downstream, or in accepted recipes. The `--url` mode crashes on an unrelated existing recipe URL (tool bug). The staging ERS DCA candidate comes from a different Fiskeridirektoratet dataset with a different quantity.
- **Homogeneity:** excluding codes 7 and 8 follows the different-lattice-different-family policy. Inside the included organisations, line resolution is mixed but the quantity, unit and process are the same.
- **Volume:** 5.5 MB is the whole homogeneous, pinnable population. It is larger than comparable accepted lot-weight families (2.3-2.4 MB).
- **Documentation nit (not blocking):** the README field-semantics section says code 2 was renamed "Fiskehav SA" in 2023, but the data shows that name from 2020. The realized-scope section is correct.
- **Possible future family:** Norges Råfisklag on its own 100 g lattice would be a separate recipe.
