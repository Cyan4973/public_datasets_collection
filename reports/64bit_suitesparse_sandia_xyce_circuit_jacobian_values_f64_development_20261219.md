# SuiteSparse Sandia Xyce circuit-simulation Jacobian values float64 development

## Outcome

I accepted `suitesparse_sandia_xyce_circuit_jacobian_values_f64` on the first judge pass, with no repair cycles.

It holds the stored entries of the SuiteSparse **Sandia** group:
- 192 matrices, all contributed by R. Hoekstra, Sandia National Laboratories.
- They are modified-nodal-analysis Newton Jacobians exported by Xyce, Sandia's parallel SPICE-class analog circuit simulator.
- Entries are:
  - device conductance stamps (siemens);
  - transient capacitance/dt stamps;
  - gmin leakage terms (about 1e-18);
  - exact ±1 voltage-source and inductor incidences.

There are two primary float64 series:

- `xyce_seq2003_jacobian_values_f64`: 2003 submission. Newton/continuation step sequences of four circuits (adder, fpga, oscil, mult), DC operating point and transient. Tokens have 14 significant digits and there are no explicit zeros.
- `xyce_asic2006_jacobian_values_f64`: 2006 submission. The six ASIC chip Jacobians: ASIC_100k, 100ks, 320k, 320ks, 680k and 680ks. Tokens have 15-17 significant digits, and the explicit stored zeros are kept.

This is new content in a modality the corpus already has: sparse-matrix values. The existing families are:
- `nist_matrix_market_sparse_matrices`: Harwell-Boeing bcsstk FEM stiffness matrices.
- `suitesparse_parsec_dft_hamiltonian_values_f64`: DFT Hamiltonians.
- `suitesparse_tsopf_power_network_kkt_values_f64`: OPF KKT matrices.

Circuit MNA Jacobians are a different generation process, and Strict v2 rates the recipe STRONG.

## Source and rights

