# Landsat-5 TM Collection-1 L1TP band-6 thermal DN uint8 development

## Outcome

Accepted `gcp_landsat_c1_tm_b6_thermal_dn_u8`. It holds complete Landsat-5
Thematic Mapper band-6 thermal-infrared (10.40-12.50 um) scene rasters from
USGS Collection 1 Level-1 L1TP Tier 1 products, as hosted in the Google Cloud
public bucket `gcp-public-data-landsat`. Values are the source-native uint8
calibrated, quantized DN (QUANTIZE_CAL 1..255). The fill value 0 outside the
rotated footprint is kept in place.

The nearest families in the corpus:
- `mpc_landsat_c2_l1_mss_dn_u8`: the same USGS archive and rights chain, but
  a different instrument (MSS), reflective bands, and a 60 m grid.
- `noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8`: 8-bit longwave-IR
  brightness counts, but global geostationary mosaics at about 8 km.
- `nasa_pds_themis_ir_mosaic_u8`: 8-bit thermal-IR mosaics of Mars.
- `mpc_aster_l1t_tir_u16`: Earth TIR scene radiance DN at 90 m, 12-bit in
  uint16.
- `mpc_goes18_abi_cmi_c13_fulldisk_u16`: geostationary IR brightness
  temperature at 16 bits.

Novelty is labelled `new_content_same_modality`. The card's `new_source`
overclaims: thermal-IR satellite rasters already exist at 8 bits (GMGSI,
THEMIS) and 16 bits (ASTER TIR, GOES C13). The USGS Landsat archive is also
already a source, through MSS. The recipe README's sentence that the corpus
"has no thermal-infrared satellite band raster at any width" is wrong. This
report supersedes it.

What the family adds is a high-resolution thermal Earth-observation regime:
120 m detector samples cubic-convolution resampled by USGS onto a 30 m grid.
This gives smooth, low-amplitude, scene-varying fields with a serrated
scan-line footprint edge. On the bytes, Strict v2 is STRONG.

## Source and rights

- **Source:** anonymous HTTPS objects
  `https://storage.googleapis.com/gcp-public-data-landsat/LT05/01/<path>/<row>/<product>/<product>_{B6.TIF,MTL.txt}`.
- **Pinned objects:** 17 product IDs, 34 objects, 128,657,540 bytes. For each
  object, `sources.tsv` pins the size, the GCS md5Hash and the generation.
  SHA-256 receipts are written at download time. Collection 1 is deprecated
  by USGS, so any drift is fatal.
- **Selection:** 17 fixed WRS-2 path/rows chosen for contrasting thermal
  regimes, each with its own target months. Within a site the rule is
  mechanical: Landsat-5 TM C1 L1TP T1 only, then the lowest MTL CLOUD_COVER,
  then the highest SUN_ELEVATION, then the product ID. 736 candidate MTLs were
  read. Realized cloud cover is 0-5%.
- **License:** public domain (USGS).
  - The USGS-managed AWS Open Data Registry entry "USGS Landsat" says:
    "There are no restrictions on Landsat data downloaded from the USGS; it
    can be used or redistributed as desired."
  - The USGS data policy, Public Imagery section, says: "Most of the satellite
    images supplied by U.S. Federal civil agencies are public domain (such as
    Landsat or ASTER). … All public domain imagery may be used, shared,
    transferred, or redistributed without restriction."
  - Both documents were captured with HTTP 200 in the driver's run,
    phrase-checked and SHA-256-pinned. The Google Cloud page naming the
    bucket as USGS/NASA Landsat Collection 1 is captured as provenance only.
- **Citation:** Landsat 4-5 TM Collection 1 Level-1, USGS,
  doi:10.5066/F7N015TQ.

## Shape and conversion

Each natural record is one scene's band-6 GeoTIFF:
- classic little-endian TIFF with one IFD;
- uint8, BlackIsZero;
- LZW with Predictor 2, in 256 × 256 tiles.

The pure-stdlib decoder does four steps:
1. LZW-decodes every tile (MSB-first, early change).
2. Undoes the horizontal predictor per tile row.
3. Crops edge-tile padding.
4. Writes the result row-major (north to south, west to east).

