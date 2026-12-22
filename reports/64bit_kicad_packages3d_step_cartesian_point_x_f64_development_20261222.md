# KiCad kicad-packages3D STEP CARTESIAN_POINT float64 development

## Outcome

Accepted `kicad_packages3d_step_cartesian_point_x_f64` from the official KiCad 3D model library (`kicad-packages3D`), immutable tag 10.0.9. Each kept model gives three primary series: the X, Y and Z coordinates (mm) of its CARTESIAN_POINTs.

The local corpus already has one CAD B-rep family, `nyu_abc_cad_step_cartesian_point_xyz_f64`, which is different material: Onshape/Parasolid mechanical parts in metres, interleaved xyz. This family comes from a different generator (KiCad CadQuery scripts written by Open CASCADE with 12 significant digits), in a different unit (mm), for a different object class (electronic packages built on pin-pitch lattices). It keeps one homogeneous axis per series. Strict v2 does not place ABC among any series' ten nearest neighbours.

This acceptance follows one repair cycle. The first judge found that Y had been dropped on a false "symmetric sibling of X" claim, and that 12 X and 86 Z samples were byte-identical copies within their series. Both are fixed.

## Source and rights

- Source: https://gitlab.com/kicad/libraries/kicad-packages3D (GitLab project 21604637), tag 10.0.9, raw-file endpoint
- Pinned list: `scripts/eligible_step_files.tsv`, 1,737 files (path, git blob SHA-1, size), sha256 `0da019e821ab1402f3c4da6e47f209bf64d943d37d7c481a5505c2335464ea53`
- Downloaded: 1,014,786,925 bytes. Every file is checked for size, git blob SHA-1 and the `ISO-10303-21;` magic.
- License: CC-BY-SA 4.0 with the KiCad article-3 design exception. `LICENSE.md` at the tag has blob `314afa8a…` and sha256 `45d2bce7…4d8f`. download.sh checks the license text semantically.
- Redistributing the library as a collection keeps plain CC-BY-SA 4.0 terms. The README carries the attribution: KiCad Libraries Team, kicad-packages3D, tag 10.0.9.

## Shape and conversion

The natural record is one component STEP model. A model is kept whole when:

- its FILE_NAME header has the exact KiCad/OCCT generator triple (author `('KiCAD','kicad')`, organization `('OCCT')`, originating_system `'KiCAD'`);
- every LENGTH_UNIT is millimetre;
- every CARTESIAN_POINT is a simple 3-D instance with finite REAL values;
- it has at least 1,000 points;
- its xyz bytes are not an exact duplicate of an earlier kept model.

Each REAL token is parsed once with `float()` and written unchanged as little-endian IEEE float64, in STEP entity order, one array per axis. Each series is then deduplicated byte-exactly on its own, in sorted path order with the first copy kept. Not collected: DIRECTION vectors, VECTOR magnitudes, radii, knots and weights.

The three axes are separate regimes because the pin-row axis depends on the family. PinSocket, SO, IDC, Wuerth and Samtec have pins along Y, while Dsub, TerminalBlock and Phoenix_SPT have pins along X. Z clusters on a few dozen heights per model.

## Accepted output

| | count |
|---|---|
| pinned files | 1,737 |
| kept models | 1,097 |
| skipped, fewer than 1,000 points | 616 |
| skipped, exact xyz duplicate | 24 |
| skipped for header, unit or parse reasons | 0 |
| directories with kept models | 19 |

| series | samples | series duplicates skipped | values | bytes | distinct | top-value share |
|---|---|---|---|---|---|---|
| `cartesian_point_x_mm_f64` | 1,085 | 12 | 2,766,997 | 22,135,976 | 65,379 | 6.25% |
| `cartesian_point_y_mm_f64` | 1,079 | 18 | 2,756,207 | 22,049,656 | 53,592 | 0.60% |
| `cartesian_point_z_mm_f64` | 1,011 | 86 | 2,634,345 | 21,074,760 | 42,680 | 4.10% |

- Primary total: 3,175 samples, 8,157,549 values, 65,260,392 bytes
- Sample sizes: 1,001 to 10,398 values, overall median 2,120
- Strict v2 verdict: STRONG

| series | nearest family | fdist | d_bf | best_bf | gap |
|---|---|---|---|---|---|
| X | Galileo broadcast-ephemeris BGD | 0.431 | 0.32 | 30.2 | -5.4% |
| Y | Galileo I/NAV af1 clock drift | 0.192 | 0.81 | 21.2 | -0.55% |
| Z | NDBC water temperature | 0.842 | 0.17 | 66.6 | -7.65% |

No redundant series, no sibling clones, no fill warnings.

Caveats, all disclosed in the README:

- The four Connector_PinSocket directories hold 706 of the 1,097 kept models (64%). They are pin-count variants of one design, so they repeat each other heavily across samples. This is the library's own composition for this generator, and it is not capped.
- Files are pinned by git blob SHA-1, which is the checksum published upstream, rather than by SHA-256.

## Judge checks

- **Gate**: `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify**: I ran `bash staging/<id>/verify.sh` myself and it passed. Its output matched the builder's counts exactly: kept 1,097; below_min_points 616; duplicates 24; series duplicates X 12, Y 18, Z 86.
- **Scripts**: build.sh and verify.sh use only local files under `.data/downloads` with `python3 -I`. A grep found no network calls and no credentials. The download log shows all 1,737 files fetched and checked.
- **Bytes** (`/tmp/autocollect/<id>/inspect1-3.py`):
  - Format: valid binary64 bit patterns; every index row has float_format ieee754, little endian, element size 8.
  - Ranges: X -61.1..110, Y -105.3..50.9, Z -6.3..24.15 mm.
  - Width: float32 round-trips exactly for only 0–38% of values per sample, so float64 is the native width.
  - Raw-text check: I regex-parsed the raw STEP text of HTQFP-64 and it equals the X, Y and Z samples on all 2,601 points.
- **README table**: I recomputed the per-family distinct-value table and it matches (PinSocket X 32–38 / Y 301–318, Dsub 614 / 40, TerminalBlock_Phoenix 248 / 39, …).
- **Interleave advisory**: false positive. Each series is single-axis, and Z's equal-value share is 0.487 at lag 1 vs 0.479 at lag 6, which is repeated heights.
- **Cross-sample redundancy** (xz):

  | family | series | per-sample | concatenated |
  |---|---|---|---|
  | PinSocket | X | 51x | 240x |
  | PinSocket | Y | 10x | 81x |
  | PinSocket | Z | 77x | 497x |

  This is material from distinct natural models, not synthetic duplication.
- **Rights**: I read the downloaded LICENSE.md, and its sha256 matches the pin. CC-BY-SA 4.0 covers the library files themselves.
- **Novelty**: `novelty.py --terms` matched only this candidate. `--url` crashes on a tool-side IPv6 parse error, so I grepped `datasets/` and `attempts/` for the KiCad host by hand: no hits. `--type cad_brep_geometry` returns only the ABC family.
