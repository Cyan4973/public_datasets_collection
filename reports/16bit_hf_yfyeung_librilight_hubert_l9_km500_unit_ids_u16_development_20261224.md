# Libri-Light HuBERT L9 km500 speech-unit uint16 development

## Outcome

`hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16` is accepted. It is the corpus's first stream of self-supervised discrete speech units. Each value is the k-means (k=500) cluster index of one 20 ms layer-9 feature frame of fairseq HuBERT-Base LS960 (iter2), the standard GSLM / "textless NLP" speech token.

The related accepted material is a different quantity. Local LibriVox recipes (`internetarchive_librivox_hires_speech_f32`, `internetarchive_librivox_mp3_granule_global_gain_u8`) and `librispeech_dev_clean_i16` hold PCM audio or codec internals. The text tokenizer families (`tokens_bert_gutenberg`, `tokens_t5_gutenberg`, `olmo_pes2o_dolma2_token_ids_u32`, downstream `tokens_bert/gpt2/t5`) and the video VQ families (`commaai_commavq_driving_video_vq_tokens_i16`, `hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16`) are discrete token streams of other kinds. Novelty kind: `new_quantity`.

## Source and rights

- **Source:** Hugging Face dataset `yfyeung/librilight-hubert-base-ls960-iter2-l9-km500`, revision `d5654d018cdceb4b515ee096ce394217a4a769eb`. It has 27 entries, 8.03 GB, and is not gated.
- **Dataset card:** 205 B, SHA-256 `391b6d503cafe1057f807bf69c861902cf16657f22b6d6e770904965d9fa2d15`.
  - Front matter: `license: apache-2.0`.
  - Model reference: `hubert_base_ls960.pt`.
  - Quantizer reference: `hubert_base_ls960_L9_km500.bin`.
- **HF API:** `cardData.license = apache-2.0`, `gated = false`.
- **Upstream components:**
  - The audio is Libri-Light, which is public-domain LibriVox recordings.
  - The model and quantizer are MIT fairseq artifacts. They are cited, not downloaded.
  - None of these conflict with the Apache-2.0 declaration.
- **Caveat:** the license is self-declared by an individual uploader (a k2/icefall contributor).
- **Pinning:** each of the 23 source objects is pinned by LFS size and SHA-256 through the pinned-revision tree API. Each downloaded range is pinned by its 64 KiB-prefix SHA-256 and its whole-range SHA-256 (`scripts/ranges.tsv`).

## Shape and conversion

- **Source records:** the repository publishes lhotse CutSet manifests. Each JSON line is one `MonoCut` covering a whole Libri-Light recording, usually one audiobook chapter and sometimes a short poem. Its `custom.kmeans` field holds the recording's unit IDs as space-separated decimal integers.
- **Download:** `download.sh` range-GETs bytes 0–3,145,727 of each of the 23 shards (small, medium ×2, large ×20), 72,351,744 B in total.
- **Inflate:** `build.sh` inflates each truncated gzip stream and keeps only newline-terminated lines.
- **Schema checks (fatal on failure):** 16 kHz, cut start 0, duration equal to the recording duration, exactly one supervision.
- **Decode:** `int()` on every token, with any value of 500 or more fatal. Values are written as little-endian uint16 in time order, one file per cut, with no remapping. uint16 is the smallest native width for 500 codes.
- **Exclusion rules:** a cut is excluded if its unit count differs from `(num_samples−400)//320+1` (the HuBERT frame count) or from 50×duration by more than 2, if it has fewer than 100 distinct units, or if its cut id repeats. Nothing was excluded.
- **Shard ordering:** shards are sorted by speaker id, so each leading range covers a few to a few dozen readers.

## Accepted output

- Series: `hubert_l9_km500_unit_ids_u16` (uint, 16-bit, little-endian, primary)
- Complete source lines: 2,585. Kept: 2,585. Excluded: 0.
- Split mix: small 91, medium 244, large 2,250
- Coverage: 148 LibriVox readers, 628 books, 511.76 h of speech
- Primary values: 92,115,449
- Primary bytes: 184,230,898
- Values per sample: minimum 1,274, median 28,461, maximum 221,770
- Distinct units per sample: 272–493 (median 473)
- Repeat-previous fraction: 0.321–0.665 (median 0.428)
- Largest per-speaker value share: 4.8%
- Index SHA-256: `e81f9593db8f4ef0c4b5a7d6213f1d12ef305708100b605db875afe4b612e4d8`
- Aggregate payload SHA-256 (index order): `e121c47e4f59a8b7ed8ff7fe1024464d743bedab81edeae65d429d59d64bc7b8`
- Strict v2: OK
  - Nearest family: `nasa_pds_juno_mwr_perijove_receiver_counts_u16`, fdist 0.288, d_bf 0.127, c_top3 0.136
  - best_bf 3.26, top op `zl.sparse_num`, gap -3.84%
  - No redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself (exit 0): 2,585 samples, 184,230,898 bytes, median 28,461, 148 speakers. It uses a separate decode path (`gzip.GzipFile.read1`, a regex, `struct`) and also checks the whole-range SHA-256. The builder thought it did not.
- **Current download.sh:** I ran it with `DATA_DIR` set to a `/tmp` copy of the downloads. The card and ranges were cache hits; the live tree-API check passed (23 pinned paths, matching size and oid), and all 23 whole-range hashes matched.
- **Scratch rebuild:** I rebuilt and re-verified in scratch. The index is byte-identical to the driver's build.
- **Local-only build:** `build.sh` reads only `$DL`. No credentials appear in any script.
- **Bytes:** my own `zlib` decode of `medium_00000001` line 5 (`medium/28/second_april_klh_0904…/second_april_20_millay_64kb`, 4,817 units) matched `0005.bin` exactly.
  - Random samples show silence units (469/368/63/470) at recording starts, Zipf-light code use, and mean runs of 1.5–2.3.
  - Per-split entropy is 8.68–8.70 bits, with distribution cosine 0.90–0.95 between splits, so the splits are homogeneous.
  - No duplicate payloads and no chapter repeated across splits.
- **License:** I read the card bytes and confirmed SHA-256 and front matter. The live HF API confirms apache-2.0, not gated.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed (bracketed) URL in another recipe. This is a tool bug and does not affect this candidate. I matched the URL by grep instead: no other recipe, registry row or ledger row uses this repository.
  - Terms-only, `--type` and `--instrument` searches found 0 same-type or same-instrument families.
  - Downstream le-u16 holds only text tokenizer IDs.
  - The staging sibling `hf_collabora_whisperspeech_librilight_encodec_rvq_codes_i16` (EnCodec RVQ, 1,024-entry codebooks, 75 Hz) uses the same audio source with a different model and quantity. If it reaches judging, Strict v2 should be checked against this family.
- **Representation:** categorical published model tokens, declared `derived_operational_numeric`. This is consistent with the accepted commaVQ, Cosmos, OLMo token-ID and MoE expert-ID families. The stream is the whole content signal of each recording, not proxy metadata.
