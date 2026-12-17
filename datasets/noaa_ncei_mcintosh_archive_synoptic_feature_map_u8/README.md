# NOAA NCEI McIntosh Archive: solar synoptic feature maps (uint8)

Per-pixel solar feature codes from the digitized **McIntosh Archive** Level-3
synoptic maps. Patrick S. McIntosh at NOAA's Space Environment Laboratory drew
these maps by hand, one per Carrington rotation, from H-alpha filtergrams,
magnetograms and He I 10830 images. The McIntosh Archive project (I. Hewins,
R. McFadden, S. Gibson, HAO/NCAR) digitized them, and NOAA NCEI distributes them
(doi:10.7289/V5765CCQ).

Each Level-3 FITS file has a primary HDU that is a `BITPIX = 8` raster on a
Carrington longitude x latitude grid (about 0.0896 deg per pixel, about
4000 x 2000 pixels). Every pixel holds one feature class. The recipe emits that
raster unchanged, one map per sample.

## Scope

- Source: `ARCHIVE/LEVEL3FITS/` on www.ngdc.noaa.gov. The listing has 859 maps:
  600 classic suffix-less maps (CR1487, 1964-10, to CR2086, 2009-07),
  132 Kodaikanal `k` maps (SC19) and 127 `DO` maps (SC24).
- Kept: classic suffix-less maps only. The filename regex
  `ptmc_compo_sm_<8d>_<6d>_cr<4d>_l3.fits.gz` excludes the `k` and `DO` maps,
  which come from a different observatory or mapping technique.
- Selection: every 12th rotation, CR1487 + 12k for k = 0..49, which gives
  CR1487..CR2075 (1964-10 to 2008-09). That is 50 maps spread evenly over solar
  cycles 20-23.
- `discover.sh` pins the files in `sources.tsv`: exact size, Last-Modified,
  primary shape, DATATYP, MAPPER and MEDIASRC. `download.sh` records the
  SHA-256 of each file.
- Download: about 18.4 MB of `.fits.gz`. Primary output: 402,894,461 bytes
  (50 samples of about 8.06 MB each).
- Only the primary HDU is used. The FULL (unprojected scan), LONG, LAT and POL
  extensions are read through to check the gzip CRC, then ignored.

## Code legend

The legend comes from `documentation/software/patmapcolortable.pro`, choice 0.
That file calls it the "original color table - critical for assigning features
in indices", written by S. Gibson, updated 2017. Its sha256 is pinned.

| code | colour | feature |
|---:|---|---|
| 0 | white | unassigned (allowed, never observed in Level-3) |
| 2 | navy | positive coronal-hole boundary |
| 3 | blue | positive coronal hole |
| 4 | light cyan | positive magnetic polarity |
| 5 | magenta | negative coronal-hole boundary |
| 6 | red | negative coronal hole |
| 7 | silver | negative magnetic polarity |
| 8 | dark green | neutral line / polarity-inversion line |
| 9 | bright green | filament |
| 10 | orange | sunspot |
| 11 | yellow | missing data |
| 12 | tangerine | map border |
| 13 | gold | 8-pixel plage centres |

- Code 1 (black) never appears in Level-3 maps and is rejected.
- **Code 12, the map border**, is an overlay frame inside the archive's own
  Level-3 raster. It covers about 80,000 pixels, roughly 1% of each map. It is
  part of the distributed product, so it is kept. `verify.sh` requires its
  share to be between 0.5% and 2%.
- Code 11 (missing data) is a native class and is kept as is.

## Eras

DATATYP changes over time:

- `Mag. Field Only`: in this selection, CR1487-CR1607 (11 maps) have no
  coronal-hole codes 2, 3, 5 or 6.
- CR1679 and CR1691 (MEDIASRC 'SC 21 Notebook') also carry DATATYP
  'Mag. Field only' / 'Mag.Field only', but their Level-3 rasters do contain
  coronal-hole codes. CR1679 has 2: 25,480, 3: 233,694, 5: 54,365 and
  6: 706,989 pixels. CR1691 has 2: 25,716, 3: 50,678, 5: 45,320 and
  6: 447,594. The header label is the archive's own, and the bytes are kept
  unchanged. The index `era` field follows DATATYP, so these two maps are
  counted in mag_field_only.
- `Mag. CH` / `Mag/CH`: all other maps, which add coronal holes and their
  boundaries.

The code table, grid convention and Level-3 pipeline are the same in both eras.
`build.sh` and `verify.sh` print the code share for each era. The full
50-map build gave these shares:

- mag_field_only (13 maps, CH codes only from CR1679/1691):
  2: 0.0005, 3: 0.0027, 4: 0.4762, 5: 0.0010, 6: 0.0110, 7: 0.4613,
  8: 0.0158, 9: 0.0094, 10: 0.0004, 11: 0.0114, 12: 0.0100, 13: 0.0004
