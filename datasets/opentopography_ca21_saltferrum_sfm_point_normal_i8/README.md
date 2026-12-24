# opentopography_ca21_saltferrum_sfm_point_normal_i8

Native **signed 8-bit per-point surface-normal components** of two sibling
small-UAS structure-from-motion (SfM) dense point clouds of the southernmost
San Andreas Fault, processed and exported by **Agisoft Metashape**:

| campaign | DOI | OT collection | collected | tiles |
|---|---|---|---|---|
| CA21_Salt (Salt Creek) | 10.5069/G9TX3CK0 | OT.072022.32611.1 | 2021-11-21 .. 2021-12-28 | 58 |
| CA21_Ferrum (Ferrum) | 10.5069/G93F4MT2 | OT.062022.32611.1 | 2021-02-23 | 98 |

Both are CC0 1.0 (DataCite `rightsIdentifier = cc0-1.0`), published by
OpenTopography in 2022.

Metashape writes an estimated unit surface normal for every dense-cloud point
into 3 LAS extra bytes. The extra-bytes descriptor (LASF_Spec record 4) has
`data_type 22` (char[3], signed), name `normals`, description `unit normal
vectors` and scale 1/127. The triple's norm is about 126.3 codes on every tile
(median per tile 126.2-126.4, maximum 126.99).

Two primary series, one raw int8 array per tile each:

- `ca21_sfm_normal_z_i8`: record byte 28, the **vertical** component. It is
  ceiling-peaked: upward-facing ground piles up at codes 120-126, and 126 is
  the realized maximum. A one-sided negative tail reaches about -85 on scarps,
  gully walls, shrubs and overhangs. Per-tile H0 is 2.7-6.9 bits and the mode
  share 1-57 %.
- `ca21_sfm_normal_x_i8`: record byte 26, the **east** component. It is
  bell-shaped around 0, spans -126..126 on large tiles and has a per-tile H0
  of 5.7-7.9 bits. It is the one representative of the symmetric x/y pair.
  Normal **y** (byte 27) has the same regime (H0 within about 0.2 bits of x
  on every probed tile) and is **not** emitted, to avoid a sibling clone.

Nothing else is emitted. XYZ is already covered for this survey programme
by `opentopography_ca21_bunds_sfm_metashape_laz_x_i32`. RGB from the same
programme was rejected as redundant. Classification is 0 for every point, and
intensity is not a measurement in an SfM cloud.

## Source

- Bucket: anonymous MinIO `https://opentopography.s3.sdsc.edu/pc-bulk/`,
  prefixes `CA21_Salt/` and `CA21_Ferrum/`. The listings were taken on
  2026-12-24, one page each, not truncated:
  - Salt: 58 `.laz` files (19.08 GB), plus `.lax` and a TileIndex zip;
  - Ferrum: 98 `.laz` files (21.78 GB).

  `discover.sh` checks every `.laz` size with `HEAD`. Content-Length equals the
  listing size for all 156 keys. The card's "minimum 267,498 bytes" for Ferrum
  is `Ferrum_point_cloud-12-0.laz`; the probed `Ferrum_point_cloud-0-7.laz` is
  a different tile (2,725,609 bytes), so there is no real disagreement. ETags
  are all-zero placeholders, so there is no server-side digest.
- Header layout, identical on all 156 tiles (checked from 4 KiB header ranges
  by `scripts/resolve_sources.py` and again at download, build and verify):
  - LAS 1.2, system and generating software `Agisoft Metashape`;
  - PDRF 2 with the compression bit, 29-byte records (20 POINT10 + 6 RGB12 +
    3 extra bytes);
  - scale 0.001 m on all axes, offset_to_point_data 1254;
  - LASzip 2.4r1, compressor 2 (point-wise chunked), 50,000-point chunks,
    items POINT10 v2 + RGB12 v2 + BYTE v2 (size 3);
  - exactly **one** extra-bytes descriptor: type 22, name `normals`, scale
    1/127.

  Any deviation fails discovery, download, build and verify. Layouts are never
  silently mixed.
- License: download.sh fetches both DataCite records and requires the
  rightsList to be exactly `['cc0-1.0']`, with titles containing `sSAF` and
  `Salt Creek` / `Ferrum`.

## Selection and scope

Selection is content-blind and covers **all 156 tiles** of both campaigns
(`excluded.tsv` is empty). The rule is: the common layout and at least 1,000
points. Each sample is the tile's **chunk-aligned leading prefix**: the first
10 LASzip chunks (500,000 points) in stored Metashape point order. This is the
same natural-record pattern as
`opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32` and the satellite
stereo LPS recipe. Full tiles are 1.3-1,000+ MB and pure-Python decoding of
all 40 GB is impractical. The prefix is not resharded or reordered.

147 tiles give 500,000 points each. The other 9 are taken **whole**, with
24,249-371,570 points; there the last, short chunk is decoded exactly to the
header point count.

| | tiles | points per series | prefix bytes |
|---|---|---|---|
| CA21_Salt | 58 | 27,636,657 | 317,180,718 |
| CA21_Ferrum | 98 | 47,180,252 | 480,842,753 |
| total | 156 | 74,816,909 | 798,023,471 (+168,360 tail bytes) |

Primary output: 2 series × 156 samples, 74,816,909 bytes each, or 149,633,818
bytes in total.

## Homogeneity

