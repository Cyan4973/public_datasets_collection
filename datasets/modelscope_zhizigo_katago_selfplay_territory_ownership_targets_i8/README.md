# KataGo Go self-play value targets (ZhiziGo, ModelScope), int8

**Int8 spatial value targets** that the KataGo self-play engine writes into its
training data files, from the ZhiziGo (zhizigo.com) self-play
data published on ModelScope as `sigmoid/KataGo_ZhiziGo_selfplay`.

Each KataGo `tdata/<16-hex>.npz` training file holds the array
`valueTargetsNCHW`: npy `'|i1'`, C order, shape `(N, 5, 19, 19)`, one row per
self-play position (1,111 to 5,000 rows per file here). The channels are
documented in KataGo `cpp/dataio/trainingwrite.h` and written in
`trainingwrite.cpp`:

| ch | meaning | emitted |
|----|---------|---------|
| C0 | final ownership in {-1,0,1} | no: same pattern as C4 without its scale or rules detail |
| C1 | ownership minus naive area (seki) | no: almost always 0 |
| C2 | board 8 turns later: +1 own stone, -1 opponent stone, 0 empty | **yes** |
| C3 | board 32 turns later | no: sibling of C2 at another horizon |
| C4 | final area/territory, `clampToRadius120(scoring*120)` with stochastic rounding, [-120,120] | **yes** |

All values are from the perspective of the player to move, so signs flip between
consecutive rows of a game.

## Board sizes and the padded 19x19 plane

The values sit on KataGo's fixed 19x19 data plane, but the games are not all
19x19. `selfplay_zhizi.cfg` (pinned, 3,441 bytes) draws each game's board size:

```
bSizes = 7,9,11,13,15,17,19,  8,10,12,14,16,18
bSizeRelProbs = 1,4,3,10,13,17,200, 1,2,4,8,15,20     (19x19: weight 200 of 298)
allowRectangleProb = 0.10
```

A w x h board occupies the top-left w x h cells of the plane, and KataGo writes
0 in every other cell. The on-board plane is channel 0 of the npz member
`binaryInputNCHWPacked` (npy `'|u1'`, shape `(N, 22, 46)`, bits packed
MSB-first). Build and verify both decode it, require each row's board to be a
top-left rectangle with 7 <= w,h <= 19, and fail if any off-board cell is
non-zero in either series. The measured mix over the 240,435 rows:

| board | rows | share |
|---|---|---|
| 19x19 | 165,991 | 69.0% |
| smaller square (7-18) | 62,030 | 25.8% |
| rectangular | 12,414 | 5.2% |

The 19x19 share varies from 0.116 to 1.000 per file. Off-board padding is
7,718,711 of 86,797,035 values per series (8.89%). Each index row records
`rows_19x19`, `rows_smaller_square`, `rows_rectangular` and
`offboard_value_count` for its sample.

## Series

| series | channel | values | samples | bytes |
|---|---|---|---|---|
| `katago_final_area_territory_target_i8` | C4 | -120..120 (mostly +-120 and 0; 15-63 distinct levels per file) | 56 | 86,797,035 |
| `katago_future_board_stones_plus8_i8` | C2 | {-1,0,1} | 56 | 86,797,035 |

One sample is one npz file. Each series holds that file's `N x 361` int8 values
of the padded 19x19 plane, row-major (row, y, x) in stored row order, for all
board sizes. Primary total: 112 files,
173,594,070 bytes, 240,435 positions.

## Scope

- Source: 14 `zzb28c512n*` tars, one per private ZhiziGo `b28c512nbt` net
  (the README gives official Elo 14000-14100). The `b40c768nbt` tar is a
  different net family and is deliberately **not** used.
- For each tar, the first 4 regular-file members in tar order. That is 56 npz
  files: 58.3 MB downloaded out of about 75 GB of zzb28c512n tars.
- The `zzb28c512n_fd14` npz files also contain a `qValueTargetsNCMove` member,
  written by a newer KataGo version. `valueTargetsNCHW` has the same format
  there and is decoded the same way.

## Missing values

