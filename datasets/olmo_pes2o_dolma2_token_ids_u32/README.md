# olmo_pes2o_dolma2_token_ids_u32

Published dolma2-tokenizer token-id streams of open-access academic papers
(peS2o v2, s2orc full text), exactly as AI2 ships them on `olmo-data.org` for
OLMo 2 stage-1 pretraining. One little-endian `uint32` sample per paper.

## Source

- Files: `http://olmo-data.org/preprocessed/pes2o/allenai/dolma2-tokenizer/part-NN-00000.npy`,
  NN = 00..25, listed in AI2's official config
  [`OLMo2-7B-stage1.yaml`](https://github.com/allenai/OLMo/blob/090253dac6688f2532509daa7aa2eb5fae50e956/configs/official-1124/OLMo2-7B-stage1.yaml)
  (pinned commit `090253da`), which also sets `vocab_size: 100278`,
  `eos_token_id: 100257`, `memmap_dtype: uint32` and the
  `allenai_dolma2.json` tokenizer.
- Format: despite the `.npy` suffix there is **no NumPy header**. Each file is a
  flat little-endian `uint32` memmap of token ids. Documents are concatenated,
  each terminated by EOS `100257`, and the file starts at a document boundary
  (probe decodes of every part begin with a paper title).
- Sizes and ETags of all 26 parts were read by HEAD on 2026-12-22. The 18 kept
  parts are pinned in `parts.tsv` (Content-Length, ETag, SHA-256 of the first
  65,536 bytes, Last-Modified). The ETags are multipart S3 ETags and differ per
  part. Parts 03, 08 and 15 were re-uploaded on 2025-03-12; the rest date from
  2024-11-26.

### Which parts

The peS2o card documents two subsets: `s2orc` (full-text papers) and `s2ag`
(title and abstract only). A 64 KiB probe of every part shows the split:

- **Kept (18 parts, full text):** 00, 01, 02, 03, 04, 05, 07, 08, 09, 10, 11, 13,
  14, 15, 21, 22, 23, 25. In the probes, documents run to about 1,500-12,500
  tokens. A decoded part-00 record reads "First molecular identification of
  Echinococcus vogeli ... Background Echinococcus granulosus ...".
- **Excluded (8 parts, abstracts):** 06, 12, 16, 17, 18, 19, 20, 24. These hold
  59-66 documents per 64 KiB, about 90-580 tokens each (title plus abstract). As
  natural records they sit far below the 1,000-value median floor, and protocol
  rule 8 forbids merging them. Keeping a few long abstracts would select an
  unrepresentative tail, so the whole subset is out of scope.

Wiki, arXiv, DCLM, StarCoder and the math subsets of the same mix are not taken.

## License

- `allenai/olmo-mix-1124` card (rev `99ee6aaa`, `license: odc-by`): "This
  **collection** is released under the **Open Data Commons Attribution License
  (ODC-By) v1.0**". The component table row reads `| pes2o | 58.6B | 412GB | 38M | ODC-BY |`.
  The card's CommonCrawl Terms-of-Use rider concerns the web-crawl subsets.
- `allenai/peS2o` card (rev `636a503e`, `license: odc-by`): "a collection of
  ~40M creative open-access academic papers". The underlying papers carry their
  own open-access (Creative Commons) licenses.
- The tokenized files on `olmo-data.org` have no per-file license statement.
  They are the pes2o component of olmo-mix-1124, referenced by path in AI2's
  official Apache-2.0 OLMo repository config. `download.sh` fetches all three
  evidence documents at pinned revisions and checks the key phrases.

## Why this is numeric material

The values are dolma2 BPE token ids (cl100k_base merges plus AI2 special
tokens, 100,278 entries). They are not UTF-8 text bytes: they form the
machine-facing integer stream that the OLMo 2 trainer memory-maps as `uint32`.
Like the accepted `tokens_bert_gutenberg` family, this is a pinned derived
operational numeric representation, with one difference: AI2 tokenized and
published the stream upstream. The recipe performs no local tokenization,
remapping or width change.

**Width.** The vocabulary needs 17 bits. In the probes, 1.9-4.5% of ids per part
exceed 65,535 (2.97% over a 16 MiB part-00 probe), so every paper of normal
length uses the upper 16-bit half. `uint32` is the published storage dtype.
Narrowing to `u16` is impossible without a lossy remap, which rule 2 forbids.
Values never exceed 100,277, so the top byte is always 0 and byte 2 is 0 or 1.

## Scope and conversion

- `download.sh` runs an HTTP Range GET of bytes `0-10485759` (10 MiB, 2,621,440
  ids) of each kept part. Every response must be `206`, carry the pinned ETag,
  and report a `Content-Range` total equal to the pinned Content-Length.
  `--max-filesize` stops a server that ignores Range. An interrupted transfer
  resumes from the current byte offset. Each prefix must match the pinned
  SHA-256 of its first 64 KiB and pass a semantic check: no id at or above
  100278, at least 100 documents of 1,000+ tokens, and 0.5-10% of ids above
  65535. The SHA-256 of every prefix is recorded in `prefixes.sha256` and
  re-checked by `build.sh`. The download is 188,743,680 bytes plus about 177 KB
  of evidence files.
- `build.sh` splits each prefix on EOS. The EOS token is **not** kept: a sample
  holds only the paper's ids. The build drops and records in
  `filtered/<id>/ingest_stats.json`:
  - the trailing partial paper after the last EOS in each prefix;
  - empty documents;
  - papers under 1,000 tokens, one by one, with nothing merged;
  - exact byte duplicates.

  An id at or above 100278 is fatal. Special ids (100256-100277, including the
  PII-mask tokens 100261-100263) are kept as published and counted.
- Samples: `samples/olmo_pes2o_dolma2_token_ids_u32/pes2o_s2orc_dolma2_token_ids_u32/part-NN_doc-DDDDD.bin`.
  `DDDDD` is the 0-based ordinal of the document among all EOS-delimited
  documents in that prefix.
- `verify.sh` re-derives every sample along a separate code path: an aligned
  byte-pattern EOS search with memoryview casts. It then compares every byte and
  index field, and checks:
  - at least 100 distinct ids per sample, and no sample whose first half repeats
    as its second;
  - 0.5-10% of ids above 65535 overall;
  - median sample length of at least 1,000;
  - every part represented;
  - manifest `sample_count` and `total_size_bytes` equal to the realized output.

Realized output (build of 2026-12-22): 7,727 papers, 47,067,771 ids,
188,271,084 bytes. Median paper length is 5,227 tokens, and 2.98% of ids exceed
65,535. Per part, 414-448 EOS-delimited documents were found (7,760 in total); 33
papers of 708-964 tokens were dropped as under 1,000, and no duplicates or
empty documents occurred. Kept papers run from 1,000 to 49,941 tokens. The
largest stored id is 100,255, and no special id (100256-100277) occurs inside
any kept paper (`ingest_stats.json`).

## Files

- `parts.tsv`: pinned part table, read by all scripts.
- `scripts/pes2o_tokens.py`: selftest, config and card checks, prefix check, build.
- `scripts/verify_pes2o.py`: independent verifier.
