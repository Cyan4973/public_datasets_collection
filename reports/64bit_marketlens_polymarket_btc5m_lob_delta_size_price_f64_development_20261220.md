# Polymarket BTC 5-minute order-book level-size float64 development

## Outcome

Accepted `marketlens_polymarket_btc5m_lob_delta_size_price_f64` after one repair cycle.

The recipe collects every order-book level update of all 288 five-minute "Bitcoin Up or Down" Polymarket markets of 2026-06-15 UTC, as recorded by Marketlens. Each value is the absolute resting size, in outcome-token shares and exact to 0.01, that one CLOB `price_change` event sets at one price level of the market's YES-centric book. A value of 0 removes the level.

Novelty is a new source, not a new modality. Order-book level sizes already exist in the corpus:
- `binance_usdm_futures_bookdepth_btc_eth_2024_w01` and `binance_usdm_futures_bookticker_2024_w01` (64-bit)
- `hyperliquid_btc_l2book_level_size_price_u32` (32-bit)

This recipe is the first per-event level-replacement stream, and the first from a binary prediction-market book bounded to [0, 1]. On the bytes it sits away from those families. Strict v2 gives OK, with the nearest family a cent-lattice money column (`hmda2023_lender_credits_f64`, fdist 0.290). No order-book family is among the 10 nearest.

Repair 1 made these changes:
- It switched the source from a third-party Zenodo-ML re-encode to the depositor's own files.
- It removed the false "byte-identical mirror" wording.
- It corrected the coverage text: 58 markets start after open.

The material and the output are unchanged; the rebuild is byte-identical.

## Source and rights

- Source: Hugging Face dataset `marketlens/polymarket-btc-5m-l2-depth`, the depositor's own publication, at revision `e4856cdda097e0897d66f0d383e1940f91309d97`.
- DataCite records Zenodo DOI 10.5281/zenodo.21933084 (creator Marketlens, version 1.0.0) as `IsIdenticalTo` this repo.
- `deltas.parquet`: 291,726,944 bytes, SHA-256 `5796c8ceed13bc3021e141ae75e93be51f1fc385ef4ad0a05abedae9620ce6cf` (equal to the HF LFS oid). Written by parquet-cpp-arrow 19.0.1: 984 row groups, 41,591,670 rows, ZSTD, all 7 columns OPTIONAL with zero nulls.
- `markets.parquet`: 40,251 bytes, SHA-256 `5bc119e26a3184968a518b624fb639e4e15d0c0d5f0a9b9ea714c6a4cf76dfd1`. It holds 288 markets, all with tick_size 0.01 and 300 s lifetimes.
- Dataset card `README.md`: 8,878 bytes, SHA-256 `b2ab0c25544294c6913f1cc64ba000c1902022d9564de72444913b664363030d`.
- License: CC BY 4.0.
  - The card's front matter says `license: cc-by-4.0`.
  - The DataCite `rightsList` has `rightsIdentifier` `cc-by-4.0` (SPDX). `download.sh` re-checks this field.
  - The HF repo is public and not gated.
- Rights chain: Marketlens captured the rows from Polymarket's public CLOB WebSocket and Gamma APIs and licenses the deposit under CC BY 4.0. Polymarket's own terms of service were not reviewed.
- Attribution: Marketlens and DOI 10.5281/zenodo.21933084.
- Personal data: none. The deltas table has no trader identities.

## Shape and conversion

- Natural record: the deposit's delta stream for one market. All rows of one `market_id`, in stored file order (non-decreasing `platform_timestamp_ms`), form one sample.
- The build fails in any of these cases:
  - a market reappears after another one
  - the market block order differs from `markets.parquet`
  - a timestamp decreases inside a market
- Rows are never re-sorted or regrouped.
- `deltas.size` (Parquet DOUBLE) is decoded with the vendored pure-stdlib reader `olmopq.py` (thrift footer, ZSTD pages, PLAIN dictionary with RLE_DICTIONARY indices and PLAIN overflow, definition levels). The values are written unchanged as little-endian IEEE-754 float64.
- Missing-value policy: every footer null_count must be 0 and every definition level must be 1.
- Every value must be finite, in [0, 1e9] and exact to 2 dp. `verify.sh` checks this independently through the shortest repr string.
- Not emitted:
  - `price`: about 99 cent-lattice codes, which would be a width-honesty problem.
  - side, snapshot/market ids, timestamps, `snapshots.parquet` and `trades.parquet`.
