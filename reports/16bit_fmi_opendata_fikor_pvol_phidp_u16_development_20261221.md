# FMI Korpo PVOL differential phase (PHIDP) uint16 development

## Outcome

Accepted `fmi_opendata_fikor_pvol_phidp_u16`. It contains native 16-bit total differential phase (PHIDP) codes from the FMI Korpo (`fikor`) Vaisala C-band dual-polarization weather radar. The codes come from the raw ODIM_H5 2.3 polar volumes in the AWS Open Data bucket `fmi-opendata-radar-volume-hdf5`.

This family is distinct from the accepted FMI recipes `fmi_radar_ppi_vrad_u8` and `fmi_radar_ppi_hclass_u8`. Those recipes use a different bucket (`fmi-opendata-radar-geotiff`), are processed Cartesian 0.5° PPI products, are 8-bit, and carry other quantities (Doppler velocity, hydrometeor class). It is also distinct from `unidata_nexrad_level2_khgx_beryl_zdr_u16`, an S-band ZDR with 10-bit codes. PHIDP accumulates along range in precipitation and wraps across the full 16-bit code range, so the high byte carries information.

This acceptance follows one repair cycle. The first judge found the data sound but asked for two factual manifest fixes: a pinned key range naming a key that is not pinned, and a gate spacing of 500 m claimed for every sweep. Both are fixed.

## Source and rights

- Source: FMI weather radar open data, volume bucket `fmi-opendata-radar-volume-hdf5` (eu-west-1). Access is anonymous HTTPS and not requester-pays.
- Objects: 32 pinned keys from `2023/04/25/fikor/202304250415_fikor_PVOL.h5` to `2024/08/09/fikor/202408092315_fikor_PVOL.h5`. Each is pinned by exact size and S3 multipart ETag (8 MiB parts, recomputed locally).
- Downloaded bytes: 1,197,242,882
- License: CC BY 4.0. The AWS Open Data Registry entry `datasets/fmi-radar.yaml` states "License: Creative Commons Attribution 4.0 International (CC BY 4.0)". It lists the resource "Volume data as HDF5, arn:aws:s3:::fmi-opendata-radar-volume-hdf5", which is this exact bucket.

## Shape and conversion

One natural record is one ODIM_H5 PVOL file, which is one volume scan of the :15-slot 13-sweep task. The sample is the PHIDP moment of all 13 sweeps, concatenated in `dataset1..13` order, each sweep 360 rays × nbins gates in stored row-major order.

The pinned sweep signature (elangle°/rays/gates) is:

```
0.5/360/500 0.7/360/500 1.5/360/500 3.0/360/500 5.0/360/459 9.0/360/256
2.0/360/248 7.0/360/248 11.0/360/210 15.0/360/155 25.0/360/95 45.0/360/57
0.4/360/992
```

- dataset1-12 have 500 m gates; dataset13 has 125 m gates.
- dataset1-6 use a 2.0 µs pulse at PRF 570 Hz; dataset7-13 use a 0.8 µs pulse at dual PRF 1200/900 Hz.

The moment is selected by its `what/quantity == 'PHIDP'` attribute (`data11` in dataset1-6, `data9` in dataset7-13). The recipe asserts gain 0.005493331705679495, offset −gain, nodata 65535 and undetect 0. A pure-stdlib HDF5 reader decodes the data: superblock v0, v1 object headers, symbol-table groups, v1 chunk B-tree, and 20×20 deflate chunks with edge chunks cropped. The codes are written unchanged as little-endian uint16. Undetect zeros are the native coding of gates without echo and are kept as stored.

Volumes are selected by a deterministic rule in `scripts/discover.py`:
1. Keep :15-slot keys dated 2023-04..2024-08 with size ≥ 30.5 MB (file size tracks echo coverage).
2. Keep the largest file per day.
3. Round-robin over the 17 months, with chosen days at least 3 days apart.

## Accepted output

- Primary samples: 32
- Primary values: 54,374,400
- Primary bytes: 108,748,800
- Values per sample: 1,699,200 (minimum, median and maximum)
- Undetect share per sample: 30.5%-58.5%; nodata count: 0
- Distinct codes per sample: 18,232-40,837, range 0..65534
- Aggregate SHA-256 of the samples in index order: `e36f1fb3b8ab26c974bc4aab2d70355d7c1fc2f35aa230ebea9d055505159d33`
- Strict v2: STRONG. The nearest family is `local:gavo_hdap_walz_photographic_plate_scans_u16` (fdist 0.70, d_bf 0.63, c_top3 0.65), and gap_pct is 0.11. The redundant, sibling, fill and interleave lists are empty.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself and it passed. The self-test passed, all 32 samples were re-derived and matched, and the index stats and manifest totals match.
- **Repair applied:** the resource `version` key range now ends at `202408092315_fikor_PVOL.h5`, the latest pinned key. No `0821` or `08-21` text remains anywhere in the recipe. `semantic_meaning` and the README now give 500 m / 125 m gates and the correct pulse and PRF per sweep group.
- **Independent decode:** I wrote my own HDF5 walker, which imports no recipe code. It reproduced 8 samples byte for byte (2023-04-29, 2023-05-02, 2023-07-16, 2023-09-13, 2023-11-22, 2024-03-15, 2024-06-30, 2024-08-09). These are disjoint from the 5 checked in the first round, so 13 of 32 are now independently confirmed. The walker also confirmed from source attributes: NOD:fikor, H5rad 2.3, `where/rscale` 500/125 m, `how/pulsewidth` 2.0/0.8 µs, and `highprf/lowprf` 570/570 and 1200/900 Hz.
- **Bytes:**
  - Nonzero medians are 268-286 deg (the system offset), and p99 is up to 354 deg.
  - Sample 2023-11-22 wraps across 0/360 deg.
  - The median gate-to-gate step is 1.5-4.2 deg.
  - There are 149,760 nonzero rays, and none repeats within or across samples.
  - zlib ratios are 1.62-2.47x.
- **Selection:** I re-ran `scripts/discover.py` on 732 cached daily listing pages, and its output is identical to `volumes.tsv`.
- **Rights:** I fetched the registry YAML myself; it names this exact bucket under CC BY 4.0. The scripts contain no credentials.
- **Novelty:** I ran novelty.py with a URL-parse guard, because one stored corpus URL is malformed. The bucket and PHIDP terms match nothing else locally, in the registry, in the ledger or downstream. The breadth keys match one recipe with the same measurement type (KHGX ZDR) and none with the same instrument line or archive.