The raster shape equals the MTL `THERMAL_LINES × THERMAL_SAMPLES`
(6921-8241 rows × 7751-8651 columns). There is no rescaling, conversion to
radiance or brightness temperature, reprojection, resampling or masking.

Fill 0 and the calibration floor DN 1 stay in place; DN 1 occurs mostly
along the serrated footprint edge. Four scenes each have one tile out of
about 900 with a few trailing LZW codes after the tile is full and no
end-of-stream code. Both recipe decoders stop at the full tile buffer, as
libtiff does. These tiles are counted in the index as `overlong_lzw_tiles`.

## Accepted output

- Series: `tm_b6_thermal_dn_u8` (primary, native_numeric, uint8)
- Samples: 17
- Primary values and bytes: 985,858,807
- Minimum sample: 54,216,151 values
- Median sample: 56,451,451 values
- Maximum sample: 71,292,891 values
- Download: 34 objects, 128,657,540 bytes
- Fill fraction: 32.34% overall, 27.3-45.3% per scene
- Valid DN range: 1..255 (DN 255 only in North Slope, 3 px, and Everglades,
  1 px)
- Distinct valid values: 90-251 per scene
- Neighbour coherence: 0.017-0.066
- Acquisitions: 1992-08-10 .. 2011-08-31
- Overlong LZW tiles: 4 in total, one each in amazon_manaus, iowa_cropland,
  central_australia and highveld
- Aggregate digest: `52b77a55178b616a1de438629abc2ef6380c99d90445755829210cc8ce4d9f82`
  (SHA-256 of the per-sample SHA-256 values concatenated in product-ID order)
- Strict v2: STRONG
  - nearest neighbour `fmi_radar_ppi_vrad_u8`: fdist 0.342, d_bf 69%
  - production gap -19.1%
  - top operation `zl.delta_int`, best ratio 6.05
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself and it passed: 17/17 samples, 985,858,807
  bytes, overall fill 0.3234. It byte-compares each sample with a second,
  separately written decoder and recomputes the statistics.
- **Reference decoder:** using the system libtiff 5.8 through ctypes, I
  called `TIFFReadEncodedTile` on every tile of all 17 source B6 files, then
  stitched and cropped. Every sample is byte-identical to libtiff's output,
  with zero differing bytes and zero short tile reads. This includes the four
  scenes with an overlong tile, so the libtiff-semantics claim is confirmed.
  The builder had not compared against a reference decoder.
- **Physical sanity:** I converted DN percentiles to brightness temperature
  using the MTL constants. RADIANCE_MULT 0.055375, ADD 1.18243, K1 607.76 and
  K2 1260.56 are identical in all 17 MTLs. Median brightness temperatures:

  | Scene | Median BT | Note |
  |---|---|---|
  | Sanjiang, February | -12.2 C | |
  | Himalaya, November | 10.9 C | p1 -17.2 C |
  | Great Basin, January | 9.5 C | |
  | Amazon, August | 25.0 C | |
  | Sahara, April | 34.9 C | |
  | Colorado desert, June | 45.9 C | p99 49.9 C |

  The values match each scene's season and landscape.
- **Rights:** I read the captured AWS registry YAML License field and the
  USGS data-policy Public Imagery paragraph in context. Both cover USGS
  Landsat imagery. There are no credentials or personal data.
- **Novelty:** I ran `novelty.py` with term searches, `--vocabulary` and
  `--type/--instrument/--archive`. There is no existing Landsat TM or
  thermal-band Landsat raster. `landsat_scene_cloud_cover_f64` uses only the
  bucket's index CSV. Thermal-IR satellite rasters do exist (GMGSI u8, THEMIS
  u8, ASTER TIR u16, GOES C13 u16), so the novelty label is
  `new_content_same_modality`. The `--url` mode crashed on an unrelated
  malformed URL elsewhere in the corpus (a tool bug); the term and host
  searches cover the same ground.
- **Homogeneity:** one sensor, one band, one product level, one quantization
  lattice and identical calibration constants in every MTL.
- **Volume:** the sample count is limited by the 1 GB cap at full-scene
  records, consistent with the DEA fractional-cover and WOfS raster
  precedents.
- **Known documentation defect:** the README novelty paragraph overstates
  novelty, as described in Outcome. It is descriptive only and does not
  affect the data.
