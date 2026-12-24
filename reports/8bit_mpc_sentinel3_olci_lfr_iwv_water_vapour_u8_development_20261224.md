# Sentinel-3A OLCI LFR integrated water vapour uint8 development

## Outcome

Accepted `mpc_sentinel3_olci_lfr_iwv_water_vapour_u8`. It holds the native uint8 `IWV` (integrated water vapour column) raster from 24 complete Sentinel-3A OLCI Level-2 Land Full Resolution (OL_2_LFR) granules.

This is the corpus's first 8-bit water-vapour family. The only same-quantity family is `earthsearch_s2c1_l2a_wvp_water_vapour_u16`, which is 16-bit, from a different instrument (Sentinel-2 MSI) and a different processor (Sen2Cor).

It is distinct from the two accepted OLCI recipes:
- `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32`: the same OL_2_LFR collection, but a different product member (`lqsf.nc`) and a packed flag word with no magnitude.
- `mpc_sentinel3_olci_wfr_chl_oc4me_u8`: the marine product, log-chlorophyll codes.

No file is shared with either recipe.

## Source and rights

- **Source:** Microsoft Planetary Computer STAC collection `sentinel-3-olci-lfr-l2-netcdf`, product member `iwv.nc`, title "OLCI Level 2 LAND Product, Integrated Water Vapour Data Set".
- **Products:** Sentinel-3A only, NT timeliness, PS1, IPF-OL-2 06.21, collection-3 SAFE `..._PS1_O_NT_003.SEN3`.
- **Processing baselines:**
  - Samples: OL__L2L.003.00.01 for 20, OL__L2L.003.00.02 for 4 (2026-10..11).
  - Downloaded files: 39 / 9. The ninth .02 file is the unused 2026-09 rank-2 backup.
- **Pins:** 48 iwv.nc files, 543,962,041 bytes. Size and MD5 match STAC `file:checksum` and Azure Content-MD5. There are 24 rank-1 files (274,581,283 B) and 24 rank-2 backups, all used offline by the content rule.
- **Access:** anonymous, short-lived Planetary Computer SAS fetched on each run and never logged. No account or key.
- **License:** Copernicus Sentinel data legal notice (Regulation (EU) No 377/2014, Delegated Regulation (EU) No 1159/2013). It grants free, full and open access, including reproduction, distribution, communication to the public and adaptation. Required notice: "Contains modified Copernicus Sentinel data 2025-2026".

## Shape and conversion

- **Natural record:** one granule's complete `IWV` raster, uint8 [4090|4091][4865], C order, about 19.9 MB.
- **HDF5 storage:** 1364×1622 chunks (9 per granule), with shuffle (element size 1, so the identity) and deflate.
- **Decoding:** pure stdlib. The accepted `h5lite.py` walks the metadata; the chunks are inflated and the padded edge chunks are clipped.
- **Codes kept as stored:**
  - physical value = code × 0.29999998 (float32 `0x3e999999`) + 0.0 kg/m²
  - code 255 = `_FillValue` (cloud, water, invalid), kept in place
  - no scaling, remapping or cropping
- **Selection:**
  - One STAC search per month (S3A, descending, `s3:land >= 60`).
  - Each granule is assigned a longitude sector (AMER / AFR_EUR / ASIA_AUS) by its bbox centre. Each month uses 2 of the 3 sectors, and the skipped sector rotates.
  - Within a slot, candidates are ranked by land share, then cloud cover.
  - Content rule: valid share ≥ 0.30, modal share ≤ 0.70, and ≥ 20 distinct valid codes. All 24 rank-1 granules passed.
- **Not emitted:** `IWV_unc` in the same file.

## Accepted output

| item | value |
|---|---|
| Samples | 24 (0 backups used, 0 empty slots, 0 rejected) |
| Primary values / bytes | 477,645,700 / 477,645,700 |
| Sample size min / median / max | 19,897,850 / 19,902,715 / 19,902,715 values |
| Overall fill (code 255) | 5.57 % (26,614,583 values) |
| Valid share per granule | 0.846 – 0.967 |
| Distinct codes per granule | 229 – 255 |
| Per-granule mean IWV | 6.2 – 42.0 kg/m² |
| Code 254 (producer clip) share | 0.048 % |
| Aggregate SHA-256 (index order) | `e9174dd25f58572b43a1ac0515b91365d50af516e89af5d6bacd7f77ba3bf1c4` |

- **Regions:** Sahara/Sahel 7, Australia 6, Brazilian cerrado 5, US Plains/Southwest 3, Turkmenistan/Iran 2, Kalahari 1. The selection skews toward arid and semi-arid clear land.
- **Strict v2:** OK. Nearest is `nasa_pds_cassini_iss_nac_lut8_raw_u8`: fdist 0.107, d_bf 0.009, c_top3 0.285, gap 0.2 vs 13.15, so it is not a clone. No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/<id>` → PASS with no warnings.
- **Verify:** re-ran `verify.sh` myself → `verify ok samples=24 rejected=0 bytes=477645700`.
- **build.sh:** no network calls.
- **h5lite.py:** differs from the accepted LQSF copy only in its docstring.
- **Independent decode:** a scratch script, written without h5lite, scanned for the raw-data chunk B-tree leaf nodes (`TREE`) and inflated and assembled the chunks of two granules (2026-02-17 Brazil, 2026-07-31 Australia). In both, one tree matched the sample byte for byte. The other tree's codes sit at 2–3 (uncertainty), which confirms the emitted variable is IWV, not IWV_unc.
- **Bytes:**
  - Histograms are smooth and unimodal around regionally plausible values.
  - Neighbour-difference entropy is 1.8–2.5 bits; zlib-6 ratio is 2.5–3.6×.
  - A 1/8-scale PNG of the US Plains granule is a coherent field with cloud/snow fill and no seams at chunk boundaries.
  - A saturation spike at code 254 is native producer clipping, not a remap.
- **Duplicates:** the two same-footprint pairs (orbit 173 Dec/Jan; orbit 35 Mar/May) have 4–7 % identical pixels and a mean |diff| of 12–33 codes on valid pixels. They are distinct fields.
- **Rights:** opened the Copernicus legal notice PDF directly and confirmed the reproduction, distribution and adaptation grant and the attribution text. No credentials in any script, and no SAS signature in any log.
- **Novelty:**
  - `novelty.py --terms` (iwv, water vapour/vapor, olci, precipitable water, tcwv, tpw, pwv, mod05), `--type/--instrument/--archive` and `--vocabulary` all checked.
  - `--url` crashed inside the tool on an unrelated corpus URL (`Invalid IPv6 URL`). In its place, a manifest grep found that only the LQSF recipe references OL_2_LFR, via `lqsf.nc`.
- **Minor doc note, not blocking:** README and download.sh attribute all 9 .003.00.02 files to 2026-10..11, but one is the unused 2026-09 backup.
