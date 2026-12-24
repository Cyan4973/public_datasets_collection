# WhisperSpeech Libri-Light EnCodec RVQ codebook indices (int16)

Source: [collabora/whisperspeech-librilight](https://huggingface.co/datasets/collabora/whisperspeech-librilight)
on Hugging Face, pinned to revision `a50716b26a8b6acd110c462003ceb0ec0da4d7cc`.
License: CC0 1.0 (dataset card front matter `license: cc0-1.0`, HF API
`cardData.license = cc0-1.0`, not gated). The underlying audio is LibriVox
public-domain read speech, as packaged by Libri-Light.

## What the numbers are

Collabora built the WhisperSpeech TTS training set by cutting Libri-Light
LibriVox chapters into voice-activity chunks of up to 30 s and encoding each
chunk with Meta's EnCodec 24 kHz neural codec at 3 kbps. At that bandwidth
EnCodec uses 4 residual vector quantizers of 1,024 entries at 75 frames/s
(4 x 10 bits x 75 Hz = 3 kbps). The upstream script
(`whisperspeech/prepare_s2a_atoks.py` in github.com/collabora/WhisperSpeech)
calls `EncodecModel.encodec_model_24khz()`, `set_target_bandwidth(3)`, casts
the codes to `np.int16` and trims each chunk to `(30 - rpad_s) * 75` frames.
Each chunk is published as `<split>/<speaker>/<book>/<chapter>_NNN.atoks.npy`,
an NPY array with descr `<i2`, C order, shape `(4, T)`, inside WebDataset tar
shards `librilight-atoks-txts/librilight-<subset>-atoks-3kbps-NNNNNN.tar.gz`
(uncompressed POSIX tar despite the suffix, sorted by speaker).

Two primary series, one homogeneous RVQ level each, never interleaved:

| series | content | probe statistics (15 chunks) |
|---|---|---|
| `encodec_cb0_i16` | row 0: coarse codebook index per frame | 425 distinct codes, about 21% frame repeats, zlib 1.89x |
| `encodec_cb1_i16` | row 1: first residual codebook index per frame | 785 distinct codes, about 12% repeats, zlib 1.59x |

Codebooks 2 and 3 are left out: their statistics (zlib 1.55x / 1.53x) are
close to codebook 1, so they would be sibling clones of it. Codebook 0 is the
anchor series. The build-phase Strict v2 check (`tools/autocollect/strict_v2.py
gate`) reported no sibling clone between codebooks 0 and 1 and no redundancy
against any reference family, so both are kept. Nearest neighbours by feature
distance: cb0 to `wine_small_frac` (fdist 0.34, not a clone), cb1 to
`igsr_1kg_nygc30x_vcf_genotype_pl_u16:pl_homalt_u16` (fdist 0.23, d_bf 0.16, not
a clone). The best brute-force ratios are 2.12x for cb0 (production gap -1.3%)
and 1.78x for cb1 (production gap -6.7%). `commaai_commavq_driving_video_vq_tokens_i16`
is not among the nearest neighbours.

Both series are `derived_operational_numeric`: they are the pinned output of a
published neural codec, stored by the source as int16 arrays, emitted
byte-for-byte with no local remap or width change. The values are categorical
codebook indices, not magnitudes.

## Relation to other families

- The HuBERT-units candidate `hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16`
  draws on the same LibriVox / Libri-Light audio, but it is a different
  publisher and a different process: k-means cluster IDs (500 classes) of
  self-supervised HuBERT layer-9 features at 50 Hz ("semantic" units). This
  recipe holds EnCodec residual-VQ acoustic codes (1,024 entries per level,
  75 Hz, on WhisperSpeech's own VAD chunking) from a codec trained to
  reconstruct the waveform. The tokenizer, frame rate, alphabet and
  segmentation all differ.
- Existing audio families in the corpus hold PCM samples (`librispeech_dev_clean_i16`,
  `internetarchive_librivox_hires_speech_f32`) or classical-codec internals (FLAC
  residuals, MP3 spectral lines and global gain, Vorbis floors). None of them
  holds neural-codec RVQ indices.
- The nearest learned discrete codes are the video tokenizers
  `commaai_commavq_driving_video_vq_tokens_i16` (spatial 8x16 grids of 10-bit
  VQ codes per frame) and `hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16`.

## Scope and selection

- Shards: 100 pinned shards in `scripts/shards.tsv`. 96 are evenly spaced over
  the 534 `large-wo6454` shards (entry `i*534//96` of the list sorted by
  number) and 4 are taken from the 16 `large-6454` shards (000000, 000004,
  000008, 000012). `large-6454` is a single very prolific reader (LibriVox
  speaker 6454), so it gets only 4 shards. Because shards are speaker-sorted,
  taking a short prefix of many shards yields many speakers. Depth within one
  speaker matters less.
- Per shard, only the leading 2 MiB (2,097,152 bytes) is fetched with an HTTP
  range request, about 125-140 complete chunks covering 1-4 speakers. The
  download totals 209,715,200 bytes plus the 2.5 KB card.
- Within a range, every complete `.atoks.npy` member is taken in tar order.
  The member cut by the range end is dropped. Long member names come from the
  PAX extended header's `path=` record, not the 100-byte ustar name.
- Validation (fatal): NPY descr `<i2`, fortran_order False, shape `(4, T)` with
  `T <= 2250`, body of exactly `8*T` bytes, all values in 0..1023.
- Exclusions (counted in `filtered/<id>/ingest_stats.json`): chunks with
  `T < 1000` frames (VAD tails, about 5-20% per shard; these are excluded, not
  emitted), chunks where row 0 or row 1 has fewer than 32 distinct codes, and
  exact duplicate chunk bodies.
- One sample per kept chunk and codebook: `T` little-endian int16 values
  (1000 <= T <= 2250). Realized: 14,237 complete members, of which 2,057
  were under 1,000 frames and none were low-diversity or duplicates. That leaves
  12,180 kept chunks from 106 distinct speakers, with median T 1,831. Each series
  has 12,180 samples, 21,598,399 values and 43,196,798 bytes, so the primary
  total is 86,393,596 bytes.

## Scripts

- `download.sh`: runs the parser self-test, fetches the card (SHA-256 pinned,
  license line checked), then fetches each 2 MiB range with curl. Each range
  must be HTTP 206 with `Content-Range: bytes 0-2097151/<pinned shard size>`,
  start with a ustar header (magic and checksum checked), and walk as valid
  `<i2` (4, T) members with in-range values and the right speaker subset.
  `ranges.sha256` is written for the build and verify steps.
- `build.sh` → `scripts/atoks.py build`: hand-written ustar/PAX walker and NPY
  parser. Writes the samples, `index/<id>/samples.jsonl` (with source member,
  speaker, frames, min/max/distinct from the stored int16, SHA-256) and the
  ingest statistics.
- `verify.sh` → `scripts/verify_atoks.py`: independent re-derivation with the
  stdlib `tarfile` module, a strict regex NPY header match and `struct`. It
  compares every sample byte and index field, and checks for stray files,
  constant or duplicate samples, the global range across the codebook, samples
  of at least 1,000 values, at least 80 speakers, both series covering the
  same chunks, and the manifest `sample_count` / `total_size_bytes`.

## Caveats

- A leading range cannot be checked against the full-shard LFS SHA-256 (it is
  recorded in `shards.tsv` for provenance only). Identity rests on the pinned
  revision and path, the Content-Range total size, and the structural checks.
- The VAD chunking is WhisperSpeech's own segmentation. The natural record here
  is that published chunk.
