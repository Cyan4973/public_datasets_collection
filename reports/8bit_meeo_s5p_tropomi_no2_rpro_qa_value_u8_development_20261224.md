# Sentinel-5P TROPOMI NO2 RPRO qa_value uint8 development

## Outcome

Accepted `meeo_s5p_tropomi_no2_rpro_qa_value_u8`. Each sample is the complete per-pixel data quality value `PRODUCT/qa_value` of one Sentinel-5P TROPOMI Level-2 NO2 orbit granule, kept as native uint8 codes.

This family is distinct from the accepted `meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32`. That recipe reads different source files (the `L2__HCHO__` product) and a different variable: a uint32 word holding an enumerated error code plus a warning bitfield. This recipe keeps the NO2 retrieval's continuous quality descriptor. It runs from 0 (no data) to 100 (full quality), in steps of 0.01. It is the product of multiplicative penalty factors (cloud radiance fraction, snow/ice, surface albedo, solar zenith angle, AMF, error flags), so the codes sit on a discrete lattice of 28–40 levels per orbit.

## Source and rights

- Source: AWS Open Data bucket `meeo-s5p` (eu-central-1, managed by MEEO), keys `RPRO/L2__NO2___/YYYY/MM/DD/S5P_RPRO_L2__NO2____..._020400_<production>.nc`
- Selection: RPRO processor 02.04.00 only. Both the filename processor field and the root `processor_version` must say 2.4.0. product_version is 2.2.0 and algorithm_version 1.6.0, with production dates 2022-11-04 to 2023-02-03.
- Access: 645 anonymous byte ranges, each fetched with `If-Match` on the pinned S3 ETag and checked against its pinned length and SHA-256: 516 HDF5 metadata page runs and 129 qa_value chunks, 34,181,608 B in total. The SHA-256 of `ranges.tsv` is `18b71c0313bea0386c5b2d0e56f2ab0e57b1558d495b2644f867371413fc6a56`. The full objects, about 70 GB, are never downloaded.
- License: the Copernicus Sentinel Data legal notice. The AWS registry entry `sentinel5p.yaml` points to it as the License of `arn:aws:s3:::meeo-s5p/RPRO/`. The notice grants free, full and open access, including reproduction, distribution, communication to the public and adaptation. Attribution: "Contains modified Copernicus Sentinel data 2018-2022".

## Shape and conversion

Each natural record is one TROPOMI orbit granule. A sample is the full `(scanline, 450 ground pixel)` qa_value array in C order:

- 3245 or 3246 scanlines at 7×3.5 km before 2019-08-06
- 4172 or 4173 scanlines at 5.5×3.5 km after it

The variable is stored as one HDF5 chunk with shuffle(1), deflate(3) and fletcher32. The build first checks the Fletcher-32 trailer. It then inflates the chunk to exactly rows×450 bytes and writes the codes unchanged; shuffle with 1-byte elements is the identity. The length-1 time axis is squeezed.

Any deviation in datatype, filters, chunk count or dims, attributes (_FillValue 255, valid 0..100, scale_factor 0.01, add_offset 0), processor version, granule id or era title is fatal.

Slot k is listing day 2018-05-01 + 12k, for k = 0..128. On each slot day the recipe takes the 020400 orbit whose sensing start is closest to 10:00 UTC. It takes the next-closest orbit only when the scanline count is off-nominal (partial orbits); 27 candidates were skipped for that.

## Accepted output

- Primary series: `s5p_tropomi_no2_qa_value_u8` (uint8, native_numeric)
- Samples: 129, with rows 3245 ×24, 3246 ×15, 4172 ×54 and 4173 ×36
- Primary values and bytes: 225,938,700
- Median sample: 1,877,400 values
- Codes: 0..100. 44 distinct globally, 28–40 per orbit. The modal code is 100 in 116 samples and 74 in 13, with modal share 0.23–0.42. The zero (no data) share is 0.154–0.163. There are no 255 fill codes.
- Strict v2: OK. The nearest family is local `gebco_2026_tid_bathymetry_source_type_grid_i8`, at fdist 0.2805, d_bf 0.81, c_top3 0.81 and gap 20.39%. There are no redundant series, siblings, fill warnings or interleave warnings.

## Judge checks

- I ran `gate.py`: PASS, no warnings.
- I ran `verify.sh` myself: "verify ok: 129 samples, 225938700 bytes". The verifier takes an independent route: a sparse mmap file, the creation-order link index, a modular Fletcher-32 check and streaming inflate.
- My own conversion check skips h5lite. It does `zlib.decompress(chunk[:-4])` on every pinned chunk range and gives 0 of 129 mismatches against the samples.
- Bytes, inspected with stdlib Python across all samples:
  - all 129 SHA-256 values are unique, and every size is rows×450
  - code histogram on the penalty lattice
  - code 0 lies in full terminator rows at both ends of the swath and fills ground-pixel column 0, so it is structural
  - lag-1 equality is 0.94 across and along track
  - zlib reduces the data to 4.6–7.5% of size
  - consecutive orbits share only 0.57–0.68 of their bytes, so there are no near-duplicates
- Scope: the slot days match 2018-05-01 + 12k exactly. Processor, product and algorithm versions are uniform, and every sample's era agrees with its date. Sensing starts span 05:05–12:30 UTC, median 09:59. The builder quoted 06:39 for the earliest; the actual earliest is 05:05, which comes from next-closest picks and does not matter.
- Rights: the License line and RPRO ARN appear in the downloaded yaml, and the grant text appears in the downloaded legal notice PDF. No credentials appear in any script, and build uses local ranges only.
- Novelty: `novelty.py --terms` and the `--type/--instrument/--archive` queries show only the HCHO u32 recipe (different files and variable) and no downstream matches. `novelty.py --url` crashes on a URL of some existing corpus recipe (urlparse Invalid IPv6), so I grepped the manifests and ledger instead.
