# NOAA National Water Model v3.0 retrospective CHRTOUT streamflow int32 development

## Outcome

Accepted `noaa_nwm_v3_retro_chrtout_streamflow_i32`. Each sample is one
hourly CONUS-wide snapshot of simulated river discharge from the NOAA National
Water Model v3.0 retrospective run, kept as the archive's stored NCO-packed
int32 values in units of 0.01 m3/s.

This family is new to the local and downstream corpora as a source. River
discharge already exists, but only as measured USGS gauge daily float64 time
series: `usgs_nwis_streamflow_daily`, `usgs_daily_values_large` and downstream
`usgs_streamflow_f64`. This recipe instead holds model output: WRF-Hydro
Muskingum-Cunge routing on the NHDPlus v2 network, driven by AORC v1.1, with
no data assimilation. Each sample is a spatial snapshot across 2.7 million
reaches, not a per-gauge time series. The novelty label is `new_source`, not
`new_quantity`.

## Source and rights

- Source: NOAA NODD bucket `noaa-nwm-retrospective-3-0-pds`, keys
  `CONUS/netcdf/CHRTOUT/<YYYY>/<YYYYMMDDHH>00.CHRTOUT_DOMAIN1`. Access is
  anonymous HTTPS and the bucket is not requester-pays.
- 40 objects are pinned in `scripts/inventory.tsv` with size, multipart ETag
  and LastModified (uploaded 2024-01-09/10). The inventory SHA-256 is
  `012c5a8d56aa5fa51bb531e816da445e65be327fd6188d9b0adf5b4fd22ba6ed`.
- Download: 1,874,689,147 bytes. Each file is validated by size, the full S3
  multipart ETag (8 MiB parts) and a full semantic decode.
- License: the AWS Open Data registry entry `nwm-archive.yaml` (ManagedBy
  NOAA) says "License: Open Data. There are no restrictions on the use of this
  data." It lists `arn:aws:s3:::noaa-nwm-retrospective-3-0-pds` as the
  complete v3.0 archive. download.sh refetches the yaml on every run and
  requires the license sentence, the ARN and the v3.0 scope sentence.
- This is US federal model output with no personal content.

## Shape and conversion

- Natural record: one hourly `CHRTOUT_DOMAIN1` file. One sample is the
  `streamflow` variable over all non-fill reaches in stored `feature_id`
  order (ascending NHDPlus ComID).
- Decoding: a pure-stdlib HDF5 reader (`h5lite.py`, copied from
  `esacci_sm_combined_daily_soil_moisture_f32`; only the docstring differs)
  resolves `streamflow`.
- Source layout: dataspace (2,776,734,), signed LE int32, deflate level 2
  only, three chunks of 925,578 elements.
- Attribute checks: long_name River Flow, units m3 s-1, scale_factor
  float32(0.01), add_offset 0, `_FillValue` = `missing_value` = -999900,
  valid_range [0, 5,000,000], and the history entry
  `streamflow=pack_int(streamflow,0.01,0.0)`.
- File checks: global attributes (retrospective, channel_rt, valid time) and
  the `time` variable are checked in every file.
- No transformation: the stored ints are written bit-for-bit, never unpacked
  to float.
- Fill: -999900 occupies the same 67,154 positions (2.42%) in every file,
  checked against a pinned SHA-256 of the positions. Those reaches are
  removed, so every sample has the same 2,709,580 reaches. `feature_id` is
  pinned by SHA-256 and not emitted.
- Range policy, enforced in download, build and verify: every kept value must
  lie in [0, 200,000,000], and at most 0.1% of a sample may exceed the
  nominal valid_range maximum of 5,000,000.
- Values above valid_range: only 2011-05-12T11 exceeds it, with 182 reaches
  at 5,237,062-8,464,417 (52,371-84,644 m3/s, routed lower-Mississippi flood
  flow). They are kept and counted in the index (`values_above_valid_range`).
- Selection: for i = 0..39, month index 10 + 13·i counted from 1979-02, day
  1 + (11·i mod 28), hour 7·i mod 24. This spans 1979-12-01T00 to
  2022-03-10T09, covers every calendar month 3-4 times and covers all 24
  hours.

