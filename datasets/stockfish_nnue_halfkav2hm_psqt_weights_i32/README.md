# Stockfish NNUE HalfKAv2_hm PSQT weights (int32)

Native quantized int32 piece-square-table (PSQT) weight tensors from the
feature transformer of Stockfish NNUE evaluation networks. The source is the
official network archive
[official-stockfish/networks](https://github.com/official-stockfish/networks)
at commit `156a8da79636dd62b7c226b39f774d9fab3b221f` (master, 2026-12-13).

## Material

Each `nn-<sha12>.nnue` network of the HalfKAv2_hm era (Stockfish 15 to 17,
2022-2024 master nets) stores, after its FT biases and int16 FT weights, a
`psqtWeights` tensor of 22528 features x 8 PSQT (material-count) buckets as
int32. The features are 32 mirrored king buckets x 11 piece kinds x 64
squares. Each value is a learned eval offset in Stockfish's internal
fixed-point units. Values span about ±44k to ±79.5k. Per sample, 3.9-21.4%
of values lie outside the int16 range: about 3.9-8.5% for the nine
arch-`0x1c102eec` L1=1024 nets and about 15-21% for the rest. Long constant
runs (2016/-2016 piece-value initialisation, zeros) are genuine
untrained-feature weights and are kept.

- One series, `psqt_weights_i32`: one sample per distinct net tensor, 180,224
  little-endian int32 values (720,896 bytes) in source order (index =
  feature*8 + bucket).
- The lag-8 structure in each sample is the PSQT-bucket axis of a single 2-D
  tensor in one unit. The order is kept native and not transposed or split by
  bucket. Median |Δ| along the feature axis (lag 8) is about 360-660, and
  across adjacent buckets (lag 1) it is about 700-1,600, measured on a spread
  of samples.
- Index rows carry auxiliary metadata only: `source_net`, `aux_l1`,
  `aux_arch_hash`, `aux_ft_hash`, `aux_source_encoding`,
  `aux_git_blob_sha1`, `duplicates_dropped`, `near_duplicates_dropped`,
  `sha256`, `min`, `max`.

## Selection (pinned in `scripts/nets.tsv`)

`scripts/discover.py` classified all 126 nets with small header range GETs.
It kept the 59 nets with version `0x7AF32F20` and FT hash
`0x7F234CB8 ^ (2*L1)`, which is HalfKAv2_hm. Their L1 widths are 128 (4 nets),
1024 (29), 1536 (8), 2048 (3), 2560 (6) and 3072 (9). Each kept net's
trailing layer-stack hash after the PSQT block equals `arch ^ ft`.

These regimes are excluded and never mixed in:

| excluded | count | reason |
|---|---|---|
| version 0x7af32f16 (HalfKP) | 15 | no PSQT tensor |
| FT 0x5f2348b8 (HalfKAv2 non-hm) | 17 | 45056 x 8 PSQT, a different feature set |
| FT 0x8f2344b8 | 8 | 819,072-value PSQT, a different feature set |
| FT 0x6165ddc9, version 0x7af32f20 | 5 | threat-input nets, different layout |
| version 0x6a448afa (2025+) | 22 | threat-input architecture |

Fine-tuned or SPSA-retuned nets often reuse the PSQT tensor exactly or
barely move it. The build processes nets in file-name order and applies two
deterministic passes:

1. Exact: a net whose decoded tensor is byte-identical to an earlier kept net
   is dropped and listed in the keeper's `duplicates_dropped`. This drops 17
   nets.
2. Near: a net is dropped if, against any earlier kept net, at least 50% of
   positions satisfy |a[i]-b[i]| ≤ 16 (`NEAR_TOL=16`, `NEAR_FRAC=0.50` in
   `scripts/build_psqt.py`). It is listed in the keeper's
   `near_duplicates_dropped`. This drops 3 nets:

| dropped | near-duplicate of | fraction within ±16 | mean abs diff |
|---|---|---|---|
| nn-a3dc078bafc7 | nn-60fa44e376d9 | 0.7935 | 10.0 |
| nn-ac1dbea57aa3 | nn-0000000000a0 | 0.9485 | 5.7 |
| nn-c38c3d8d3920 | nn-1b951f8b449d | 0.5489 | 22.3 |

The highest remaining pair is at 0.2863 (nn-1ceb1a57d117 vs nn-e1fb1ade4432),
so the 0.50 threshold sits in a clear gap. Both drop lists, with the
fractions, are in `filtered/<id>/ingest_stats.json`. The build realizes 39
distinct tensors (7,028,736 values, 28,114,944 bytes).

## Pipeline

- `download.sh` fetches only HTTP byte ranges: the header `[0, 16+desc_len)`
  and the PSQT block plus the 4-byte trailing hash. The URLs are
  commit-pinned `raw.githubusercontent.com` URLs for plain blobs, and
  `media.githubusercontent.com` for the one Git LFS net. Each response must
  be HTTP 206 with the exact length. Every piece is validated semantically
  (header pins, FT hash, `COMPRESSED_LEB128` magic and byte count, exactly
  180,224 values, trailing stack hash). The download also fetches the CC0
  LICENSE and README, checking their text and pinned sha256. Total download is
  about 36.7 MB. The script never uses tests/data.stockfishchess.org, which
  ignore Range.
- `build.sh` runs the LEB128 self-test, then decodes the tensors (signed
  LEB128 for 25 nets, raw int32le for 34), drops exact and near duplicates,
  and writes the samples and the index.
- `verify.sh` re-derives every tensor with an independent decoder. It checks
  sample bytes, the index fields, min/max from the stored int32 values,
  exact and near duplicate accounting (each absent pinned net must be
  byte-identical to, or ≥ 0.50 within ±16 of, an earlier kept net), a
  pairwise within-±16 check over all kept samples (fails at ≥ 0.50),
  non-degeneracy (≥1000 distinct values, some values
  outside the int16 range), and the manifest totals.

## License

CC0-1.0. The README states: "All networks in this repository were uploaded by
the authors under the CC0 license"; LICENSE is the CC0 1.0 Universal legal
code.
