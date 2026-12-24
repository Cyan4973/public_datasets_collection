# NASA BARREL Campaign-4 2016 Balloon Payloads 4A-4H: Level-2 USPC Ultra Fast Spectra, Native 8-bit Per-Channel Bremsstrahlung X-ray Counts of the NaI(Tl) Spectrometer (30 raw energy channels per 10 ms accumulation, CDF_UINT1 'Counts'), Stored Record x Channel Order, One Payload-Day CDF per Sample, 13 of 16 Campaign-4 Daily Files, UInt8

- Candidate id: `barrel_uspc_10ms_bremsstrahlung_xray_spectrum_counts_u8`
- Width: uint8
- Quantity: Integer photon counts (0..~10 observed, CDF_UINT1 native) of atmospheric bremsstrahlung X-rays from precipitating radiation-belt electrons in each of 30 raw energy channels per 10 ms accumulation. The per-record energy edges in the 'energy' variable are auxiliary.
- Source: https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/
- Resources: https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4a/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4b/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4c/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4d/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4e/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4f/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4g/uspc/, https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/4h/uspc/, https://api.datacite.org/dois/10.48322/3azn-hd29, https://science.data.nasa.gov/about/license
- License: CC0-1.0 (DataCite rightsList on each BAR_4x_L2_USPC DOI; NASA Science Data default for NASA-led missions)
- License evidence: https://api.datacite.org/dois/10.48322/3azn-hd29
- License quote: DataCite record 'BARREL 4E X-ray Spectrometer (USPC) Bremsstrahlung X-ray Spectrum Ultra Fast Time Resolution, Level 2, 10 ms Data' (publisher Space Physics Data Facility): rightsList 'Creative Commons Zero v1.0 Universal', rightsIdentifier cc0-1.0. DOIs: 4A qqaw-g498, 4B x1vj-7e22, 4C 0exd-5863, 4D te8x-0295, 4E 3azn-hd29, 4F d1b9-1265, 4G evdm-e082, 4H np9h-zy23. The BARREL Data Use Policy: 'BARREL data products are made freely available to the public'. Its notify/acknowledge points are requests.
- Natural record: One payload-day Level-2 USPC CDF (bar_4X_l2_uspc_YYYYMMDD_v10.cdf). The series is the file's whole Counts array [records x 30] in stored order.
- Estimated samples: 13
- Estimated primary values: 744,000,000
- Estimated download bytes: 337,000,000
- Estimated primary bytes: 744,000,000
- Decode path: Stdlib CDF v3 reader: CDR->GDR->zVDR to 'Counts' (DataType 11 UINT1, dims [30], compressed). Walk the nested VXR tree to the CVVR blocks, gzip-decompress each, and concatenate to records x 30 bytes, written unchanged as uint8. Probe scripts: /tmp/autocollect/s/cdfvars.py and cdfpeek.py.
- Novelty kind: new_source
- Measurement type: balloon_bremsstrahlung_xray_spectrum_counts
- Instrument line: BARREL balloon NaI(Tl) X-ray spectrometer, USPC 10 ms 30-channel mode
- Archive collection: nasa_spdf_cdaweb
- Novelty evidence: novelty.py --terms barrel balloon bremsstrahlung: no BARREL, balloon X-ray or bremsstrahlung-spectrum family at any width. No entries in the registry or the pipeline. The --type balloon_bremsstrahlung_xray_spectrum_counts check gives 0. A CDAWeb UINT1 header scan of ~1,780 datasets found this as the only uncollected native-8-bit science count array.
- Homogeneity: Identical NaI(Tl) spectrometer on 8 campaign-4 payloads (Esrange, Aug 2016), one USPC 30-channel 10 ms mode, raw counts. Campaign 5 is excluded. The three largest campaign-4 files (4C 0822, 4G 0830, 4D 0822) are dropped by a pinned size rule to stay under 1 GB, leaving 13 files of 0.36M-3.89M records.
- Risks: (1) Strict v2: sparse low-mean Poisson (71-80% zeros, H0 about 1 bit, xz about 6.5x). It may sit near sparse-count families (k2 counting frames, BAT DPH), though the 30-channel periodicity is distinctive. (2) Possible fill warning on quiet files. (3) The data are not altitude-filtered: ascent records are included. (4) The PI-notification request in the policy is soft. (5) Output is large, about 744 MB; one file per payload (about 450 MB) is an alternative.
- Probe evidence: HEAD 200 on all 18 USPC files (5.1-105.6 MB). A 1-byte range GET with -L on bar_4c_l2_uspc_20160821_v10.cdf returned 206. Header of 4E 20160825: Counts UINT1 [30], maxrec 3,412,707; energy UINT2 [30]; TEXT 'Each record is a 10ms accumulation'. Decoded CVVR blocks: zeros 0.75-0.77, max 6-8, H0 0.97-1.06 bits, xz 6.2-6.7x.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_065746_342977.jsonl`).
