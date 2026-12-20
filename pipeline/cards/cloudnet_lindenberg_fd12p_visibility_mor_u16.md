# ACTRIS Cloudnet Raw Files (CC BY 4.0): DWD Lindenberg Vaisala FD12P Present-Weather Sensor 1-Minute Meteorological Optical Range (forward-scatter visibility, integer metres, instrument cap 50,000 m), One Daily PW*.DAT File per Sample, 2004-2014, Native Integer Metres as UInt16

- Candidate id: `cloudnet_lindenberg_fd12p_visibility_mor_u16`
- Width: uint16
- Quantity: Meteorological optical range (MOR, horizontal visibility) in metres, as the 1-minute value from the Vaisala FD12P forward-scatter present-weather sensor at the DWD Meteorological Observatory Lindenberg. This is the first numeric field after the 'FD <status>' tag in each line. The second numeric field is a 10-minute running average, which is derived and should be omitted or kept auxiliary.
- Source: https://cloudnet.fmi.fi/api/raw-files?instrument=fd12
- Resources: https://cloudnet.fmi.fi/api/raw-files?instrument=fd12, https://cloudnet.fmi.fi/api/download/raw/95e7326d-3657-4dac-9aa9-ee2a3a787ea7/PW090611.DAT, https://docs.cloudnet.fmi.fi/
- License: CC BY 4.0
- License evidence: https://docs.cloudnet.fmi.fi/
- License quote: Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence. (The same portal-wide statement, covering raw files served by the raw-files API, is the precedent for the accepted cloudnet_lindenberg_ld40_spf_backscatter_u16 and cloudnet_lindenberg_chm15k_beta_raw_f32.)
- Natural record: One instrument-day: one PW<yymmdd>.DAT raw file holding 1,440 one-minute lines for one UTC day
- Estimated samples: 3,900
- Estimated primary values: 5,600,000
- Estimated download bytes: 471,000,000
- Estimated primary bytes: 11,300,000
- Decode path: Fixed-width ASCII lines such as 'dd.mm.yyyy HH:MM[:SS] FD <status 100/102> <MOR_1min> <MOR_10min> <present-weather codes...>'. Split on whitespace, require token[2]=='FD', parse token[4] as int (missing shows as '/////' and is dropped), require 0 <= v <= 50000, emit little-endian uint16 per daily file. Drop duplicated minutes. Pure stdlib (str.split/int/array). The raw-files API JSON gives uuid, checksum (md5), size and downloadUrl per file, for pinning.
- Novelty kind: new_quantity
- Measurement type: meteorological_optical_range
- Instrument line: vaisala_fd12p_present_weather_sensor
- Archive collection: cloudnet.fmi.fi
- Novelty evidence: novelty.py --terms fd12 / 'present weather sensor': no matches. 'optical range' matches only knmi_uurgeg_hourly_visibility_vv_code_u8, which holds hourly SYNOP VV class codes (8-bit categorical), not continuous MOR in metres. No 16-bit visibility family appears locally or in the downstream list (the isd_* families have no visibility). Only the archive is shared with the accepted Cloudnet ceilometer recipes (LD40 u16, CHM15k f32): a different instrument, a different quantity and different files (instrument=fd12).
- Homogeneity: A single instrument (DWD FD12P, Lindenberg), a single unit (m) on an integer-metre lattice, one cadence (1 min) and one quantity throughout 2004-2014. The status token (100/102) and the 10-minute average are not emitted. The 2004-2006 lines carry seconds in the timestamp and extra trailing fields, but the MOR column position is unchanged.
- Risks: About 2.4% of each downloaded file is kept (130 KB per day for 2.9 KB kept); ~11 MB primary from 471 MB, with no leaner product. The cloudnet download endpoint ignores HTTP Range, so each file is fetched whole. Some saturation runs at the 50,000 m cap: ~8% overall in an 8-day probe, up to ~49% on a clear summer day, so some days may approach the 80% one-value fill warning. Single site.
- Probe evidence: raw-files API, instrument=fd12: 3,926 files (2004-01-01..2014-11-17, site lindenberg, 470,957,758 bytes total, median 119 KB). Instrument record: 'DWD FD12P', model Vaisala FD12P, owner German Meteorological Service. A one-byte range GET returned HTTP 200 with the full 132,271 B, so Range is ignored. A random 8-day probe decoded 11,496 one-minute MOR values: range 0-50,000, ~1,300 distinct values per day, 8.2% at the 50,000 cap; examples 05.07.2005 (0% cap, min 83 m), 16.02.2013 (fog, min 129 m), 17.06.2010 (49% cap).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_070729_629675.jsonl`).
