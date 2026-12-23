# OLMo 2 peS2o dolma2 token-id uint32 development

## Outcome

Accepted `olmo_pes2o_dolma2_token_ids_u32`. The material is the pre-tokenized token-id streams of open-access academic papers, exactly as AI2 publishes them for OLMo 2 stage-1 pretraining.

- **Source:** the peS2o v2 `s2orc` full-text subset of `allenai/olmo-mix-1124`.
- **Tokenizer:** dolma2 BPE (cl100k_base merges plus AI2 special tokens, 100,278 entries).
- **Format:** headerless little-endian `uint32` memmaps.
- **Samples:** one per EOS-delimited paper.

Two families of the same modality already exist locally: `tokens_bert_gutenberg` and `tokens_t5_gutenberg`, both 16-bit. They are Gutenberg books tokenized locally with vocabularies of 65,536 entries or fewer. Downstream holds `tokens_bert`, `tokens_gpt2` and `tokens_t5`, all at `le-u16`.

This recipe is the first 32-bit token-id stream:
- Its 17-bit vocabulary puts 2.98% of ids above 65,535.
- Its content is scientific full text, not books.
- AI2 tokenized and published the stream; the recipe does no local tokenization.

It is labelled `new_content_same_modality`.

## Source and rights

- **Files:** `http://olmo-data.org/preprocessed/pes2o/allenai/dolma2-tokenizer/part-NN-00000.npy`. All 26 are listed in AI2's official `configs/official-1124/OLMo2-7B-stage1.yaml` at OLMo commit `090253dac6688f2532509daa7aa2eb5fae50e956` (sha256 `5e68e7b1…0d081`). The config declares:
  - `vocab_size: 100278`
  - `eos_token_id: 100257`
  - `memmap_dtype: uint32`
  - tokenizer `allenai_dolma2.json`
- **Pinning:** each of the 18 kept parts is pinned in `parts.tsv` by Content-Length, multipart ETag and the SHA-256 of its first 65,536 bytes. Each 206 range response must carry the pinned ETag and Content-Range total. download.sh records the SHA-256 of each full 10 MiB prefix, and build.sh re-checks it.
- **License:** `allenai/olmo-mix-1124` card (rev `99ee6aaa`, `license: odc-by`): "This **collection** is released under the **Open Data Commons Attribution License (ODC-By) v1.0**". Its component table row reads `| pes2o | 58.6B | 412GB | 38M | ODC-BY |`.
  - The OLMo README at the pinned commit names OLMo-mix-1124 as the stage-1 data and says the training configs "refer to training data that gets streamed in live over HTTP". So the olmo-data.org files are the published tokenized form of that ODC-By collection.
  - The `allenai/peS2o` card (rev `636a503e`) is tagged odc-by, and its citation note reads "ODC-By".
  - The CommonCrawl Terms-of-Use rider on the mix concerns its web-crawl subsets.
  - Attribution: OLMo 2 Team (arXiv:2501.00656) and Soldaini & Lo, peS2o.

## Shape and conversion

- **File format:** each part file is a flat LE uint32 array of documents, each terminated by EOS `100257`, and it starts at a document boundary.
- **Fetch:** download.sh range-fetches bytes `0-10485759` of each full-text part.
- **Kept parts:** 18 (00–05, 07–11, 13–15, 21–23, 25).
- **Excluded parts:** the 8 parts holding s2ag title-plus-abstract records (06, 12, 16–20, 24). Those records run about 90–580 tokens, below the 1,000-value floor, and may not be merged.
- **Build:** build.sh splits each prefix on EOS (EOS not kept) and writes each paper's ids unchanged as one LE uint32 file. It drops:
  - the trailing partial paper of each prefix (81,059 tokens in total);
  - papers under 1,000 tokens, one by one;
  - exact duplicates.

  Any id at or above 100,278 is fatal.
- **No transform:** no remap, width change or container bytes. The representation is the machine-facing stream the OLMo 2 trainer memory-maps.

## Accepted output

- Kept parts: 18 × 10,485,760 bytes = 188,743,680 bytes fetched
- EOS-delimited documents in the prefixes: 7,760
- Dropped: 33 papers of 708–964 tokens; 0 empty documents; 0 duplicates
- Primary samples: 7,727 (413–445 per part)
- Primary values: 47,067,771
- Primary bytes: 188,271,084
- Sample length: min 1,000, p10 2,235, median 5,227, p90 10,694, max 49,941
- Ids above 65,535: 2.979% (per part 2.89–3.07%)
- Largest stored id: 100,255; no special id (100,256–100,277) occurs in any kept paper
- Aggregate SHA-256 over samples in index order: `f3dd3a55a448a77d5821d976b71c29c62678b86d48a5af711609d226b1ce0832`
- Strict v2: OK
  - Nearest family: `local:ooni_probe_asn_u32`, fdist 0.3133, d_bf 0.4962, c_top3 0.4968.
  - best_bf 3.2323, top op `zl.field_lz`, transformer gap_pct −2.98, mode_share 0.0591.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself (exit 0): `verify_ok samples=7727 values=47067771 bytes=188271084 median=5227 above_65535=0.0298 parts=18`. Its EOS search (aligned `bytes.find` plus memoryview) is separate from the build's `array.index` path.
- **Struct spot check:** 7 samples (part-00 doc 0 and 1, and samples from parts 01, 05, 10, 15 and 25) were compared with `struct.unpack_from('<nI')` against the raw prefix at the indexed `token_offset`. All matched exactly, with EOS directly before (except at offset 0) and after each paper.
- **Semantic decode:** I fetched `cl100k_base.tiktoken` into `/tmp` and decoded samples. They are coherent titled full-text papers, for example:
  - "First molecular identification of Echinococcus vogeli…"
  - "Social Support and Family Functioning in Chinese Families of Children with Autism…"
  - "Contribution to harmonic balance calculations… single-reed instruments"
  - "Aminoacyl-tRNA Synthetase Complexes in Evolution"

  The most frequent ids (279 ' the', 11 ',', 315 ' of', 13 '.', 323 ' and', 304 ' in') match cl100k.
- **Distribution:**
  - Per-sample entropy is 7.8–9.4 bits, the top-id share 3–4.4%, lag-1 equality at most 0.4%, and the zlib ratio 2.3–2.9x.
  - Byte 3 is always 0. Byte 2 is 1 for about 3% of values, so the upper 16-bit half is in use and the width is the published dtype, not a hollow widening.
  - No two samples share their first 64 tokens or a 100-token mid-paper window. The 101 shared 64-token endings are boilerplate conflict-of-interest and acknowledgment phrases.
- **Rights:** I read the pinned mix and peS2o cards from the local downloads and the OLMo README at the pinned commit; the quotes are given above. No credentials in any script.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate, and `--type text_encoding_stream` lists only the three 16-bit Gutenberg families.
  - The repository's `--url` mode crashes on a malformed corpus URL. A `/tmp` copy patched only to skip it finds only this staging recipe and the unrelated `allenai/objaverse` recipe.
  - Downstream `le-u32` has no token-id family.
- **Caveats recorded:**
  - The data is a bounded leading 10 MiB prefix of each part (about 0.5% of s2orc tokens), not a random sample.
  - The ids are categorical BPE codes. They are accepted as a pinned derived operational representation on the precedent of the accepted and downstream token-id families.
  - The tokenized files carry no per-file license; rights follow from the ODC-By collection card plus the official config and README that tie these exact files to it.
