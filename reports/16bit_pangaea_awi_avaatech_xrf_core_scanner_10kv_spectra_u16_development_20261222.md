# PANGAEA AWI Avaatech XRF core-scanner 10 kV spectra uint16 development

## Outcome

Accepted `pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16`: raw energy-dispersive X-ray fluorescence spectra from the Avaatech XRF core scanner at the Alfred Wegener Institute (AWI, Bremerhaven). They were published on PANGAEA by Kuhn, G (2015) as the series "X-ray fluorescence on sediment core <core> (raw data from XRF-core scanner)" (keyword `awixrfraw2015`, 104 datasets).

The recipe keeps one excitation regime only: 10 kV, 1.2 mA, 12 s live time, filter F1, the light-element run. Each sample is one core's scan run: a matrix of 2048-channel spectra in down-core order (about 20 eV per channel), stored as native integer photon counts in little-endian uint16.

This is the first terrestrial laboratory XRF core-scanner line and the first PANGAEA geochemistry instrument data in the corpus. The modality (stacked XRF photon-count spectra) is shared with `nasa_pds_m2020_pixl_xrf_histograms_u16`. The instrument, archive and count regime differ, and Strict v2 does not place PIXL among the 10 nearest families. Novelty kind: `new_source`. Strict v2 verdict: OK.

## Source and rights

- **Source:** 49 PANGAEA datasets, DOI `10.1594/PANGAEA.844224` … `844344`, pinned in `cores.tsv`.
  - Each dataset is a ZIP at `https://hs.pangaea.de/Raw/PS/<cruise>/<core>_xrf-raw.zip`. All ZIPs are Last-Modified 2015-02-02, except one from 2019-02-01.
  - Each core is pinned by ZIP size, the central directory offset, size, entry count and sha256, the run folder, the spectrum count and the byte span.
- **Download:** 413,953,656 bytes of anonymous HTTPS range GETs, made up of 379,448,942 bytes of run spans and 34,504,714 bytes of central directories. The full 49 ZIPs would be 2,041,024,293 bytes.
  - Every member in a span is CRC32-checked against the central directory.
  - The 30 kV and 50 kV runs are never fetched.
- **License:** CC BY 3.0.
  - Every one of the 49 JSON-LD records states `"license": "https://creativecommons.org/licenses/by/3.0/"`, `"conditionsOfAccess": "unrestricted"` and `"isAccessibleForFree": true`. download.sh re-checks this for each core.
  - The JSON-LD `distribution.contentUrl` is the exact ZIP fetched.
  - Attribution: each sample's DOI is in `samples.jsonl`. Instrument documentation is hdl:10013/epic.45026.d004.

## Shape and conversion

- **Natural record:** one core's 10 kV scan run (one PANGAEA dataset, one scanner session). A sample is `[n_spectra, 2048]`, spectrum-major.
  - Spectra are sorted by (file-name core label, leading integer of the section label, depth in mm parsed numerically, file name), which is down-core order.
- **Conversion:** inflate (raw deflate or stored), check CRC32, decode Latin-1, take the 2048 integers after `$DATA:` and `0 2047`, then pack as `<H`.
  - No calibration, clipping, normalisation or remap is applied.
  - Headers, depths and the WinAxil `.wax` fit files are not emitted.
- **Regime check:** the file name must read `12s 10kV 1199|1200|1201uA F1`, and the header must have `$ACC_VOLT` 10.0, `$TUBE_CUR` 1.1985–1.2015 mA and live time 12 s.
- **Selection** used metadata only: JSON-LD plus the file names in the ZIP central directory. A core qualified if it has exactly one run folder whose every spectrum is in the regime, with the folder's members contiguous in the ZIP. Of the 104 datasets, 49 qualified; the other 55 are listed with reasons in `excluded.tsv`:
  - 27 scanned at 8 s / 1800 uA;
  - 4 at 10 s / 1000 uA;
  - 17 with No-Filter or no settings in the file name;
  - 4 repeat scans;
  - 2 mixed folders;
  - the remainder with no matching folder.