- **Source:** SuiteSparse Matrix Collection, group Sandia (https://sparse.tamu.edu/Sandia?per_page=All).
  - ids 984-1169 (2003) and 1415-1420 (2006).
  - Tarballs come from `https://sparse.tamu.edu/MM/Sandia/<name>.tar.gz`, which 301-redirects to the collection's Cloudflare R2 bucket.
- **Download:** all 192 tarballs, 74,176,566 bytes.
  - The exact size and R2 ETag of each tarball are pinned: plain MD5, or multipart `-N` for the four largest ASIC objects.
  - download.sh checks the banner, the `% name: Sandia/<name>` and `% author: R. Hoekstra` headers and the size line.
  - Observed SHA-256s are written to `SHA256SUMS.observed`.
- **License: CC BY 4.0.**
  - https://sparse.tamu.edu/about says: "The matrices themselves are under the CC-BY 4.0 License". It permits modification provided the modifications are stated.
  - The Sandia group page carries only "Circuit simulation matrices from Sandia National Laboratory." It has no research-only or Basel clause, unlike the blocked Schenk_* groups.
  - download.sh re-checks both pages.
  - The manifest carries the modification statement and the Davis & Hu (2011), Kolodziej et al. (2019) and R. Hoekstra citations.

## Shape and conversion

- **Natural record:** one `<name>/<name>.mtx` matrix is one sample. The sample holds every stored entry value in Matrix Market column-major file order.
- **Decoding:**
  - Each value token goes through `float()` to binary64 and is written as little-endian `'<d'`.
  - Every token must re-render exactly as repr, `%.16g` or `%.17g`.
  - There is one documented exception: 40 subnormal tokens printed with only 6 digits, such as `-1.33398e-322`, in adder_dcop_03/07/09/12 and fpga_dcop_07. They are accepted only when `float(token)` gives the stored value.
- **Not emitted:** row and column indices, header comments and the RHS `_b.mtx` members.
- **Explicit zeros (ASIC only):**
  - These are real entries in the `.mtx` stream. For every matrix, stored count minus zeros equals the listed nnz.
  - They are kept as 0.0: 1.4%, 0%, 26.7%, 28.0%, 31.8% and 27.3% per ASIC matrix.
  - The README cites TSOPF as precedent for keeping zeros, but TSOPF had no explicit zeros. Keeping them is still the source-native choice.
- **Duplicate rule, implemented separately in build and verify:**
  1. Drop a matrix whose value stream is byte-identical to an earlier kept matrix. Only adder_dcop_01 (= init_adder1) is dropped this way.
  2. Within one circuit, drop a matrix when at least 80% of its entries have the bit-identical value at the same (i,j) in an earlier kept matrix. This drops 25 converged-tail steps: adder_dcop_62..69, fpga_dcop_39..51 and oscil_dcop_54..57, with agreement 0.801-0.818.
  - Kept seq matrices have maximum agreement median 0.44, p90 0.74 and max 0.795.

## Accepted output

| series | samples | values | bytes | values per sample | aggregate SHA-256 |
|---|---|---|---|---|---|
| xyce_seq2003_jacobian_values_f64 | 160 (adder 63, fpga 40, oscil 54, mult 3) | 1,616,356 | 12,930,848 | 1,544-193,276 (median 5,892) | `652688c01597732e1d5d4b700f29a97e78c2d2d7b44cb0391337dace270c2c3c` |
| xyce_asic2006_jacobian_values_f64 | 6 | 12,197,173 | 97,577,384 | 578,890-3,871,773 (median 2,329,176) | `71cfbf6e96d80ad321278c838e2f49f92a19a6e36fb4812869d35920ccee53a9` |
| total | 166 | 13,813,529 | 110,508,232 | median 5,892 | |

- **Distinct values per sample:** 434 (mult_dcop_01) to 80,211 (ASIC_680k). ASIC_320k and 320ks have 1,340 and 832 distinct values among 2.6M and 1.8M entries.
- **Top-value fill:** at most 0.318 (ASIC_680k, the value 0.0).
- **Strict v2, as measured by the driver:**

| series | best_bf | top op | gap_pct | nearest family | fdist | d_bf | c_top3 |
|---|---|---|---|---|---|---|---|
| seq2003 | 2.59 | `zl.range_pack` | -13.03% | NIST MM entry_value_f64 | 0.1505 | 0.204 | 0.240 |
| asic2006 | 21.35 | `zl.sparse_num` | -1.19% | NASA FITS scaled pixels | 0.543 | 0.074 | 0.299 |

## Judge checks

1. **Gate:** `gate.py` passes with no warnings.
2. **Verify:** I ran `verify.sh` myself: verify_ok, 166 samples, 110,508,232 bytes, 19.7 s.
   - Its text-mode/struct decoder rebuilt every sample SHA-256 and both aggregate hashes.
   - It re-derived the same 26 drops.
   - `build.sh` touches only local `.data` files, and the tool imports no network modules.
3. **Own decode:** a separate tarfile + `float()` decoder in `/tmp` reproduced adder_dcop_03, oscil_dcop_53 and ASIC_320ks byte for byte.
4. **Bytes:** I inspected 10 samples with `struct`.
   - Values are mixed-sign and span subnormal to 1e6, with circuit-typical stamp constants: ±0.1818/0.3636 in fpga, ±1e3/1e5/1e6 in oscil, -1e-18 gmin in ASIC.
   - The mantissas are full: 97.1% (seq) and 99.6% (asic) of nonzero values have a nonzero low byte. float32-exact shares are 0.2-2% outside oscil and the ASIC zeros, so the width is honest.
   - Index min/max match the recomputed values; verify checks this.
5. **Cross-sample redundancy (zstd -19 --long):**
   - Conditional gain of each kept step over the previous kept step, by circuit:

     | circuit | median | min | whole-chain compressed / sum of individual |
     |---|---|---|---|
     | adder | 0.883 | 0.306 | 0.863 |
     | fpga | 0.904 | 0.561 | 0.908 |
     | oscil | 0.633 | — | 0.623 |
     | mult | 0.915 | — | 0.964 |

   - Oscil is the most redundant chain, but it is 668 KB, 0.6% of the output.
   - ASIC ks after k: conditional gain 0.88 / 0.99 / 0.94. Only 1.3 / 2.0 / 6.1% of 8-value blocks occur verbatim in the partner, far below the 46-96% at which TSOPF excluded matrices.
   - The ks value sets are fully contained in the k value sets (same circuit, different reduction), but the sequences are distinct. This containment is not mentioned in the README; it is a minor documentation gap.
6. **Rights:**
   - I read the CC BY 4.0 sentence and the modification guidance in the downloaded `about.html`.
   - The downloaded Sandia group page has no licence, research-only or Basel text.
   - The `.mtx` headers (title, author, kind, notes next/first) carry no extra terms.
   - The scripts hold no credentials.
7. **Novelty:**
   - `novelty.py --terms` finds nothing comparable, locally or downstream.
   - `--type` and `--instrument` find 0 families. `--archive` finds only PARSEC and TSOPF, which are different quantities.
   - NIST MM holds bcsstk structural matrices, not circuit matrices.
   - `novelty.py --url` still crashes ("Invalid IPv6 URL") on another recipe's URL. I grepped manifests by hand: only PARSEC and TSOPF use `sparse.tamu.edu`, and none uses `MM/Sandia`.
   - I label the recipe `new_content_same_modality`, consistent with PARSEC and TSOPF, not the card's `new_quantity`.
8. **Strict v2 flags:**
   - No redundant series, sibling clones or fill warnings.
   - The interleave hints (seq2003 lag 7 ratio 0.047, asic2006 lag 6 ratio 0.14) are false positives. Each series emits only the value column, so the hints come from the repeating MNA stamp structure along columns.
9. **Sample count:** 160 is plenty. 6 ASIC samples is the source's entire ASIC population, and every one is multi-MB, which is consistent with the TSOPF precedent of 3-4 samples per series.