A 0 has three meanings:

1. a neutral (dame/seki) point in C4, or an empty point in C2;
2. a row with no target: when the row's globalTargetsNC weight is 0 (C34 for
   C4, C33 for C2; the all-zero rows match zero weights C27/C33/C34 exactly,
   e.g. no-result games), KataGo writes an all-zero map for that channel. This
   happens for 11-17% of rows;
3. an off-board padding cell of a board smaller than 19x19 (8.89% of values).
   verify.sh enforces this one: every off-board cell must be 0.

Nothing is filtered or imputed, and rows stay in stored order. build.sh and
verify.sh both reject a sample if its zero fraction reaches 0.80. Observed
zero fractions are 0.13-0.42 for C4 and 0.64-0.75 for C2, padding included.

## Acquisition

ModelScope's file API returns a 302 to a signed, expiring
`cdn-lfs-cn-1.modelscope.cn` URL, which honours Range. `download.sh`:

1. fetches LICENSE and README.md and checks their sha256 and the MIT text,
   then fetches `selfplay_zhizi.cfg` and checks its sha256 and `bSizes` line;
2. checks that every pinned tar is still in the API tree with the same Size
   and LFS Sha256;
3. resolves each tar's signed URL at run time, and again on retry. CDN URLs
   are never pinned;
4. range-fetches each member's 512-byte ustar header plus its data, then
   checks the header checksum, name, type and size, the npz sha256, and the
   decoded `valueTargetsNCHW` layout, row count and value domains, and the
   on-board plane (top-left board, zero off-board cells), before keeping the
   bare npz.

`scripts/members.tsv` pins the tar, header and data offsets, size, sha256 and
row count of each member. `discover.sh` documents the ustar header walk that
found the offsets. It is not part of the pipeline.

## Decoding

`scripts/katago_vt.py` (stdlib only) uses `zipfile` to read the
`valueTargetsNCHW` member, whose name has no `.npy` suffix. It validates the
npy header and takes `body[r*1805 + c*361 : +361]` for each row. It matches
each row's packed on-board bytes against the 169 legal top-left rectangles.
Its selftest covers a synthetic npz with mixed board sizes and rejects bad
planes and non-zero padding. `scripts/verify_vt.py` is independent: it walks
the zip central directory by hand, inflates with raw zlib, parses the npy
header with a strict regex and gathers by point index. It reads the on-board
plane as a big-endian integer and derives w and h from it. It byte-compares
every sample against this re-derivation and checks the index (board-mix and
off-board fields included), the expected board-mix and off-board totals, the
manifest totals, value domains, zero off-board cells, the zero-fraction
ceiling, duplicate payloads and the floors.

## License

MIT. The dataset repository's `LICENSE` reads "MIT License / Copyright (c)
2026 hzyhhzy & zhizigo.com / Permission is hereby granted, free of charge, to
any person obtaining a copy of this software and associated documentation
files (the "Software") ...". The README front matter says
`license: MIT License`, and the ModelScope dataset API License field is
`MIT License`. The repository root holds LICENSE, README.md,
`selfplay_zhizi.cfg` (the self-play configuration), `.gitattributes` (Git-LFS
rules) and `data/` (the tars). There is no program code, so the "Software"
wording is read as covering the data files. That wording is the weak point of
the license evidence. Keep the notice.

## Caveats

- The material is low-cardinality and mode-dominated. C4 is mostly +-120,
  with 13-42% zeros per file; C2 is ternary and mostly empty. Consecutive rows of one
  game share nearly the same C4 map, up to a sign flip. This is the natural
  structure of the source.
- Board sizes are mixed, so about 31% of rows carry structural zero padding on
  the 19x19 plane (see above). That is how KataGo stores them; the rows are
  kept, not cropped.
- Breadth keys suggested for the registry: measurement_type
  `go_selfplay_board_territory_target_map`, instrument_line
  `KataGo self-play engine (ZhiziGo private b28c512nbt nets)`,
  archive_collection `modelscope:sigmoid/KataGo_ZhiziGo_selfplay`.
