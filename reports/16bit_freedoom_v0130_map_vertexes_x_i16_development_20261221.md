# Freedoom v0.13.0 map VERTEXES X coordinates int16 development

## Outcome

`freedoom_v0130_map_vertexes_x_i16` is accepted. It holds the native signed 16-bit X coordinates, in Doom map units, of the binary `VERTEXES` lump of every level in the three Freedoom v0.13.0 IWADs, one sample per level, minus three precautionary provenance exclusions.

There is one homogeneous primary series, `vertex_x_i16`. Y is the symmetric sibling axis and is not emitted.

This is a new quantity from a release the corpus already uses. The accepted `freedoom_v0130_wad_palette_index_textures_u8` reads the same `freedoom-0.13.0.zip`, but only the graphics lumps of `freedoom2.wad`. This recipe reads only level geometry, which traces to the separate `levels/*.wad` source files. No byte is shared.

No hand-authored game-level vector geometry exists locally or downstream. Strict v2 measured the recipe as OK: the nearest family is `tls_co2_reference_harm_lowgain_i16` at fdist 0.345, d_bf 0.115, gap -1.88%.

## Source and rights

- Tag v0.13.0 = commit `cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae`, published 2024-01-30.
- `freedoom-0.13.0.zip`: 24,143,781 bytes, sha256 `3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59`.
  - `freedoom1.wad`: 28,795,076 bytes, CRC-32 `0x5b55e156`, sha256 `7323bcc1…9f703d`.
  - `freedoom2.wad`: 28,787,748 bytes, CRC-32 `0x68a76eb5`, sha256 `a8772e08…0ecd4b`.
- `freedm-0.13.0.zip`: 11,331,651 bytes, sha256 `b420f13508ef745d7b38e83d15e55e0fc0b09d9a503c96741cddd9773d43f7c9`.
  - `freedm.wad`: 22,218,796 bytes, CRC-32 `0xe5636b13`, sha256 `d9adc4d7…5b68ad`.
- License: BSD-3-Clause. `COPYING.adoc` at the tag commit is checked against git blob `57a9f63e95a8f66ac4edc7aa9d446f4297176355` and covers all Freedoom project content. Both zips ship `COPYING.txt`.
- Provenance: `scripts/map_provenance_v0.13.0.tsv` (100 rows) pins, per level, the tag source file, its git blob, the vertex count and the `VERTEXES` sha256. Three levels are excluded as a precaution:
  - E1M5: CWolfRu's C1M9 lineage; the author asked for withdrawal in #528.
  - freedoom2 MAP01: a Blastfrog revision, the same precaution the texture recipe applies.
  - freedoom2 MAP18: a Jenesis import on "implicit permission".

  This is not a full per-author audit, and the README says so.

## Shape and conversion

- Each natural record is one level: a `ExMy`/`MAPxx` marker followed by exactly `THINGS…BLOCKMAP`. UDMF/Hexen lumps, a deviating lump sequence, duplicate markers and bad `VERTEXES` lengths are fatal.
- The WAD header and directory are parsed with `struct`. The `<hh` pairs of `VERTEXES` are unpacked, and element 0 is written as raw int16 LE in stored order: editor vertices first, then the vertices the ZenNode node builder added when splitting linedefs. Nothing is sorted, deltaed or deduplicated within a level.
- Dedup is by lump hash and by X-byte hash across WADs, and constant samples are dropped. Neither removed anything at v0.13.0.
- No size threshold: small FreeDM arenas are kept as natural records.

## Accepted output

| series | samples | values | bytes | median | min | max |
|---|---|---|---|---|---|---|
| `vertex_x_i16` | 97 | 175,417 | 350,834 | 1,366 | 217 | 6,806 |

- Per WAD: freedoom1 35, freedoom2 30, freedm 32.
- Levels under 1,000 vertices: 38.
- Download: 35,477,583 bytes.

## Judge checks

- **Gate and verify:**
  - `gate.py`: PASS, no warnings.
  - My own `verify.sh` run: "verify ok: 97 samples, 175417 values, 350834 bytes, median 1366, min 217, max 6806, excluded 3".
  - `build.sh` reads only the local zips.
- **Bytes:** in `/tmp/autocollect/…`, an independent stdlib decode of all 100 maps matched all 97 samples byte for byte. What the samples show:
  - **Range:** X from -7,744 to 10,432, honest native int16.
  - **Grid:** the median map has 92% of values on multiples of 8 (minimum 70%).
  - **Split vertices:** 14.7% of values, located via the LINEDEFS maximum vertex index; they are less grid-aligned.
  - **Spread:** 89-883 distinct values per map, largest single-value share 6.9%.
  - **No near-duplicates:** largest cross-map vertex-set containment 0.146, largest X 8-gram containment 0.009.
- **Rights:**
  - I read `COPYING.adoc`.
  - I spot-checked the github.com Atom commit feeds for 17 levels. The only flagged-contributor commit is map06 `9dfbb7c` (Blastfrog, Jenesis import). It was superseded by `ac216d1` ("move map06 to map18, add new map06"), which matches the README, and MAP18 is excluded.
  - The GitHub REST API was rate-limited, so the feeds were used instead.
- **Novelty:**
  - `novelty.py --url` crashed on an unrelated corpus URL (IPv6 urlparse error; tooling issue). I used `--terms` and grepped the manifests instead: only the accepted Freedoom texture recipe matches (graphics lumps, u8), and its downstream mirrors are graphics only.
  - `--type`/`--instrument` return 0 hits.
- **Breadth:** driver Strict v2 verdict OK, with no redundant, sibling, fill or interleave flags.
- **Volume:** small (351 KB), but it is the whole natural population of about 100 levels. 91 accepted recipes are below 1 MB.
