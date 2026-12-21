# ClimSim high-res E3SM-MMF cloud condensate float64 development

## Outcome

`leap_climsim_highres_e3sm_mmf_cloud_condensate_mixing_ratio_f64` is accepted. It contains the grid-scale cloud liquid (`state_q0002`) and cloud ice (`state_q0003`) mixing-ratio fields of the E3SM-MMF climate simulation that LEAP publishes as ClimSim high-res.

It is a separate family from the accepted `leap_climsim_lowres_e3sm_mmf_state_fields_f64`:
- That recipe takes dense air temperature (`state_t`, K) from the separate low-res release (ne4pg2, 384 columns). Its report already said the other variables would be separate families.
- This recipe comes from different files (the high-res release, ne30pg2, 21,600 columns) and a different physical quantity.
- The byte regime is different too: about 30-36% exact zeros, plus nonzero values spanning roughly 60 decades.

## Source and rights

- **Source:** `LEAP/ClimSim_high-res` on the Hugging Face Hub, pinned to revision `f8dda6917eea8e8e05d7037cbc18c240aa9af2a9`.
- **Files:** 37 `train/<yyyy-mm>/E3SM-MMF.mli.<yyyy-mm-dd>-<sssss>.nc` input-state files, each 106,619,808 bytes. Path, LFS sha256 and xet hash are pinned in `selection.tsv` and re-checked through the paths-info API.
- **License:** CC BY 4.0.
  - The dataset card front matter at the pinned revision declares `license: cc-by-4.0`.
  - The HF API reports `cardData.license = cc-by-4.0`, and gated, private and disabled are all false.
  - The ClimSim GitHub README states that data hosted on Hugging Face is under CC BY 4.0 (code is under Apache 2.0).
- **Access:** anonymous HTTP Range GETs, with no credentials.

## Shape and conversion

- **Selection:** one mli file every 5,083 twenty-minute steps from `0002-01-01-00000` through model year 0008. Because 5083 mod 72 = 43 shares no factor with 72, the 37 picks land on 37 distinct times of day and drift through the seasons.
- **Natural record:** one complete variable of one timestep file, 60 levels × 21,600 columns = 1,296,000 doubles.
- **Download:** for each file, `download.sh` range-fetches the 16 KB header prefix and parses it with a pure-stdlib CDF-5 parser. It checks the dims, NO_LEAP calendar, NC_DOUBLE `[lev,ncol]` type, vsize, that q0002 and q0003 are adjacent, and the in-file ymd/tod. It then fetches the contiguous q0002+q0003 byte range named by that file's own header. Every response is checked for status 206, the exact Content-Range, and ETags matching the pinned hashes. One whole file (ordinal 18) is fetched as a sha256 and range-slice canary.
- **Conversion:** a bit-exact big-endian to little-endian byte swap in source order (lev-major, ncol fastest), with no float arithmetic. Index min/max are computed from the stored values.
- **Not taken:** temperature, vapour, winds, pressure, prescribed gases, surface fields and the mlo output files.

## Accepted output

| series | samples | values | bytes | zero share (series / worst sample) | max (kg/kg) |
|---|---|---|---|---|---|
| `climsim_hr_e3sm_mmf_state_q0002_cloud_liquid_f64` | 37 | 47,952,000 | 383,616,000 | 30.08% / 31.65% | 1.0163e-3 |
| `climsim_hr_e3sm_mmf_state_q0003_cloud_ice_f64` | 37 | 47,952,000 | 383,616,000 | 35.91% / 38.12% | 1.5058e-3 |
| **total** | **74** | **95,904,000** | **767,232,000** | | |

- Every sample is 10,368,000 bytes; the median is 1,296,000 values.
- There are no negatives, negative zeros or subnormals.
- Download: 874,835,602 bytes.
- **Strict v2: OK.**
  - Liquid: best_bf 1.838, nearest family `seanoe_eot20_ocean_tide_constituent_grids_f64` at fdist 0.328 (c_top3 0.33), gap -0.35%.
  - Ice: best_bf 1.518, same nearest family at fdist 0.233 (c_top3 0.41), gap +0.23%.
  - No redundant series, no sibling clones, no fill or interleave warnings.

Realized value floors go lower than the one-file probe quoted in the card and README (about 1e-57 for liquid):
- Liquid smallest nonzero values range from about 2e-56 (year 2) to about 3e-65 (year 8).
- Ice smallest nonzero values are about 1e-39 to 1e-42.
- The model-top liquid background decays over the run, from about 1e-34 to about 5e-43.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it and it passed (74 distinct payloads; byte, index and manifest totals re-derived independently).
- **Header:** I wrote my own minimal CDF-5 header parser and ran it on the canary file. It confirmed the 29 NC_DOUBLE variables, `state_q0002` and `state_q0003` as `[lev,ncol]` at begins 23,675,808 and 34,043,808 with vsize 10,368,000 each, and header_end 2,200.
- **Canary bytes:** the canary's q0002 and q0003 slices, byte-swapped, equal the emitted samples value for value.
- **Value checks** (`struct` on four samples per series, model years 2, 4, 6, 8):
  - In sampled nonzeros, 0 of about 17k are float32-exact and none have zero low 28 mantissa bits, so the values are genuine double precision, not widened float32.
  - The per-level zero shares are physical. Liquid is 99-100% zero at levels 15-17 and falls to about 11% near the surface. Ice peaks in the upper troposphere and is about 67% zero near the surface.
  - Lower-troposphere means are about 1e-5 kg/kg.
- **Near-duplicates:** consecutive samples share only 0.0001-0.0006% equal nonzero values at the same positions, so they are not near-duplicates. The 37 times of day are all distinct.
- **Rights:** I read the downloaded `README.md` and `api_info.json`, and fetched the ClimSim GitHub README license line. No credentials appear in any script, and build.sh and verify.sh make no network calls.
- **Novelty:** `novelty.py --url` crashes on an unrelated corpus URL (IPv6 parse bug), so I ran `--terms` (climsim, e3sm, state_q0002, state_q0003, condensate, clwc, ciwc, qcloud, mixing_ratio) and grepped manifests by hand. I also ran `--type sim_atmos_field --archive huggingface.co/leap` and `--vocabulary`. The only overlap is the low-res temperature recipe. No cloud-condensate family exists at any width, locally or downstream.
- **Novelty kind:** new_quantity, not new_modality.
