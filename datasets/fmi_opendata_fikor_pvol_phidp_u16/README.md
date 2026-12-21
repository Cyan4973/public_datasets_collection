# fmi_opendata_fikor_pvol_phidp_u16

Native uint16 **total differential phase (PHIDP)** codes from FMI's Korpo
(`fikor`) Vaisala WRM200 C-band dual-polarization weather radar. The source is
the raw ODIM_H5 2.3 polar volumes (`PVOL`) in the anonymous AWS Open Data
bucket `fmi-opendata-radar-volume-hdf5`, licensed CC BY 4.0. There is one
sample per volume scan: the PHIDP moment of all 13 sweeps, concatenated in
`dataset1..dataset13` order, each sweep as 360 rays x nbins gates in stored
row-major order.

- Coding: `PHIDP_deg = 0.005493331705679495 * code - 0.005493331705679495`
  (360/65535 deg per code). `0` = undetect, `65535` = nodata. The codes are
  emitted unchanged.
- 32 volumes x 1,699,200 gates = 54,374,400 values, 108,748,800 bytes.
- Download: 32 files, 1,197,242,882 bytes. The kept-to-downloaded ratio is
  about 1:11 because each file carries 16-19 moments and only PHIDP is kept.
  There is no leaner per-moment product.

## Selection (volumes.tsv, resolved by discover.sh + scripts/discover.py)

The bucket rotates through three scan tasks every 5 minutes (per-hour file
sizes of roughly 26/44/31 MB at :00/:05/:10, then repeating). Only the
**:15 slot** is used. Every pinned volume must have exactly this 13-sweep
signature (elangle deg, rays, gates), or download and build fail:

```
0.5/360/500 0.7/360/500 1.5/360/500 3.0/360/500 5.0/360/459 9.0/360/256
2.0/360/248 7.0/360/248 11.0/360/210 15.0/360/155 25.0/360/95 45.0/360/57
0.4/360/992
```

360 one-degree rays per sweep; 500 m gates (where/rscale) in dataset1-12 and
125 m gates in dataset13 (0.4 deg, 992 gates); dataset1-6 use a 2.0 us pulse
at PRF 570 Hz, dataset7-13 a 0.8 us pulse at dual PRF 1200/900 Hz
(how/pulsewidth, highprf/lowprf).

All 32 selected volumes were range-probed for this signature on 2026-12-21.
Probes also confirmed it in 2023-08, 2023-09, 2024-01 and 2024-04. Outside
2023-04..2024-08 the size pattern changes (early 2023 is smaller, and from
2024-09 the :05/:10 slots coincide), so that period is excluded.

Undetect share depends on echo coverage. File size is a good proxy for it.
Calibration probes (full PHIDP decode via range requests) gave:

| :15 volume | file MB | PHIDP undetect share |
|---|---|---|
| 2023-08-28 09:15 | 41.4 | 0.305 |
| 2024-01-22 12:15 | 36.0 | 0.471 |
| 2024-02-13 19:15 | 37.2 | 0.416 |
| 2023-09-15 23:15 | 32.0 | 0.592 |
| 2023-06-17 05:15 | 30.9 | 0.646 |
| 2024-01-24 08:15 | 29.0 | 0.690 |
| 2023-08-07 00:15 | 26.4 | 0.760 |
| 2024-04-29 21:15 | 27.0 | 0.786 |

The selection rule is:

1. Keep :15-slot keys dated 2023-04-01..2024-08-31 with size >= 30,500,000
   bytes. That leaves 922 files on 151 days.
2. Keep the largest file per day.
3. Round-robin over the 17 calendar months. Each round takes from every month
   its largest remaining day that is at least 3 days from every chosen day,
   until 32 volumes are chosen.

The result spans all seasons, including winter precipitation in
Nov-Feb, with one volume per day and no consecutive scans of the same storm.
(2023-06-17 is a calibration probe only; it is not pinned.) The smallest pinned file
(2023-06-22 03:15, 33.0 MB) decodes to 58.5% undetect. Across the 32 built
samples the undetect share is 30.5%-58.5% and the nodata count is 0.
build.sh and verify.sh reject any sample above 75%.

## Decoding

`scripts/odim_h5.py` is a pure-stdlib HDF5 reader for exactly this subset:

- superblock v0 and v1 object headers, with continuation messages
- symbol-table groups (TREE/SNOD/HEAP) and v1/v2/v3 attribute messages
- layout v3 chunked datasets with a v1 chunk B-tree

The repository's `h5lite.py` rejects these files because it expects OHDR
headers. Chunks are 20x20 and deflate-compressed. Any other filter (for
example shuffle) is rejected. Edge chunks are cropped to the dataspace,
because many gate counts (459, 57, 155, 210, 248, 256, 992) are not multiples
of 20. `scripts/phidp.py` selects the moment by `what/quantity == 'PHIDP'`,
never by index (it is `data11` in datasets 1-6 and `data9` in 7-13). It then
asserts gain, offset, nodata and undetect.

- `scripts/selftest.py` (run by build.sh and verify.sh) writes synthetic
  ODIM-like files with `scripts/synth_odim.py`. The test files cover:
  - odd dimensions and garbage-padded edge chunks
  - a two-level out-of-order chunk B-tree and split object headers
  - PHIDP stored at a different `data<k>` index in each sweep

  It checks a byte-exact decode, and that a wrong signature, gain, shuffle
  filter, big-endian datatype, foreign radar, or truncated file is rejected.
- `scripts/verify_phidp.py` re-derives every sample through its own
  group-walk and chunk-placement code (array-based), not through
  `read_u16_2d`/`extract_volume`.
- Authoring cross-check (calibration volume, not pinned): the PHIDP payload of 2023-06-17 05:15 decoded via HTTP
  range requests gave sha256 `c46d0a14b4d08d4e…` through both the build path
  and the verify path. 2024-02-13 19:15 gave `1437e5184d9da726…` through the
  build path.

## Scripts

- `download.sh` runs a one-byte liveness GET, then fetches each pinned key
  with `curl -C -` into `.part` files with stall detection. Each file is then
  validated by `scripts/validate_download.py`: exact size, recomputed 8 MiB
  multipart ETag, HDF5 signature, and a full PHIDP decode with all checks.
- `build.sh` runs the self-test, then `scripts/build_phidp.py`. Samples go to
  `samples/<id>/fikor_pvol_phidp_codes_u16/fikor_<YYYYMMDDHHMM>_phidp.u16`.
  The index rows include the source key, sweep layout, undetect/nodata counts,
  distinct codes, min/max (from the stored uint16) and sha256.
- `verify.sh` runs the self-test, then `scripts/verify_phidp.py`.
- `discover.sh` documents the listing and selection. It is not needed to
  reproduce the data.

## Notes and caveats

- Nearest local families:
  - `fmi_radar_ppi_vrad_u8` and `fmi_radar_ppi_hclass_u8`: same radar, but a
    different bucket (GeoTIFF), Cartesian QC products, 8-bit, and different
    quantities.
  - `unidata_nexrad_level2_khgx_beryl_zdr_u16`: S-band ZDR, 10-bit codes
    2..1058.

  PHIDP uses the full 16-bit range: it accumulates along range, and the
  system offset sits near 270-290 deg.
- Only PHIDP is collected. Sibling moments from the same files (VRADH, ZDR,
  KDP, RHOHV, ...) are deliberately not added.
- Undetect zeros remain a large share of every sample (30.5%-58.5% in the built samples). That is
  the native radar coding of gates without echo.
