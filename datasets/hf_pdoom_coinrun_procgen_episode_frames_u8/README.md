# p(doom) CoinRun Procgen Random-Agent Episode Frames (uint8)

Rendered 64x64 RGB observation frames of the OpenAI Procgen **CoinRun** 2-D
platformer. They come from the CC0 p(doom) CoinRun dataset, which was released
with the Jasmine world-model codebase. Each sample is one published ArrayRecord
record: one random-agent episode chunk of up to 160 frames, emitted as a raw
`uint8` tensor `[T, 64, 64, 3]` (interleaved RGB, as stored).

- Source: <https://huggingface.co/datasets/p-doom/coinrun-dataset>, revision
  `aaf8f4c8a77c6059ace243a1e4838ece7eb4fdd1`
- Scope: the two shards `test/data_0000.array_record` and
  `test/data_0001.array_record`, in full: 100 + 100 records. The publisher's
  `metadata.json` gives mean sequence lengths of 143.54 and 144.58, i.e. 28,812
  frames and 354,041,856 bytes.
- Download: about 21.6 MB (two shards of about 10 MB each, plus metadata, the
  dataset card and the asset-license file). The decoded output is about 16.4x
  larger because the frames compress very well: flat sprite colours, repeated
  tiles and scrolling backgrounds. Spot check after the build: `zstd -19` takes
  two 160-frame samples (1,966,080 bytes each) down to 43,644 and 39,838 bytes,
  about 45-49x.

## Why this material

Game-engine renders are a modality the corpus does not have yet. The nearest
families are natural video (`blender_open_movies_yuv420_u8`, decoded YUV of
animated films) and photographic or medical RGB images. CoinRun frames are
palette-like sprite composites over parallax backgrounds. Consecutive frames
are often exact repeats or exact scrolls, because the random agent often
stands still or pushes against a wall. The build counted 1,647 identical
adjacent frame pairs out of 28,612 (about 5.8%). Those statistics differ from
camera or film imagery.

## Homogeneity

The family covers one environment (CoinRun), one renderer and resolution
(64x64x3 `uint8`), one policy (uniform random agent) and one split (`test`).
The `val`/`train` splits and the other 15 Procgen games are deliberately left
out. Records are the publisher's episode chunks: full 160-frame chunks plus
shorter chunks. Realized sequence-length distribution over all 200 records
(`build_stats.json`): T = 160 for 169 records, T = 40 for 21, and one record
each at 36, 43, 57, 59, 91, 106, 121, 125, 137 and 157 (min 36, mean 144.06,
median 160). There are no exact-duplicate records and no constant frames.

## Decode path (pure stdlib + `zstd` CLI)

`scripts/coinrun_ar.py`:

1. **Riegeli blocks**: a 24-byte block header `<QQQ hash, previous_chunk,
   next_chunk>` sits at every 65,536-byte boundary, including inside chunks
   that span blocks. The reader skips these headers. For every header inside a
   chunk, it checks that `previous_chunk == boundary - chunk_begin` and
   `next_chunk == chunk_end - boundary`.
2. **Chunks**: each chunk has a 40-byte header `<QQQQQ header_hash, data_size,
   data_hash, type | num_records<<8, decoded_data_size>`. The file is laid out
   as: signature `s`, then 100 data chunks (`r`, one record each, compression
   byte `z`), then the footer `r` chunk (101 protobuf records), then padding
   `p`, then the postscript `r` chunk at the start of the last block (3 copies
   of `{footer_offset, magic}`), then one trailing padding chunk (`p`, zero
   records, all-zero data; 65,382 data bytes in both shards) that fills the
   final block. Anything after the postscript other than well-formed all-zero
   padding is fatal.
3. **Simple chunk**: compression byte, varint `sizes_size`, sizes block,
   values block. Each zstd block is prefixed by its varint decompressed size
   and decompressed with `zstd -d`. Record sizes must sum to
   `decoded_data_size`.
4. **Record**: a pickle of `{raw_video: bytes, sequence_length: int, actions:
   numpy int32[T]}`. The pickle is **never unpickled**: the script walks it
   with `pickletools.genops`. It takes the `BINBYTES` after the key
   `raw_video` and the `BININT*` after `sequence_length`, and checks that the
   actions buffer is `4*T` bytes. `raw_video` must be a multiple of 12,288
   bytes and at least `T*12288` bytes. It is trimmed to `T*12288` if longer;
   in the probes it was always exactly `T*12288`.
