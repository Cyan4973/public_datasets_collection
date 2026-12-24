# PANGAEA 904266: monthly global Forel-Ule water-colour index (OC-CCI v4.0), uint8

Per-pixel **Forel-Ule (FU) index** maps from Pitarch, van der Woerd, Brewin and
Zielinski (2019), *Twenty years of monthly global maps of Hue angle, Forel-Ule
and Secchi disk depth, based on ESA-OC-CCI data*, PANGAEA,
<https://doi.org/10.1594/PANGAEA.904266> (CC BY 4.0). Method and data
description: Pitarch et al. (2021), ESSD 13, 481-490,
<https://doi.org/10.5194/essd-13-481-2021>.

The FU index is the classical 21-step water-colour scale (FU 1-3 indigo/blue
open ocean ... FU 14-21 brown/yellow coastal and turbid water), extended at the
blue end with FU 0 ("a new lower end FU=0 was proposed in order to introduce
more differentiation within the bluest waters ... This dataset includes that
addition", ESSD 2021). Each pixel is assigned the FU class nearest in
hue-angle units to the hue angle of the ESA Ocean Colour CCI v4.0 merged
(SeaWiFS, MODIS-Aqua, MERIS, VIIRS) remote-sensing reflectance spectrum.
The variable's long_name is "Extended Forel-Ule index of the remote-sensing
reflectance (0 to 21)".

## What is collected

- **One series**, `forel_ule_index_u8` (primary, `uint8`): the `FU` variable of
  one monthly file = one complete global 4 km field, `1 x 4320 x 8640`
  (37,324,800 values, 37.3 MB) per sample, in stored row-major order:
  latitude rows from 89.979 N to 89.979 S (1/24 degree), longitude columns
  from -179.979 to 179.979 (orientation read from the `lat`/`lon` variables
  of the 1997-09 file).
- **20 months**: every 13th of the 256 published months, starting 1997-09:
  1997-09, 1998-10, 1999-11, 2000-12, 2002-01, 2003-02, ..., 2017-03,
  2018-04. Each step advances the calendar month by one, so all 12 calendar
  months and all sensor eras (SeaWiFS-only to 2002, MERIS/MODIS, VIIRS) are
  represented. 746,496,000 bytes in total.
- Values: FU classes 0..21 exactly as stored; **255 = missing** (the source
  NaN fill: land, sea ice, cloud or no valid retrieval in the month). About
  46-65% of each global field is missing (realized: 0.465 in 2004-03 to 0.645 in 1997-09, overall 0.533) (land alone is ~30% of the grid).
  The missing fraction of every month is in the sample index and in
  `filtered/<id>/build_stats.json`; build warns at >= 80%.
- Not collected: hue angle (`alfa`) and Secchi disk depth (`z_SD`) from the
  same files (continuous float32, a different regime), the 1-degree and
  North-Atlantic 0.25-degree zips (downsampled derivatives).

## Conversion

The source stores FU as exact integers in a float32 variable (NetCDF-4/HDF5,
one deflate chunk of the whole field). The build inflates the chunk, maps each
float32 bit pattern `k.0 -> k` for `k = 0..21` and any NaN -> 255, and writes
the bytes unchanged in order. Any other value (non-integer, outside 0..21,
infinity, -0.0) is fatal in both build and verify. This is lossless for every
valid value.

## Acquisition (byte ranges, ~60 MB instead of ~1.1 GB)

`months.tsv` pins, per month, the file name, size, nginx ETag, and the
addresses of the FU object header, its v1 B-tree node and the single FU chunk
(addresses differ from file to file; they were found with the same walker by
metadata-only range probes). `download.sh`:

1. checks the PANGAEA `?format=textfile` metadata (CC-BY-4.0 line, 256 monthly
   files, each pinned file listed);
2. sends a one-byte GET per pending month to trigger **tape staging** (PANGAEA
   answers HTTP 503 until a file is staged; during authoring this took from
   minutes to more than half an hour per file);
3. loops round-robin over pending months, skipping those still at 503 and
   sleeping between passes (Retry-After clamped to 60-600 s) within
   `TAPE_WAIT_BUDGET` (default 5 h; exceeded -> exit 75, re-runs keep
   validated months);
4. per month, lets `scripts/fu_h5.py need` name the next missing range: 8 KiB
   at 0 (superblock v2 + root group object header), 8 KiB at the FU object
   header (contains the B-tree node), then exactly the deflate chunk
   (2.5-3.5 MB). Every response must be 206 with the exact Content-Range and
   the pinned ETag;
5. `fu_h5.py check-month` re-walks the structure (lookup3 checksums of the
   superblock and object headers), requires the pinned positions, exact
   inflation to 149,299,200 bytes and the value domain, and the chunk SHA-256
   is recorded in `downloads/<id>/chunks.sha256` for build and verify; all 20
   chunk SHA-256 values are also pinned in `months.tsv`.

`scripts/fu_h5.py` is a small pure-stdlib HDF5 reader for exactly this subset:
superblock v2/3, v2 object headers with continuation blocks, compact link
messages, dataspace/datatype/fill/filter-pipeline/layout-v3 messages and v1
raw-data B-trees. Its `selftest` checks lookup3 against Bob Jenkins' reference
vectors, walks synthetic files (with and without continuation blocks, several
range paddings), detects a corrupted header checksum, and exercises the
conversion's reject paths.

## Verification

`verify.sh` (`scripts/fu_verify.py`) does not import the build code: it reads
the B-tree node at the pinned address directly from the range files, requires
its single entry to be the pinned chunk, checks the chunk SHA-256, inflates it,
counts distinct float32 bit patterns (each must be NaN or an exact integer
0..21), re-derives every byte through a per-pattern lookup and compares with
the sample. It also checks every index field, the manifest totals, at least
1,000,000 valid pixels and 10 FU classes per month, and rejects constant or
duplicate samples.

## Caveats

- FU is an algorithmic classification of a derived quantity (hue angle of
  merged reflectances); it is, however, the published variable of this
  dataset, narrowed losslessly.
- The distribution is very skewed: FU 1-4 dominate the open ocean; FU >= 15
  appears only in a few coastal/turbid pixels; about 99% of valid pixels are
  FU <= 8 (ESSD 2021).
- The SeaWiFS-only era has more gaps than later merged months.