- Both campaigns come from the same sSAF slip-distribution programme, with the
  same exporter, LAS layout, extra-bytes descriptor and quantization (scale
  1/127, norm about 126.3). Terrain is similar: desert washes and fault scarps
  near the Salton Sea.
- Ferrum tiles are flatter on average, so normal z is more peaked there
  (H0 about 2.7-3.5 bits). Salt Creek, especially Salt_Creek_2, is rougher
  (H0 4.8-6.9 bits). These are differences in content within one quantity and
  one encoding, not different regimes.
- Salt has two Metashape sub-projects, `Salt_Creek_1_*` and `Salt_Creek_2_*`,
  with the same layout. Both are kept.

## Strict v2 probe (author phase)

The author phase ran `tools/autocollect/zlsim.py gate` on a throwaway manifest
in `/tmp`. Its input was 6 tiles × 200,000 points (2 Salt_Creek_1,
1 Salt_Creek_2, 3 Ferrum), range-fetched (13 MB) and decoded with the same
code path. Verdict `OK`:

- **normal z**: nearest fdist 0.34 (alphaearth embedding i8), best_bf 2.11,
  production gap -3.5 %, no clone.
- **normal x**: nearest fdist 0.28 (smollm2 / llama q8 weights, d_bf 0.17,
  c_top3 0.17), best_bf 1.24, gap -0.24 %, no clone.
- No sibling clones and no fill warnings (z mode share 0.57 on the probe,
  below the 0.80 warning).

x was therefore kept. The build-phase gate on the full output is
authoritative.

## Strict v2 on the full output (build phase)

`tools/autocollect/strict_v2.py gate` on the realized 156 × 2 samples gave
verdict `OK`: no redundant series, no sibling clones, no fill warnings and no
interleave warnings.

- **normal z**: best_bf 2.10 (top op `zl.tokenize_numeric`), production gap
  -4.21 %, mode share 0.57. Nearest neighbours: alphaearth embedding i8 at
  fdist 0.23 (d_bf 0.42, c_top3 0.33) and MODIS FPAR u8 at fdist 0.28
  (c_top3 0.34). None is a clone.
- **normal x**: best_bf 1.21, gap -0.45 %, mode share 0.09. The nearest
  neighbour is smollm2-135M q8 MLP weights at fdist 0.149, just below the
  0.15 feature threshold. It still fails the compression criteria clearly
  (d_bf 0.152 against the 0.05 threshold, c_top3 0.155 against 0.10), so it is
  not a clone. Other near-noise int8 families (SHARAD echo i8, DeepSeek FP8
  codes) match it on d_bf and c_top3 (about 0.014-0.025) but are far apart in
  features (fdist 0.26). So x is the weaker, low-ratio, bell-shaped member of
  the pair: close to the existing near-noise int8 families on some axes,
  though never on all four at once.

## Conversion

`scripts/build_normals.py` (multiprocess, `JOBS` env):

1. Parse the header and VLRs from the prefix, require the layout and the
   pinned point count and descriptor scale.
2. Decode the chunk table from the tail. Its first `prefix_chunks` sizes must
   equal the pinned sizes, and the prefix must end exactly there.
3. Decode each chunk with `tools/laz/laszip.py` `decode_pointwise_chunk`
   (the repository decoder, which handles POINT10 v2, RGB12 v2 and BYTE v2).
   Each chunk must consume exactly its table byte length.
4. Field identity checks:
   - decoded X/Y/Z inside the header bounds;
   - the norm of (b26, b27, b28) with median in [125.5, 127.0] and ≥ 99 % of
     points in [124, 127.5]. All test tiles had 100 % in band. This shows
     bytes 26-28 are the normal triple, and z (byte 28) is the one that
     piles up at +126.
5. Copy byte 28 (z) and byte 26 (x) **unchanged** into `<tile>.bin` under each
   series directory. Index `min_value`/`max_value` are computed from the
   stored int8 values.
6. Degeneracy floor per sample: ≥ 16 distinct codes and no code > 95 %. The
   z mode legitimately exceeds 50 % on some flat Ferrum tiles, so Eaton's
   50 % rule is not used.

`scripts/verify_normals.py` is independent of `lazprefix.py` and the build:

1. Rebuild each tile as a **sparse** file (prefix plus tail at its true
   offset and the true file size).
2. Decode it through `laszip.read_header` / `read_chunk_table` /
   `iter_chunks`, re-parsing the descriptor from the raw VLR bytes.
3. Extract the triple with `struct '<26x3b'` and byte-compare every sample.
4. Repeat the norm and degeneracy checks, then check the index, stray files,
   floors, cap and manifest totals.

## Self-test (author phase)

The scripts were self-tested on 7 whole small tiles and 6 truncated 4-chunk
prefixes in `/tmp`:

- check_payload accepted the 7 whole tiles;
- build and verify passed on all 13;
- verify caught a one-byte corruption in a sample;
- build throughput is about 70k points/s per process.

## Caveats

- Normal x is noisy (xz ratio about 1.2-1.4) and its nearest neighbours are
  quantized LLM weights. It passed the probe gate, but the full-build gate
  decides whether it stays.
- The element order x, y, z inside `normals` follows the LAS extra-bytes
  array convention and Metashape's export. z is confirmed by its upward
  pile-up. x and y cannot be told apart from the data alone, and they share
  one regime.
