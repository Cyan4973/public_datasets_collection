# Stockfish NNUE HalfKAv2_hm PSQT weights int32 development

## Outcome

Accepted `stockfish_nnue_halfkav2hm_psqt_weights_i32` after one repair cycle.

Each sample is the quantized int32 piece-square-table (PSQT) weight tensor from the feature transformer of one Stockfish NNUE evaluation network of the HalfKAv2_hm era (2022-2024 master nets). These values are learned integer eval offsets, one per (king-bucketed piece-square feature, material bucket), summed directly into the engine evaluation.

This is the first integer fixed-point weight family at 32 bits; every local 32-bit `nn_weights` family is float32. It is unrelated to the accepted `lczero_test80_selfplay_mcts_policy_f32` (self-play policy targets, not network weights).

The repair cycle added a near-duplicate filter. Exact-byte dedupe had left three fine-tune pairs whose PSQT barely moved. The repair also corrected the stated value range and the share of values outside int16.

## Source and rights

- **Source:** `official-stockfish/networks` on GitHub, commit `156a8da79636dd62b7c226b39f774d9fab3b221f` (master, 2026-12-13), 126 `nn-<sha256[:12]>.nnue` files.
- **Access:** 58 plain git blobs on `raw.githubusercontent.com` and 1 Git LFS object on `media.githubusercontent.com`. Only commit-pinned HTTP 206 byte ranges are fetched: the header, plus the PSQT block and its trailing 4-byte hash. tests/data.stockfishchess.org are never used, because they ignore Range.
- **Download:** 36,764,846 bytes local, including the license files.
- **License:** CC0-1.0.
  - The repository README (sha256 `e07d5042…`) says: "All networks in this repository were uploaded by the authors under the CC0 license."
  - `LICENSE` (sha256 `a2010f34…`) is the CC0 1.0 Universal legal code.
  - download.sh checks both texts and their sha256 at the pinned commit.

## Shape and conversion

- **Selection:** `scripts/discover.py` classified all 126 nets from header range GETs. The 59 nets with version `0x7AF32F20` and FT hash `0x7F234CB8 ^ (2*L1)` are HalfKAv2_hm with L1 = 128/1024/1536/2048/2560/3072. They are pinned in `scripts/nets.tsv` with blob sha1, offsets and hashes.
- **Excluded regimes:**
  - HalfKP (15 nets)
  - HalfKAv2 non-hm with 45056 features (17)
  - FT `0x8f2344b8` (8)
  - threat-input nets (5 + 22)
- **Decode:** the PSQT block is the third feature-transformer tensor. It is read as signed LEB128 (25 nets) or raw int32le (34 nets), and must hold exactly 180,224 values. The 4 bytes that follow must equal arch^ft (the layer-stack hash), which fixes the block's position.
- **Stored form:** little-endian int32 in native order, index = feature*8 + bucket, with no rescale. The lag-8 structure is the bucket axis of this 2-D tensor and is kept as stored.
- **Dedupe**, in file-name order:
  1. Exact sha256 dedupe drops 17 nets, from SPSA or layer-stack-only retunes.
  2. A near-duplicate pass drops a net if at least 50% of positions are within ±16 of any earlier kept net. This drops 3 nets:
     - nn-ac1dbea57aa3 vs nn-0000000000a0: 0.9485
     - nn-a3dc078bafc7 vs nn-60fa44e376d9: 0.7935
     - nn-c38c3d8d3920 vs nn-1b951f8b449d: 0.5489

     The next pair is at 0.2863.
- **Constant runs:** the ±2016 runs are kept as genuine weights. They are the pawn piece-value initialisation (126×16) on impossible rank-1/8 pawn squares, about 4.5% of values.

## Accepted output

- Pinned nets: 59. Dropped: 17 exact and 3 near duplicates.
- Primary samples: 39. By L1: 128 ×3, 1024 ×23, 1536 ×4, 2048 ×2, 2560 ×5, 3072 ×2. By encoding: int32le 25, LEB128 14.
- Values per sample: 180,224 (720,896 bytes).
- Primary values: 7,028,736.
- Primary bytes: 28,114,944.
- Value extremes: -78,895 / 79,519. Per-sample |extreme| ranges from about 44k to 79.5k.
- Values outside int16, per sample: 3.9-8.5% for the nine arch-0x1c102eec nets, 15.4-21.4% for the rest.
- Distinct values per sample: 41,379-60,109.
- Aggregate SHA-256 over samples in index order: `8557464040967a171f2443f3fea4205445f66b73b0835e4a7b2bedf7156a2cec`.
- Strict v2: STRONG. Nearest family is `tr_ood:ta_hyperion_infrasound_bdf_40sps_counts_i32` at fdist 0.463 (d_bf 0.028, c_top3 0.165). best_bf is 2.57, gap_pct -5.8. No redundant series, sibling clones or fill warnings.

## Judge checks

- **Mechanics:** `gate.py staging/<id>` passes with no warnings. I re-ran `verify.sh` myself: errors=0. Verify:
  - re-derives all 59 nets with its own decoder;
  - attributes every absent net as an exact duplicate or a ≥0.50 near-duplicate;
  - finds a pairwise maximum of 0.2863 over the 741 kept pairs.
- **Decode:** a separate decoder I wrote in `/tmp/autocollect/` matches the stored bytes exactly for 5 nets covering both encodings and L1 = 128, 1024, 1536 and 3072. It also confirms the exact-duplicate claims (1c00 = 1111, LFS 47fc = 37f1) and the c38c near-duplicate figures (0.5489, MAD 22.3).
- **Semantics:** at bucket 3, the per-piece means are pawn 3.4k, knight 13.4k, bishop 14.1k, rook 22.1k and queen 42.5k, with opposite signs for opponent pieces and king ≈ 0. This confirms the HalfKAv2_hm indexing and that the tensor is real PSQT.
- **Near-duplicates:** I computed all-pair statistics. The closest kept pair has mean |diff| 60 on values with median magnitude about 12.8k, with 28.8% of positions within ±16. The median pairwise MAD is 2,086. These are related fine-tunes of one lineage (cosine ≈ 0.9999), not byte-level clones.
- **Rights:** I read the downloaded README and LICENSE and matched their sha256 against the pins. No script contains credentials, and build/verify make no network calls.
- **Novelty:** novelty.py `--url`, `--terms`, `--type`, `--instrument`, `--archive` and `--vocabulary` show no prior Stockfish, NNUE or integer 32-bit weight family.
- **Minor wording, not blocking:**
  - The manifest origin note says "58 of the kept nets" where it means the 59 pinned nets.
  - The README's lag-8/lag-1 median ranges cover a 5-sample spread. Across all 39 samples they are 322-664 and 453-1,635.
