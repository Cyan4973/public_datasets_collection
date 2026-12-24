# Libri-Light HuBERT-Base L9 km500 discrete speech unit IDs (uint16)

Source: Hugging Face dataset
[`yfyeung/librilight-hubert-base-ls960-iter2-l9-km500`](https://huggingface.co/datasets/yfyeung/librilight-hubert-base-ls960-iter2-l9-km500),
pinned revision `d5654d018cdceb4b515ee096ce394217a4a769eb`, licence Apache-2.0
(card front matter `license: apache-2.0`, not gated). The underlying audio is
Libri-Light, which consists of public-domain LibriVox recordings.

## What is collected

The repository publishes lhotse `CutSet` manifests (`*.jsonl.gz`). Each JSON
line is one `MonoCut` covering a whole Libri-Light recording, usually one
audiobook chapter, sometimes a short poem. Its `custom.kmeans` field holds the
space-separated unit IDs of the whole recording. A unit ID is the k-means
(k=500) cluster index of each 20 ms layer-9 feature frame of fairseq HuBERT-Base
LS960 iter2, made with the published quantizer
`https://dl.fbaipublicfiles.com/hubert/hubert_base_ls960_L9_km500.bin`. These
are the standard GSLM / "textless NLP" speech tokens.

One series, `hubert_l9_km500_unit_ids_u16`: one little-endian uint16 file per
cut, in time order, with values 0..499. uint16 is the smallest native width
that holds 500 codes.

## Scope

The full repository is 8.03 GB across 23 shards. Each shard is sorted by
speaker id string. `download.sh` takes only the **leading 3 MiB** of each of
the 23 shards (small, medium 0-1, large 0-19), 72.4 MB in total. Each range is
a truncated gzip stream. Each shard starts at a different point of the speaker
order, so the pull covers many readers and books across all three Libri-Light
splits.

Realized build: 2,585 cuts (small 91, medium 244, large 2,250) from 148
LibriVox readers, about 512 h of speech, 92,115,449 unit IDs, 184,230,898 bytes.
Cut length ranges from 1,274 to 221,770 units, with a median of 28,461. Each cut
has 272-493 distinct units (median 473), and 32-66% of its frames repeat the
previous unit (median 43%). No cut was excluded: every complete line passed the
exact frame-count, distinct-unit and duplicate-id checks.

## Pipeline

- `download.sh`
  - pins the card by SHA-256 and checks the licence line
  - checks the pinned-revision tree API, so each of the 23 paths has the size
    and LFS SHA-256 listed in `scripts/ranges.tsv`
  - curl range GETs bytes `0-3145727` of each shard
  - validates each range: exact length, pinned 64 KiB prefix SHA-256, pinned
    whole-range SHA-256 (from the first download, 2026-12-24), gzip magic, and
    at least 5 complete MonoCut JSON lines of the right split
- `build.sh` (`scripts/hubert_units.py`)
  - runs a synthetic self-test of the decoder: truncation at many points,
    multi-member streams, rejection of bad records
  - inflates each range with `zlib.decompressobj(31)` and keeps only
    newline-terminated lines
  - schema-checks each MonoCut, then parses `custom.kmeans` and range-checks
    each value to 0..499
  - excludes and records a cut whose unit count is not exactly
    `(num_samples-400)//320+1`, the HuBERT conv-frontend frame count (this
    held for all 216 probed cuts)
  - also excludes and records cuts with `|count - 50*duration| > 2`, fewer
    than 100 distinct units, or a duplicate cut id
  - writes `samples/<id>/hubert_l9_km500_unit_ids_u16/<tag>/<line:04d>.bin`,
    the index, and `filtered/<id>/ingest_stats.json`
- `verify.sh` (`scripts/verify_hubert_units.py`)
  - re-derives everything through a separate path: `gzip.GzipFile.read1`
    until the truncation `EOFError`, a regex on the `kmeans` field, and
    `struct` read-back
  - compares every byte and index field
  - rejects stray, duplicate or degenerate files and out-of-range values
  - checks the 1,000-value median floor and the manifest
    `sample_count`/`total_size_bytes`

## Notes and risks

- The units are a derived representation: a pinned, published model plus
  quantizer applied to speech. The recipe declares them as
  `derived_operational_numeric`. They are a machine-facing artifact (LM input
  in GSLM, unit-based TTS/ASR), not a local remap.
- The values are categorical codes, but they are strongly structured in
  sequence: 35-45% of frames repeat the previous unit, and long silence runs
  use unit 469.
- Cut length varies a lot, from a 25 s poem (about 1.3k units) to a 50 min
  chapter (about 150k units); the realized maximum is 221,770 units (about
  74 min). Each cut is one natural record and is never
  concatenated or split.
- Leading ranges are speaker-clustered: each shard contributes a handful to a
  few dozen readers.
