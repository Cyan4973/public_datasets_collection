# NOAA GOES-16 GLM L2 LCFA per-event radiant energy codes (uint16)

Per-event optical radiant energy of every lightning event that the GOES-16
(GOES-East) Geostationary Lightning Mapper (GLM) reported over one contiguous
24-hour window. The window runs from 2024-05-19 17:00 UTC (DOY 140) to
2024-05-20 17:00 UTC (DOY 141), one full diurnal cycle. Each sample is the
complete `event_energy` vector of one 20-second L2 LCFA (Lightning Cluster
Filter Algorithm) NetCDF4 file, in file order, as the stored 16-bit packed
codes.

## Source

- Bucket: NOAA Open Data Dissemination (NODD) `noaa-goes16` on AWS, anonymous
  HTTPS, `GLM-L2-LCFA/{YYYY}/{DDD}/{HH}/OR_GLM-L2-LCFA_G16_s…_e…_c….nc`.
- Product: GOES-R GLM L2 "Lightning Detections: Events, Groups, and Flashes",
  operational (`production_environment = OE`), platform G16, instrument FM1.
  NCEI collection gov.noaa.ncdc:C01527, doi:10.7289/V5KH0KK6.
- Scope: the 4,320 20-s start slots from s20241401700000 to s20241411659400.
  Exactly one slot, s20241410321400 (2024-05-20 03:21:40), is absent upstream,
  which leaves 4,319 files and 2,137,521,948 bytes. The window starts at 17:00
  because DOY 140 has a distribution gap from 15:00 to 16:59 UTC: only 106 and
  11 files were published in those hours.
- `scripts/inventory.tsv` pins start code, key, size and the single-part MD5
  ETag of every file. Its SHA-256 is pinned in `scripts/glm_energy.py`.
  `discover.sh` rebuilds it from the 24 hourly ListObjectsV2 pages.

## License

The AWS Registry of Open Data entry for the NOAA GOES buckets
(`awslabs/open-data-registry/datasets/noaa-goes.yaml`) says: "NOAA data
disseminated through NODD are open to the public and can be used as desired.
… NOAA requests attribution for the use or dissemination of unaltered NOAA
data. However, it is not permissible to state or imply endorsement by or
affiliation with NOAA." The NCEI ISO record for the product lists only a
citation request and the standard liability disclaimers. GOES-R products are
works of the U.S. Government.

Caveat: every GOES-R L2 NetCDF file carries the ground-segment boilerplate
global attribute `license = "Unclassified data.  Access is restricted to
approved users only."`. It is a legacy attribute, contradicted by NOAA's own
public anonymous NODD distribution of exactly these files. The accepted recipe
`mpc_goes18_abi_cmi_c13_fulldisk_u16` discloses the same attribute.

## Conversion

`scripts/glm_energy.py` with the pure-stdlib HDF5 reader `scripts/h5lite.py`,
a copy of the reader in `datasets/noaa_cdr_oisst_v21_sst_i16`. For each file:

1. Check the size and MD5 against the inventory, and the lookup3 checksum of
   every HDF5 metadata block that is touched.
2. Check the global attributes: title, `platform_ID` G16, `orbital_slot`
   GOES-East, `instrument_ID` FM1, `production_environment` OE, Conventions,
   `dataset_name` equal to the file name, and `time_coverage_start` equal to
   the key's start code.
3. Require identical packing attributes on `event_energy` in every file
   (`scale_factor` 1.9023999344584512e-17, `add_offset`
   2.8514998886357517e-16, `_Unsigned` "true", `_FillValue` -1, units J);
   otherwise the run fails.
4. Require the datatype to be 16-bit little-endian fixed point, with no
   filters, chunked (256, 2) layout and exactly ceil(n/256) 512-byte chunks
   with filter mask 0 at offsets k·256. `event_id` length and the contiguous
   int32 `event_count` must equal n.
5. Concatenate the chunks, keep the first 2n bytes, and write them unchanged
   as n little-endian uint16 values. No scale or offset is applied. The
   stored type is an HDF5 signed short, but NetCDF's `_Unsigned = "true"`
   declares it unsigned, so it is labelled uint16. Physical energy in joules
   is code × scale_factor + add_offset.

Files with fewer than 1,000 events are decoded and validated but not emitted.
They are listed in `filtered/<id>/ingest_stats.json`, and none were dropped in
this window (the smallest file has 2,790 events). The fill code 65535 is kept native and counted per
sample. It is fatal if it exceeds 0.1% of a file's events.

Output: `samples/<id>/glm_g16_lcfa_event_energy_u16/{YYYYDDD}/{HH}/glm_g16_event_energy_s{start}.bin`,
with one index row per sample in `index/<id>/samples.jsonl`.

Verification takes an independent route through the same files:
creation-order link index instead of name index, chunk placement by offset
key instead of concatenation, and a struct reader instead of array. It
byte-compares every sample, the index rows, the ingest stats and the manifest
totals. A synthetic HDF5 self-test (`scripts/selftest_glm.py`) runs first.

## Size

Realized: 4,319 samples, 57,465,000 events, 114,930,000 bytes of uint16;
events per file min 2,790, median 13,453 (26.9 KB per sample), max 30,591.
No file was dropped. 15 fill codes (65535) occur in 13 files (at most 2 per
file). Non-fill codes span 18..65,211, mean 329.1. This sits behind
2,137,521,948 bytes of whole-file downloads (about a 5.4% extraction ratio). HDF5 has no byte-range projection
for a single variable short of reimplementing remote chunk reads, so whole
files are fetched. Realized numbers are written to `ingest_stats.json` and
the manifest.

## Probe observations

- Six probe files (4,832 to 27,045 events) decoded identically through both
  routes. Codes ranged from 18 to 31,468 with 890 to 2,482 distinct codes,
  roughly 34-42% above 255, and no fill codes.
- One file (s20241401701000, 1.14 MB, 26,576 events) has a much flatter code
  distribution (11,052 distinct codes, 79% above 255). It is a one-off burst
  in the operational product, kept as published.

## Exclusions

- Every other LCFA variable: event lat/lon/time/id/parent, and all group_*
  and flash_* variables, including group/flash energy.
- Other hours and days.
- GOES-17, GOES-18 and GOES-19.

## Run

```
bash staging/noaa_goes16_glm_lcfa_event_energy_u16/download.sh
bash staging/noaa_goes16_glm_lcfa_event_energy_u16/build.sh
bash staging/noaa_goes16_glm_lcfa_event_energy_u16/verify.sh
```