- The dataset id contains "price" only because of the candidate name. This is cosmetic, as in the `nist_ur5` and `coilstellaration` precedents.
- Coverage is as published:
  - The first delta falls between 166.9 s before and 200.2 s after open (median 36.05 s before).
  - 58 of 288 markets start after open, because of reseeds after WebSocket reconnections in the deposit.
  - The last delta falls 78.6 to 227.6 s after the scheduled close, and at most 61.1 s after `resolved_at`.

## Accepted output

- Series: `level_size_shares_f64` (primary, native_numeric, float64 ieee754, little-endian)
- Samples: 288, one per market, the whole deposit
- Primary values: 41,591,670
- Primary bytes: 332,733,360
- Values per sample: minimum 9,429 (market 227, 18:55Z), median 150,450.5, maximum 228,674
- Value range: 0 to 1,000,922.28 shares. The README says "about 985k"; the realized maximum is 1,000,922.28.
- Zero (level-removal) share: 0.494% overall, at most 5.33% in one sample. This is also the largest single-value share in any sample.
- Whole-number share: about 11.1%
- Distinct values per sample: 4,111 to 75,783 (median 58,911.5)
- Download: 291,776,073 bytes
- Newline-terminated `sample_path sha256` list SHA-256: `fa5006c2251c22b692d77c8e4dfcf4beec6b414f5a099d41fa06f000959272a4`
- Strict v2: OK.
  - best_bf 3.72, top op `zl.tokenize_numeric_sorted`, gap +0.69%, mode share 1.24%.
  - Nearest: `hmda2023_lender_credits_f64` at fdist 0.290 (d_bf 0.024, c_top3 0.030), then GTDB archaea branch lengths at 0.295 and HMDA discount points at 0.309.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `bash verify.sh` (my own run): exit 0, `verify_ok samples=288 values=41591670 bytes=332733360 median_values=150450.5`, 49 s.
- `build.sh`, `verify.sh` and the Python scripts have no network calls. `download.sh` uses curl only, with pinned sizes and hashes and stall-bounded resume.
- Recomputing the index's sample-hash list reproduces `fa5006c2…272a4`, which confirms that the repair-1 rebuild is byte-identical to the build from the re-encode. Two different Parquet encodings decoding to the same bytes is itself evidence that the decoder is correct.
- Independent decode: the HF datasets-server `/rows` endpoint (server-side pyarrow), 100 rows at each of three global offsets (0; 20,795,835; 41,591,570) covering samples 0, 131 and 287. All 300 `size` values equal the stored float64 at the mapped offset, and `market_id` matches.
- Bytes: I inspected samples 0, 57, 143, 227 and 287 with `struct`. Exponent fields are 0 to 1042, i.e. genuine binary64. The streams show realistic level replacements (near-touch levels stepped by a few shares, about 17k walls, retail whole-share sizes). There are no NaN or negative values and no near-duplicate samples (288 distinct sha256 values).
- Coverage and value statements in the manifest and README match the index and `markets.parquet` exactly, apart from the approximate maximum noted above.
- Rights: I fetched the live DataCite JSON (rights cc-by-4.0 SPDX, IsIdenticalTo the HF repo) and the HF revision API (license cc-by-4.0, not gated, LFS sha256 values equal to the pins).
- Vendored `olmopq.py` and `selftest_olmopq.py` are code-identical to the accepted `hf_olmo_power_telemetry_nvml_gpu_power_mw_u32` copies; only the docstrings differ.
- Novelty: novelty.py URL, term, type, instrument and vocabulary checks. The URL check needed a /tmp wrapper because an unrelated recipe URL makes `urlparse` raise inside novelty.py. Labelled `new_source` because order-book level-size material already exists locally.
