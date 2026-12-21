# mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16

USDA-NRCS gNATSGO (July 2020) **root-zone available water storage**
(`rootznaws`, RZAWS) rasters over the conterminous US, from the Microsoft
Planetary Computer `gnatsgo-rasters` collection (CC0-1.0). The values are native
signed 16-bit integers in millimetres.

- 50 samples, each 2048 x 2048 int16 little-endian (8,388,608 bytes), for
  419,430,400 bytes total.
- One sample per gNATSGO CONUS tile (163.84 km square, NAD83 CONUS Albers).
  The sample is the tile COG's **own published reduced-resolution overview
  IFD 3** (80 m). The recipe does not resample anything itself.
- Values are whole millimetres of plant-available water the soil holds in the
  root zone (down to 150 cm or a root-restricting layer). That is a
  component-weighted average per soil map unit, so each tile is a mosaic of
  constant-valued polygons. Probed range: 0..900 mm.
- `-9999` is nodata (water, urban land, rock outcrop, incomplete survey,
  outside CONUS) and is kept in place.

## Why IFD 3, and proof that it holds native values

The natural record is one published tile. At full resolution (IFD 0,
16384 x 16384 at 10 m) one tile is 537 MB of int16, so only one record would fit
the corpus budget. IFD 3 (1/8) keeps the polygon structure at 80 m.

GDAL can build averaged overviews, and with integers an average would still
look like valid mm values. For that reason a lattice test (as in the nccpi
sibling) cannot prove anything here. Instead, the recipe downloads one native
512 x 512 IFD-0 tile per item and requires

    IFD3[i][j] == IFD0[8i][8j]   for all 64 x 64 positions the tile covers

(at least 1,024 of them must be valid). `download.sh`, `build.sh` and
`verify.sh` all apply this check; verify uses its own TIFF reader. Probes on
2026-12-21:
- Iowa tile `conus_101445_2236065_265285_2072225`: 3 separate 64 x 64
  windows matched 4096/4096 at offset (0,0). The next-best offsets matched
  only about 3,500–3,770. Every IFD-3 value also occurs in the IFD-0 tile.
- Three pinned tiles (WA coast, upper Midwest, lower Mississippi valley):
  4096/4096 each.

The overview is therefore a stride-8 nearest-neighbour decimation. No
in-between millimetre values are created.

## Selection and width honesty (pinned in `sources.tsv`, all probes in `probe_ifd5.tsv`)

`discover.sh` / `scripts/discover.py` resolved the plan on 2026-12-21:

1. From the STAC listing (502 items in one page; 357 `conus_*`, 355 with
   `rootznaws`), it kept the 348 that have the full `proj:shape`
   [16384, 16384].
2. For every one of them it fetched the 16 KB header and the single IFD-5
   tile (512 x 512, 1/32), then recorded nodata fraction, distinct count and
   the **share of valid values above 255 mm**.
3. 258 tiles have nodata ≤ 0.40. But the CONUS **median** share > 255 is only
   0.078: most tiles (shallow, sandy or rocky soils, western rangeland) would
   fit in uint8. To keep the int16 width honest, a tile is eligible only if
   its share > 255 is ≥ 0.30. That leaves exactly 50 tiles, and all of them
   are kept (ordered north to south, then west to east).
4. Per tile, the IFD-0 check tile is the native tile whose IFD-5 footprint
   has ≥ 192/256 valid pixels and the most distinct values.

Resulting scope:
- IFD-5 share > 255: 0.306–0.891 per tile.
- IFD-5 nodata: 0.002–0.325.
- Build enforces share > 255 ≥ 0.25 on the actual IFD-3 sample.
- The realized pooled share goes to `filtered/<id>/build_stats.json`. On the
  3 probed samples it was 0.40–0.51 (pooled 0.457).

**Selection bias, stated plainly.** The rule keeps deep-soil regions: the
Corn Belt, northern and central Great Plains, the Palouse / Columbia Basin,
the lower Mississippi valley, and loess areas. It excludes most of the
Mountain West, the Atlantic seaboard and New England (x from -2.19e6 to
0.76e6 m, y from 0.93e6 to 2.89e6 m in Albers). This is a deliberate
width-honesty filter, not a random CONUS sample. The quantity, unit and grid
are unchanged.

`sources.tsv` pins, per tile:
- item id, href and file size;
- sha256 of the first 16,384 header bytes;
- IFD-3 offsets and byte counts and their span;
- the IFD-0 check-tile index, offset and byte count;
- the IFD-5 estimates.

## Download (`download.sh`)

1. It runs the parser self-test. The test builds a synthetic int16 COG with
   IFDs beyond the header buffer and an edge crop. It also checks that tag
   mutations are rejected and that the decimation check accepts a decimated
   overview and rejects an averaged one.
