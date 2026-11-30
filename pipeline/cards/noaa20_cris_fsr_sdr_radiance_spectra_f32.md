# NOAA-20 CrIS Full-Spectral-Resolution SDR Calibrated Infrared Radiance Spectra (LW/MW/SW bands, ES_Real*), Native Float32

- Candidate id: `noaa20_cris_fsr_sdr_radiance_spectra_f32`
- Width: float32
- Quantity: Calibrated Earth-scene spectral radiance in mW/(m^2 sr cm^-1) from the Cross-track Infrared Sounder, a Fourier-transform interferometer. Each granule array is [4 scans x 30 fields of regard x 9 FOVs x channels], with the channel axis fastest: LW 717 channels (650-1095 cm^-1), MW 869 (1210-1750 cm^-1), SW 637 (2155-2550 cm^-1). The spectra are smooth thermal-emission continua cut by CO2, H2O and O3 absorption lines.
- Source: https://registry.opendata.aws/noaa-jpss/
- Resources: https://noaa-nesdis-n20-pds.s3.amazonaws.com/?list-type=2&prefix=CrIS-FS-SDR/2025/06/01/, https://noaa-nesdis-n20-pds.s3.amazonaws.com/CrIS-FS-SDR/2025/06/01/SCRIF_j01_d20250601_t0000269_e0000567_b39039_c20250601003637239000_oeac_ops.h5
- License: NOAA open data (NODD): open to the public, usable as desired, attribution requested
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-jpss.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. ... NOAA requests attribution for the use or dissemination of unaltered NOAA data.
- Natural record: One 32-second CrIS SDR granule (SCRIF_j01_*.h5). It holds three primary series, ES_RealLW, ES_RealMW and ES_RealSW, each a complete [4,30,9,nchan] float32 array of 774,360, 938,520 and 687,960 values (2,400,840 per granule).
- Estimated samples: 80
- Estimated primary values: 192,067,200
- Estimated download bytes: 1,265,000,000
- Estimated primary bytes: 768,268,800
- Decode path: HDF5 (IDPS SDR). Probing one granule showed that each ES_Real*/ES_Imaginary* dataset is a single chunk compressed with the deflate and shuffle filters. Decompressed sizes match exactly: 3,097,440 / 3,754,080 / 2,751,840 bytes = 4*30*9*{717,869,637}*4. The values are little-endian float32 after a 4-byte unshuffle. The builder should walk the HDF5 object headers and v1 chunk B-tree in pure stdlib (zlib plus a byte unshuffle), as earlier recipes did (zenodo_lodopab_ct_sinograms_f32, dandi_*), to locate /All_Data/CrIS-FS-SDR_All/ES_Real{LW,MW,SW}. Granule selection: list one or two days (S3 ListObjectsV2 with prefix=CrIS-FS-SDR/YYYY/MM/DD/) and take every Nth granule so that day/night and all latitudes are covered.
- Novelty kind: new_modality
- Measurement type: ir_sounder_radiance_spectrum
- Instrument line: noaa20_cris_fts
- Archive collection: noaa-nesdis-n20-pds.s3.amazonaws.com/CrIS-FS-SDR
- Novelty evidence: novelty.py --url https://noaa-nesdis-n20-pds.s3.amazonaws.com/ --terms CrIS 'infrared sounder' VIIRS JPSS: no URL, registry, ledger or downstream matches (the only term hit is nasa_pds_crism_trdr_i16, a substring match on 'cris'). No hyperspectral thermal-IR sounder radiance exists in the vocabulary. The nearest type, spectrum_1d, holds DESI optical flux, AfSIS lab FTIR absorbance, XRD and MS spectra, all lab or astronomical. This is satellite Earth-emission interferometer spectra in a 4-D scan geometry.
- Homogeneity: One instrument (NOAA-20 CrIS, FSR mode), one product version (oeac_ops) and one unit. The three bands differ in magnitude (LW median about 74, MW about 7.6, SW about 0.4 radiance units), so each band must be its own series, never pooled. No fill was found in the probed granule (all values finite, from -0.02 to 121). Keep the imaginary parts and geolocation out of the primary payload.
- Risks: Needs a careful pure-Python HDF5 walker (superblock v0/v2, B-tree v1 chunk index). Each file is single-chunk per dataset, so this is manageable. The download is about 1.6x the primary bytes because each 15.8 MB file also carries imaginary spectra and quality flags. Lower the granule count to suit the per-candidate byte cap; 60 granules is still about 576 MB of output. Adjacent channels are highly correlated, which helps compression but should differ from the existing spectrum_1d families.
- Probe evidence: S3 listing of CrIS-FS-SDR/2025/06/01/ shows granules of about 15.7-15.9 MB. Fetched one granule (15,732,460 bytes, under the 20 MB cap). Scanned for its zlib streams and unshuffled them: LW q0/q50/q99 = 19.6/74.2/105.8, MW 0.22/7.6/39.4, SW -0.019/0.395/1.70, with zero fill values. The AWS registry YAML lists CrIS-FS-SDR among the products kept with no retention policy.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_212806_619227.jsonl`).
