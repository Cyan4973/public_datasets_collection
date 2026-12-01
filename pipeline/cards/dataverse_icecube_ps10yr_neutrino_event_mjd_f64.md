# IceCube 10-Year All-Sky Point-Source Neutrino Sample (2008-2018, Harvard Dataverse DVN/VKL316, CC0): Per-Event Interaction Times (MJD, 1e-8 day), One Season per Sample, Float64

- Candidate id: `dataverse_icecube_ps10yr_neutrino_event_mjd_f64`
- Width: float64
- Quantity: Interaction time (MJD, UT1, given to 1e-8 days, about 1 ms) of every track-like muon-neutrino candidate event in IceCube's 10-year time-integrated point-source selection, in chronological order within each detector season (IC40, IC59, IC79, IC86-2011 ... IC86-2017). The values need 13 significant digits, so f64 is the honest width.
- Source: https://icecube.wisc.edu/data-releases/2021/01/all-sky-point-source-icecube-data-years-2008-2018/
- Resources: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/VKL316, https://dataverse.harvard.edu/api/access/datafile/10218367?format=original, https://dataverse.harvard.edu/api/access/datafile/10218418
- License: CC0 1.0
- License evidence: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/VKL316
- License quote: latestVersion.license = {'name': 'CC0 1.0', 'uri': 'http://creativecommons.org/publicdomain/zero/1.0', 'rightsIdentifier': 'CC0-1.0'} (dataset version 2.0)
- Natural record: One detector season's event file, events/<season>_exp (about one year of data-taking each). There are 10 seasons: IC40 (~37k events, the smallest) up to IC86-2017 (~146k events). The sample is that season's MJD column.
- Estimated samples: 10
- Estimated primary values: 1,134,000
- Estimated download bytes: 116,000,000
- Estimated primary bytes: 9,100,000
- Decode path: curl the original CSV/whitespace text of the 10 'events' files by datafile id (?format=original): IC40 10218360, IC59 10218364, IC79 13656885, IC86_I 10218367, IC86_II 10218359, IC86_III 10218362, IC86_IV 10218365, IC86_V 10218363, IC86_VI 10218361, IC86_VII 13656886. Verify the md5 from the API. Skip '#' header lines, split on whitespace, take column 0 with float(), pack '<d'. Pure stdlib. Important: the 'uptime' folder has identically named *_exp files (~40-57 KB), so select by datafile id or directoryLabel == 'events', never by filename.
- Novelty kind: new_modality
- Measurement type: neutrino_event_times
- Instrument line: IceCube Neutrino Observatory in-ice DOM array (IC40/IC59/IC79/IC86), track-like muon-neutrino point-source event selection
- Archive collection: harvard_dataverse
- Novelty evidence: novelty.py --url: no URL matches. Terms icecube/neutrino/VKL316 match only unrelated 'neutrino' simulations: The Well neutron-star-merger f32, accepted, and the ICARUS LArTPC f16, rejected. No registry or ledger entry for IceCube. --type neutrino_event_times: 0 families. The closest existing type is photon_event_times (Fermi GBM TTE f64), a different instrument and process: a gamma-ray burst photon list vs a decade-long all-sky neutrino event list. Read-only zlsim fingerprint screen (4 seasons, 19.6k events each) against the 64-bit library: nearest crossref_indexed_ts_u64 0.0831, gmn beg_julian_date 0.0839, CORS pseudorange 0.0973. All are above the 0.05 redundancy distance.
- Homogeneity: One series, one unit (MJD days, UT1), one generation process: IceCube track reconstruction plus the PS event selection, with times written at 1e-8 day. Detector configurations differ (IC40/59/79 partial arrays vs IC86 full), which changes the event rate but not the quantity's unit or lattice. Keep the other columns (log10 E with 2 decimals, AngErr, RA/Dec/Az/Zen with 3 decimals) out of the primary payload. They are low-precision fixed-point values that would be widened at 64 bits.
- Risks: (1) Small family: about 9 MB total and 10 samples. That is the entire published population (rule-4 OK, floors easily met), but it is far below the ~100 MB downstream target. (2) Only one primary series. (3) The predicted zlsim verdict is OK rather than STRONG: the nearest fingerprint is 0.083, and sorted time tags resemble other timestamp families in shape. A full gate run might still find compression closeness to crossref/gmn Julian-date series; the probed distance is well clear, though. (4) One known duplicated event in IC86-2015 (documented in the readme); keep it as published. (5) The uptime/events filename collision must be handled by file id.
- Probe evidence: Dataverse API: CC0 1.0, version 2.0. The 10 events files have original sizes 3.76-14.87 MB (total ~115.7 MB) with md5 values listed. Ranged GETs of datafiles 10218367, 10218359, 10218360 and 10218364 (?format=original) returned header '# MJD[days] log10(E/GeV) AngErr[deg] RA[deg] Dec[deg] Azimuth[deg] Zenith[deg]' and rows like '55694.99190986 4.55 0.20 242.625 -22.626 75.666 67.342'. Parsed 19,605 events per file: MJD strictly chronological in all 4. Readme (datafile 10218418) confirms the 1e-8-day MJD precision and the events/uptime folder layout.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_154654_730000.jsonl`).
