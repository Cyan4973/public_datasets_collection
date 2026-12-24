# WhisperSpeech Libri-Light EnCodec RVQ codebook indices int16 development

## Outcome

I accepted `hf_collabora_whisperspeech_librilight_encodec_rvq_codes_i16`. It comes from Collabora's CC0 WhisperSpeech release of Libri-Light acoustic tokens.

The family holds neural-audio-codec residual vector-quantizer indices: Meta EnCodec 24 kHz at 3 kbps, which uses 4 codebooks of 1,024 entries at 75 frames/s. These are categorical codec symbols published by the source and consumed directly by the WhisperSpeech semantic-to-acoustic model.

The local corpus has nothing like it:
- Audio is otherwise held as PCM (`librispeech_dev_clean_i16`, `internetarchive_librivox_hires_speech_f32`) or as classical-codec internals (FLAC residuals and coefficients, MP3 spectral lines, scalefactors and global gain, Vorbis floors).
- The only learned discrete codes are video tokenizers (`commaai_commavq_driving_video_vq_tokens_i16`, `hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16`).

The novelty is therefore labelled `new_quantity`.

## Source and rights

- Source: Hugging Face `collabora/whisperspeech-librilight`, revision `a50716b26a8b6acd110c462003ceb0ec0da4d7cc`, folder `librilight-atoks-txts/`.
- Shards: 623 `*-atoks-3kbps-*` token shards, split as large-6454: 16, large-wo6454: 534, medium: 65, small: 8. They are uncompressed POSIX tar despite the `.tar.gz` suffix, sorted by speaker, and 134-252 MB each.
- License: CC0 1.0. The dataset card front matter reads `license: cc0-1.0` (card SHA-256 `d10c8cca5e365039c2acc13116d294a87bd245bc7ad817f8a8b85c08d659e8df`, pinned and re-checked by `download.sh`). The HF API reports `cardData.license = cc0-1.0` and `gated = false`.
- Underlying audio: LibriVox public-domain recordings, as packaged by Libri-Light.
- Codec: the EnCodec code repository is MIT.

## Shape and conversion

Each natural record is one WhisperSpeech voice-activity chunk, `large/<speaker>/<book>/<chapter>_NNN.atoks.npy`. It is an NPY v1 array with descr `<i2`, C order and shape `(4, T)`, with T ≤ 2,250 frames (30 s at 75 Hz).

`download.sh`:
- fetches the leading 2 MiB of 100 pinned shards: entries `i*534//96` of the sorted large-wo6454 list, plus large-6454 shards 000000, 000004, 000008 and 000012;
- requires HTTP 206 with the pinned Content-Range total for each range;
- walks every range as valid `<i2` (4, T) members.

`build.sh`:
- walks the ustar/PAX headers and drops the member truncated by the end of each range;
- validates each NPY header, the 8·T body length and the 0..1023 value range, all fatally;
- writes row 0 (codebook 0) and row 1 (codebook 1) byte for byte as two little-endian int16 series, one sample per chunk and codebook.

Codebooks 2 and 3 are omitted as statistical siblings of codebook 1. Chunks under 1,000 frames, low-diversity chunks and duplicate chunks are excluded and counted.

## Accepted output

| | |
|---|---|
| Complete members walked | 14,237 |
| Excluded under 1,000 frames | 2,057 |
| Excluded low-diversity / duplicate | 0 / 0 |
| Kept chunks | 12,180 |
| Distinct speakers | 106 |
| Median frames | 1,831 (range 1,000-2,250; unfiltered median would be 1,734) |
| `encodec_cb0_i16` | 12,180 samples, 21,598,399 values, 43,196,798 bytes, range 1..1023 |
| `encodec_cb1_i16` | 12,180 samples, 21,598,399 values, 43,196,798 bytes, range 0..1023 |
| Primary total | 24,360 samples, 43,196,798 values, 86,393,596 bytes |
| Download | 209,740,943 bytes |

Strict v2 verdict is OK:
- `encodec_cb0_i16`: nearest is `tr_train:wine_small_frac` (fdist 0.336), best ratio 2.12x, production gap -1.34%.
- `encodec_cb1_i16`: nearest is `igsr_1kg_nygc30x_vcf_genotype_pl_u16:pl_homalt_u16` (fdist 0.230, d_bf 0.159, c_top3 0.172), best ratio 1.78x, production gap -6.65%.
- No redundant series, no sibling clones, and no fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it and it passed, reproducing all counts and the manifest totals.
- **Build is local:** `build.sh` reads only the local ranges, after checking `ranges.sha256`.
- **Shard pins:** I re-fetched the HF tree API at the pinned revision. Its subset counts are 534/16/65/8, and all 100 `shards.tsv` rows (number, size, LFS oid) match the tree and the stated `i*534//96` rule.
- **Independent decode:** I decoded one range with `tarfile` and `struct`. The NPY header is genuine, and 70 emitted rows are byte-identical to rows 0 and 1. Rows 2 and 3 have about 500 distinct codes and 4-5% repeats, which justifies omitting them.
- **Distributions:**
  - cb0: 759 distinct codes; Zipf-skewed (silence code 62 and code 408 at about 5-6% each); 21.6% frame repeats; per-sample mode share median 8.6%, max 30%.
  - cb1: 981 distinct codes, 12% repeats.
- **Natural records:** adjacent chunks barely overlap (12-gram median 0.5%, max 4.9%), so they are independent records, not overlapping windows. The longest constant runs (median 22, max 218 frames) are silences. There are no constant or duplicate samples.
- **Rights:** I read the CC0 card myself and confirmed gated=False and private=False through the API. No credentials appear in any script. The only personal metadata is public numeric LibriVox reader IDs, kept as index metadata.
- **Novelty:**
  - `novelty.py --url` crashes on an unrelated bracketed URL in another manifest, so I grepped the source host by hand: no recipe uses it.
  - Term search found no recipe, registry, ledger or downstream match for whisperspeech, encodec, atoks or rvq.
  - `--type` and `--instrument` searches found 0 matches.
  - The vocabulary has no audio-codec-token type.
- **Sibling HuBERT candidate:** it uses the same LibriVox audio but a different publisher, tokenizer (k-means over HuBERT layer-9 features, 500 classes, 50 Hz) and segmentation.
