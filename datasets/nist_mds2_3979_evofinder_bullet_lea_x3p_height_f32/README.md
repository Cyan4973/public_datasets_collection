# NIST mds2-3979 Evofinder bullet land-engraved-area height maps (float32)

Native float32 surface-height maps of fired-bullet land-engraved areas from
the NIST Public Data Repository dataset
[mds2-3979](https://data.nist.gov/od/id/mds2-3979), *3D Scans of Bullets of
Interest from the Noblis/NIST Bullet Black Box Study* (DOI
10.18434/mds2-3979, version 1.0.0). The bullets were test-fired for the
BulletBB study and scanned with a ScannBI Technology **Evofinder** ballistic
identification system (BIS software 6.7.1.148, unit serial 848). The scans
are published as ISO 25178-72 X3P files.

One sample = one bullet: the scan of **land index 1** (`<bullet>_Evo1.x3p`).
Its `bindata/data.bin` Z matrix is copied verbatim: metres, IEEE binary32,
3.5714 um lateral grid, SizeY rows of SizeX values with X fastest,
867-1533 x 520-961 pixels. Unmeasured pixels are canonical NaN
`0x7FC00000`, kept in place.

## Licence

The RMM (NERDm) record declares `license = https://www.nist.gov/open/license`
and `accessLevel = public`. The licence page says works of NIST employees are
not subject to US copyright (17 U.S.C. 105). It also grants a "non-exclusive
irrevocable and unconditional right to print, publish, prepare derivative
works and distribute the NIST data, in any medium". `download.sh` re-checks
the licence URL, access level, DOI and version on every run. Cite the DOI.

## Scope and selection

- The dataset holds 148 bullets in 12 group archives (`GroupA.zip` ..
  `GroupL.zip`, 1.56-3.07 GB each). Each archive also holds Quantum 3D
  Microscope scans and the full-circumference Evofinder export.
- The rule takes one `GroupX/GroupX/<bullet>_Evo1.x3p` per bullet. 140
  bullets have it. `bullet_roster.tsv` records all 148 and the reason for
  each exclusion:
  - 6 bullets only have fragment scans (`_Evo_Fragment*`).
  - 2 bullets lack the land-1 scan (QQ7639-Q1_BWQ, QQ5973-Q1_MBN). No other
    land is substituted.
- One fixed land per bullet keeps the records independent. It also keeps the
  output around 0.55 GB rather than 3.3 GB for all lands.
- Excluded:
  - all other land indices
  - `_Evo.x3p` full-circumference exports (they duplicate the lands)
  - every Quantum (`_Qua-*`) x3p: another instrument, on a 16-bit height
    lattice
  - `Additional Evo x3ps.zip`: later re-scans of 4 QQ bullets under another
    naming scheme, not used to back-fill
  - `Evo Native Hicklin files.zip`: proprietary `.bul` files

## Acquisition

`download.sh` never fetches a whole group archive:

1. It fetches the RMM record JSON and checks identity, licence and the 12
   pinned archive sizes and SHA-256 values (`zip_archives.tsv`). It then
   fetches each published `GroupX.zip.sha256` and compares it to the pin.
   The multi-GB archives are not hashed locally.
2. For each archive it reads a 64 KiB tail and the classic EOCD (ZIP64 is
   refused), then the exact central directory. Each HTTP 206 Content-Range
   must report the pinned archive size.
3. It re-derives `selection.tsv`, `bullet_roster.tsv` and `zip_archives.tsv`
   (including the central-directory SHA-256) and requires byte equality
   with the pinned copies.
4. For each selected member it range-GETs `[local header, next local
   header)` (members use data descriptors, flag bit 3). It inflates the raw
   deflate stream and checks the exact stream end, size, CRC-32 and data
   descriptor. Then it validates the inner X3P, see `scripts/x3p.py`:
   - member set
   - `md5checksum.hex` against `main.xml`
   - `MD5ChecksumPointData` against `data.bin`
   - instrument, model, version
   - DataType F on X/Y/Z
   - lateral increment `3.57142857142857e-006`
   - SizeZ 1 and `len(data.bin) == SizeX*SizeY*4`
   - NaN policy: canonical NaN only, at most 60% NaN
   - at least 10,000 distinct finite values, |z| < 0.05 m

Transfer: 333,484,107 B of member ranges plus about 1.4 MB of metadata.

`discover.sh` documents how the pinned tables were produced. It needs about
1.4 MB of metadata requests.

## Build and verify

- `build.sh` re-runs the regime checks and writes one `.bin` per bullet to
  `samples/<id>/evofinder_lea_land1_height_m_f32/`.
- `samples.jsonl` records the following per sample:
  - `size_x`, `size_y`, `shape`
  - `nan_count`, `nan_fraction`
  - `finite_min`, `finite_max` (finite values only, from the stored
    float32)
  - `distinct_finite`, instrument serial, scan date, source member, SHA-256
- `verify.sh` re-parses every X3P with an independent minimal parser and
  checks the following:
  - every sample is byte-equal to `data.bin`
  - NaN counts and finite min/max match recomputed values
  - non-finite values are canonical NaN only
  - no sample is constant and none is duplicated
  - manifest counts equal the realized output

## Notes

- Heights are absolute stage Z values. The per-bullet offset varies (realized
  finite range -12.64 mm to -0.20 mm) and the in-map finite range is
  0.06-8.05 mm (curvature plus striae). NaN fraction per map is 3.9-45.3%
  (21.0% overall). Realized output: 140 samples, 550,777,480 B. No form removal is applied.
- Calibres differ across groups (scan summary over 148 bullets: 78 9 mm,
  26 .40, 26 .38 Special, 18 .357; quality A 131, B 14, C 2, D 1), so map
  widths differ. The
  instrument, software, grid, unit and data type are identical for every
  sample.
- An early Strict v2 gate on 8 evenly spread samples returned `STRONG`: the
  nearest family had fdist 0.559, best_bf was 2.63 and the production gap
  was -5.1%.