## Accepted output

- Primary samples: 40
- Values per sample: 2,709,580 (10,838,320 bytes)
- Primary values: 108,383,200
- Primary bytes: 433,532,800
- Value range: 0 to 8,464,417. The per-sample maximum is 768,504 to
  3,919,240, apart from 2011-05-12 at 8,464,417.
- Zero fraction: 0.348 to 0.578 (median 0.450)
- Distinct values per sample: 21,568 to 38,781
- Values above 65,535 per sample: 3,729 to 10,273
- Values above the nominal valid_range: 182 in total, all in 2011-05-12T11
- Code version: v5.3.0-alpha1 in all 40 files. Writer:
  netcdf 4.8.1 / hdf5 1.10.8.
- Aggregate decoded SHA-256:
  `1837b65a7c1c9b797370813c21b20169093c486d4fadadc3597dfb4c6c5c6d86`
- zlsim breadth: OK. Nearest is downstream `inspirehep_citation_count_u32`
  at distance 0.0539 (loss 0.0213).

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh`. It passed in 46 s and its aggregate
  SHA-256 matches the build's. It re-decodes every source file through the
  creation-order link index, inflates in streaming 64 KiB pieces, finds fill
  by the 32-bit word 0xFFF0BE24, and byte-compares every sample and index
  row.
- **Independent decode:** I wrote a raw zlib-stream scan of
  `201105121100.CHRTOUT_DOMAIN1` that does not use h5lite. It found three
  925,578-element int32 chunks whose concatenation, minus the 67,154 -999900
  fills (22,564 / 18,546 / 26,044 per chunk), equals the 2011 sample
  byte-for-byte.
- **Value checks on 4 samples (1979, 1996, 2011, 2022):**
  - No negative values.
  - Byte-lane non-zero fractions are about 0.55 / 0.08 / 0.003 / 0. The
    third byte is used and the fourth is not; int32 is the native stored
    type, and u16 cannot hold the values.
  - The last digit of values of 100 or more is uniform.
  - Order-0 entropy is 4.6-5.2 bits.
  - Same-position equality across samples is only 7-9% for non-zero values,
    so the samples are not near-duplicates. All 40 sample hashes differ.
  - The over-range 2011 values are smooth runs along a flowline (8,464,417,
    8,462,471, 8,443,609, …). They are physical model output, not
    corruption.
- **Zero dominance:** zero (below 0.005 m3/s at the packing) is a real
  physical value for dry or near-dry headwater reaches. The -999900 fill is
  removed separately, and the driver reported no fill warnings.
- **Rights:** I read the downloaded registry yaml (SHA-256 `91370b7b…`) and
  confirmed that the license sentence covers the v3.0 bucket ARN. No
  credentials appear in any script, and build and verify do no network I/O.
- **Novelty:** `novelty.py` URL, term, type, instrument, archive and
  vocabulary checks found no NWM, WRF-Hydro or simulated river-network
  family at any width, locally or downstream.

## Documentation errata (data unaffected)

- **Over-range reaches are not contiguous.** The manifest
  `missing_value_policy`, the README ("182 reaches at contiguous stored
  positions (from index 1,500,050)") and a code comment in `nwm_chrtout.py`
  say the 182 over-range reaches are contiguous. In the emitted 2011 sample
  they actually fall in 10 clusters of kept indices: 1,464,915-1,464,937;
  1,796,909; 1,808,379-1,808,429; 1,808,485-1,808,540; 1,928,214-1,928,344;
  1,951,247-1,951,392; 2,337,025-2,337,134 (maximum 8,464,417 at
  2,337,052); 2,574,620-2,574,623; 2,629,597-2,629,602;
  2,629,707-2,629,711. The count, the value range and the enforced policy
  are correct.
- **Probe-file profile figures.** The manifest `semantic_meaning` describes
  "about 5,000-9,500 values per sample" above 65,535 and zero on 38-48% of
  reaches, figures taken from three probe files. The realized ranges over
  the 40 samples are 3,729-10,273 and 0.348-0.578.
