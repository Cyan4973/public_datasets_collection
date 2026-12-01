# DMSP-OLS night-time visible DN uint8 development

## Outcome

Accepted `worldbank_len_dmsp_ols_night_vis_u8`.

The recipe collects uncalibrated low-light visible digital numbers from the DMSP F18 Operational Linescan System, the photomultiplier-tube (PMT) channel at night. It takes 12 whole nightly orbit segments of 2013 from the World Bank Light Every Night archive.

This is the first DMSP-OLS and the first night-time-lights material in the corpus at any width, locally or downstream. Its content differs from the existing 8-bit `sat_radiance_raster` families (Landsat MSS DN, Statlog Landsat, THEMIS IR mosaic), which are daytime reflectance or thermal-IR imagery. Here the signal is:

- a 6-bit quantized low-light signal;
- city lights and gas flares saturating at 63;
- moonlit cloud and snow at mid DN;
- dark-scene noise at a few DN;
- an along-orbit gain that follows lunar illumination.

Measured breadth (zlsim) is OK. The nearest family is `noaa_asos_1min_pg1_wind_speed_u8`, at feature distance 0.0466 but compression loss 0.136, so it is not compression-equivalent.

## Source and rights

- Source: the public anonymous S3 bucket `s3://globalnightlight` (us-east-1, not requester-pays), prefix `F182013/`, layer `<F18YYYYMMDDhhmm>.night.OIS.vis.co.tif`.
  - Producers: NOAA NCEI OIS ("OLS Interleaved Smooth") data, regridded by the University of Michigan to 30-arcsec cloud-optimized GeoTIFFs.
  - S3 LastModified: 2021-01-16.
- Pinned objects: 12 files, 353,305,788 bytes. Each has a pinned size, a single-part ETag (equal to its MD5), the IFD0 width and height, and a grid corner (`sources.tsv`). Per-file SHA-256 is recorded in `download_plan.tsv`.
- License: CC BY 4.0.
  - The World Bank dataset terms state that datasets "are provided to you under a Creative Commons Attribution 4.0 International License (CC BY 4.0)" unless labelled otherwise.
  - The AWS Open Data registry entry says the data are "openly available under the terms of the World Bank's open data license". Its License field reads "World Bank Open Database License (ODbL)" but links the CC BY 4.0 legal code. The mislabel is documented in the manifest.
  - The underlying DMSP-OLS data are US-government data from the NOAA NCEI archive, so the World Bank third-party carve-out does not apply.
- Personal data: none. This is coarse night-time satellite imagery.

## Shape and conversion

Each natural record is one nightly orbit-segment COG. Its file layout:

- a classic little-endian TIFF written by IDL 8.5.1 in GDAL COG layout;
- IFD0 holds uint8 data in one band, LZW-compressed with predictor 1, in 256x256 tiles;
- the grid is WGS84 lat/lon at 1/120°;
- six overview IFDs follow;
- there is no GDAL_NODATA tag.

The OpenNightLights README documents the `.vis.co.tif` band as DN in [0, 63], with no-data value 255.

The pure-stdlib decoder works in four steps:

1. It LZW-decodes every IFD0 tile, using TIFF early change and accepting the libtiff EOI-at-old-width trailer.
2. It clips edge tiles to W x H. The upstream edge padding is 0, so this step prevents fake DN 0 values.
3. It drops 255.
4. It writes each segment's remaining DN in row-major order (north to south, west to east) as one raw uint8 sample.

Values are otherwise unchanged. The grid shape and fill count are recorded per sample in `samples.jsonl`.

Segment selection follows a fixed rule in `scripts/select_segments.py`, logged in `selection_log.tsv`:

- For month m, take the first segment on the 15th starting at or after 2(m−1) h UTC.
- The candidate must have an overview-estimated mode share of 0.30 or less and 40–95 M valid pixels.
- All 12 first candidates passed.

The rotation spreads grid west edges across all longitudes. Lunar age runs from about 3 days (January) to about 13 days (December).

Values come from nearest-neighbour regridding of ~2.7 km OLS smooth pixels onto a ~0.9 km grid. Runs of equal DN are therefore upstream structure, not interpolation. On the full F18201309151618 grid:

- 76% of pixels equal the pixel above, and 79% equal the pixel to the left;
- 0 of 15,962 data rows repeat the previous row;
- there are 0 holes inside the swath.

## Accepted output

- Primary samples: 12, one per month of 2013.
- Primary values and bytes: 887,382,240.
- Minimum sample: 54,565,471 values (F18201307151335).
- Median sample: 78,268,932 values.
- Maximum sample: 91,479,085 values (F18201310151844).
- Value range: 0–63 in every sample. All 64 DN are present in every sample, and no value exceeds 63.
- Most common DN: 7.0–13.4% of a sample (DN 1–6).
- Saturated DN 63: 0.11–1.48%.
- DN 0: 0.12–1.46%, with no zero run of 256 or more.
- Grid fill dropped as no-data: 63.9–73.6% per segment.
- Sample count is limited by the cap. Whole segments average ~74 M values, and a second segment per month would exceed 1e9 bytes. Segments are never cropped or tiled.

## Judge checks

- `python3 tools/autocollect/gate.py staging/worldbank_len_dmsp_ols_night_vis_u8` gave gate PASS with no warnings: 12 samples, median 78,268,932 values, widths [8].
- I ran `bash staging/worldbank_len_dmsp_ols_night_vis_u8/verify.sh` myself; it exited 0. Its checks:
  - the self-test passed;
  - all 12 segments re-derived through the separate full-grid path are byte-equal to the samples;
  - 24 tiles per segment matched the bit-serial reference decoder;
  - the GDAL-written IFD1 overview matched exactly on every segment (0 mismatches over 13.6–22.9 M non-fill pixels each).
- I wrote an independent TIFF IFD parser and dict-based LZW decoder and ran it on F18201307151335. It reproduced the sample's first 256-row band (306,873 values, prefix) and last band (1,913,417 values, suffix) byte for byte. The tags confirm IDL 8.5.1, no predictor, no nodata tag and the 30-arcsec WGS84 grid.
- Standard-library byte inspection of all 12 samples covered histograms, zero and saturation runs, lag-1 equality (0.65–0.81) and zlib-6 ratio (0.17–0.28). On one full grid I also measured 2-D neighbour equality, repeated rows and inner holes. Nothing was degenerate, proxy-like or concatenated.
- build.sh and verify.sh read only local files; dmsp_cog.py has no network code. No credentials appear in any script.
- I opened the licence evidence myself: the World Bank dataset terms (CC BY 4.0), the AWS registry YAML (ODbL label linked to CC BY 4.0) and the OpenNightLights README (no other terms; data sourced from NOAA NCEI).
- `novelty.py` found no DMSP, night-lights or Light Every Night family in `datasets/`, the registry, the ledger or downstream. The only DMSP hit is the F17 SSMIS sea-ice CDR, a different instrument and quantity. Satellite imager DN rasters exist at 8 bits, so the novelty is labelled new_source, not new_modality.