- **uint16 overflow rule:** the `.spe` counts are unbounded ASCII integers, and Ca Kα peaks in carbonate-rich cores exceed 65535.
  - Such cores are dropped whole, never clipped: 844233, 844257, 844259, 844311, 844319, 844323, 844333, 844334 and 844343, with peaks of 69,521–170,566.
  - The rule narrows the family to low-carbonate, mostly siliciclastic cores, and the README states this.
  - Widening to uint32 would leave the upper bytes almost always zero (hollow).
  - The same pattern was accepted for the r2r water-depth and scidb electric-field uint16/int16 overflow rules.

## Accepted output

- Pinned and downloaded cores: 49 (39,086 spectra)
- Cores dropped for counts > 65535: 9
- Primary samples: 40
- Spectra: 28,962
- Primary values: 59,314,176
- Primary bytes: 118,628,352
- Minimum sample: 33 spectra (67,584 values; PS75/235-1)
- Median sample: 1,232,896 values
- Maximum sample: 2,363 spectra (4,839,424 values; PS75/098-5)
- Maximum count per core: 30,034–62,561
- Zero share per core: 0.474–0.527; series mode share 0.498 (zero)
- Distinct values in the series: 46,001
- Strict v2: best_bf 3.760 (top operation `zl.sparse_num`), gap_pct +1.42.
  - Nearest by features: `tr_ood:whole_body_pet_activity_u16` (fdist 0.316, d_bf 0.193, c_top3 0.208).
  - Closest by compression: `isis_emu_musr_positron_histogram_counts_u16` (d_bf 0.016, c_top3 0.054, but fdist 0.654, so not a clone).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** my own run exits 0 in about 20 s. All 40 samples are re-derived byte-exact through an independent ZIP local-header walk and `.spe` parser, and the same 9 cores are dropped. Index fields and manifest totals match, with 0 identical neighbouring spectra and 0 all-zero spectra.
- **Independent decode:** with my own stdlib struct/zlib code, I decoded a mid-run `.spe` from 844224, 844274, 844305, 844332 and 844238. Each packed spectrum sits at the 4096-byte-aligned index matching its down-core position.
- **Headers:** identical layout across the 2012, 2013 and 2014 campaigns: slit 10 mm down-core × 12 mm cross-core, 10.0 kV, 1.200 mA (1.199 for PS81), MEAS_TIM 12 live.
- **Spectral sanity in all 40 cores:**
  - Fe Kα peak at channel 316–320, Si Kα at 84–87, Rh L at 131–134, and Ca Kα at about 182–184 where present. One lattice, with about 1% gain drift between campaigns.
  - Totals per spectrum range from 249k to 2.40M counts, with no low-count outliers.
  - The last non-zero channel has a median of about 1,320–1,430, with sparse pile-up counts up to channel 2043. The about 49% zero share is the physical tail above 10 keV.
- **Duplicates:** md5 of every 4 KiB spectrum shows 0 duplicates within or across cores. The 82 PS69-292-2 spectra filed inside PS69/291-1 are distinct, and stay contiguous by core label.
- **Rights:** all 49 stored JSON-LDs say CC BY 3.0, unrestricted, free. A live re-fetch of PANGAEA.844290 confirms the license and the contentUrl. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` finds no match for avaatech, core scanner, sediment core, awixrfraw2015 or xrf-raw in local recipes, the registry or downstream.
  - The `--url` mode crashes on a malformed URL in another existing recipe, so I grepped the manifests by hand. The PANGAEA host appears only in unrelated ApRES, SIMBA, CaFFe and hydrophone recipes.
  - `--type xrf_spectrum` lists PIXL u16 and CheMin u32; there are 0 same-instrument and 0 same-archive matches.
- **Network:** build.sh and verify.sh read only `.data/downloads/<id>/`; none of the build or verify scripts make network calls.
