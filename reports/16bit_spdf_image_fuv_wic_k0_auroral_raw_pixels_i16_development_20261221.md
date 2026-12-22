# IMAGE FUV WIC K0 raw pixel frames int16 development

## Outcome

Accepted `spdf_image_fuv_wic_k0_auroral_raw_pixels_i16`: native `CDF_INT2` `WIC_PIXELS` frames from NASA IMAGE's Far Ultraviolet Wideband Imaging Camera (WIC), key-parameter product `im_k0_wic` v01. Each sample is one ~124 s spin snapshot, a 256x256 stored raster of raw camera digital words showing Earth's auroral oval and dayglow in the N2 LBH band (140-190 nm), taken from high elliptical orbit.

This is the first IMAGE FUV product in the corpus at any width. The only other space-borne auroral imager in the corpus is `spdf_polar_vis_earth_camera_compressed_counts_u8`, a different mission and instrument stored as 8-bit quasi-log onboard-compressed codes. The 16-bit `raw_space_frame` members (IRIS, TRACE, SECCHI COR2, Mastcam-Z, Cassini VIMS) are solar, planetary or astronomical cameras. Strict v2 verdict: OK.

## Source and rights

- Source: 18 whole daily `im_k0_wic_YYYYMMDD_v01.cdf` files, fetched from NASA's anonymous HDRL/HelioCloud S3 mirror of SPDF/CDAWeb (`gov-nasa-hdrl-data1/spdf/cdaweb/data/image/fuv/wic_k0/`).
- Days: 20000710, 20000905, 20001101, 20010414, 20010815, 20011229, 20020305, 20020630, 20021230, 20030703, 20030919, 20031231, 20040313, 20040624, 20040921, 20050115, 20050710, 20051001.
- Download size: 1,223,936,194 bytes. Each file is pinned by key, size, S3 multipart ETag and LastModified (2025-03-22).
- License: CC0-1.0.
  - The SPASE record `spase://NASA/DisplayData/IMAGE/FUV/WIC/PT124S` (sha256 `e600c7e5...7db5b`) puts AccessRights Open and Rights CC0-1.0 inside the product's own AccessInformation blocks (SPDF wic_k0 directory and CDAWeb ProductKey IM_K0_WIC).
  - DataCite 10.48322/ckgq-x390 lists `cc0-1.0`.
  - The CDF `Rules_of_use` attribute is empty.
  - Acknowledge PI S. B. Mende (UC Berkeley SSL) and SPDF.

## Shape and conversion

- Format: single-file, uncompressed CDF v2.6 in network byte order. All 25 variables are rVariables, with rDimSizes 256x256.
- Reader: `scripts/cdf26r.py`, a pure-stdlib reader that walks CDR -> GDR -> rVDR chain -> VXR tree (nested and chained) -> VVR. It clips VVR blocks pre-allocated past MaxRec. CPR/CVVR records, sparse records, zVariables, coverage gaps and truncated files are hard errors.
- Each selected record (131,072 bytes) is unpacked as 65,536 big-endian int16 values in stored row-major order and written as little-endian int16. Nothing is cropped, rescaled or reordered.

A record is eligible when:
- HV_MCP >= 1000 V. Camera-off and ramp records are dark bias frames, a different regime.
- DATA_QUAL == 1.
- EPOCH lies inside the file's day and increases monotonically.
- It has no negative pixel. FILLVAL -32768 never occurs in these days; the negatives are int16 wraparound of over-range bright peaks.
- It has no all-zero row. Telemetry dropouts appear as 16-row zero blocks.
- It has at least 256 distinct values.

From each day's eligible records, 160 are kept at `eligible[floor(j*m/160)]`; each day offered 262-617 eligible records.

## Accepted output

- Primary series: `wic_pixels_i16` (int16, little-endian, shape [256, 256])
- Primary samples: 2,880 (18 days x 160)
- Primary values: 188,743,680
- Primary bytes: 377,487,360
- Sample size: 65,536 values (131,072 bytes) each
- Value range: 0..32,688. 2,560 frames have min 0 because of the out-of-field wedge (from 2000-11-01 on); the 320 frames from 2000-07/09 have min ~335-545.
- Frames with pixels above the nominal VALIDMAX 16384: 400
- Overall zero share: 3.19%
- Epoch span: 2000-07-10T01:48:47.706 to 2005-10-01T23:48:30.306
- Aggregate decoded SHA-256 (index order): `24493b5770d7a30a4f4ddb0746dddf2d04f55a0ac90be172af3462cd46cdb67c`
- Strict v2: best_bf 1.909 (top op zl.sparse_num), gap -1.32%. Nearest family `canoe_ouster_os1_128_ambient_nir_u16` (fdist 0.274, d_bf 0.20, c_top3 0.21), not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0, 2,880 samples, byte-exact against an independent re-decode of all 18 CDFs, 160 per day. `build.sh` uses only local files (no network calls in build, verify or the scripts), and the build log shows all 14 parser self-test cases passing.
- **Parser offsets:** checked against the CDF v2 internal layout (GDR rDimSizes +60, rVDR name +64, VVR data +8, AEDR value +48, ADR name +52).
- **CDF attributes:** dumped from 20030703 myself: CATDESC 'Raw image of LBH aurora', UNITS 'digital words', VALIDMIN 0, VALIDMAX 16384, FILLVAL -32768, Logical_source im_k0_wic, Rules_of_use empty.
- **Bytes, per-day statistics:** 3 frames per day on all 18 days. Offset ~335-550 DN, night medians ~300-700, dayside medians 3,000-9,000. Neighbour differences are equal horizontally and vertically, confirming the 2-D layout. A coarse block map shows the Earth disk and auroral structure.
- **Values above 16384:** the histogram is continuous across 16384, and the 32,688 maximum is the centre of a smooth PSF-shaped blob. This is genuine signal, not a flag bit.
- **Negative-pixel rejects:** 20020630 r290 has 60 negatives and no FILLVAL, inside a smooth peak (-16828 = 48708 read as unsigned). This confirms wraparound; dropping these frames is a conservative, documented policy. Kept frames lie in 0..32688, so their bits are identical as i16 or u16.
- **All-zero-row rejects:** on 20050115 (214), 20001101 (119) and 20040313 (78) they are 16-row-aligned zero runs, i.e. genuine telemetry dropouts.
- **Near-duplicates:** consecutive kept frames share only 117-1,135 identical nonzero pixels out of 65,536 (mean abs diff 68-1,235 DN).
- **Rights:** I fetched the SPASE XML (sha256 matches the manifest) and the DataCite record; both state CC0-1.0 for this exact product.
- **Novelty:** `novelty.py --terms` matches only this staging recipe for the WIC-specific terms. The `--url` mode crashed on an unrelated malformed corpus URL, so I grepped manifests, the registry and the ledger by hand: no `image/fuv` or `wic_k0` path. In `--type raw_space_frame`, same_instrument_line and same_archive_collection both return 0.
- **Homogeneity:** one instrument, product, variable and unit. MCP HV drifts 1137-1216 V across the mission, and the mask wedge widens 12 -> 19 columns. Both are layout or gain maintenance within one regime.