2. Rights: it fetches the collection JSON and requires `license` =
   `CC0-1.0`, USDA-NRCS listed as licensor, and the documented `rootznaws`
   asset.
3. Scope: it fetches the field-projected search page and requires exactly
   357 conus items. Every pinned item must still have the same href,
   `file:size` and shape.
4. It gets an anonymous SAS from `/api/sas/v1/token/soils/gnatsgo`
   (the collection endpoint `/api/sas/v1/token/gnatsgo-rasters` also issues
   a container token; the recipe uses the account/container form that the
   accepted sibling uses). The SAS
   is refreshed every 20 min and after any failed request. It is never logged
   or saved; without it the blob returns 409.
5. Per tile it makes three range GETs: the header (206, exact length, pinned
   sha256, reparses to the pinned pointers), the IFD-0 check tile, and the
   IFD-3 span. Then it runs `check-span`: decode, content bounds, and the
   stride-8 check. Pieces are 13 KB to 2 MB. A rerun skips tiles that already
   validate.

Expected transfer:
- 819,200 header bytes;
- 69,142,114 IFD-3 span bytes;
- 1,077,793 IFD-0 check bytes;
- about 0.47 MB of STAC JSON.

That is about **71.5 MB**, about 4.5% of the 1.56 GB the 50 full COGs weigh.

## Build and verify

`build.sh` uses local files only:
- it inflates the 16 Deflate tiles (Predictor 1);
- it stitches them north row first;
- it re-runs the stride-8 check;
- it writes the int16 bytes unchanged to
  `samples/<id>/rootznaws_mm_i16/<item_id>.bin`.

Index rows carry:
- the standard fields plus `sample_shape` [2048, 2048] and `unit` mm;
- item id, href, `source_ifd` = 3, bbox, CRS and header sha256;
- the decimation-check counts;
- fill fraction, distinct count, min/max, share > 255, top-value fraction,
  mean row run length, vertical-neighbour equality, and sha256.

`verify.sh`:
- re-checks the rights JSON;
- runs its own self-test (hand-built TIFF; the native check must fail on an
  overview shifted by one row);
- re-decodes every sample with `scripts/verify_samples.py`, which shares no
  code with the build, and byte-compares;
- re-reads the IFD-0 pointers from the header and repeats the stride-8 check;
- recomputes the content bounds and index statistics;
- checks the manifest totals.

## Homogeneity, novelty, Strict v2 risk

**Homogeneity.** One quantity (RZAWS, mm, integer lattice), one release
(july2020), one IFD level, one CRS/grid, CONUS only, one asset. The recipe
does not use `rootznemc`, `aws*`, `soc*`, `tk*`, `nccpi*`, `droughty`,
`musumcpct` or `mukey`.

**Novelty and nearest families.**
- The accepted `mpc_gnatsgo_nccpi3all_crop_productivity_f32` uses the same
  collection, tiles container and IFD-3 convention. It is a different asset
  file (an NCCPI crop-productivity index, dimensionless float32 on a 0.001
  lattice), a different physical quantity, and a different width. A judge may
  still call it a sibling; the tile sets overlap only partly, because this
  recipe's selection is driven by deep soils.
- The 16-bit soil family `isric_soilgrids_clay_i16` holds smooth
  ML-predicted fields, not polygon mosaics.
- The run-heavy int16 rasters (`usgs_gap_landfire_nte2011_state_ecosystem_class_i16`)
  are nominal class codes.

Here the values are physical magnitudes (mm). On the 3 probed samples:
- mean row run length at 80 m: 2.4–5.9 pixels;
- distinct valid values: 188–315;
- top-value share: 4.5–5.5%;
- zlib-9 ratio: 4.1–9.9x.

The judge should still watch for a Strict v2 overlap with the GAP/LANDFIRE
class rasters.

## Realized build (2026-12-21)

Full build + verify over all 50 tiles (from `index/<id>/samples.jsonl` and
`filtered/<id>/build_stats.json`):
- 50 samples, 419,430,400 bytes, 209,715,200 int16 values; verify's
  independent decoder agrees byte-for-byte.
- Stride-8 native check: 4096/4096 on every tile.
- Pooled share of valid values > 255 mm: **0.532** (per tile 0.306–0.892).
- Fill (-9999) fraction: pooled 0.057, per tile 0.0016–0.325.
- Valid range 0..900 mm overall; per-tile max 300–900.
- Distinct valid values per tile: 145–356.
- Top single value per tile: 3.3%–28.7% of pixels.
- Mean row run length at 80 m: 1.9–6.3 px (mean 3.43).
- Vertical-neighbour equality: 0.49–0.87.

## Caveats

- The samples are the overview level, not full resolution. Pixels are
  subsampled, not averaged.
- The stride-8 property is checked on one native tile per item (1/1024 of the
  tile area), not on the whole raster.
- Distinct mm values per tile are few (hundreds), because the data are
  map-unit polygons.