5. The script writes the frames unchanged to
   `samples/<id>/coinrun_episode_frames_u8/test_data_000N_recRRR.bin`.

The HighwayHash chunk hashes are not recomputed. Integrity instead rests on
the pinned SHA-256 of each shard, the block-pointer checks, and the footer and
postscript cross-checks.

`build.sh` first runs a self-test on a synthetic ArrayRecord file. The
synthetic file has chunks that span blocks, a footer, padding and a
postscript, plus the trailing padding chunk. The self-test also runs seven
negative cases: a corrupt block pointer, a non-zstd compression byte, a bad
`raw_video` length, a bad `actions` length, a truncated file, non-zero
trailing padding, and a wrong footer offset (asserted to fail on the footer
check itself). Build then walks
the chunks sequentially and requires the walk to agree with the footer index.
`verify.sh` re-derives every sample by a different path: postscript, then
footer, then random-access chunk offsets. It compares the bytes and SHA-256 of
every sample, the index fields, and the record counts and mean lengths in
`metadata.json`. It also checks the manifest totals. It rejects constant or
near-constant samples, and reports exact-duplicate records.

The `actions` array is not emitted. It is a small count of discrete action
IDs and is not part of the compression target.

## License and attribution

- Dataset: **CC0 1.0**. The dataset card at the pinned revision says
  `license: cc0-1.0` and `**License:** [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)`.
  Please cite: Mahajan, Nguyen, Srambical, Bauer, *Jasmine: A simple,
  performant and scalable JAX-based world modeling codebase*, p(doom) blog,
  2025, <https://pdoom.org/jasmine.html>.
- Environment: Cobbe et al., *Leveraging Procedural Generation to Benchmark
  Reinforcement Learning*, ICML 2020. The Procgen code is MIT-licensed.
- Rendered game art: the frames show Procgen assets. The list below comes from
  `ASSET_LICENSES.md` at openai/procgen commit `37b521db`, a copy of which is
  kept in the downloads directory. CoinRun uses Kenney sprites (player
  aliens, enemies, tiles, coins) and the `platform_backgrounds` group. That
  group includes, for example, `parallax_forest` (ansimuz, CC-BY 4.0) and
  CraftPix, Alucard and other background sets (CC0, CC-BY 3.0 or OGA-BY 3.0).
  All of these licenses are permissive. The attribution-licensed ones require
  credit, given here:
  - Many Game Asset Packs: kenney, CC0, <https://www.kenney.nl/assets>
  - Frog Asset: GameArtGuppy.com, CC-BY 4.0
  - Food Icons: thekingphoenix, CC0
  - Space Background, Sci-Fi Background: ansimuz, CC0
  - Mountain Background, Forest Background: ansimuz, CC-BY 4.0
  - Background: rubberduck, CC0; Space Backgrounds: Rawdanitsu, CC0; Snow
    Background: ramses2099, CC0
  - Top-Down Backgrounds: davis123, CC-BY 3.0
  - Water Backgrounds: rh0 (CC0), Alucard (CC-BY 3.0), SugarMoonWitch
    (CC-BY 3.0), lzubiaur (CC0)
  - 2D Background Set: Alucard, CC-BY 3.0
  - Parallax 2D Backgrounds, Fantasy Cartoon Game Backgrounds, Beach
    Backgrounds: CraftPix.net 2D Game Assets, OGA-BY 3.0
  - Battle Backgrounds: Nidhoggn, CC0; Sunrise Background: tgfcoder, CC0

## Files

- `download.sh`: curl-only, resumable (`-C -`, stall-based limits). It checks
  the size and SHA-256 of every resource, the Riegeli signature, the first
  data chunk, the `metadata.json` identity, and the license text.
- `build.sh`: runs the self-test, then decodes the shards. It writes
  `samples/`, `index/<id>/samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `verify.sh`: independent re-derivation and checks.
- Logs: `$DATA_DIR/logs/hf_pdoom_coinrun_procgen_episode_frames_u8/`.
