# JAT BabyAI BossLevel: MiniGrid egocentric object-type grids (uint8)

The data are BabyAI-bot simulator rollouts packaged by JAT. For each step of an
episode, the recipe keeps the MiniGrid `OBJECT_TO_IDX` code of the 49 cells of the
agent's partially observable 7x7 egocentric view. Each episode is a BabyAI
**BossLevel** task (procedurally generated multi-room gridworld, compositional
language mission) solved by the scripted BabyAI bot. The episodes were generated and
packaged by the JAT (Jack of All Trades) project, Hugging Face
`jat-project/jat-dataset`, config `babyai-boss-level`.

- One sample = one episode (one parquet row) = `T steps x 49` uint8 values, step-major.
  Episodes are never concatenated.
- Scope: the first six of the 21 train shards (`train-00000..00005-of-00021`), taken
  whole, at commit `921defdd6f8ae5271f2d4925150c48dba0cb3199`. That is 27,144 episodes,
  2,292,889 steps and 112,351,561 bytes, from a 46.6 MB download. The full train split
  (95,000 episodes, about 392 MB at u8) is well under the cap. Six shards put the family
  a bit above the ~100 MB downstream selection budget without inflating it.
- No episode filtering. Step counts range from 1 to about 400, with a median of about
  66 (about 3.2k values). About 20% of episodes have fewer than 21 steps (under 1,000
  values). They are kept as natural records, because the protocol floor is on the
  median.

## Source layout and decode

`discrete_observations` is `optional list<optional list<optional int64>>` (max
definition level 5, max repetition level 2). Each step holds 148 values. JAT's
generator (`data/envs/babyai/create_babyai_dataset.py` in huggingface/jat) builds them as:

```
np.append(observation["direction"], observation["image"].flatten())
```

So position 0 is the agent direction (0-3), and positions `1 + 3j + c` hold the
MiniGrid `Grid.encode()` image `[x][y][c]` for cell `j = x*7 + y`, where channel
`c = 0` is the object, 1 the color and 2 the state. The dataset card says "size (147,)"
and puts the observation before the direction. The parquet data and the generator code
both show 148 values with the direction first. The build enforces the layout
explicitly:

- repetition levels: 0 starts an episode, 1 starts a step, 2 continues a step. Every
  step must hold exactly 148 values. Every definition level must be 5 (no null or empty
  episode, step or element).
- ranges: direction 0-3, object 0-10, color 0-5, state 0-2.
- MiniGrid invariants: unseen (0) and empty (1) cells always have color 0 and state 0,
  and walls (2) are always grey (color 5). On the probe test shard these hold for every
  cell. The cell at x=3, y=6 (the agent's own cell, j=27) is never unseen.

Only the object channel is emitted (positions 1, 4, ..., 145). The other per-step
fields are not emitted, not even as auxiliary series:

- direction: one value per step, uniform over 0-3.
- color: 77% one value. It is a per-object attribute and a different regime.
- state: about 99% zero.
- actions and rewards: per-step scalars, too thin to stand as series.

The parquet reader is `scripts/minipq.py`, pure stdlib. It was copied from the
accepted `hf_coilstellaration_coilset_field_error_curvature_f64` recipe and extended
with:

- a nested-schema leaf walker;
- an RLE/bit-packed hybrid decoder into one byte per value, with C-level lane slicing
  and `bytes.translate`, so there is no per-value Python loop;
- `read_u8_leaf_chunk`, which returns the repetition levels, definition levels and
  values of an INT32/INT64 leaf whose values lie in 0..255. It supports dictionary and
  PLAIN pages and data pages v1 and v2.

Self-tests run in both `build.sh` and `verify.sh`:

- `scripts/selftest_minipq.py` covers snappy and the flat pages (unchanged), checks bit
  unpacking for widths 0-8 against a big-int reference, and round-trips synthetic
  `list<list<int64>>` chunks. These chunks include nulls, empty lists, mid-record page
  splits, an unsorted dictionary, PLAIN and v2 pages, and both codecs, checked against a
  reference Dremel shredder.
- `scripts/selftest_jat.py` builds 148-value-step chunks and checks both extraction
  paths. It also checks that a 147-value step, a null step, a coloured empty cell and an
  out-of-range direction are rejected.

`build.sh` extracts the object grid through 49 strided lane copies per row group.
`verify.sh` checks the pinned shard checksums again and decodes the shards again. It
re-derives every episode with a separate per-step slice path and compares bytes, index
rows and sha256 values. It rejects:

- stale or missing files;
- codes outside 0..10;
- constant samples;
- a degenerate series, meaning fewer than 4 distinct codes or one code at 80% or more.

It also checks the manifest totals.

## Character of the material

On the probe test shard, the object shares are 1 empty 0.41, 0 unseen 0.36, 2 wall
0.18, 4 door 0.019, 5 key 0.010, 6 ball 0.009 and 7 box 0.009. The order-0 entropy is
about 1.8 bits per value. The stream compresses very well, about 10x with zlib and
about 19x with lzma, because consecutive steps of one episode see mostly the same view
and walls and occlusion form 7-cell column structures.

The 41% "empty" mode is intrinsic to the occupancy encoding of open rooms. It is not
fill, padding or no-data. "Unseen" is also a genuine observation symbol: occluded or
out-of-view cells. On the probe shard the most common value of a single episode never
reaches 80% (the maximum was 0.796), so the gate's fill warning should not trigger on
short episodes. The values are categorical codes rather than magnitudes. The precedents
are accepted categorical label maps such as land cover and panoptic segmentation.

## License

The dataset card states `license: apache-2.0` and says "This dataset is release under
the Apache 2.0 license." `download.sh` checks both statements again at the pinned
commit. The environment is BabyAI as implemented in Farama Minigrid (Apache-2.0), and
the bot comes from mila-iqia/babyai (BSD-3-Clause). Both are permissive code licenses
and do not conflict with the Apache-2.0 data release. The gridworlds are procedurally
generated, with no third-party content.

## Files

- `resources.tsv`: the six pinned shards, with name, size, SHA-256, rows and leaf value
  count.
- `download.sh`: fetches the dataset card and the shards (resumable curl) and validates
  each payload.
- `build.sh` / `verify.sh` / `scripts/jat_babyai.py`: decode, emit and re-check.
- Outputs:
  - samples: `$DATA_DIR/samples/<id>/babyai_bosslevel_object_idx_u8/train-0000N/ep_RRRRR.bin`
  - index: `$DATA_DIR/index/<id>/samples.jsonl`
  - stats: `$DATA_DIR/filtered/<id>/ingest_stats.json`
  - logs: `$DATA_DIR/logs/<id>/`
