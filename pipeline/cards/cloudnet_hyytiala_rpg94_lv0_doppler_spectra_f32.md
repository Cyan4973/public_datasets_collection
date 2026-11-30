# ACTRIS Cloudnet Hyytiälä (UH) RPG-FMCW-94-DP W-Band Cloud Radar Level-0 Raw Doppler Power Spectra (TotSpec, compressed signal blocks), Native Float32

- Candidate id: `cloudnet_hyytiala_rpg94_lv0_doppler_spectra_f32`
- Width: float32
- Quantity: Doppler power spectra from a vertically pointing 94 GHz FMCW cloud radar: linear spectral reflectivity per Doppler bin (TotSpec, the total-power spectrum), for every range gate flagged as containing signal. Bins come from the radar's own signal-block compression. 3 chirp sequences with 1024/1024/512 FFT bins over 370 range gates up to 11 km.
- Source: https://cloudnet.fmi.fi/search/data?site=hyytiala&instrument=rpg-fmcw-94
- Resources: https://cloudnet.fmi.fi/api/raw-files?site=hyytiala&instrument=rpg-fmcw-94&dateFrom=2024-07-01&dateTo=2024-07-31, https://cloudnet.fmi.fi/api/download/raw/1ac73545-220c-4228-92eb-77c6a5094261/240710_130002_P09_ZEN.LV0, https://raw.githubusercontent.com/actris-cloudnet/rpgpy/main/rpgpy/data.pyx
- License: CC BY 4.0 (Cloudnet portal-wide data licence)
- License evidence: https://docs.cloudnet.fmi.fi/
- License quote: License: Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence. ... Share — copy and redistribute the material in any medium or format; Adapt — remix, transform, and build upon the material for any purpose, even commercially
- Natural record: One hourly RPG LV0 file (chirp program P09, ZEN = zenith): the TotSpec values of all of its profiles (about 1,100 profiles/hour), in file order (profile -> gate -> block -> bin). The 2024-07-10 13:00 probe file gave 1,405,163 values (5.6 MB).
- Estimated samples: 40
- Estimated primary values: 60,000,000
- Estimated download bytes: 1,500,000,000
- Estimated primary bytes: 240,000,000
- Decode path: Pure-stdlib port of rpgpy's _read_rpg_l0 (MIT). Header: FileCode 889346, HeaderLen 44141 (data at HeaderLen+8), DualPol=1, CompEna=1, AntiAlias=0, RAltN 370, TAltN/HAltN 93, SequN 3, SpecN (1024,1024,512). Per profile: SampBytes, 17 met/hk floats after time/msec/QF, skip (3+TAltN+2*HAltN+RAltN+RAltN[dual]) floats, SLv and SLh, then the is_data[RAltN] mask. Per gate: SpecBytes, n_blocks u8, min/max i16[n], then the TotSpec f32 blocks, then the HSpec/ReVH/ImVH blocks (dual), TotNoisePow and HNoisePow. A 60-line probe port decoded all 1114/1114 profiles of the probe file. Every SpecBytes and SampBytes check matched, ending exactly at EOF (33,122,992 bytes).
- Novelty kind: new_modality
- Measurement type: cloud_radar_doppler_spectrum
- Instrument line: rpg_fmcw94_dp_cloud_radar
- Archive collection: cloudnet.fmi.fi/api/raw-files
- Novelty evidence: No radar Doppler-spectrum family exists anywhere. novelty.py --terms rpg-fmcw 'doppler spectr' hyytiala LV0 returns nothing in recipes, registry, ledger or downstream. Same-type check: weather_radar_velocity has only fmi_radar_ppi_vrad_u8 (8-bit C-band PPI). The URL shares only the cloudnet.fmi.fi host with the accepted chm15k ceilometer recipe (a different instrument and quantity).
- Homogeneity: One radar (UH RPG-FMCW-94-DP serial RPG-FMCW-17-002), one site, one chirp program (P09), one measurement geometry (ZEN), one variable (TotSpec, linear units). Keep HSpec / ReVHSpec / ImVHSpec out, or emit them as separate series (cross-spectra are signed). Do not mix other chirp programs or the non-ZEN scan files.
- Risks: Hourly file sizes vary enormously with weather: 9 MB clear-sky to 1.6 GB rainy hours, and July 2024 days total 0.4-11.9 GB. The builder must choose hours with a stated, non-weather-biased rule, e.g. fixed hours across many days, skipping files above a size cap, and document the cap as a bias. Size caps favour light-cloud hours (an IGN-style selection-bias critique). The licence is portal-wide; it names data generally, not raw files specifically. Values span about 1e-7..1e-1 with no fill (only signal blocks are stored). Decoder complexity is moderate; validate it with the SpecBytes/SampBytes self-checks.
- Probe evidence: API /api/raw-files for hyytiala 2024-07-10 lists 48 rpg-fmcw-94 raw files (LV0 ZEN hourly, MD5 checksums given). One whole LV0 file (33 MB) was fetched, because the API download ignored the range header. The stdlib port decoded 1114 profiles and 294,941 signal blocks into 1,405,163 TotSpec float32 values, min 1.08e-7, max 0.126, 0 non-positive, 99.8% distinct.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_084644_996848.jsonl`).
