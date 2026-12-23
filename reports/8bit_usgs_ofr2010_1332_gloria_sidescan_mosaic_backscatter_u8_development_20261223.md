# USGS GLORIA EEZ side-scan sonar 50 m mosaic backscatter uint8 development

## Outcome

Accepted `usgs_ofr2010_1332_gloria_sidescan_mosaic_backscatter_u8`. It holds native 8-bit normalized seafloor acoustic backscatter from the USGS EEZ-SCAN GLORIA Mk II (6.5 kHz) long-range side-scan sonar surveys, published as 50 m/pixel quadrangle mosaic sheets in USGS Open-File Report 2010-1332 (Paskevich et al., 2011).

The recipe meets the retry condition of the blocked `usgs_sidescan_sonar_tiff_u8` entry: multiple coherent official mosaics with live bounded URLs and verified single-band uint8 uncompressed TIFF pixels. It differs from the accepted `usgs_grandbay_klein3900_sidescan_xtf_u16`, which holds raw 16-bit Klein 3900 harbour-sonar pings, in instrument, product level (map-projected mosaic) and width.

## Source and rights

- Source: <https://pubs.usgs.gov/of/2010/1332/gloria_data/>, 13 region folders, 275 top-level sheet zips (Last-Modified 2011-04-21..28)
- Pinned selection: 30 zips, 347,032,071 bytes. Size and Last-Modified are pinned in `sheets.tsv`, and the sha256 of each zip is in `download_manifest.tsv`.
- License: U.S. Government public domain. Every sheet's FGDC metadata states "Access_Constraints: None" and "Use_Constraints: Public domain data from the U.S. Government are freely redistributable with proper metadata and source attribution. The U.S. Geological Survey (USGS) must be referenced as the originator…". download.sh rejects zips whose metadata lacks this statement.

## Shape and conversion

Each natural record is one complete 50 m GLORIA quadrangle mosaic sheet: the single-band uint8 GeoTIFF `<sheet>.tif` inside `<region>/<sheet>.zip`. It is read in memory and decoded by a pure-stdlib strip parser that asserts classic II, strip layout, bps 8, spp 1, compression 1, photometric 1, planar 1 and sample format 1. It is written unchanged, row-major, as one raw uint8 sample. Side files (GIF, HTML, .aux, .tfw, XML) are ignored.

Selection (`scripts/select_sheets.py`, deterministic):
1. Keep top-level `<prefix>_qNN` 50 m sheets (269).
2. Keep zips of at least 8,000,000 bytes (149).
3. Within each region, take every 6th sheet in name order (30 sheets, all 13 regions).

`build.sh` then keeps sheets with no more than 30% background (value 255). Six were dropped: aa_q04 0.365, aa_q27 0.505, cym_q01 0.407, gak_q31 0.506, gak_q41 0.376, ji_q02 0.324. Losing cym_q01 means 12 of the 13 regions remain.

The following come from the USGS product and are kept as stored, not added locally:
- slant-range and aspect-ratio correction (along-track pixel duplication)
- stencilling
- per-mosaic normalization
- the 255 background flood fill
- enclosed pre-flood background values: 0 in most regions, 127 on gmx_q03

The Gulf of Mexico sheet gmx_q03 is "radiometrically enhanced", which gives it a 108-code stretched lattice. Projections are LCC, Albers or TM by region, all at 50 m.

## Accepted output

- Candidate sheets: 30. Kept: 24. Dropped for background: 6.
- Regions: aleutian_arc, atlantic_coast, bering_sea, gomex, gulf_of_alaska, hawaii1, hawaii2, hawaii3, johnston_island, kingman_palmyra, pacific_coast, puerto_rico
- Survey legs (FGDC Beginning_Date): 1982-02-02 to 1991
- Primary samples: 24
- Primary values = bytes: 455,311,546
- Minimum sample: 15,331,372 values (cow_q29, 3346x4582)
- Median sample: 18,615,811 values
- Maximum sample: 26,423,619 values (gak_q51, 3921x6739)
- Per-sheet 255 share: 0.027-0.278 (series 0.1114). Distinct codes per sheet: 108-251 (series 256).
- Strict v2: OK. best_bf 1.892 (zl.range_pack), production gap -2.42%. Nearest is tr_ood `met_painting_rgb_plane_u8` (fdist 0.274, d_bf 0.071, c_top3 0.079). No redundant, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings (24 samples, median 18,615,811, width 8).
- `verify.sh`, run by the judge: `verify ok kept=24 dropped=6 regions=12 bytes=455311546 series_fill255=0.1114 distinct=256`.
- Local-only build: a grep of build/verify scripts for curl, urllib, socket, http and credentials found none. The download log shows 30 validated zips, 347,032,071 bytes.
- Selection: `select_sheets.py` on `inventory_2026-12-23.tsv` regenerates `sheets.tsv` byte for byte.
- Bytes: an independent struct-based TIFF walker on bs_q18, gmx_q03, hw3_q70, ji_q09 and cow_q29 found the following:
  - single IFD, ModelPixelScale 50x50, RowsPerStrip 1-3
  - pixels equal the samples byte for byte, and sha256 equals the index
  - valid order-0 entropy 5.4-6.8 bits; neighbour mean absolute difference 3.2-5.5 DN (9.3-9.8 on gmx_q03)
  - no duplicated non-background rows
- Spatial distinctness: the FGDC bounding boxes of all 24 kept sheets are distinct 2x2-degree footprints, including the 10 Hawaii sheets.
- Rights: the live `ec_q16-meta.txt` and the in-zip metadata of all 24 kept sheets carry "Access_Constraints: None" and the public-domain Use_Constraints.
- Novelty:
  - `novelty.py --url` crashes ("Invalid IPv6 URL"), a known tool bug.
  - `--terms GLORIA EEZ-SCAN 2010-1332` finds only this draft and the never-built blocked u16 entry, and nothing downstream.
  - `--type sidescan_sonar` finds only the 16-bit Klein recipe; same instrument line and archive are empty.
- Text: the round-2 repair is applied (1982-1991 survey legs; realized shapes 3,346-4,576 x 4,280-6,739). A grep for "1980s", "1984", "per side" and "13 regions" finds only statements about the 30-sheet selection, each followed by the realized 12-of-13 statement.
