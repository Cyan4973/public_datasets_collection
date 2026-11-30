# ROSAT PSPC-B Pointed Observations: Per-Photon Proportional-Counter Pulse-Height (PHA, 256-channel 8-bit ADC) Event Sequences, UInt8

- Candidate id: `heasarc_rosat_pspcb_event_pha_u8`
- Width: uint8
- Quantity: Raw pulse-height-analyser channel of each detected soft X-ray photon (0.1-2.4 keV gas proportional counter). This is an energy-proportional ADC code on the instrument's 256-channel lattice. FITS stores it 1-based (TLMIN3=1, TLMAX3=256), so the stored value is PHA-1 (0..255): a lossless re-indexing to the hardware channel. Events stay in arrival-time order within one observation.
- Source: https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/
- Resources: https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/, https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/700000/rp700068a01/rp700068a01_bas.fits.Z
- License: LicenseRef-NASA-SMD-Open-Data (NASA mission data, public)
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: NASA SMD states that information produced from SMD-funded scientific research is held as a public trust, made publicly available, and openly shared. (Same rights basis and evidence page as the accepted nasa_heasarc_nicer_detector_u8 recipe, which is from the same HEASARC archive.)
- Natural record: One ROSAT PSPC pointed observation (rpNNNNNNxNN): the PHA column of the STDEVT extension of <obs>_bas.fits.Z, in time order. Sampled bas files run about 220 KB to 2.6 MB compressed, roughly 10k-130k events each (about 20 bytes per event compressed, 22 bytes per row raw).
- Estimated samples: 1,000
- Estimated primary values: 45,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 45,000,000
- Decode path: curl the .fits.Z files. Decompress Unix-compress (LZW) with the `gzip -dc` CLI, or a ~30-line pure-Python LZW decoder. Parse the FITS headers as 2880-byte blocks of 80-char cards. Locate EXTNAME='STDEVT'; NAXIS1=22. Rows are big-endian >hhhhdhhh (X,Y,PHA,PI,TIME,DETX,DETY,STATUS); take PHA, subtract 1, write uint8. Filter by primary-header INSTRUME='PSPCB' and DATE-OBS. Probe-validated: a 40 KB range prefix of rp700068a01_bas.fits.Z decoded through gzip -dc and struct gave 1,634 events, PHA 7..230.
- Novelty kind: new_source
- Measurement type: photon_event_attributes
- Instrument line: rosat_pspc_b_proportional_counter
- Archive collection: heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data
- Novelty evidence: novelty.py --url .../FTP/rosat/ --terms rosat pspc: no recipe, registry, ledger or downstream match (same host only: NICER, Fermi LAT, SDO). At 8 bits, photon_event_attributes holds NICER detector address (a location, not an energy) and FUSE MCP PHA (0-31, the charge-cloud gain distribution of a microchannel plate). This is the first gas-proportional-counter X-ray spectrometer, and the first full 8-bit spectral PHA (0-255) carrying source-spectrum energy information. NICER PI exists only at 16 bits (i16, a different instrument). Not in attempts/dataset_status.tsv or pipeline/candidates.tsv.
- Homogeneity: Keep only INSTRUME='PSPCB' (PSPC-C has a different gain and operated only until Jan 1991). Keep only pointed observations (rp*), not RASS survey scans. Keep only observations after the PSPC-B high-voltage reduction of Oct 1991, which changed the PHA gain scale; the builder should confirm the cutover from header dates. Store raw PHA, never PI (PI spans 1-500 and is gain-corrected). One sample per observation. Selection can be every Nth listed observation, or largest-first across the ~5,500 rp directories, to stay near a 1 GB download.
- Risks: (1) Byte breadth: PHA draws are near-iid from a skewed distribution (low-channel peak around 10-25, tail to about 230). This shape resembles PacBio pulse-width codes, which made digitraffic_tms speed WEAK, so zlsim WEAK is a real possibility. The wider 0-255 range and spectral bumps may separate it from FUSE PHA (0-31). (2) Extraction ratio is about 1/22: ~1 GB of .Z yields ~45 MB of u8. That is tolerable because the absolute kept signal is large and there is no leaner product, but the volume could be trimmed. (3) Same quantity class as the accepted FUSE PHA (photon_event_attributes at 8 bits), so the judge may rank novelty as new_source, not new_quantity. (4) .Z files need LZW decompression; the gzip CLI handles it.
- Probe evidence: Directory listings are live: 10 top-level groups and ~5,519 rp observation directories (94+1154+1216+279+257+275+389+1015+412+400). Sampled 19 bas file sizes: 223 KB to 2.6 MB. A one-file range GET (bytes 0-40000) decoded to a primary header (TELESCOP='ROSAT', INSTRUME='PSPCB'), STDGTI, and STDEVT with NAXIS2=19946 rows, NAXIS1=22, PHA TFORM 1I, TLMIN3=1, TLMAX3=256. 1,634 decoded events had PHA min 7, max 230, mode region 8-16.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_050326_817756.jsonl`).
