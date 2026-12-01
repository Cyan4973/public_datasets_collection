# COSMIC-METISSE MESA EEP stellar-evolution tracks (Standard), float64

Maclean et al. (2026) computed MESA (revision 24081) stellar-evolution tracks
and resampled them onto equivalent evolutionary points (EEPs) in MIST format
for the COSMIC-METISSE binary population-synthesis code. The deposit is
doi:10.15139/S3/XXQBXM on UNC Dataverse, under CC0 1.0.

Each `<mass*1e4>_history.data.eep` file is one star: one initial mass at one
metallicity. It holds a table of `N_pts` EEP rows by `N_col` MESA history
columns, written as 17-significant-digit E-format doubles, which is the exact
float64 repr. The columns are star_age, star_mass, star_mdot, the He/CO core
masses and radii, log_L, log_LH, log_LHe, log_Teff, log_R, log_g, the surface
and central abundances, log_center_T, log_center_Rho, degeneracy, the
convective envelope, binding energy and timescales.

This recipe emits each track as one row-major little-endian float64 sample of
shape `N_pts x N_col`.

## Scope

- Only `Standard.tar.gz` (datafile 7561809, 894,820,552 B, MD5
  `cd9f76a6c70afd14eea061ea54605119`) is used. The NewCBM, NewWinds and
  NewWindsAndNewCBM physics variants are never mixed in.
- There are two series. Both sets carry the same 48 history columns, but
  they are kept separate because their EEP grids and physical regimes differ:
  - `metisse_hydrogen_star_eep_track_f64`: the `Standard/hydrogen/` tracks,
    ZAMS onward. Their primary EEPs run 1/202/353/454/(554)/605/631/707/808,
    plus 1409 for low masses, so tracks have 454, 631, 707, 808 or 1409 rows.
  - `metisse_helium_star_eep_track_f64`: the `Standard/helium/` naked
    He-star tracks. Their EEPs are 1/102/253, plus 854 for low masses
    (format_MESA_He.dat), so tracks have 253 or 854 rows.
- Each set publishes 28 metallicity folders. The pinned list is in
  `scripts/metisse_eep.py`, and the build fails if it changes. All 28 are
  about 3.6 GB of text, or about 0.9 GB as f64, which is too close to the
  1 GB cap. So the recipe keeps every other folder of the ascending-Z list:
  - 14 metallicities, Z = 1.4e-5, 2.8e-5, 5.6e-5, 9.8e-5, 2.1e-4, 4.2e-4,
    7e-4, 1.4e-3, 2.8e-3, 5.6e-3, 9.8e-3, 0.021, 0.042, 0.07.
  - Every track in a kept folder is taken whole. Rows are never cut.
- Stub tracks with fewer than 1,000 values are skipped and listed in
  `filtered/<id>/ingest_stats.json`. Example: `00003000_history.data.eep`,
  which has N_pts=1 because the run never got past its first EEP.

## Missing values

MESA's `-99` log-of-zero sentinel and exact zeros, for example `co_core_mass`
before C ignition, are kept as stored values. Each index row records
`zero_fraction` and `sentinel_minus99_fraction`. The probed He tracks show
about 9.5% zeros and 0.3% sentinels. Both `verify.sh` and the build fail on
non-finite or unparseable tokens and on row or column count mismatches.

## Index extras

Each index row also carries `track_set`, `z_folder`, `z_folder_value`,
`z_init_header`, `y_init_header`, `initial_mass`, `n_pts`, `n_eep`, `n_col`,
`eeps`, `phase`, `star_type`, `shape`, `min`/`max` (taken from the stored
float64) and `sha256`.

## Run

```bash
bash staging/unc_cosmic_metisse_mesa_eep_stellar_tracks_f64/download.sh   # ~895 MB
bash staging/unc_cosmic_metisse_mesa_eep_stellar_tracks_f64/build.sh
bash staging/unc_cosmic_metisse_mesa_eep_stellar_tracks_f64/verify.sh
python3 -I staging/unc_cosmic_metisse_mesa_eep_stellar_tracks_f64/scripts/metisse_eep.py selftest
```

- `download.sh` re-validates the Dataverse metadata (title, CC0, file id,
  size, MD5) on every run. It always starts from the `api/access` URL, which
  redirects to a signed S3 URL, and resumes with `curl -C -`.
- `build.sh` streams the tarball (`tarfile` mode `r|gz`) and does not extract
  it.
- `verify.sh` re-streams the archive with a separate gzip/ustar/pax reader and
  a regex tokenizer. It byte-compares every sample, checks the index min/max
  and zero/sentinel fractions, and rejects constant samples, samples that are
  more than 90% zero or sentinel, duplicate payloads, and degenerate
  mass/metallicity coverage. It also checks the manifest counts.

Logs are written to `.data/logs/unc_cosmic_metisse_mesa_eep_stellar_tracks_f64/`.

## Caveats

- Realized output (build of 2026-11-30): 1,719 samples, 482,888,448 bytes.
  - hydrogen: 1,188 tracks (85 masses x 12 Z, plus 84 x 2 Z), 0.1 to
    300 Msun, 396,913,920 bytes.
  - helium: 531 tracks (33 to 39 per Z), 0.35 to 150 Msun, 85,974,528 bytes.
  - 48 helium stub tracks with N_pts=1 were skipped. No hydrogen tracks were
    skipped.
- Zero fraction per track has a median of about 9.6% and a maximum of 17.9%.
  The -99 sentinel fraction is at most 0.61%.
- Each sample is a 2-D table of 48 heterogeneous quantities. Some are linear
  (ages up to about 1e10 yr, masses, abundances) and some are log10. Columns
  are physically distinct but are the same 48 columns in every sample.
- The header `Zinit` (for example 1.721e-3 in `folder_Z0002100`) differs from
  the folder Z label. Both are recorded.
