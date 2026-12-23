# NIST mds2-3979 Evofinder bullet land-engraved-area height maps float32 development

## Outcome

`nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32` is accepted.

It holds native float32 surface-height maps of fired-bullet land-engraved areas. They come from the NIST Public Data Repository dataset *3D Scans of Bullets of Interest from the Noblis/NIST Bullet Black Box Study* (DOI 10.18434/mds2-3979). The scans were made with a ScannBI Technology Evofinder ballistic identification scanner (BIS software 6.7.1.148, unit serial 848) and published as ISO 25178-72 X3P files.

Each sample is the scan of land index 1 of one bullet (`<bullet>_Evo1.x3p`). Its `bindata/data.bin` Z matrix is copied verbatim: metres, IEEE binary32, little-endian, with unmeasured pixels as the canonical NaN 0x7FC00000.

This is a new source in a known measurement type, not a new modality. The corpus already has 32-bit surface topography: the Wyko OPD f32 and Nanoscope v9 ZSensor i32 families. It had no forensic ballistic-scanner material, no X3P source, and no curved-cylinder height maps with large native NaN edge masks.

Strict v2 measured breadth as STRONG. The nearest family is `local:worldclim_tavg_10m:worldclim_tavg_f32` at fdist 0.511 (d_bf 0.714, c_top3 0.779). The best_bf is 2.96 with top op `zl.delta_int`, and the production gap is -8.0%.

## Source and rights

- **Record:** NIST PDR ark:/88434/mds2-3979, version 1.0.0, modified 2025-09-02, DOI 10.18434/mds2-3979.
- **Archives:** `GroupA.zip` .. `GroupL.zip`, 1,562,334,886–3,070,216,255 B each.
  - Each archive's size, RMM SHA-256, central-directory offset, size, entry count and SHA-256 are pinned in `zip_archives.tsv`.
  - The published `.zip.sha256` files are checked against the pins.
- **Used members:** the 140 `GroupX/GroupX/<bullet>_Evo1.x3p` members, 333,484,107 B of exact byte ranges.
  - They are pinned in `selection.tsv` (local-header offset, range end, compressed and uncompressed size, CRC-32).
  - `download.sh` re-derives the selection and the 148-bullet roster from the live central directories and requires them to be byte-identical to the pins.
- **Licence:** the NERDm record declares `license = https://www.nist.gov/open/license` and `accessLevel = public`, with no restricting `rights` field.
  - The licence page covers 17 U.S.C. 105 works and grants a worldwide, non-exclusive, irrevocable, royalty-free right to publish, modify and distribute, with acknowledgement of NIST.
  - Six of the eight authors are at Noblis, Inc. (a study contractor) and two at NIST. NIST as publisher applies the licence to the exact record and components, the same basis as the other accepted NIST PDR recipes.
  - The DOI citation is kept in the manifest.
- **Excluded:**
  - every other land index
  - the full-circumference `_Evo.x3p` exports, which duplicate the lands
  - all Quantum 3D Microscope (`_Qua-*`) scans, from another instrument on a 16-bit lattice
  - `Additional Evo x3ps.zip`, re-scans of 4 QQ bullets under another naming scheme
  - `Evo Native Hicklin files.zip`, proprietary `.bul` files

## Shape and conversion

- **Fetch.** Each member is fetched by an exact HTTP 206 range (Content-Range total must equal the pinned archive size). The raw deflate stream is inflated and checked for exact stream end, size, CRC-32 and data-descriptor agreement.
- **Validate the inner X3P:**
  - The member set is exactly `{main.xml, bindata/data.bin, md5checksum.hex}`, so there is no valid-points mask.
  - `md5checksum.hex` equals MD5(main.xml), and `MD5ChecksumPointData` equals MD5(data.bin).
  - Instrument: Manufacturer `ScannBI Technology Ltd`, Model `Evofinder`, Version `6.7.1.148`.
  - Axes: CX and CY are AxisType I, DataType F, Increment 3.57142857142857e-006. CZ is AxisType A, DataType F, Increment 1, Offset 0.
  - SizeZ is 1 and `len(data.bin) == SizeX*SizeY*4`.
  - The only non-finite pattern is 0x7FC00000, NaN is at most 60%, there are at least 10,000 distinct finite values, and |z| < 0.05 m.
