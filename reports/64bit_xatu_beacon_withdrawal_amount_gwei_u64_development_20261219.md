# Xatu beacon withdrawal amount uint64 development

## Outcome

Accepted `xatu_beacon_withdrawal_amount_gwei_u64`: the amount, in gwei, of every consensus-layer withdrawal in every canonical Ethereum mainnet beacon block whose slot started in calendar 2024 (UTC). There is one sample per UTC day. Values are native uint64, in withdrawal_index order, which is the protocol's validator-sweep order.

This family is distinct from the accepted `xatu_beacon_validator_balances_gwei_u64`. That recipe stores per-epoch balance vectors: about 3.2e10 everywhere, 35 bits, in validator order. This recipe stores the stream produced by the automatic withdrawal sweep:
- mostly narrow 25-bit reward skims, about 0.018 ETH each;
- sparse 35-bit full exits, about 32 ETH each;
- a long tail of residual, slashed and topped-up amounts.

Skims are semantically balance minus 32 ETH, but the table, the sampling process and the byte statistics all differ. Strict v2 measured OK against balances (fdist 0.27 to 0.31, d_bf 8.8%). The nearest family overall is `ia_item_size_bytes` (fdist 0.179).

## Source and rights

- Source: ethPandaOps Xatu public parquet exports, table `default.canonical_beacon_block_withdrawal`, mainnet. The daily objects are `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal/2024/M/D.parquet`; paths are not zero-padded.
- Objects: 366 daily files, 817,686,519 bytes in total, one row group each. `days.tsv` pins each file's size, ETag (MD5), Last-Modified, footer length, num_rows, and slot / withdrawal_index footer statistics.
- Spot pin: 2024/6/1.parquet, 2,111,849 B, ETag/MD5 `1f88cc655220d30addfce3803456fb49`.
- License: CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0", and its License section says "Code: MIT / Data: CC BY". This is the same evidence accepted for the seven existing Xatu recipes.
- Safety: only the `slot`, `withdrawal_index` and `withdrawal_amount` column chunks are fetched. Validator index, withdrawal address and client metadata are never fetched or emitted.

## Shape and conversion

- Download: for each day, the exact parquet footer is range-fetched, then only the three projected column chunks, 401,172,511 bytes in total. Every response must:
  - be HTTP 206;
  - carry the requested Content-Range with the pinned object size;
  - carry the pinned ETag.

  Each day is then fully decoded and checked before it is accepted.
- Decode: the pure-stdlib Xatu parquet reader (Thrift compact footer, ZSTD via `compression.zstd`, dictionary, RLE/bit-packed and PLAIN pages). It is a copy of the accepted base-fee recipe's reader with unchanged code. Its self-test adds unsigned INT32 and FLBA(16) UInt128 cases.
- Narrowing: each 16-byte little-endian UInt128 must have zero high bytes, otherwise the build fails. The low 8 bytes are written unchanged as LE uint64. Decoded FLBA min/max must reproduce the footer statistics.
- Order: rows are sorted by `withdrawal_index`, and slot is checked to be non-decreasing along it. At most 16 withdrawals per block are allowed, every slot must fall inside the UTC day, and every amount must be greater than 0.
- Natural record: one upstream UTC-day partition. The per-block group of 16 is not a usable record.

## Accepted output

- Primary samples: 366, one per day from 2024-01-01 to 2024-12-31
- Primary values: 41,871,925
- Primary bytes: 334,975,400
- Values per sample: min 110,736, median 114,512, max 114,912
- Distinct values per sample: 84,661 to 108,368
- Value range: 2,150 to 64,051,360,405 gwei
- Values at or above 2^32: 459,497 in total (1.10%); per day from 66 (2024-01-11) to 11,049 (2024-01-12, an exit wave), median 908
- Bit lengths: 25 bits 37,944,298 (90.6%); 26 bits 2,359,333; 24 bits 514,089; 35 bits 456,302; 36 bits 681
- Blocks with withdrawals: 2,616,996. All but one carry the full 16; the exception is one block on 2024-04-17 with 5, where the sweep hit its 16,384-validator cap.
- Slots without withdrawals (missed slots): 18,204, from 18 to 279 per day
- withdrawal_index: one contiguous run over the year, with 0 gaps, 0 duplicates and 0 day-boundary jumps
- Strict v2: OK, best depth-3 ratio 3.149 (`zl.field_lz`), gap -1.15%, nearest family `ia_item_size_bytes` at fdist 0.179; no redundant, sibling, fill or interleave flags

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- I ran `verify.sh` myself: exit 0 in 67 s. The self-tests passed, every chunk sha256 matched, the second ordering path gave the same bytes, and the index contiguity and manifest totals checked out.
- Code review:
  - `build.sh` and `verify.sh` use only local files; `withdrawals.py` has no network code and only writes curl config entries.
  - `xatu_pq.py` differs from the accepted base-fee copy only in its docstring.
  - No credentials appear in any script.
- Bytes: I decoded 7 days with `struct`. Skim medians rise from 17.5M to 19.4M gwei across the year. Exits cluster around 32.00e9 to 32.01e9, with upper-32-bit value 7. The most common value is exactly 32 ETH, at no more than 0.83% of a day. All 366 sample sha256 are distinct, and the index rows are correct (uint/64/little/8 bytes per element).
- Width: uint64 is the protocol Gwei type and the narrowest lossless width, because every day has values at or above 2^32. The mostly-zero upper bytes are a property of the data, not widening.
- Rights: I fetched the xatu-data README myself and confirmed the CC BY 4.0 data statement.
- Novelty: no recipe, registry row or downstream le-u64 family covers `canonical_beacon_block_withdrawal`; the type, instrument and archive queries return 0 matches. `novelty.py --url` crashes on an unrelated recipe URL ("Invalid IPv6 URL"), so I checked URL novelty by grepping the manifests instead. That crash is a tool bug for follow-up.
- Homogeneity: Capella and Deneb share the EIP-4895 withdrawal rules. The 2023 launch backlog and post-Pectra (EIP-7251/7002) periods are excluded.
