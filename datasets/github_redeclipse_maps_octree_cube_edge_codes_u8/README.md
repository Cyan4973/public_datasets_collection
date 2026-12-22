# Red Eclipse 2 official maps: native octree cube-edge codes (uint8)

One sample per map. A sample holds the stored `uchar edges[12]` of every
deformed octree cube (`OCTSAV_NORMAL`) in the map's world file, in the
depth-first order the file stores them. The bytes are unchanged.

## What the values are

Red Eclipse 2 uses the Cube 2 / Tesseract engine family. The world is a
sparse octree. Each leaf cube is empty, entirely solid, or *deformed*. A
deformed cube stores 12 edge bytes:

- `edges[0..3]`: the four edges parallel to x
- `edges[4..7]`: the four edges parallel to y
- `edges[8..11]`: the four edges parallel to z (z is up)

Each byte gives two corner positions along its edge, in 1/8-cube steps:

- low nibble: where the solid part of the edge starts (0..8)
- high nibble: where it ends (0..8)
- start <= end, so only 45 codes are valid

Examples: `0x80` is a full, undeformed edge; `0x00` is a collapsed edge;
`0x40` is an edge pushed in to half its length. Together, the 12 edges give
the cube's sliced or sloped solid (ramps, terrain, bevels, arches). Mappers
make these shapes in the in-game editor. This is the engine's native stored
geometry, not a rasterization or a mesh export.

All 12 bytes are the same quantity with the same encoding. They are kept in
the engine's native edge order, as stored pixel layouts are. The index and
`ingest_stats.json` report the `0x80` share per axis group. If bundling the
three axis groups is judged unacceptable, the fallback is one representative
group (`edges[8..11]`, vertical), not three sibling series.

## Source

- Repository: <https://github.com/redeclipse/maps>, pinned at commit
  `e6a7c394709abe731a38e958453bf44925caf949`. This was HEAD on 2026-12-22;
  the commit date is 2026-12-16.
- Files: `https://raw.githubusercontent.com/redeclipse/maps/<commit>/<map>.mpz`.
  There are 46 maps, 27,495,578 bytes in total. `scripts/resources.tsv`
  gives each map's size, git blob SHA-1 (the object id in the commit tree)
  and MAPZ version. The versions found are 50, 51, 52, 55, 56, 58, 59 and 61.
- License texts: `readme.txt`, the eleven `<map>.txt` statements, and
  `src/doc/all-licenses.txt` from redeclipse/base at commit
  `c5042ab407cc277dc47cda05658cb17733065272`. Together they are 131,790
  bytes.
- Format reference: redeclipse/base at the same base commit:
  - `src/engine/worldio.cpp`: `load_world`, `loadc`, `loadvslots`
  - `src/engine/pvs.cpp`: `loadpvs`
  - `src/engine/blend.cpp`: `loadblendmap`
  - `src/game/game.h`: `enttype[].links`
  - `src/engine/texture.h`: `VSLOT_*` bits

### Exclusions (7 of the 53 maps in the repository)

- `ubik`: `ubik.txt` reads "Originally by LuckyStrike-Rx / Ported to Red
  Eclipse 2.0+ by Ricky "unixfreak" Thomson". It names an outside original
  author and gives no license.
- `challenges-port-01` to `-06`: six small test-room cuts of one Cube 2 map,
  "port" by [RM]Temka. Each holds 4,548-63,804 edge bytes. They are licensed
  (CC BY-SA 3.0), but they are fragments of one level that overlap each
  other, so they are left out to keep one natural, independent record per
  map.

No Sauerbraten or Tesseract map packs are mixed in.

## License and attribution

- `maps/readme.txt`: "In the absence of an explicit license, content is
  considered to be covered by the CC-BY-SA license, either version 4.0 or (at
  your option) any later version".
- `base/src/doc/all-licenses.txt` (Debian copyright format) has
  `Files: *` / `License: CC-BY-SA-4.0+`, plus these map entries:
  - neodrive, cyanide, octavus, venus, bloodlust, fortitude: CC-BY-SA-3.0
  - suspended: CC-BY-3.0 (Matt "greaserpirate" Kalt)
  - castle, rooftop: CC0-1.0 (Fatony)
- Per-map `<map>.txt` files:
  - CC BY-SA 3.0: bloodlust, cyanide, deadcomplex, fortitude, neodrive,
    octavus, venus
  - CC BY-SA 4.0: conquest, echo, edge, purge
  - None has a NonCommercial or NoDerivatives term.
- All other collected maps have no license file of their own, so the project
  default CC BY-SA 4.0+ applies to them.
