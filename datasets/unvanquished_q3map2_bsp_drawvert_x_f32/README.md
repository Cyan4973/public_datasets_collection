# Unvanquished release maps — q3map2 BSP drawvert x / z (float32)

Per-vertex world coordinates of the compiled maps of the free FPS game
[Unvanquished](https://unvanquished.net/). Each official map ships as a
`map-<name>_<version>.dpk` (a zip). It contains `maps/<name>.bsp`, a Quake-3
IBSP version 46 file compiled by q3map2 from a NetRadiant `.map`. The recipe
reads lump 10 (DRAWVERTS, 44-byte `drawVert_t` records: `xyz f32[3]`,
`st f32[2]`, `lightmap f32[2]`, `normal f32[3]`, `color u8[4]`). It copies
`xyz[0]` (x) and `xyz[2]` (z, vertical) bit-exactly, in stored vertex order,
into one little-endian float32 sample per map per series.

Material: game-level world geometry in Quake units. It mixes brush-face
vertices snapped to the editor grid (mostly integer or power-of-two lattice
values that repeat along surfaces), tessellated Bezier patches, and baked
`misc_model` triangles. x carries the horizontal extent. z concentrates on a
few floor, ceiling and step heights, so it is a different regime and not a
symmetric sibling. y, the horizontal twin of x, is deliberately not emitted.

## Scope: the whole release catalogue (11 maps)

The scope is the complete map set of the official
`release/unvanquished_0.56.2.zip`. Its central directory lists exactly these
11 map dpks, and its `pkg/md5sums` member gives the pinned md5 values:

| map | version | drawverts | licence | author(s) |
|---|---|---:|---|---|
| antares | 1.1 | 172,610 | CC BY-SA 3.0 | Paweł “Pevel” Micek |
| chasm | 1.3 | 43,953 | CC BY-SA 3.0 | Cody “Supertanker” Jackson |
| forlorn | 0.16 | 106,231 | CC BY-SA 3.0 | Jack “EmperorJack” Purvis |
| parpax | 2.8 | 166,657 | CC BY-SA 4.0 | Maximilian “Viech” Stahlberg |
| perseus | 1.1 | 291,713 | CC BY-SA 3.0 | Paweł “Pevel” Micek |
| plat23 | 1.14 | 25,504 | CC BY-SA 3.0 | Jack “EmperorJack” Purvis |
| spacetracks | 1.2 | 252,774 | CC BY-SA 3.0 | Cody “Supertanker” Jackson |
| station15 | 1.2 | 134,226 | CC BY-SA 3.0 | Cody “Supertanker” Jackson |
| thunder | 1.4 | 285,823 | CC BY-SA 3.0 | Jack “EmperorJack” Purvis |
| vega | 1.5 | 277,266 | CC BY-SA 3.0 | Stijn “Ingar” Buys |
| yocto | 1.1 | 202,385 | CC BY-SA 3.0 | Paweł “Pevel” Micek |

All maps credit the Unvanquished team as well. Vertex counts come from header
probes and are confirmed by the build. Expected totals: 1,959,142 values per
series, 7,836,568 bytes per series, 15,673,136 primary bytes over 22 samples,
median 172,610 values per sample.

Eleven samples is below the soft ~20 target, but this is the entire natural
population. The package server also keeps older revisions of the same maps
(`map-<name>_<older>.dpk`, `_b*.pk3`) and Tremulous ports under `/old-maps/`.
Older revisions are re-compiles of the same level, not independent records,
so they are not used to pad the count. `usstremor_1.1` is on the server but
not in the 0.56.2 release, and it ships a separate `LICENSE` file, so it is
excluded.

## Rights

Every package's `README.md` carries the grant:

- "Unless otherwise stated, the content of this package is available under
  the conditions of the Creative Commons Attribution-Share Alike 3.0 license"
  (8 maps).
- forlorn and vega use the same sentence without "Unless otherwise stated".
- parpax: "... Creative Commons Attribution-ShareAlike 4.0 International
  License".

`download.sh` and `build.sh` check for that phrase. Each
`about/map-<name>.txt` was read during authoring:

- **Assets under other terms are not emitted.** The third-party items with
  other terms are textures and sounds: CC BY 3.0, CC Sampling Plus, one
  CC BY-NC sound in chasm, and Lunaran's NC q4power texture set in chasm,
  perseus and yocto.
- **Baked model geometry.** It is inventoried from each package's `.map`
  source into `filtered/<id>/attribution.json` (`misc_model` entities only).
  `misc_anim_model` is a runtime entity and is not baked.
  - parpax: 4× `mgturret.iqm` by chris807, CC BY-SA 4.0 per
    `res-buildables` `models/buildables/mgturret/license.txt`.
  - spacetracks: `chair.ase` and `sandal.md3`, the author's own, "released
    under the same license as the map".
  - station15: `tree01a.ase` (Lloyd Morris, CC BY-SA 3.0), `mundo_tree2a.ase`
    (yughues, public domain), `fan_frame.md3` and `sandal.md3` (author's own,
    same terms as the map). `shrub01a2-4.ase` and `builder.md3` are not
    individually credited; they fall under the package's "unless otherwise
    stated" CC BY-SA 3.0.
  - vega: 135 prop instances, mostly its own `models/mapobjects/vega/*`, plus
    KOsAD `conteneur/barril2`/`etagere` (8 instances) and sectorb17 `fire_ex`
    (1). **Open question:** these third-party props are covered only by vega's
    package-wide statement ("The map ... and related assets are available
    under ... CC BY-SA 3.0"). Their original authorship is not separately
    documented. Dropping vega would leave 10 maps.
  - antares, chasm, forlorn, perseus, plat23, thunder and yocto have no
    `misc_model`.

Share-alike applies to redistributed derivatives. Per-map authors and licence
are written into every index row.

## Pinning and validation

`files.tsv` pins, for each dpk:

- size and official md5;
- CRC32 inside the release zip;
- the sha256 of the dpk's zip central directory (bytes from the
  central-directory offset to EOF);
- the BSP member's CRC32 and uncompressed size.

The full-file sha256 could not be pinned without downloading 163 MB during
authoring. `download.sh` therefore records it in
`downloads/<id>/SHA256SUMS`.

`download.sh` uses `curl -C -` with a stall-based abort and no `--max-time`.
It rejects a file on a size or md5 mismatch. `scripts/validate_dpk.py` checks
the pinned central-directory sha256, the BSP CRC/size, IBSP magic and
version 46, a drawverts lump length that is a positive multiple of 44, and the
presence of the about file and the README licence phrase.

Download: 11 files, 163,380,180 bytes.

```bash
bash staging/unvanquished_q3map2_bsp_drawvert_x_f32/download.sh
bash staging/unvanquished_q3map2_bsp_drawvert_x_f32/build.sh
bash staging/unvanquished_q3map2_bsp_drawvert_x_f32/verify.sh
```

`verify.sh` (`scripts/verify_unv.py`) does not import the build code:

- It re-inflates each BSP, checks its CRC32, re-parses the header with one
  struct format, and decodes lump 10 with `struct.iter_unpack('<11I')`.
- It compares the re-derived bytes with every sample, and checks the index
  rows, sha256, min/max from the stored float32, and the manifest totals.
- It rejects NaN/Inf, constant samples, near-degenerate samples (<16 distinct
  values), duplicate payloads and below-floor output.

## Novelty and caveats

- **Nearest corpus relative.** xonotic_q3map2_bsp_drawvert_x_f32 is the same
  q3map2 drawvert x/z extraction from a different game and authors. It is
  BLOCKED on rights (GPL-3.0+), and its retry condition asks for explicitly
  CC-licensed map data, which these packages have. If Xonotic were ever
  unblocked, the two families would likely be Strict v2 clones.
- **Other 32-bit mesh families.** Mesh geometry already exists at 32 bits
  (scanned and CAD meshes such as modelnet10). This is a new source in a
  known modality, not a new modality. Its grid-lattice, heavy-repeat value
  regime is the point.
- **Probe evidence.** A real plat23 decode during authoring gave: x in
  -2992..2992 with 876 distinct values and 92.7% integers; z in -1520..576
  with 201 distinct values and 99.7% integers; no -0.0, NaN or Inf.
- **`scripts/probe.py`** is the authoring probe. It reads each dpk's central
  directory and its README/about members with range requests, and writes
  `probe.json` plus `about/` to the current directory, so run it from a
  scratch directory.
