# NOAA GEFS-Aerosols Total AOD at 550 nm Analyses (00 UTC, 2021-2025), GRIB2 Codes UInt16

This recipe collects 128 complete global analysis fields of column total aerosol optical
depth (AOD) at 550 nm. They come from NOAA's GEFSv12 aerosol component, GEFS-Aerosols
(FV3 dynamics with GOCART aerosols). Each field covers the regular 0.25-degree grid of
1440 x 721 = 1,038,240 points, from the 00 UTC cycle at forecast hour 0. Each sample is
one GRIB2 message, decoded from complex packing with order-2 spatial differencing (data
template 5.3) into the integer codes that NOAA stores.

- Source: NOAA NODD bucket `s3://noaa-gefs-pds`, anonymous HTTPS. Each message is
  fetched by HTTP range request, using the byte offsets from the file's `.idx` sidecar.
  The file is `gefs.<yyyymmdd>/00/chem/pgrb2ap25/gefs.chem.t00z.a2d_0p25.f000.grib2`.
- License: NOAA NODD open data. The AWS registry entry says the data "are open to the
  public and can be used as desired". NOAA asks for attribution and forbids implying
  NOAA endorsement. Evidence:
  `https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-gefs.yaml`
  (checked 2026-12-22). It is the same text as for the accepted HRRR recipe.

## Quantity and codes

Physical value AOD = (R + X * 2^E) / 10^D. Every collected message has E = 13 and D = 8,
so one code step is 8.192e-5 AOD. R/10^8 is the field minimum (0.00097-0.0055 over the 128 fields)
and is recorded per sample in the index. The codes are strongly right-skewed. Clean ocean
sits at a few hundred (AOD about 0.03-0.05). The field median was 572 (AOD 0.049) on 2021-01-11. Dust,
smoke and haze plumes reach field maxima of 27,145-63,707 (median 43,136; AOD 2.2-5.2) over the 128 realized fields, which hold 8,422-19,152 distinct codes each.

Probe fields (fully decoded at authoring, 2026-12-22):

| date | message bytes | extra octets | nbits | groups | max code | distinct codes | AOD range |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2021-01-11 | 920,677 | 2 | 15 | 27,985 | 38,401 | 11,968 | 0.0021-3.148 |
| 2022-01-16 | 958,380 | 3 | 16 | 27,381 | 41,536 | 14,496 | 0.0028-3.405 |

The most common code covers 0.18-0.56% of a field over the 128 fields (0.2-0.4% in the two probe fields). A coarse ASCII map of 2021-01-11 shows
the expected January pattern: Saharan dust over West Africa and the tropical Atlantic,
haze over the Indo-Gangetic plain, and clean southern oceans. This confirms the scan
order: rows run from north to south and columns run east from 0 degrees. On both probe
messages the build decoder and the independent verifier decoder agree byte for byte.

## Selection and homogeneity

- One quantity (total AOD at 550 nm), one model (GEFSv12 GEFS-Aerosols), one cycle
  (00 UTC), one lead (f000) and one grid.
- The message is identified by section 4, not by idx text or message number. Messages
  1 and 4 are also AOTK, at 340 nm and 440 nm, and species-specific AOTK messages follow
  it (dust, sea salt, sulphate, organic matter, black carbon). The recipe requires
  product template 4.48, category 20, number 102, aerosol type 62000 (Total aerosol), a
  545-565 nm wavelength interval and forecast time 0. The idx label case also changed
  between years ("Total Aerosol" in 2023, "Total aerosol" in 2024).
- One code lattice. NCEP picks E (11-14) and D (6-8) per message, so the same code would
  mean a different AOD in different samples. The recipe keeps only messages with
  E = 13 and D = 8. That is the most common pair, at 128 of the 366 dates on the stride.
  The year split is 29 / 27 / 21 / 26 / 25 from 2021 to 2025. Only the offset R still
  varies, as in `ecmwf_opendata_ifs_vo500_grib_u16`, and it is recorded per sample.
  Caveat: NCEP appears to derive E from the field's range. The inferred rule is the
  smallest E that keeps the codes within 16 bits, which for E = 13 means a global maximum
  AOD of about 2.7-5.4. So this lattice filter is not content-neutral: it keeps only dates whose maximum falls
  in that band. Realized kept dates per month: Jan 12, Feb 14, Mar 15, Apr 15, May 14,
  Jun 14, Jul 5, Aug 8, Sep 9, Oct 7, Nov 6, Dec 9. July-November are therefore
  under-represented (5-9 dates per month against 12-15 for January-June).