- Some of these maps are remixes that credit earlier community authors in
  their `mapauthor` string, for example JoJo/Derek Stegall, W!CK3D, FaTony and
  LuckyStrike-Rx. `deli` and `ghost` credit LuckyStrike-Rx as a co-author.
  None of these maps carries a restriction, so they fall under the project's
  stated default. LuckyStrike-Rx's `venus` is explicitly CC BY-SA 3.0. Only
  `ubik`, whose readme presents the work as someone else's original and gives
  no license, is excluded.
- `download.sh` fails if the readme default, the `all-licenses.txt` lines
  used here, or any per-map CC BY-SA statement changes, or if an NC/ND term
  appears.

ShareAlike: derived material must keep the same license and credit the
authors. Credit per map, taken from the map's own `maptitle` / `mapauthor`
variables and `.txt` files:

| map | title | authors |
|---|---|---|
| affluence | Affluence | Greaserpirate; remixed by Dziq & Snipergoth |
| atop | Atop | MirceaKitsune |
| auster | Auster | Alex "molexted" Foster |
| backrooms | The Backrooms | SniperGoth |
| bloodlust | Bloodlust | Joseph "ballist1c" Calabria, Matt "greaserpirate" Kalt; ported by Ricky Thomson |
| cargo | Cargo 64 | JoJo, W!CK3D, Dziq, dc and MirceaKitsune |
| castle | Castle | FaTony, remix by SniperGoth |
| center | Center | Derek 'JoJo' Stegall, remix by SniperGoth |
| conquest | Conquest | Ricky Thomson |
| cyanide | Cyanide | Ricky Thomson, Molexted |
| deadcomplex | Dead Complex | Jonathan 'Wicked' Roels & Jonathan 'Ulukai' De Nil, remix by SniperGoth |
| deathtrap | Death Trap | Derek Stegall, Architect, Favorito, and SniperGoth |
| deli | Delicatessen | LuckyStrike-Rx and Ricky Thomson |
| depot | Depot | Derek 'JoJo' Stegall, remix by SniperGoth and Unixfreak |
| deserttrouble | Trouble in the desert | SniperGoth |
| dutility | Dutility | Quinton Reeves and Derek 'JoJo' Stegall |
| echo | Echo | JoJo, W!CK3D, Ulukai and dc |
| edge | Edge | Ricky Thomson |
| ennui | Ennui | Alex "molexted" Foster |
| error | Fatal Error | Blarg and MirceaKitsune |
| escape | The Escape | Goku, remix by SniperGoth |
| eternal | The Eternal Voyage | SniperGoth |
| fortitude | Fortitude | James 'Max Payne' Tonjes, Alex 'molexted' Foster and dc |
| gauntlet | The Gauntlet of death | SniperGoth |
| ghost | Ghost | LuckyStrike-Rx, Unixfreak, Snipergoth |
| hangar | Hangar inspection A482 | SniperGoth |
| institute | Institute | Derek "Jojo" Stegall, remixed by Alex "molexted" Foster, SniperGoth |
| mystery | Mystery Cave | SniperGoth |
| neodrive | Neodrive | Kirill 'TristamK' Kolesnikov and Ricky Thomson |
| octavus | To-Ru Octavus | Ricky Thomson and Alex 'molexted' Foster |
| panopticon | Panopticon of the lost | SniperGoth |
| park | Skatepark of Frag | SniperGoth |
| purge | Purge | Derek 'JoJo' Stegall, dc, Snipergoth |
| retrowave | The Virtual Land | SniperGoth |
| rift | Rift | Alex Foster and Quinton Reeves |
| rooftop | Unknown Rooftop | SniperGoth |
| siege | Operation Beach Siege | SniperGoth |
| soccer | Soccer | SniperGoth |
| space | Space Techno | T1 and MirceaKitsune |
| stairs | Stairs | SniperGoth |
| station | Eclipse Station | MirceaKitsune |
| suspended | Suspended Apparatus of Doom | Greaserpirate >DOOM<, remix by SniperGoth |
| tomb | Tomb | Jonathan Roels (W!CK3D) and MirceaKitsune |
| trespass | Trespass | Greaserpirate, JD, Dziq and Molexted |
| venus | Venus | LuckyStrike-Rx, Jonathon 'Ulukai' De Nil and Ricky Thomson |
| wet | Wet | LuckyStrike-Rx, Unnamed and Ricky Thomson |

Every index row carries the map's `maptitle` and `mapauthor`, so credit
travels with each sample.

## Processing

`scripts/re_octree.py` uses only the Python standard library. It ports the
byte-consuming logic of `load_world` for MAPZ v50-61:

