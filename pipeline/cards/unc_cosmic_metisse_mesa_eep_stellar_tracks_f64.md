# COSMIC-METISSE MESA Stellar-Evolution EEP Tracks (Maclean et al. 2026, UNC Dataverse, CC0): Per-Track 48-Column Evolutionary Tables (star_age, star_mass, mdot, core masses/radii, log L/LH/LHe, log Teff, log R, log g, surface abundances, ...), Native 17-Digit Float64

- Candidate id: `unc_cosmic_metisse_mesa_eep_stellar_tracks_f64`
- Width: float64
- Quantity: Stellar-evolution model track tables from MESA (r24081), resampled onto equivalent evolutionary points (EEPs): per initial mass and metallicity, rows = EEPs (~850-1,700), columns = 48 physical quantities. They are printed as 17-significant-digit E-format doubles (exact float64 repr), so the values are native f64, not widened decimals.
- Source: https://dataverse.unc.edu/dataset.xhtml?persistentId=doi:10.15139/S3/XXQBXM
- Resources: https://dataverse.unc.edu/api/access/datafile/7561809, https://dataverse.unc.edu/api/datasets/:persistentId/?persistentId=doi:10.15139/S3/XXQBXM
- License: CC0 1.0
- License evidence: https://dataverse.unc.edu/api/datasets/:persistentId/?persistentId=doi:10.15139/S3/XXQBXM
- License quote: Dataverse dataset metadata: latestVersion.license.name = "CC0 1.0" (applies to all 5 files, including Standard.tar.gz).
- Natural record: One EEP track file (<mass>_history.data.eep) = one star (initial mass, metallicity Z, hydrogen or helium track set): a full row-major table of ~850-1,700 EEP rows x 48 columns (~40k-80k f64).
- Estimated samples: 3,500
- Estimated primary values: 60,000,000
- Estimated download bytes: 894,820,552
- Estimated primary bytes: 480,000,000
- Decode path: curl the single Standard.tar.gz (894,820,552 bytes; S3-redirected via Dataverse, Range supported). Stream it with Python tarfile mode 'r|gz' and pick members matching */eeps/*_history.data.eep. Skip '#' header lines (keep initial_mass/Z/N_pts/N_col from the header for the index). For each data line, split() and float() each token, which gives the exact double from the 17-digit repr. Write row-major little-endian f64 with struct.pack. Suggest two series, hydrogen/ and helium/ track sets, kept separate because column sets and regimes differ. Total stays under 1 GB unpacked-to-binary (3.6 GB text / ~32 chars per value is about 0.9 GB f64), so cap or subset metallicities if needed.
- Novelty kind: new_modality
- Measurement type: stellar_evolution_track
- Instrument line: MESA r24081 stellar-evolution code, MIST-style EEP resampling for COSMIC-METISSE (Maclean et al. 2026), Standard physics variant
- Archive collection: dataverse_unc
- Novelty evidence: novelty.py --url (UNC Dataverse) and --terms MESA/METISSE/'stellar tracks' return no URL, recipe, registry, ledger or downstream matches. No stellar_evolution_track (or any stellar-structure model) type exists in --vocabulary, and grep of pipeline/candidates.tsv and attempts/dataset_status.tsv for MESA/MIST/stellar evolution finds nothing. --type stellar_evolution_track: 0 same-type, 0 same-archive (dataverse_unc).
- Homogeneity: One code (MESA r24081, MIST-format EEP resampling), one model variant (the 'Standard' tarball only; do not mix NewCBM/NewWinds variants), and one table layout per track set. Hydrogen-rich and helium-star tracks have different format files and regimes, so keep them as separate series. Columns mix ages (1e4-1e10 yr), masses, log quantities, and abundances down to 1e-70, plus exact zeros and a -99 log-of-zero sentinel. That mix is intrinsic to the record and identical across tracks.
- Risks: 1) Byte-level breadth is unmeasured. Smooth f64 sequences have gone zlsim WEAK at 64 bits before, but here each row interleaves 48 heterogeneous columns with exact zeros, sentinels and 70-decade abundances, which should differ from smooth single-field grids. 2) One ~895 MB download is needed even if only part is kept, though the kept signal is large. 3) The exact track count is unverified (estimated from 3.6 GB unpacked at ~0.4-1.3 MB per file). 4) Dataverse access URLs redirect to time-limited S3 signed URLs, so download.sh must use curl -L on the api/access URL each time. 5) Some columns (e.g. co_core_mass early on) are zero for long stretches; per-track zero fraction is moderate, not dominant.
- Probe evidence: Range GET bytes 0-1,500,000 returned 206 and gunzipped to 7.0 MB of tar. Members seen: Standard/helium/folder_Z0002100/eeps/00009150_history.data.eep (1,317,168 B; header 'MIST version number = 1.1, MESA revision number = 24081', initial_mass 9.1498713275E-01, N_pts 854, N_EEP 4, N_col 48), data rows like '3.0811488133876810E+004 9.1498713275332522E-001 -4.1761198352197013E-010 ...', plus format_MESA_He.dat and 28 Z*_metallicity.in files. Dataverse API lists 4 model tarballs (~890 MB each) plus work_bigZ.tar.gz, licence CC0 1.0. A one-byte range on api/access/datafile/7561809 returned HTTP 206.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_162648_662071.jsonl`).