- **Emit.** `data.bin` is written unchanged in native X3P order: SizeY rows of SizeX values, X fastest. There is no scaling, filling, form removal or reordering. `size_x`, `size_y`, `shape`, NaN counts, finite min/max (from the stored float32), scan date, serial and MD5 are recorded per sample in `samples.jsonl`.
- **Selection rule.** One `_Evo1.x3p` per bullet, giving 140 of 148. The 8 exclusions, each with its reason in `bullet_roster.tsv`:
  - 6 bullets with only fragment scans: KQ1307-Q__OIJ, KQ1892-Q__EPF, KQ1759-Q__HYS, KQ1302-Q__ZPM, QQ7306-Q2_SSS, KQ2397-Q__BRR
  - 2 bullets without a land-1 scan: QQ7639-Q1_BWQ, QQ5973-Q1_MBN

  No other land is substituted.

## Accepted output

- Primary series: `evofinder_lea_land1_height_m_f32`, float32 LE, ieee754
- Samples: 140, from 12 groups (8–17 per group)
- Primary values: 137,694,370
- Primary bytes: 550,777,480
- Values per sample: 493,592–1,273,418 (median 990,855). Map sizes are 867–1533 (X) by 520–961 (Y).
- NaN: 28,950,707 values (21.03%), 3.9–45.3% per map (median 21.0%), mostly in the top and bottom edge rows
- Finite heights across all maps: -12.643 mm to -0.199 mm. Within-map range: 0.059–8.050 mm (median 0.163 mm; 5 maps exceed 1 mm).
- Distinct finite values per map: 186,779–757,400 (median about 466k)
- Instrument serial 848 for all samples. Scan dates run from 2024-12-18 to 2025-06-09.
- Aggregate SHA-256 of the sample bytes concatenated in index order: `c0e4d0ecba71a6a753831234f260bc0cc9bd47c216b8cd951b56002fd191ff3e`

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/<id>` gives PASS with one warning, "51% of scanned values are NaN".
  - The gate reads head and middle slices, and row 0 of every inspected map is entirely NaN.
  - The full recount is 21.03% NaN, which is the native invalid-pixel marker at the edges of the land-engraved area.
- **Verify.** I ran `bash staging/<id>/verify.sh` myself: exit 0, `verify ok samples=140 bytes=550777480 values=137694370 nan_fraction=0.2103 median_values=990855 serials=['848']`.
  - Verify re-parses every X3P with an independent zipfile+regex parser and checks byte equality, MD5s, NaN and finite min/max recomputation, canonical NaN only, duplicates and manifest counts.
  - build.sh reads only `.data/downloads/<id>/x3p`. All network I/O (curl) is in download.sh, discover.sh and fetch_lib.sh. No credentials.
- **Bytes.** I decoded 6 samples with array and struct, independently of the recipe code:
  - Consecutive distinct finite values are spaced exactly one float32 ULP apart (e.g. 5.82e-11 m at about -0.7 mm), so these are genuine binary32 values, not a widened integer lattice.
  - Row and column neighbour differences are micrometre-scale, consistent with curvature plus striae.
  - The NaN layout is edge-row bands, with per-column NaN fraction nearly constant.
  - The 3 offset or range outliers (QQ6144-Q2_FKK, QQ5973-Q2_AJS, KQ2138-Q__IJJ) are tilted or deformed questioned bullets on the same instrument and unit, kept native.
  - Spot check of KQ4509-K3_BLX: main.xml shows CZ Increment 1 and Offset 0, and the sample is byte-equal to data.bin.
  - All 140 SHA-256 hashes are unique.
- **Rights.** I read the stored NERDm record (licence URL, accessLevel public, version, DOI, authors) and fetched the NIST licence page text.
- **Novelty.**
  - `novelty.py --terms evofinder x3p mds2-3979 bullet toolmark ballistic noblis` found only unrelated 'bullet' and 'x3p' tokens and nothing downstream.
  - `--url` crashes on an existing bracketed manifest URL, so I grepped manifests, the registry and the ledger instead: no other mds2-3979 or Evofinder entry.
  - `--type surface_topography_height_map` lists 4 families, none from the same instrument line or archive.
  - Strict v2 reports no redundant series, sibling clones, fill warnings or interleave warnings.
- **Caveats.**
  - About 21% of the volume is native NaN.
  - The absolute Z offset varies by bullet (90% of map midpoints lie between -2.3 and -0.44 mm).
  - Part of each map's content is smooth bullet curvature rather than striae.
  - Map widths vary with calibre.

  None of these breaks homogeneity: one quantity, one instrument unit and software, one grid, one unit.
