# AMOR foraminifera keel-view images uint8 development

## Outcome

Accepted `pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8`. Each sample is one complete native 8-bit grey image (640x480) of a single fossil planktonic foraminifer shell. The shells are menardiform globorotalids: *Globorotalia menardii*, *limbata*, *multicamerata* and related forms. The AMOR microfossil-orientation robot of the Natural History Museum Basel turned each shell into keel (profile) view and imaged it under polarized reflected light on a dark mount.

No local, registry, ledger or downstream family covers microfossil specimen imagery or the AMOR instrument. Other 8-bit grayscale microscopy families do exist (IFCB plankton ROIs, DIC, brightfield, CASA frames), so this is new content and a new instrument within a known modality, not a new modality.

## Source and rights

- Dataset: Knappertsbusch, M. W. (2015), *TIFF and Raw images of menardiform globorotalids from ODP Holes 154-925B and 154-926A*, NMB Basel, PANGAEA doi:10.1594/PANGAEA.855899 (supplement to Knappertsbusch 2016, Swiss J. Palaeontology).
- Files: `https://store.pangaea.de/Publications/KnappertsbuschM_2016/IMAGES/.../*_Tiff.zip`, listed in the 6th column of the dataset's textfile export.
- License: CC BY 3.0. The textfile header reads `License: Creative Commons Attribution 3.0 Unported (CC-BY-3.0)`. `download.sh` and `build.sh` refuse a table without that exact line. Attribution to Knappertsbusch 2015 / NMB Basel and the DOI is carried in the manifest and README.
- Access is anonymous HTTPS with no credentials. The images show fossil shells and contain no personal data.

## Shape and conversion

The PANGAEA table lists 140 slide rows: 136 from Hole 925B and 4 from 926A. The recipe takes every 4th data row in table order (0-based 0, 4, …, 136), which gives 35 slides. Row 136 is a 926A slide, so both holes are represented. The selection is re-derived from the table on every download and build and checked against `scripts/selection.tsv`. That file pins each archive's size, ETag, whole-file SHA-256, central-directory SHA-256, and TIFF and auxiliary member counts.

Each TIFF member must meet all of these conditions, or the recipe fails:

- classic little-endian (II), single IFD;
- 640x480, 8 bits, uncompressed, BlackIsZero, one sample per pixel;
- one 307,200-byte strip.

No member is coerced. The strip bytes are written unchanged as the sample, row-major with the top row first.

AMOR's own `log.txt` records `rotation: yes` and `expanded to 640x480: yes`. The exact-zero band (about the right-hand 190–230 columns, plus small wedges) is therefore part of the instrument output and is kept as stored.

Two frames are excluded by documented rules:

- `925075072aK2701keelpainted.tif`: its name breaks the 15-character AMOR naming convention (hand-painted patch);
- `925146131cK5901.tif`: its Software tag is Adobe Photoshop 7.0, not the AMOR IMAQ writer.

The `*_Raw.zip` thresholded silhouettes and the per-slide analysis `.txt` files are never fetched.

## Accepted output

- Series: `amor_keel_view_grey_u8` (primary, native_numeric, uint8)
- Slides: 35 (34 from 154-925B, 1 from 154-926A); TIFF members: 1,864; excluded: 2
- Samples: 1,862 (925B 1,802, 926A 60), each 307,200 values
- Primary values and bytes: 572,006,400
- Source archive bytes: 104,680,465
- Per-sample zero fraction: 0.238 / 0.331 / 0.427 (min / median / max)
- Per-sample mean: 3.3 to 37.3 (median 13.6); max 230 to 254; min 0
- Per-sample H0: 1.53 to 5.52 bits (median 2.59)
- Distinct sample SHA-256: 1,862 of 1,862
- Strict v2: OK. Best depth-3 ratio 6.70, top op `zl.sparse_num`, production gap +1.18%. Nearest family is local `hf_tyluan_fives_topcon_fundus_green_channel_u8` (fdist 0.365, d_bf 0.37, c_top3 0.43; not a clone). No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it (18 s) and it reported `verify ok` with the numbers above. Per its source, the verifier does not import the build helpers. It re-hashes the archives against the selection.tsv pins, re-parses each TIFF with its own tag reader, re-applies the name, writer, constant and duplicate rules, and compares every sample byte-for-byte, the index fields and the manifest totals.
- **build.sh:** confirmed to read only local files (selftest, table re-derivation, `sha256sum -c` against SHA256SUMS and the pins, decode). No curl, http or urllib anywhere in the build or verify path.
- **Download on disk:** 104.7 MB, matching the pinned total. The builder's "678 MB" figure does not describe these files.
- **Independent decode:** with my own struct reader I decoded 10 members across 10 slides. All have the identical tag set (strip at offset 8, IFD at 307,208, Software `National Instruments IMAQ`), and every strip equals the emitted `.bin` file.
- **Visual check:** stretched PNG renders show genuine single lens-shaped keel-view shells on a dark mount, with the right-hand zero band, so the 640 stride is correct.
- **Value distributions:**
  - Every image uses 96–100% of the levels between 1 and its max (no comb or stretch artifacts).
  - Values 0 (padding) and 1 (dark mount) make up about 77% of pixels. The largest single-value share stays below 80% (driver mode_share 0.57).
  - Per-slide medians are consistent (zero fraction 0.31–0.38).
- **Near duplicates:** a coarse-thumbnail screen over all pairs found 43 pairs under a mean-diff of 1.0. The closest are distinct captures (78–91% equal pixels, almost all background, different padding geometry), which is not degenerate.
- **Rights:** I read the downloaded table header (CC-BY-3.0) and Contents.htm, which confirms 640x480 8-bit TIFFs and the 15-character naming convention and states no conflicting terms.
- **Novelty:**
  - `novelty.py --terms` found nothing relevant. The 'amor' hits are 'Sagamore' substrings.
  - Type and instrument queries return 0 members.
  - `novelty.py --url` crashes on an unrelated manifest URL (a known tool bug), so I grepped the manifests, registry and ledger directly and found no use of this source.
- **Volume:** 1,862 natural samples (572 MB) is a deterministic every-4th-slide subset. The full population (about 7,500 frames, about 2.3 GB raw) would exceed the 1 GB cap.
- **Minor note:** the README's "Breadth check (full build)" paragraph cites the earlier 1,863-sample measurement (fdist 0.378) and says so explicitly. The driver's re-measure on the 1,862-sample build is the authoritative one recorded above.
