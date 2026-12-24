# UCAC4 zone-file star right ascension (int32 mas)

This recipe collects the native int32 J2000/ICRS right ascension, in
milliarcseconds, of every star in 100 whole declination-zone files of the
Fourth US Naval Observatory CCD Astrograph Catalog (UCAC4; Zacharias et al.
2013, AJ 145, 44; CDS catalogue I/322A).

## Source

UCAC4 is distributed as 900 binary zone files `u4b/z001` .. `u4b/z900`. Each
zone is 0.2 degree wide in declination. Zone 1 starts at the south celestial
pole, and the catalogue holds 113,780,093 stars in total. Each file is a flat
array of 78-byte integer records in PC (little-endian) byte order, sorted by RA
(see `ucac4doc.txt`, section 5a). Record bytes 1-4 hold `ra` (I*4, mas) and
bytes 5-8 hold `spd` (I*4, mas, south pole distance). A star in zone z has spd
in `[(z-1)*720000, z*720000)`.

- Pinned host: CfA VizieR mirror, `https://vizier.cfa.harvard.edu/ftp/cats/I/322A/UCAC4/`
  (supports byte ranges).
- Fallback: CDS primary, `https://cdsarc.cds.unistra.fr/ftp/I/322A/UCAC4/`. It
  returned 404 for a zone file on 2026-12-23.
- `sources.tsv` pins the zone list, with each file's exact size, record count
  and md5. The md5 values come from the published `u4b/md5sum.txt`, whose own
  sha256 is pinned in `download.sh`.

## Rights

UCAC4 was compiled and released by US Naval Observatory (US Navy) staff. It is
therefore a US federal government work, which carries no US copyright under
17 U.S.C. 105. `ucac4doc.txt` says: "The UCAC4 comes free of charge." It also
says: "This data release is available free of charge on a double sided DVD or
through astronomical data centers." There is no explicit Creative Commons
text. The rights basis is federal-work status plus the free-of-charge release
statement, and `download.sh` re-checks that sentence in the pinned document.

## Scope and selection

The recipe takes every 9th zone, z = 5 + 9k for k = 0..99 (z005, z014, ...,
z896). That gives 100 whole zone files spread evenly from dec -89.2 to +89.2,
so the selection crosses the Galactic plane, the bulge and the polar caps.

- Download: 100 zone files, 984,227,634 bytes. With the md5 list and the
  documentation, the total is 984,357,093 bytes. The 100 files are about 11% of
  the roughly 8.7 GB catalogue (sum of the mirror listing).
- Output: 100 samples, 12,618,303 int32 values, 50,473,212 bytes.
- Per-zone star counts range from 1,496 (z896, north cap) to 276,602. The
  median is 133,349.5.

The output keeps only 4 of every 78 downloaded bytes. That ratio is unavoidable
because the fields are interleaved inside the records and no projected
binary export exists. The selection is therefore capped at 100 zones.

## Sample definition

There is one sample per zone file. A sample is the complete `ra` column of
that file, in file order, which is RA-ascending, so each series is
non-decreasing. Zones are never sharded or concatenated. The recipe emits one
series, `ucac4_zone_star_ra_mas_i32`. SPD, magnitudes, proper motions, flags
and IDs are not emitted. SPD is only used for validation.

Values span the full range from 0 to 1,295,999,999. The gaps between
neighbouring stars track the local star density, which changes by more than
10x where a zone crosses the Milky Way.

## Validation

- `download.sh` resumes each transfer with `curl -C -` into a `.part` file,
  with stall detection and no `--max-time`. Each file must match its pinned
  size and md5. It is then semantically validated by
  `scripts/ucac4.py validate`:
  - size % 78 == 0
  - RA in [0, 1296000000)
  - RA non-decreasing
  - SPD inside the zone band
  - the pinned record count
- `build.sh` (`scripts/ucac4.py build`) re-checks the size, md5 and invariants,
  then writes `samples/<id>/ucac4_zone_star_ra_mas_i32/zNNN.bin` and
  `index/<id>/samples.jsonl`. Each index row also records the zone, the source
  md5, the min and max, the number of distinct values and the sha256.
- `verify.sh` (`scripts/verify_ucac4.py`) re-derives each RA column by
  byte-strided slicing of the source file. That code path is independent of
  build's struct unpacking. It byte-compares the result with the sample and
  then rechecks:
  - the invariants, including the SPD band
  - non-degeneracy: at least half the values in a zone are distinct
  - every index field
  - the set of sample files
  - the manifest `sample_count` and `total_size_bytes`
  - the acceptance floors

```bash
bash staging/usno_ucac4_zone_star_ra_mas_i32/download.sh
bash staging/usno_ucac4_zone_star_ra_mas_i32/build.sh
bash staging/usno_ucac4_zone_star_ra_mas_i32/verify.sh
```
