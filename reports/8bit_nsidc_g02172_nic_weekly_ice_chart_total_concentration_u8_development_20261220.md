# NSIDC G02172 NIC weekly ice chart total concentration uint8: development report

## Outcome

Accepted `nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8`. The recipe covers the complete total-concentration chart population of NSIDC G02172 v1. These are the U.S. National Ice Center Arctic Sea Ice Charts in Gridded Format, 1972-2007.

- Each sample is one operational NIC analyst chart: a native 361x361 uint8 grid of concentration codes on the 25 km Na25 EASE-Grid.
- This is new content in an existing modality, not a new modality:
  - Sea-ice concentration at u8 already exists in the corpus as `noaa_cdr_seaice_conc_nh_daily_u8`, a passive-microwave CDR from 2022-2024.
  - USNIC analyst products already exist as `noaa_ims_snow_ice_cover_u8`, a categorical snow/ice cover product.
- What is new here:
  - The fields are analyst-drawn polygons, piecewise constant on a step-5 lattice.
  - They include fast ice and undigitized codes.
  - The grid is different (361x361 EASE) and so is the era (1972-2007).
- On the bytes the family is distinct. Strict v2 gives STRONG: the nearest family is `tr_ood:coco_panoptic_category_id_u8` at fdist 0.398, and the production gap is -13.7%.

## Source and rights

- **Source:** NOAA@NSIDC anonymous HTTPS archive at `https://noaadata.apps.nsidc.org/NOAA/G02172/weekly/`, files `nic_weekly_YYYY_MM_DD_tot.v0.bin`.
- **Inventory:**
  - 1,706 `*_tot` files in the Apache listing, each 130,321 bytes.
  - The sha256 of the sorted name/size inventory is pinned: `13cd5dce6e38a7b3f68b11ac58b55c5168aecc7d71fe2359f533199d3a2e4b75`.
  - Download total: 222,327,626 bytes.
- **Producer:** U.S. National Ice Center, compiled by F. Fetterer and C. Fowler, distributed by NSIDC. DOI 10.7265/N5X34VDB.
- **Rights:**
  - U.S. Government work, public domain under 17 U.S.C. 105, with the NOAA open data dissemination policy.
  - The landing page's only condition is: "As a condition of using these data, you must cite the use of this data set."
  - The citation is kept in the manifest and README.
  - This is the same basis and host as the accepted `noaa_ims_snow_ice_cover_u8` and `nsidc_snodas_masked_swe_i16`.

## Shape and conversion

- **Format:** each upstream file is a headerless flat array of 361x361 unsigned bytes (user guide section 1.1.1.1). The build copies the bytes unchanged, one chart per sample.
- **Code table** (user guide Table 1):
  - 0-100 in multiples of 5: percent concentration;
  - 108: fast ice;
  - 157: undigitized;
  - 253: areas not covered;
  - 254: land.
- **Allowed set:** {0, 5, ..., 100, 108, 157, 253, 254, 255}, enforced in download, build and verify. 255 appears only in the ancillary spreadsheet and never occurs in the data.
- **Spreadsheet conflict:** the ancillary xlsx labels the codes differently. The data favour the guide:
  - every chart has exactly 61,737 cells of 254;
  - there are only 2 distinct 254 masks, one for 1972-2004 and one for 2005-2007;
  - those masks render as land.
- **Excluded:** the fst/myr/thn partial-concentration siblings, the climatologies, the GIF browse images and the G10033 successor.
- **Era notes:** pre-1995 charts come from EWG Atlas SIGRID rasters and 1995-2007 charts from NIC E00 vectors. NSIDC harmonised both onto one grid and code table, and the guide notes that the post-1995 files are clipped at 45N "to match the EWG Atlas".

## Accepted output

| Item | Value |
|---|---|
| Downloaded charts | 1,706 |
| Byte-identical reissue dropped | 1 (`2007_07_16` = `2007_07_02`) |
| Primary samples | 1,705 |
| Primary values / bytes | 222,197,305 |
| Values per sample | 130,321 (361x361), all samples |
| Date range | 1972-01-03 to 2007-12-31 |
| Charts per year | 52-53 weekly to 2000, 38 in 2001, 25-26 biweekly from 2002 |

- **Aggregate decoded SHA-256** (samples concatenated in index order): `f9f22f90816f3fd1abb9fc86fb386545865b0463310707d04bd848eea8144399`
- **Codes present:** 0, 5, 10, 15, 20, 25, 30, 40, 50, 55, 60, 70, 75, 80, 85, 90, 95, 100, 108, 157, 253, 254.
- **Cell shares:** 254 47.4%, 0 23.7%, 253 14.3%, 95 7.9%, 100 3.0%, 108 1.3%.
- **Code 157:** 42,799 cells in total, all in charts before 1995.
- **Strict v2:** best_bf 25.29, top op `zl.delta_int`, gap_pct -13.7, mode share 0.474, nearest fdist 0.398, no clones. Verdict STRONG.

## Judge checks

- **Gate:** `gate.py staging/<id>` passes with no warnings.
- **verify.sh:** I ran it myself. It passes: 1,705 samples, 0 duplicates, top code share 0.474.
- **Scripts:**
  - build.sh reads only local inventory and chart files.
  - verify.sh is independent of the helper module.
  - The scripts contain no credentials.
- **Bytes** (stdlib Python on 10 charts spread across 1972-2007, plus all 1,705 charts for the temporal checks):
  - Sizes and codes are as documented.
  - An ASCII render of 1996-09-10 shows the expected Arctic geography: land as 254, the central pack as 95/100, coastal fast ice as 108, and the corners as 253.
  - The seasonal cycle of ice cells peaks in March (24,366) and bottoms out in September (11,709).
  - Consecutive charts differ in 1,216 to 20,600 cells (median 4,339), so there are no near-duplicates.
  - zlib-9 ratio is 0.034-0.049.
- **Format and code table:** I extracted the user guide text from the PDF myself (stdlib zlib parse of the content streams). Section 1.1.1.1 and Table 1 match the manifest.
- **Rights:** I fetched the landing page; the citation condition is the only one.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - `--url` crashes on an existing corpus URL ('Invalid IPv6 URL', a tool bug). The manual grep finds no G02172 or G10033 anywhere; the host is used only for G02156 (IMS) and G02158 (SNODAS).
  - The scout's `new_modality` label is an overclaim, corrected here to `new_content_same_modality`.