- mag_ch (37 maps): 2: 0.0056, 3: 0.1218, 4: 0.3811, 5: 0.0052,
  6: 0.1216, 7: 0.3262, 8: 0.0192, 9: 0.0085, 10: 0.0004, 11: 0.0003,
  12: 0.0099, 13: 0.0002

Code 0 is allowed by the legend but never appears in the realized output.
The realized code set is {2..13}.

The MEDIASRC header field records where each original came from:

- early maps: NASA NTRS atlas scans
- SC21: notebook copies
- later: photocopies of hand-drawn maps, then the hand-drawn maps themselves
- CR1619 and CR1631: "missing map" / MAPPER "No original"

Every index row records MEDIASRC and MAPPER.

## Conversion

1. Inflate the `.fits.gz` file.
2. Parse the primary header. It must have SIMPLE = T, BITPIX = 8, NAXIS = 2,
   CTYPE Longitude/Latitude, and no BZERO, BSCALE or BLANK.
3. Copy the `NAXIS1*NAXIS2` data bytes unchanged to
   `samples/<id>/feature_code_u8/cr<NNNN>.u8`. Longitude runs fastest. The
   first row is latitude -90 deg.

Each map keeps its own shape (3947-4044 x 1992-2044). The index records
`shape` = [NAXIS2, NAXIS1], `car_rot`, `date_obs`, `datatyp`, `era`, `mapper`,
`mediasrc`, `cdelt1`/`cdelt2`, the code histogram, min/max, and the sample and
source SHA-256.

## Validation

- `download.sh`:
  - checks the exact size;
  - decodes the full gzip stream and checks its CRC;
  - checks the primary header, the pinned shape and that CAR_ROT matches the
    filename;
  - checks the code set is a subset of {0,2..13};
  - checks the pinned SHA-256 once one is recorded;
  - checks the rights evidence (see below).
- `build.sh` treats any violation as fatal. No file is skipped.
- `verify.sh` re-decodes every file with a separate decoder
  (`scripts/verify_samples.py`: raw zlib stream plus its own card parser) and
  compares the result byte for byte. It also checks:
  - index fields, histograms and SHA-256;
  - at least 4 codes per map and a mode share of at most 0.9;
  - the share of border code 12;
  - at least 8 codes overall, and no duplicate samples;
  - the manifest `sample_count` / `total_size_bytes`.

## License

**CC0 1.0, as declared by the data.gov catalog record** "Synoptic Maps
Composites Observed from McIntosh", harvested from NCEI's ISO record. The
originator is a NOAA (U.S. Government) laboratory.

- The NCEI ISO 19115-2 record
  `gov.noaa.ngdc.stp.solar_imagery:Composites_Synoptic_Maps_McIntosh` lists
  only `otherRestrictions`: a distribution-liability disclaimer and a citation
  request ("Cite As: Patrick S. McIntosh, NOAA Space Environment Laboratory
  (1964). Synoptic Maps Composites Observed from McIntosh. NOAA National
  Centers for Environmental Information. doi:10.7289/V5765CCQ").
- NCEI's `How_to_use_this_dataset_2024.pdf` says the digitized archive "is
  publicly available through" NCEI.
- The FITS headers carry no restrictive notice.

`download.sh` stores all four documents under `downloads/<id>/evidence/` and
checks the key phrases, including the CC0 URL on the data.gov page.

Caveats:
- The Level-3 digitization was done by the HAO/NCAR project (NSF-funded). Its
  rights statement is the NCEI/data.gov record.
- data.gov's `accessLevel` field reads "non-public". That contradicts the
  anonymous public distribution and looks like an artifact of how the
  `otherRestrictions` code was harvested.

## Novelty

These are hand-cartographed maps of solar magnetic polarity, coronal holes,
polarity-inversion lines and filaments in Carrington coordinates. The nearest
local material is `jsoc_hmi_sharp_patch_masks_u8`, which holds machine
confidence codes on small CCD patches.

A Strict v2 pre-screen ran on the 5 probe maps on 2026-12-16:

- Verdict: OK, not redundant.
- Nearest family: `encode_roadmap_chromhmm18_state_bins_u8` (fdist 0.316,
  d_bf about 1.0). Next: `dc_lidar_classification_u8` (fdist 0.46).
- best_bf: 77.7. Mode share: 0.54.

## Files

- `discover.sh`: listing, HEAD and 32 KiB range probes, writes `sources.tsv`.
  It is not called by `download.sh`.
- `download.sh`, `build.sh`, `verify.sh`.
- `scripts/mcintosh_fits.py`: select, header, validate and build.
- `scripts/verify_samples.py`: the independent verifier.
