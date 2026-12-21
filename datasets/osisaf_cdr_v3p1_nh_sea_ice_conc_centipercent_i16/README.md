# OSI SAF Sea Ice Concentration CDR v3.1, Northern-Hemisphere daily `ice_conc` (int16)

EUMETSAT OSI SAF global sea ice concentration climate data record v3.1
(OSI-450-a1, doi:10.15770/EUM_SAF_OSI_0023). We keep the Northern-Hemisphere
daily `ice_conc` grids on the EASE2 25 km north grid (432 x 432 cells), stored
on their native 0.01 % integer lattice. 0 means open water, 10000 means 100 % ice,
and -32767 is the variable's own `_FillValue` for land and off-grid cells.

- **Scope.** The SSM/I + SSMIS era 1988-2020, which has a daily cadence. We take
  two files per month: the first available day in 1..14 and the first in 15..end.
  That gives **792 samples**, evenly spread over the seasons. Only two months fall
  back to another day. In 1988-01 the record has an SSM/I gap before the 13th, so
  that month uses 1988-01-13. In 2000-12 the 1st is missing, so it uses 2000-12-02.
- **Excluded.**
  - The SMMR era (1978-1987, every other day, different sensor footprint).
  - The Southern Hemisphere, which would be a separate series or recipe.
  - The 2021+ interim ICDR (OSI-430-a1, a different product).
  - Every other variable: `raw_ice_conc_values` (about 90 % fill), the three
    uncertainty fields, `status_flag`, and the coordinates.
- **Output.** One raw little-endian int16 file per day,
  `samples/<id>/ice_conc_nh_i16/ice_conc_nh_YYYYMMDD.bin`. Each file holds
  186,624 values (373,248 bytes) in row-major (yc, xc) order. Total:
  295,612,416 bytes. The index is `index/<id>/samples.jsonl`.
- **Download.** 792 files, 884,682,976 bytes. Exact sizes are pinned in
  `file_list.tsv`.

## License

The data is under CC BY 4.0. Every file carries the global attributes
`license = "http://creativecommons.org/licenses/by/4.0/"` and
`doi = "10.15770/EUM_SAF_OSI_0023"`. The scripts check both, for every file.
The product page https://osi-saf.eumetsat.int/products/osi-450-a1 states
"Licensed under CC BY 4.0 by EUMETSAT" and "You must include attribution to
EUMETSAT OSI SAF". Attribute the data as:
*EUMETSAT OSI SAF, Global sea ice concentration climate data record 1978-2020
(v3.1, 2025), OSI-450-a1, doi:10.15770/EUM_SAF_OSI_0023. Copyright EUMETSAT / OSI SAF.*

## Decode

The v3.1 files were written by netcdf 4.4.1.1 / HDF5 1.10.2. Their layout:

- HDF5 superblock v0 with version-2 object headers.
- `ice_conc` is int32 LE with shape (1, 432, 432). It is stored as **one** chunk
  (1, 432, 432) with the filters shuffle (element size 4) then deflate (level 4),
  indexed by a version-1 B-tree.

`scripts/h5lite.py` is the pure-stdlib reader from
`datasets/noaa_cdr_seaice_conc_nh_daily_u8`, vendored unchanged. It verifies
the lookup3 checksum of every metadata block it touches.

`scripts/osisaf_sic.py` does the rest:

1. Checks the product and variable attributes, the date, the datatype, the
   layout and the filters.
2. Inflates the chunk to exactly 746,496 bytes.
3. Inverts the 4-lane shuffle.
4. Unpacks the int32 values and validates them.
5. Narrows them to int16.

The int32 → int16 narrowing is **lossless**. Every stored value lies in
{-32767} ∪ [0, 10000], and anything else is fatal. No scaling or remapping is
applied.

Verify takes an independent decode path. It resolves the variable through the
creation-order link index and inverts the shuffle by arithmetic lane
recombination, then byte-compares the result with each sample.

`scripts/selftest.py` runs before build and verify. It builds synthetic HDF5
files: superblock v0, compact links and attributes, an int32 shuffle(4)+deflate
chunk with a v1 B-tree, and a decoy dataset. It then checks:

- that the decode is exact;
- that the shuffle round-trip works, using an independent forward shuffle;
- that a wrong date, license, fill attribute, shuffle size or datatype is
  rejected;
- that a deflate-only pipeline, a truncated chunk, a missing link and corrupted
  metadata are rejected;
- that out-of-range values (10001, -1, -32768) are rejected;
- that degenerate grids are rejected: all fill, constant, ≥80 % one value, or
  no intermediate concentrations.

## Missing values

`-32767` is preserved unchanged. It is a static land / off-grid mask of 88,847
cells, about 47.6 %. Build and verify reject the following:

- any value outside {-32767} ∪ [0, 10000];
- any grid where one value covers ≥ 80 % of the cells;
- grids with no fill;
- grids with fewer than 100 distinct valid values or fewer than 1000 cells
  strictly between 0 and 10000.

Probe profiles show the range:

- 2012-03-01: 72,945 zeros, 5,728 at 10000, 19,104 intermediate, 4,886 distinct.
- 2012-09-15 (summer minimum): 91,253 zeros (48.9 %), 211 at 10000, 6,313
  intermediate, 4,213 distinct.

## Scripts

- `discover.sh`: documents how `file_list.tsv` was produced, from the 396 monthly
  catalogs plus HEAD requests. It is metadata only and not part of the download
  path.
- `download.sh`: checks the pinned sha256 of `file_list.tsv`, then fetches with
  `curl -fL -C -`, using 6 parallel transfers, stall detection and up to 6 passes.
  It rejects size mismatches and files without an HDF5 signature, decodes every
  file, and writes `sha256.tsv`.
- `build.sh` / `verify.sh`: work from local files only. Logs go to
  `.data/logs/<id>/`.

## Novelty

The only passive-microwave sea ice concentration family in the corpus is
`noaa_cdr_seaice_conc_nh_daily_u8`. It is NOAA/NSIDC G02202 v4: integer percent
plus flag codes 251-255, on the polar stereographic 448x304 grid, at 8 bits.

This recipe is a different producer's independent CDR: EUMETSAT OSI SAF, with a
different algorithm, a different EASE2 grid and a 0.01 % lattice that has about
4-5k distinct values per grid. It is new at 16 bits. The CMIP6 `siconc` f32
family is model output, not a retrieval.

A reviewer may still regard this as the same physical quantity as the NSIDC
recipe.
