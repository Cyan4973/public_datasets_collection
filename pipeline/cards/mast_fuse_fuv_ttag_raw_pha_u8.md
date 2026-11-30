# FUSE (Far Ultraviolet Spectroscopic Explorer) Raw Time-Tag Photon Events, Detector Segment 1A: Native 8-bit Microchannel-Plate Pulse-Height Amplitude (PHA, 0-31) per Exposure, UInt8

- Candidate id: `mast_fuse_fuv_ttag_raw_pha_u8`
- Width: uint8
- Quantity: Per-photon pulse-height amplitude (charge-cloud amplitude, 5-bit, 0-31) from the FUSE delay-line microchannel-plate detector segment 1A. It is the EVENTS table column 'PHA', TFORM '1B', in the raw TTAG files (*1attagfraw.fit.gz). The value sequence follows photon arrival order.
- Source: https://archive.stsci.edu/missions/fuse/data/
- Resources: https://archive.stsci.edu/missions/fuse/data/, https://archive.stsci.edu/missions/fuse/data/a0340101/a03401010011attagfraw.fit.gz, https://archive.stsci.edu/missions/fuse/data/d1710101/d17101010011attagfraw.fit.gz, https://archive.stsci.edu/publishing/data-use
- License: CC0-1.0 / public domain (NASA mission data at MAST)
- License evidence: https://archive.stsci.edu/publishing/data-use
- License quote: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use." The only collections listed as not public domain are the Digitized Sky Survey (and Guide Star Catalogs); FUSE is neither. This is the same evidence basis as the accepted mast_iue_swp_raw_image_u8.
- Natural record: One raw TTAG exposure file for detector segment 1A (<obs><exp>1attagfraw.fit.gz). Each sample is the full PHA column of the EVENTS extension. Probes: 115,608 events (a0340101, 2000), 74,113 (d1710101, 2004-02-12), 26,935 (g927..., 2006-11-26). Files are 0.38-0.58 MB gzipped.
- Estimated samples: 1,500
- Estimated primary values: 105,000,000
- Estimated download bytes: 700,000,000
- Estimated primary bytes: 105,000,000
- Decode path: gzip.open, then a pure-stdlib FITS reader. Walk 2880-byte header blocks, locate XTENSION=BINTABLE EXTNAME=EVENTS with TTYPE4='PHA' TFORM4='1B', NAXIS1=9 (TIME 1E, X 1I, Y 1I, PHA 1B), and take byte 8 of each row. Discovery: Apache listing of /missions/fuse/data/ (5,905 observation dirs), then each dir listing, filtering the regex [a-z0-9]+1attagfraw\.fit\.gz. Check the primary header INSTMODE='TTAG' and DETECTOR='1A'.
- Novelty kind: new_source
- Measurement type: photon_event_attributes
- Instrument line: fuse_fuv_mcp_detector_1a
- Archive collection: mast_fuse
- Novelty evidence: novelty.py --url https://archive.stsci.edu/missions/fuse/data/ --terms FUSE 'pulse height' ttag: no URL match, only spurious 'fuse' substring hits (diffuse, mid360 text). No registry or ledger entries. The FUSE archive was never used. --type photon_event_attributes lists NICER detector address u8, NICER PI i16 and Fermi LAT f32; none is an MCP pulse-height distribution. MAST is used only for IUE raw frames and JWST ramps (different quantities).
- Homogeneity: One detector segment (1A), one observing mode (TTAG raw), one quantity and scale (5-bit PHA 0-31). Histogram-mode (HIST) files and other segments (1B/2A/2B) are excluded. The PHA distribution evolves with MCP gain sag over 1999-2007, and a persistent spike at 15-16 appears in all probes; this is genuine detector behaviour within one regime, not mixed sources. Calibration-program directories (prefix m/s) could optionally be excluded to keep science pointings only.
- Risks: (1) Breadth: values are nearly independent of each other (repeat-rate 0.09-0.28) with low entropy (3.6-4.5 bits), so the gate might find them close to downstream nicer_rawx/rawy_u8 or nicer_detector_id_u8, which are also nearly independent small-alphabet event attributes. The distribution shapes differ (peaked gain curve with a 15/16 spike vs uniform detector IDs). (2) Extraction ratio is about 1:9 of the decompressed table (TIME, X, Y dropped), so about 700 MB is downloaded for about 105 MB kept; the absolute signal is still large. (3) Only 5 bits of 8 are used (as with the accepted Voyager 4-bit family). (4) Some observations have dozens of exposures; cap per observation (e.g. the first 1A exposure per obs dir) to spread across targets and epochs.
- Probe evidence: HEAD of a03401010011attagfraw.fit.gz returned 200, Content-Length 582636. Fetched three small raw files (0.3-0.6 MB each) and parsed the primary header (INSTMODE TTAG, DETECTOR 1A, EXPTIME 1684.9 s) and the EVENTS table (TFORM 1E/1I/1I/1B). PHA histograms cover 0-31. Entropy is 4.47 bits (2004) and 3.62 bits (2006); the spike at 15/16 is in every probe. The /missions/fuse/data/ listing has 5,905 obs dirs; sampled dirs hold 1-25 1A TTAG exposures each. The MAST data-use page was re-fetched with the CC0 sentence present.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_011704_151258.jsonl`).
