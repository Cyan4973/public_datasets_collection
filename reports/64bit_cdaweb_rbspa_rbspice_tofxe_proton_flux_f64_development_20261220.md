# Van Allen Probe A RBSPICE TOFxEH proton intensity float64 development

## Outcome

Accepted `cdaweb_rbspa_rbspice_tofxe_proton_flux_f64`. It collects the native float64 directional differential proton intensity `FPDU` from the RBSPICE time-of-flight x energy hydrogen channel on Van Allen Probe A (Level-2 v1.2.9). There is one sample per UTC day, all from one instrument configuration window.

This family is distinct from three accepted neighbours:
- `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`: same spacecraft, but REPT relativistic electrons (1.8-20 MeV), pitch-angle binned at L3.
- `cdaweb_mms1_hpca_brst_hplus_flux_f64`: MMS H+ plasma flux at 1.4 eV-37.6 keV, per burst.
- `spdf_rbspa_emfisis_wfr_bfield_psd_f32`: RBSP-A wave power, a different quantity and width.

The novelty is new content in an existing modality: 64-bit space-physics particle flux already exists locally. Strict v2 measured it **STRONG**:
- The nearest family is `seanoe_eot20_ocean_tide_constituent_grids_f64` at fdist 0.634, d_bf 0.17 and c_top3 0.30.
- The production gap is -1.15%.
- Neither HPCA nor REPT is the nearest neighbour on the bytes.

## Source and rights

- Source: 22 daily CDF files, `rbsp-a-rbspice_lev-2_tofxeh_YYYYMMDD_v1.2.9-NN.cdf`, from NASA GSFC's anonymous HelioCloud bucket `gov-nasa-hdrl-data1`. The bucket mirrors SPDF/CDAWeb `rbsp/rbspa/l2/rbspice/tofxeh/`.
- Pinning: each file is pinned by key, size, S3 ETag and FPDU record count in `sources.tsv`. `download.sh` enforces the SHA-256 of `sources.tsv`: `b4239d4c6fd7ff5e287e85b79e6826b4c65b02cc05ced96f6bdc6f63703b45ca`.
- Download: 745,120,796 bytes holding 1,290,361 FPDU records.
- License: CC0-1.0.
  - The DataCite record of DOI 10.48322/ydv2-ch72 has title "Van Allen Probe A RBSPICE TOF x Energy Hydrogen Rates converted Level-2 data" and SPASE id `spase://NASA/NumericalData/RBSP/A/RBSPICE/L2/TOFXEH`. Its `rightsList` is `cc0-1.0` (SPDX).
  - The NASA Science Data license page states that NASA-led mission data are CC0 unless the file is marked with a restrictive notice. The files carry none: `Rules_of_use` is only a pointer to the RBSP Rules of the Road.
  - `download.sh` re-fetches and checks both documents.

## Shape and conversion

- **Natural record:** the complete `FPDU` zVariable of one daily file, `records x 6 telescopes x 14 energy channels`, in C order with the energy channel fastest. Each run of 14 values is one telescope spectrum at midpoints 44.7-597.6 keV.
- **Decode:** a pure-stdlib CDF v3 walk (CDR -> GDR -> zVDR -> nested VXR -> GZIP CVVR leaves), with leaf coverage of records 0..MaxRec checked. The NETWORK-order doubles are byte-reversed to little-endian with their bit patterns unchanged; there is no arithmetic.
- **Homogeneity:** every record of every day satisfies three checks: the Sector set is exactly {0,3,...,33} (12 of 36), Duration lies in [0.430, 0.460] s, and the FPDU_Energy table matches its pinned SHA-256. Other configuration eras (18 or 36 sectors, 0.15-0.30 s accumulations, or the early-2013 energy table) and RBSP-B are excluded.
- **Day selection:** a 12-day grid from 2014-11-15. Four grid days failed the configuration or quality screen and were replaced by the next qualifying day: 2014-11-15, 2015-01-02 and 2015-02-07 carry whole-day quality 10, and 2015-03-15 has Duration excursions.
- **Record policy:** a record (one 84-value block) is dropped whole if it holds FILLVAL -1e31, a NaN, an infinity, a negative value or a non-zero FPDU_Quality flag. Nothing is substituted. VALIDMAX 6e6 is a stale attribute and is deliberately not applied. Exact zeros are genuine no-count measurements and are kept.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 22 (22 of 22 pinned days, 0 skipped) |
| Records | 1,290,285 (76 dropped for quality, 0 for fill or invalid values) |
| Primary values | 108,383,940 |
| Primary bytes | 867,071,520 |
| Minimum sample | 2,763,684 values (2015-02-19) |
| Median sample | 5,249,202 values |
| Maximum sample | 5,960,976 values (2015-07-25) |
| Exact zeros | 30.25% overall, 17.7-52.0% per day |
| All-zero records | 1.7-3.3% per day |
| Nonzero range | 1.11e5 to 1.08e10 counts/(MeV cm^2 s sr) |
| Distinct nonzero values (summed per day) | 75,587,343 |
| Of which float32-exact | 2 |

## Judge checks

- **Gate:** I ran `gate.py`; it passed with no warnings.
- **verify.sh:** I ran it; exit 0 in about 91 s.
  - The synthetic selftest passed.
  - The independent `verify_samples.py`, which uses its own CDF walk and does not import the build code, byte-compared all 22 samples.
  - It recomputed every index field, the ingest stats, the skip list and the manifest totals.
- **Bytes:** I inspected 3 samples (20141117, 20150303, 20150725) with `struct`/`array`.
  - Lengths are exact multiples of 84 values.
  - Exponents run from 2^17 to 2^31.
  - Spectra fall smoothly with energy, and per-channel zero shares are physically sensible (ch1-6 about 3%, ch13 80-94%).
  - The low 29 mantissa bits are never all zero.
  - There are no duplicate nonzero records; consecutive-identical records are exactly the all-zero records.
- **Lattice test:** I decoded Duration from the 2015-03-03 CDF with the recipe reader. FPDU x Duration for three (telescope, channel) cells sits a mean of 0.25 from the nearest integer multiple of its minimum (uniform scatter), and 99% of the products are distinct. The values are corrected continuous intensities, not a widened integer-count stream.
- **Rights:** I opened the downloaded DataCite JSON (exact product, `cc0-1.0`) and the NASA license HTML (CC0 sentence present). No credentials appear in any script, and the bucket is anonymous.
- **Novelty:** `novelty.py --terms rbspice tofxe tofxeh` matched nothing outside this candidate. `--url` crashes on an existing corpus URL (an "Invalid IPv6 URL" tooling bug), so I grepped manifests instead: no hits. `--type`/`--archive` lists only REPT. Strict v2 verdict is STRONG, with no redundant, sibling-clone, fill or interleave flags.
- **Volume:** the 1 GB cap bounds the recipe at natural day size, from a population of about 265 days in the window. 22 samples over 8 months is acceptable for a source limited this way.
- **Provenance:** `download.latest.log` shows the current `download.sh` ran: it checked the pinned `sources.tsv` and removed 3 superseded unpinned files.
