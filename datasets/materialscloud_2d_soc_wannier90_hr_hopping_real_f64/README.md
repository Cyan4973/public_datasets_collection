# Materials Cloud 2D SOC Wannier90 Hamiltonians: Re H_mn(R), float64

Real part of every tight-binding Hamiltonian matrix element in the 426
Wannier90 `aiida_hr.dat` files of Materials Cloud Archive record
[rfcdy-wcy32](https://archive.materialscloud.org/records/rfcdy-wcy32)
(J. Zhou, S. Poncé, J.-C. Charlier, *High-throughput calculations of spin Hall
conductivity in non-magnetic 2D materials*, doi:10.24435/materialscloud:yv-h7,
CC BY 4.0).

## Material

- 426 non-magnetic 2D monolayers: 216 insulators + 210 metals, all from one
  automated fully-relativistic (spin-orbit) workflow: Quantum ESPRESSO 7.2 +
  Wannier90 3.1.0, PseudoDojo nc-fr-04 PBE standard (record README.txt).
- One sample = one material's complete Wannier Hamiltonian file
  `Data/Wannier_Hamiltonians/{insulators|metals}/<formula>_<spacegroup>/aiida_hr.dat`.
- Primary series `wannier90_hr_real_ev_f64`: column 6 of every data row
  (`R1 R2 R3 m n Re Im`), i.e. Re H_mn(R) in eV, in stored order
  (R blocks in file order; within a block n slow, m fast).
- Metals and insulators are the same quantity from the same code, unit and
  print format; they are kept together as one family.

## Width honesty

Wannier90 computes `ham_r` in double precision and prints it as `F12.6`, so the
values sit on an exact 1e-6 eV decimal lattice and include signed zeros
(`-0.000000`, preserved as -0.0). float64 is the honest width: these are
double-precision results rounded by the printer, not integer codes. The recipe
does not re-code them as int32 micro-eV.

## Native redundancy

Hermiticity, H(-R) = H(R)^†, means roughly half of each file's Re entries
mirror other entries (Re H_nm(-R) = Re H_mn(R) up to print rounding). This is
native to the hr.dat format and is kept as is. Magnitudes decay exponentially
with |R|: the outer shells are dominated by exact zeros and ±1e-6 to ±1e-5
values, while onsite and nearest-neighbour terms reach a few eV.

## Excluded

- `Data/Top_materials/` (10 showcase materials, no hr.dat in the 426 set) and
  every other file in each material folder (`aiida.in/out/win`, `aiida_band.dat`, ...).
- Im H_mn(R): it is a different statistical regime (about 30% negative zeros,
  far fewer distinct values), and adding it would push the total past 1 GB.
- R vectors, m, n and Wigner-Seitz degeneracies: index bookkeeping, not emitted.

## Pipeline

- `download.sh`: record API JSON (checks DOI, `rights == cc-by-4.0`, and the
  Data.7z size/md5 listed there), README.txt (md5 pinned), and Data.7z
  (408,780,659 B, md5 `1d261e780f092b8c7c1f2e051855c798`), fetched resumably
  with `curl -C -` and a stall timeout. It then parses the 7z header and asserts
  216 + 210 `aiida_hr.dat` members with CRCs (4,719,678,462 bytes).
- `build.sh` → `scripts/wannier_hr.py build`: `scripts/sevenzip.py` is a
  minimal pure-stdlib 7z reader. It handles the LZMA1-encoded header, the
  single solid LZMA2 folder (32 MiB dictionary, decoded with
  `lzma.LZMADecompressor(FORMAT_RAW)`), SubStreamsInfo and FilesInfo. The ~5 GB
  unpacked stream is decoded incrementally (1 MiB input chunks) and sliced into
  members; only one member is held in memory at a time, nothing is extracted
  to disk, and each member's CRC32 is checked. Each hr.dat is
  validated structurally: header, degeneracy weights summing to an integer
  k-grid, num_wann²·nrpts rows of 7 tokens, (m,n) order, and R constant per
  block and unique. `float(token[5])` is written as little-endian f64.
- `verify.sh` → `scripts/wannier_hr.py verify`: re-decodes the archive,
  re-parses with an independent strict line-by-line parser, and compares every
  sample byte-for-byte. It also re-checks sha256, min/max (from stored f64),
  zero and signed-zero counts, index typing, stray files, and manifest totals,
  and rejects degenerate samples (fewer than 1,000 values, fewer than 50
  distinct values, or more than 95% zeros).
- Sample file names are `<class>__<material>.f64`, with the `|` in space-group
  names (e.g. `Ag2I2_P4|nmm`) replaced by `~`. The original archive path is kept
  in the index field `source_member`, along with `num_wann`, `nrpts`,
  `kgrid_points`, `min`, `max`, `zero_count`, `negative_zero_count` and `sha256`.

The 7z reader was self-tested byte-exact against bsdtar-created solid LZMA2
archives with encoded headers, and against the live archive's header
(3,963 entries, 3,332 streams, 426 hr.dat members).

## Scope (realized)

All 426 hr.dat files: 426 samples, 94,386,056 values, 755,088,448 bytes.
Per-sample value counts range from 7,744 to 692,224 (median 193,600);
num_wann ranges over 8..70 orbitals (most common 28, 40, 56) and nrpts over
25..841 Wigner-Seitz points (most common 169, 121, 147). Global value range is
-29.085334 to 10.053211 eV. 9.75% of values are exact zeros, about half of
those printed as `-0.000000` (stored as -0.0, 4.87% of all values). Build and verify each
take about 1.5 min on the build host.
