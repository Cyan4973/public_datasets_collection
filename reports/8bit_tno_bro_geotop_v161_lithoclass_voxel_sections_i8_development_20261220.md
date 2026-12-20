# BRO GeoTOP 1.6.1 lithoclass and fine-sand probability sections (int8): development report

## Outcome

Accepted `tno_bro_geotop_v161_lithoclass_voxel_sections_i8`. The recipe collects complete north-south vertical sections of TNO's GeoTOP 3D voxel model of the Dutch shallow subsurface (Geological Survey of the Netherlands). This is the first family from GeoTOP and from the dinodata.nl OPeNDAP archive. The BRO register already contributes CPT (f32) and groundwater-level (i16) families, but those are different products from a different service.

There are two primary series, each one netCDF variable:
- `geotop_lithok_most_probable_lithoclass_i8`: `lithok`, the most-probable lithoclass code {0..9}
- `geotop_kans5_fine_sand_probability_pct_i8`: `kans_5`, the simulated probability that a voxel is fine sand, in integer percent 0..100

## Source and rights

- Source: TNO-GDN Hyrax OPeNDAP, `https://www.dinodata.nl/opendap/GeoTOP/geotop.nc`.
  - The file is a netCDF4 of about 14.7 GB (the listing shows 1,829,573,966 B, which is the size wrapped modulo 2^32).
  - Title `geotop v01r6s1`, comment `GeoTOP 1.6.1`, history `Generated on Thu May 01 22:54:36 CEST 2025`.
  - Int16 variables of shape `[x=2646][y=2811][z=313]`.
- Licence: CC0 1.0.
  - NGR ISO record `7D35598D-DFBF-C64D-0F1A-92A80A45EB14` ("BRO - GeoTOP (GTM) as-is") has otherConstraints `Geen beperkingen` anchored to `http://creativecommons.org/publicdomain/zero/1.0/deed.nl`, plus INSPIRE `noConditionsApply` and `Geen gebruiksbeperkingen`.
  - The PDOK Atom feed `https://service.pdok.nl/tno/bro-geotop/atom/index.xml` has `<rights>https://creativecommons.org/publicdomain/zero/1.0/deed.nl</rights>` and links the same record.
  - `download.sh` re-fetches and re-checks both on every run.
- Access: anonymous DAP4 subset requests, 212 in total (106 planes × 2 variables), about 1.76 MB each, 373,907,731 B altogether. `geotop.nc` itself is never fetched.

## Shape and conversion

- **Natural record:** one complete leading-axis x plane, i.e. a full N-S vertical section of the model, taken at x = 0, 25, ..., 2625 (106 planes, RD x = 13600 + 100·x m). This follows the accepted complete-section precedent of the hemibrain and MICrONS volumes.
- **Decode:** DAP4 chunk headers (LE uint32, flags in the top byte) are parsed. The DMR must hold exactly one Int16 variable of dims [1,2811,313], with model title/comment and `_FillValue` -127. The payload must be exactly 2N+4 bytes, and the CRC32 is checked.
- **Narrowing:** Int16 to int8 is lossless. The declared valid range is -127..127, and the realized domains are {-127,0..9} and {-127,0..100}; anything else is fatal.
- **Crop:**
  - z is cropped once for the whole dataset to indices 0..299 (-50.0..+99.5 m NAP), which removes 13 all-fill levels. The top realized voxel is at index 299 at x=1825 (the Veluwezoom push moraine), and build and verify fail on any modelled voxel above the crop.
  - Each plane is trimmed only of its leading and trailing all-fill y columns. Interior fill is kept, and both variables use the same span.
- **Order:** y ascending, z fastest; shape `[y_count, 300]`.
- **Fill:** -127 is the native `_FillValue` (air above ground, water, unmodelled areas) and is kept as a sentinel. The fill masks of lithok and kans_5 are identical everywhere.

## Accepted output

| series | samples | values = bytes | median | min / max sample | distinct non-fill | fill share |
|---|---|---|---|---|---|---|
| lithok | 106 | 41,721,000 | 250,200 | 600 (x=0) / 812,700 (x=1800) | 9 | 0.6983 |
| kans_5 | 106 | 41,721,000 | 250,200 | 600 / 812,700 | 101 | 0.6983 |

- Total: 212 samples, 83,442,000 int8 values and bytes.
- Per-sample fill share: 0.646 to 0.879, median 0.674.
- Aggregate SHA-256 of samples concatenated in x order:
  - lithok `aec6c3f35540a753f15c199018387246e038a890211fec9fdb4d61134f66aded`
  - kans_5 `5e7d8a79092d8cd6f465e385e9adf74a893d042cb5619593b8d572336ad6c907`
- Strict v2: STRONG.
  - lithok: best_bf 13.92, top op delta_int, gap -28.25%; nearest is GOES ABI flood u8 at fdist 0.257.
  - kans_5: best_bf 4.79, gap -2.3%; nearest is dt_analysis_i8 at fdist 0.361.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics and reproducibility:**
  - `gate.py` PASS with no warnings.
  - I re-ran `verify.sh` myself and it passed. It re-decodes every plane, re-derives the span from kans_5, byte-compares every sample, and checks domains, mask equality, coverage, min/max and manifest totals.
  - `build.sh` reads local files only.
- **Independent decode check:**
  - I fetched DAP2 ASCII for full 313-level columns of both variables at (x=1000, y=892) and (x=1825, y=1500).
  - The first 300 levels match the emitted sample bytes exactly, and levels 300..312 are all fill.
  - The RD coordinates match the index formulas: x=113600 is index 1000, and y=427700 is index 892 with y_index_start 417.
- **Bytes:**
  - All 212 sample hashes are distinct.
  - Histograms are as listed in the checks.
  - Ground-surface quantiles per plane are geologically plausible: west p50 is -1.5 m NAP, and the maximum is 99.5 m at the Veluwezoom.
  - The variables cohere: mean kans_5 is 50.3 where lithok=5, versus 0 to 13 elsewhere.
- **Rights:** I read the downloaded `atom.xml` and `csw.xml` (CC0 anchors present and covering the GeoTOP voxel model) and the OPeNDAP contents page (no conflicting terms). The scripts contain no credentials.
- **Novelty:**
  - `novelty.py` returns no URL or term hits outside this candidate. I ran it through a /tmp wrapper because the tool crashes on a bracketed corpus URL; this is a tool bug to fix separately.
  - `--type`, `--instrument` and `--archive` all return 0.
  - Categorical 8-bit voxel label volumes exist (hemibrain tissue mask, SAROS), so this is labelled `new_source`, not `new_modality`.
- **Minor notes, not blocking:**
  - Manifest `size_bytes` for the planes (373,919,000) is approximate; realized is 373,907,731, which is expected for responses generated on the fly.
  - x=0 is a 600-value edge record, but it is a complete natural record.
