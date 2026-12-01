# Sentinel-3 OLCI L2 WFR OC4Me chlorophyll-a, native uint8 codes

`mpc_sentinel3_olci_wfr_chl_oc4me_u8` collects the `CHL_OC4ME` raster of 36
complete Sentinel-3A/3B OLCI Level-2 water, full-resolution (OL_2_WFR)
granules. Each 3-minute open-ocean frame becomes one sample. The data comes
from the Microsoft Planetary Computer mirror of the EUMETSAT products.

## Material

- **Quantity:** near-surface chlorophyll-a (algal pigment) concentration from
  the OC4Me maximum-band-ratio algorithm, at 300 m full resolution.
- **Encoding (producer-native):** uint8 code `c` with
  `log10(chl [mg m-3]) = 0.015748031437397003 * c - 2.0`, i.e. 2/127 per code
  in log10 space. Codes 0..254 cover about 0.01..100 mg m-3. `255` is
  `_FillValue` (land, cloud or unretrieved). The codes are emitted verbatim,
  with no conversion to mg m-3 and no masking.
- **Sample:** one granule = the full `[rows][4865]` raster (rows = 4090 or
  4091, as stored), C order, about 19.9 MB per sample. The raster is never
  tiled or cropped.
- **Homogeneity:**
  - one variable (`CHL_OC4ME`) and one producer (EUMETSAT MAR)
  - one processor and baseline: `IPF-OL-2 07.06`, `OL__L2M.003.05.01`,
    checked on every file
  - one timeliness class (NT), one code lattice, one FR geometry
  - Sentinel-3A and 3B carry identical instruments and use the same
    processing
  - excluded: CHL_NN, TSM, reduced-resolution WRR, NR timeliness and other
    baselines
  - `CHL_OC4ME_unc` sits in the same file but is not emitted

## Selection (discover.sh, 2026-11-30)

`discover.sh` runs one STAC search per calendar month from 2024-12 to 2025-11
on `sentinel-3-olci-wfr-l2-netcdf`. Each search requires:

- `s3:saline_water >= 80`, `eo:cloud_cover <= 20`, NT timeliness
- `s3:land == 0`, so there is no coast or land in the frame
- an href ending `_MAR_O_NT_003.SEN3/chl_oc4me.nc`
- shape `[4090|4091, 4865]`

From each month it takes 3 granules: 2×S3A + 1×S3B and 1×S3A + 2×S3B in
alternate months. Within each platform the picks are evenly spaced over UTC
time of day, which for these sun-synchronous daytime frames means spread over
longitude, so different ocean basins. The result is 18 S3A + 18 S3B granules
covering all seasons. Between 22 and 107 granules per month were eligible.
`discover.sh` also confirmed by HEAD request that blob Content-Length and
Content-MD5 match the STAC `file:size` and `file:checksum`. 128 KiB header
range reads confirmed the baseline and processor attributes on all 36 files.
Everything is pinned in `download.sh`: 497,400,570 bytes in total.

## Fill policy

`255` stays in place. Measured on the 36 downloaded granules, the fill share
is 0.12–0.37 (median about 0.28), even though STAC cloud cover is ≤ 20 %.
The difference is structural. A sun-glint band at one swath edge (east or
west depending on geometry) reaches 45–67 % fill in the outer tenth of the
columns, and residual cloud and flagged pixels add to it. A first draft
threshold of 0.30, chosen before measuring, would have dropped 11 of 36
ordinary open-ocean frames for this structural reason, so the rule was set
after measurement. One rule applies identically in `build.sh` and
`verify.sh`: a granule whose fill share is above 0.40 is excluded whole and
listed in `filtered/<id>/build_summary.json`. At least 30 granules must
remain. Each
kept granule must also have:

- at least 50 distinct non-fill codes
- a median non-fill code in 20..200

## Scripts

- `download.sh`: anonymous Planetary Computer SAS (refreshed on retry), then
  resumable `curl -C -` with stall-based limits for each pinned
  `chl_oc4me.nc`. Each file must pass an exact size and MD5 check. It is then
  validated with `scripts/olci_chl.py validate`, which checks product_name,
  baseline, processor, dtype, shape, chunking, filters, fill, scale and
  offset.
- `build.sh`:
  1. Runs a synthetic self-test: an HDF5 image with a two-level v1 chunk
     B-tree whose leaves are in reverse order, shuffle+deflate chunks, and
     edge chunks on both axes, checked byte-exact.
  2. Decodes every file with `scripts/h5lite.py` (copied from the accepted
     SRAL recipe) and `scripts/olci_chl.py`.
  3. Writes `samples/<id>/olci_wfr_chl_oc4me_log10_code_u8/<item_id>.bin` and
     `index/<id>/samples.jsonl`. Each index row holds the shape, fill stats,
     code range and median, and sha256.
- `verify.sh`: `scripts/verify_chl.py` re-decodes every planned file on a
  second path (creation-order link lookup, streaming inflate, memoryview
  placement). It then:
  - re-applies the exclusion rule
  - byte-compares each sample
  - recomputes the statistics
  - checks the index rows against the manifest totals

## License

Copernicus Sentinel data legal notice (free, full and open; reproduction,
distribution and adaptation granted). Attribution: "Contains modified
Copernicus Sentinel data 2024-2025".