- Date rule: every 5th day from 2021-01-01 to 2025-12-31 (366 candidates, all present on
  2026-12-22), filtered to E = 13 and D = 8. `scripts/candidates_all.tsv` lists every
  candidate with its E, D and nbits and whether it was kept. A missing chem directory, or
  a date without exactly one section-4 match, is fatal in `discover.sh`.
- The group-reference width `nbits` is 14-16 on the kept dates. The hard limit is 16 in
  download, build and verify. Across all candidates, one skipped (E=12, D=8) date had
  nbits 17. The extra-descriptor width is 2 or 3 octets (3 when |hmin| > 32767). Both
  are decoded and recorded.

## Scripts

- `discover.sh` regenerates `scripts/plan.tsv` (date, message number, offset, length,
  sha256) from the rule above. For each date it range-fetches the first 400 bytes of
  every AOTK message and classifies it by section 4. It documents how the plan was
  resolved and is not part of the download path.
- `download.sh` fetches about 123 MB in total. For each date it fetches the `.idx` and
  checks that the pinned message number still sits at the pinned offset and length. It
  then range-GETs exactly that message and checks the length, the `GRIB`/`7777` framing
  and the sha256 where one is pinned. Finally it fully decodes the message with every
  layout assertion. Realized sha256 values go to `downloads/<id>/messages.tsv`. All 128
  were pinned into `plan.tsv` after the first full download (2026-12-22), so a changed
  message now fails the download. `discover.sh` emits `-` in the sha256 column; re-pin
  after re-running it.
- `build.sh` decodes each message to `samples/<id>/aod550_total_codes_u16/<yyyymmdd>.bin`.
  Each file is a row-major 721 x 1440 little-endian uint16 array in GRIB scan order.
  The build also writes `index/<id>/samples.jsonl`, with R, E, D, nbits, groups, code and
  AOD ranges and checksums, plus `filtered/<id>/field_stats.tsv`.
- `verify.sh` runs `scripts/verify_aod.py`. It re-derives every field with an independent
  section walker and a per-value streaming bit reader, using two-pass integration, and
  requires byte equality with the built sample. It also checks the index, the manifest
  totals, and the date rule (5-day stride, all five years). Finally it rejects degenerate
  fields: fewer than 100 distinct codes, a maximum below 4096, any single code at 80% or
  more, or duplicate samples.
- `scripts/gefs_aod_grib2.py selftest` runs at the start of download and build. It
  round-trips synthetic fields through a test-only template-5.3 encoder, covering
  order 1 and 2, 1-4 extra-descriptor octets, width-0 groups, length increments of 1-3
  and negative hmin. The verifier runs its own synthetic round trips with 2-4 octets.
  The decoder core comes from the accepted `noaa_hrrr_conus_sfc_cape_grib_codes_u16`.

## Novelty and risks

- No aerosol optical depth field exists in the local corpus at any width. The nearest
  16-bit families are the GRIB-code recipes `noaa_hrrr_conus_sfc_cape_grib_codes_u16`
  (CAPE, zero-floored, 10 J/kg lattice) and `ecmwf_opendata_ifs_vo500_grib_u16`
  (vorticity, symmetric, simple packing). AOD is a different quantity with a lognormal,
  plume-structured distribution and a 15-16-bit code range. Strict v2
  (`tools/autocollect/strict_v2.py gate`, 2026-12-22) gave verdict OK, with best ratio
  2.30 (top op `zl.delta_int`) and mode share 0.0015. The nearest families were the
  `idc_htan_hms_tcycif_rarecyte_channel_frames_u16` marker frames (fdist 0.21,
  d_bf 0.25) and the `slf_envidat_wfj_snowmicropen_force_i16` force counts (fdist 0.28,
  d_bf 0.07). The HRRR CAPE and vo500 GRIB-code families were not among the 10 nearest.
- The fields are model analyses, so they are smooth at 0.25 degrees.