1. Header:
   - gzip; `MAPZ` magic; version 50-61; `headersize` 44
   - worldsize, a power of two from 1024 to 65536
   - entity, vslot, PVS and blendmap fields
   - gameid `fps`
2. Map variables. The stored type id decides what is read:
   - int or float: 4 bytes
   - string: length, then text plus NUL
   - unknown type: nothing
   - The grass variables that pre-v60 and pre-v58 maps import must be int or
     float.
3. `texmru`: a ushort count, then that many ushorts.
4. Entities:
   - 16-byte `entbase` and `numattr` ints
   - the pre-v56 type shifts (`SOUNDENV` before v52, `PHYSICS` before v55,
     `WORLDCOL` before v56)
   - a link list when `enttype[type].links` is not zero and is at most the
     map's game version
   - Red Eclipse's `entities::readent()` is empty, so no extra bytes follow.
5. vslots:
   - negative run counts
   - changed bits: one int before v58, one 64-bit word in v58, two words from
     v59
   - shader parameters, with the palette flag
   - per-bit word counts from the 78 `VSLOT_*` properties
6. Octree, `loadchildren`/`loadc`:
   - every octsav kind: children, empty, solid, normal
   - every flag: material `0x40`, merged `0x80`, surfaces `0x20`
   - Surface vertex payloads are skipped using only the stored `vertmask`
     and `numverts`: the 8-byte merged-quad shortcut, a shared normal, and
     per-vertex xyz and/or normal. The uv and `LAYER_DUP` payloads exist
     only for version <= 43, which no collected map uses.
   - Unused octsav bits and flags on a children byte are rejected.
7. PVS, when `numpvs > 0` (only `suspended`): water planes, length table, PVS
   buffer, view-cell tree.
8. Blendmap:
   - legacy (1): a top-down quadtree with 64x64 images
   - sliced (2): per axis, a slice count, then each slice's index and
     quadtree
9. The file must end exactly after the last section. Any overrun, unknown
   node, or trailing byte is fatal.

`scripts/redeclipse_edges.py build` checks each map's size and git blob
SHA-1, parses it, and rejects the whole build if any edge byte breaks
low <= high <= 8. It then writes `samples/<id>/octree_cube_edges_u8/<map>.u8`,
the index (`map`, `map_version`, `game_version`, `worldsize`, `cubes_normal`,
`share_0x80`, per-axis `share_0x80_x/y/z`, `distinct_codes`, `maptitle`,
`mapauthor`, source URL and blob id) and `filtered/<id>/ingest_stats.json`
(per-map section statistics, cube counts by kind and flag, per-axis
histograms).

`build.sh` first runs `scripts/selftest_synthetic.py`. Its writer mirrors
`writemap`/`savec`/`savepvs`/`saveblendmap` and builds maps for v50, 52, 55,
56, 58, 59 and 61 with:

- every variable type
- linking and non-linking entities, including the type shifts
- vslot runs and changed slots with multi-word and high-word bits
- every octsav kind and flag, with all vertex-payload shapes
- a PVS with water planes and a two-level view-cell tree
- both blendmap kinds

The parser must return exactly the normal cubes' edges. It must reject
streams truncated by one byte, padded by one byte, or with a bad octsav,
version, header size, magic, or no gzip wrapper.

`verify.sh` re-walks every octree with a separate stack-based walker. It
checks that the walker ends at the same offset and finds the same edges, and
that every sample matches byte for byte. It also checks:

- index fields and statistics
- every code is valid
- samples are whole 12-byte records
- no sample is constant, and no two maps are duplicates
- floors, and the manifest `sample_count` / `total_size_bytes`

Self-test of the parser on real data: in the driver build, all 46 collected
maps parse to an exact end of file. This includes `suspended`, the only map
with a PVS section (numpvs 17,395). All edge bytes are valid, and all 45
codes appear.

## Scope and statistics

Realized output of the driver build over all 46 maps:

- 31,108,176 edge bytes (2,592,348 deformed cubes), 46 samples
- median 572,994 bytes per map; smallest `gauntlet` 9,084 (757 cubes),
  largest `octavus` 2,255,628
- `0x80` (full edge) share: 67.3% overall; by axis x 64.8%, y 63.0%,
  z 74.0%
- per map `0x80` share: 57.6% (`deserttrouble`) to 78.9% (`purge`); no map
  reaches 80%
- all 45 valid codes appear

The data is highly repetitive. Many identical deformed cubes repeat across a
map, so zlib compresses the per-axis groups about 30x.

Not in the sample: textures, materials, merge flags, surface vertices,
entities, empty/solid cube layout, and the octree topology itself (the
`OCTSAV_CHILDREN` structure).
