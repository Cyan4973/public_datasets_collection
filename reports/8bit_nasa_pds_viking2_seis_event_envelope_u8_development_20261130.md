# Viking Lander 2 seismometer event-mode envelope uint8 development

## Outcome

Accepted `nasa_pds_viking2_seis_event_envelope_u8`. It is the complete restored event-mode envelope record of the Viking Lander 2 three-axis short-period seismometer (Utopia Planitia, Mars, sols 0–~560, 1976-09-04 to 1978-03-17). The values are the instrument's onboard 7-bit envelope codes, emitted unchanged as uint8, with one sample per axis per sol.

This is the corpus's first seismic-envelope family at any width. The existing seismometer families (`earthscope_xa_apollo_pse_lunar_seismogram_i16`, `earthscope_dw_dwwssn_lp_seismogram_i16`) are raw 16-bit ground-motion waveforms. This family is the onboard-filtered, compressed amplitude envelope (0.5 Hz low-pass, 1.01 s cadence). Novelty kind: `new_quantity` (the scout's `new_modality` was an overclaim). Measured breadth is OK: the nearest family is `noaa_asos_1min_pg1_wind_speed_u8` at feature distance 0.0624 (loss 0.017). That neighbour fits a signal dominated by wind-driven lander vibration.

## Source and rights

- Source: NASA PDS Geosciences Node, data set `VL2-M-SEIS-5-RDR-V1.0`, volume `VL_9020`, `https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/`
- Files used: `data/vpds_event_{x,y,z}amp.csv` (34,735,970 / 34,579,194 / 35,035,641 bytes) with their `.lbl` labels, `document/vpds_event_xyzamp_format.txt`, and `vl_9020_240503.md5`
- Pinned MD5s (from the volume list): x `ca38fb5513b0deffbcd8b8566794f94d`, y `e1052da65fce7cd16804bf78ccad7d5d`, z `03cb804adc9a9fe97301fcf99ba236f7`
- Local SHA-256: x `63181897c7740ea4d0484250d4d590c1e5014702e5be4c6afdfa470aa01c1ccd`, y `83338a2a9c95d24384ffcd8ce2c325e16ea328a585c8a9501d0eab3420249371`, z `6e66daf0aceda3d976d0122661c40dd1e3660a3865c2addc38fafb17182e024a`
- Download: 104,370,280 bytes in the download directory
- Rights: NASA SMD science information policy ("information produced from SMD-funded scientific research activities be made publicly available"). The data is archived anonymously in NASA PDS, and the restoration was funded by NASA MDAP grant NNX12AJ47G. Requested citation: R. D. Lorenz, Y. Nakamura, J. Murphy, *Viking Seismometer Data Restoration and Meteorological Application*, VL2-M-SEIS-5-RDR-V1.0, PDS, 2016. Same basis as the accepted `nasa_pds_sharad_edr_raw_echo_i8`, `nasa_pds_mola_megdr_i16` and other PDS Geosciences recipes.

## Shape and conversion

Each CSV row is one 51.5 s telemetry frame: record number, decimal sol, sol/hour/minute/second, then 51 envelope codes (7-bit unsigned, per the label and format document). Frames run back to back within acquisition periods: the median step is 51.5 s and 89.6% of steps fall within 50–55 s. Most gaps are single-frame dropouts.

A sample is one axis for one `DATA_ACQUISITION_SOL`: all kept frames concatenated in archive order, one byte per code, with no scaling or remap. Axes are never mixed, and single frames are never samples. This is a seismometer day volume, like the Apollo PSE station-day precedent. Splitting at 5-minute gaps would still give a median of 3,162 values, so the sol grouping does not rescue a sub-floor shape.

Row policy, identical in build and verify:
- drop rows without exactly 57 fields, rows that fail to parse, and rows with a reading outside 0–127: none in any file;
- drop exact duplicate frames (same decimal-sol tag and all 51 readings): 4,812 (x) and 4,814 (y, z). These are restoration re-reads, including tape blocks of up to 888 frames;
- drop sol groups with fewer than 20 frames: 8 per axis (32 frames);
- drop sol groups with mode share above 0.90: none (the maximum is 0.890).

Not collected: the FREQ zero-crossing files (the builder reports a cumulative mod-32 counter; I did not verify this, and the exclusion only narrows scope), the high-rate 20.2 Hz waveforms (a different regime), and the meteorology tables.

## Accepted output

- Samples: 1,530 (510 sols × 3 axes)
- Primary values / bytes: 38,439,975 (x 12,813,393; y 12,813,291; z 12,813,291)
- Sample size: min 1,020, p10 3,315, median 17,977.5, p90 53,244, max 87,006 values
- Codes: all 128 occur, 127 occurs 78 times; shares are 1 = 43.66%, 2 = 25.10%, 3 = 8.39%, 4 = 4.60%, 0 = 4.33%; order-0 entropy 2.73 bits
- Per-sample mode share: p10 0.255, median 0.488, p90 0.761, max 0.890; samples above 0.75 hold 5.4% of values
- Aggregate SHA-256 of the samples in index order: `2e4536ac671baf19b0a53941ec88451094b90c5b22b19d6aeb1d14ad014ad250`

## Caveats

- The README's account of duplicates (midnight straddles plus one ~13-frame block) understates the re-read blocks. The dedup itself is correct.
- About 0.34% of X frames (853 with more than 4 distinct codes) repeat an earlier frame under a sol tag shifted by ~30, 60 or 90 sols. This is a restoration time-tag ambiguity. They are kept; the effect is negligible.
- 68 single stray-sol frames and occasional backward time steps (41 in Z) are kept in archive order.
- Daytime signal is mostly wind and lander vibration, not marsquakes.

## Judge checks

- `gate.py`: PASS, no warnings. I re-ran `verify.sh` and it succeeded: an independent csv-module parse with byte-for-byte comparison of all 1,530 samples, plus SHA-256, min/max, sample set and manifest totals.
- `build.sh` and `verify.sh` read only local files. A grep of the scripts found no credentials.
- I read every sample with stdlib Python to get the histograms, longest constant runs (max 77), duplicate hashes (none), axis cross-identity (0 identical frames) and lag-1 autocorrelation.
- I traced duplicate frames and residual repeated frames in the raw CSVs, and checked the gap distribution and session-split medians for rule 8.
- In a small probe of `catalog/seismic_inst.cat` and `seismic_dataset.cat`, I confirmed the event-mode definition (7-bit envelope, 0.5 Hz low-pass, 1.01 s), maximum gain about 99% of the time, and that event data were taken all day for sols 0–60 and at night afterwards.
- `novelty.py` (`--url`, `--terms`, `--type/--instrument/--archive`, `--vocabulary`) shows no Viking or envelope family locally or downstream; seismometer families exist only as 16-bit waveforms.
- I fetched the license page and confirmed the quoted SMD sentence; it is the same basis as about a dozen accepted PDS recipes.
- Fill warning: zlsim's 0.80 comes from a quiet-sol window at the code-1 noise floor. The source has no fill value and the warning is justified.
