# Mascope Reference

Ingestion and query for mirrored **free-to-use public chemistry databases**,
adding formula -> identity annotation on top of Mascope's de novo composition
engine, and for the **open MS/MS spectral libraries** a spectral-similarity
scorer reads. See [`docs/dev/public_database_integration.md`](../../docs/dev/public_database_integration.md)
for the design.

## What it does

- **ETL adapters** ([`adapters/`](src/mascope_reference/adapters)) - one per
  source (PubChem, EPA CompTox, ChEBI, HMDB, LIPID MAPS, COCONUT, NORMAN), plus a
  generic `custom` adapter for hand-authored / paper-derived peak lists (CSV/TSV)
  and a `peaklist` adapter for self-describing JSON lists. Each streams a dump
  into normalized [`ReferenceRecord`](src/mascope_reference/record.py)
  instances. Pure transforms - no database, no chemistry engine.
- **Shipped lists** ([`lists/`](src/mascope_reference/lists)) - Mascope's own
  curated atmospheric CIMS lists, one schema 2 file per list.
  [`peaklist.py`](src/mascope_reference/peaklist.py) defines the format and the
  checks a list must pass, and [`seed.py`](src/mascope_reference/seed.py) loads
  each list as its own versioned source.
- **Normalization** ([`normalize.py`](src/mascope_reference/normalize.py)) -
  canonicalizes formulas to the *same* Hill order as the de novo path (reusing
  `mascope_tools.composition`) and computes monoisotopic mass on ingest, so
  reference and assigned formulas compare identically.
- **Versioned ingest** ([`ingest.py`](src/mascope_reference/ingest.py)) - each
  load records a `reference_source` row and bulk-inserts `reference_compound`
  rows; the new load becomes the active version of its source, and `deactivate`
  takes a source's active load out.
- **Source scope** ([`scope.py`](src/mascope_reference/scope.py)) - what a
  source row records about how its compounds may be matched: a window of
  elements, carbon count and mass, a radical allowance and a polarity. A public
  database loads at the atmospheric window and a list someone authored loads
  unbounded.
- **Indexed query** ([`query.py`](src/mascope_reference/query.py)) -
  `by_formula`, `by_mass_window`, and batched `annotate_formulas`, over the
  active version of each source.
- **The name universe** ([`universe.py`](src/mascope_reference/universe.py)) -
  the compounds every loaded source knows for a neutral formula, uncapped, and
  whether exactly one is counted and a lifting source names it: what level 3c
  reads (peaky's contract, section 7.0). Each source's role (`lift`, `count`,
  `record`, `names` or `none`) and licence are data,
  [`universe_roles.toml`](src/mascope_reference/universe_roles.toml), read by
  [`universe_roles.py`](src/mascope_reference/universe_roles.py). A source the
  file does not name, such as a `custom` import, counts for nothing; a NORMAN
  list loaded as `norman-<list>` counts. While a required source is not
  loaded, no formula is evaluated. The sources only peaky carries load
  universe-only ([below](#the-name-universes-sources-only-peaky-carries)).
- **Cross-source dedup** ([`dedup.py`](src/mascope_reference/dedup.py)) -
  `collapse_by_inchikey` merges the same molecule from multiple sources into one
  identity when a single answer is wanted.
- **MS/MS reference spectra** - adapters for MassBank, MoNA and GNPS
  ([`adapters/massbank.py`](src/mascope_reference/adapters/massbank.py),
  [`mona.py`](src/mascope_reference/adapters/mona.py),
  [`gnps.py`](src/mascope_reference/adapters/gnps.py)) stream a library dump
  into [`SpectrumRecord`](src/mascope_reference/spectrum.py) instances, each
  with its own licence; `ingest_spectra` loads them into `reference_spectrum`
  as a versioned load, and
  [`spectral_query.py`](src/mascope_reference/spectral_query.py) reads them
  back `by_inchikey` or `by_precursor`, licence-filtered. Nothing scores them
  yet: that is MAS-360, the candidate ranking by spectral similarity.

## Sources

Every source is mirrored from a dump the project publishes, never queried
live: fetch the dump out of band and point `mascope reference sync <source>
<file>` at it. All of them are free to use; the licence each record carries is
what the operator's
[licence gate](../../docs/maintaining.md#reference-licence-gating) filters on.

| Source | Content | The dump the adapter reads | Licence |
| --- | --- | --- | --- |
| `pubchem` [PubChem](https://pubchem.ncbi.nlm.nih.gov/) | ~120M compounds; name, SMILES, InChIKey, exact and monoisotopic mass, formula, cross-references | The Compound SDF dumps (`Compound/CURRENT-Full/SDF` on the FTP site) | Public domain |
| `comptox` [EPA CompTox / CCTE](https://comptox.epa.gov/dashboard/) | ~1.2M environment-relevant chemicals, "MS-ready" structures | The CompTox Chemicals Dashboard bulk CSV export (DSSTox) | Public domain |
| `chebi` [ChEBI](https://www.ebi.ac.uk/chebi/) | ~200k curated biologically relevant molecules, with an ontology | `ChEBI_complete.sdf` | CC BY 4.0 |
| `hmdb` [HMDB](https://hmdb.ca/) | ~250k human metabolites | `hmdb_metabolites.xml` | Free with attribution; verify commercial terms first |
| `lipidmaps` [LIPID MAPS (LMSD)](https://www.lipidmaps.org/) | ~48k curated lipids, systematic nomenclature | The LMSD SDF dump | CC BY 4.0 |
| `coconut` [COCONUT](https://coconut.naturalproducts.net/) | ~400k natural products | The bulk CSV export | CC0 / open |
| `norman` [NORMAN Suspect List Exchange](https://www.norman-network.com/nds/SLE/) | Curated suspect lists (PFAS, pesticides, ...) | A suspect list, or the merged SusDat table, as CSV (distributed via CompTox) | Open |

`custom` (a flat CSV or TSV) and `peaklist` (a self-describing JSON list)
read hand-authored lists; the authoring guide
([reference_data_authoring.md](../../docs/dev/reference_data_authoring.md),
moving to the user documentation) has their formats.

### The name universe's sources only peaky carries

The name universe counts on 32 sources only peaky carries (decision MAS-1711):
28 CompTox lists, CPDat, MCM v3.3.1, peaky's registry and Kang 2024. 31 of them
load with the same `sync`, **universe-only**: a load's row records the kind
`universe`, and its compounds count and name formulas in the name universe and
nowhere else. No Stage A identity, list hit, annotation, Reference list or
target reads them ([`query.active_join`](src/mascope_reference/query.py) reads
compound sources only). Each source's role is peaky's, in
[`universe_roles.toml`](src/mascope_reference/universe_roles.toml), beside its
licence and where the licence was read.

| Source | Content | The file the adapter reads | Licence |
| --- | --- | --- | --- |
| `comptox-<list>` [CompTox lists](https://comptox.epa.gov/dashboard/chemical-lists) | 28 lists by name: PESTACTIVES, EPAHAPS, NATADB, ... (`COMPTOX_LISTS` in [`comptox_list.py`](src/mascope_reference/adapters/comptox_list.py)); `comptox-s13-eucosmetics` loads S13_EUCOSMETICS | A CSV with `list` and `dtxsid` columns holding every list (peaky's membership input), or one list's CSV export from the dashboard | Public domain: US EPA data, as the DSSTox export |
| `cpdat` [CPDat v4.0](https://doi.org/10.23645/epacomptox.5352997) | The chemicals of EPA's Chemicals and Products Database | The release zip as published (`cpdat_v4.0.zip`): every DTXSID of its tables; or one CSV with a `dtxsid` column | CC0 |
| `peaky-registry` [peaky](https://github.com/ultra-trace-systems/peaky) | peaky's pass-0 registry: known species the formula grid does not reach, each a compound, a generic label, an expert one or a class tag | The `members.csv.gz` of a universe bundle `peaky universe build` writes (an overlay with no inputs will do); its rows of source `registry` | Apache-2.0, as peaky |
| `monoterpene-hom-kang2024` | Kang's monoterpene HOM formulas, peaky's snapshot: formula-only membership, for rule R2 | `peaky/data/peaklists/monoterpene_hom_kang2024.json` in peaky's repository | CC BY 4.0, as the thesis it extracts |

- **A CompTox list and CPDat are DTXSIDs.** Each member takes its formula,
  InChIKey and preferred name from the active `comptox` load, the DSSTox
  export, as peaky takes them from DSSTox. So load `comptox` first, and these
  again after a new one. A DTXSID the export lacks (a mixture, a salt), or
  holds with a charged InChIKey, is skipped, as peaky refuses it.
- **The registry keeps each entry's scope** in the record's cross-references
  (`universe_scope`): a generic label or an expert one counts and never names
  a compound, and a class tag never counts. Its labels may be shown as a name
  (`redistribute = "names"`), as the contract names a compound by its DSSTox
  name, else by the registry's label.
- **MCM v3.3.1 has no adapter.** Its site states no licence, and the
  University of York's website terms forbid reproducing it without
  permission; whether Mascope may load it is Decision MAS-1731. Until then the
  universe lacks it, so no formula is evaluated.

### MS/MS spectral libraries

Loaded with the same `sync`, as spectra rather than compounds. Stage A never
matches a spectrum, so a library has no window, and the licence gate of
[`reference_licenses`](../../docs/maintaining.md#reference-licence-gating),
which is Stage A's, does not apply to it: the read path takes the licences to
keep from its caller. Only MS2 spectra that were measured, with a precursor
m/z and at least one peak, are kept; a load counts what it left out by reason.

| Source | Content | The dump the adapter reads | Licence |
| --- | --- | --- | --- |
| `massbank` [MassBank Europe](https://massbank.eu/) | ~110k MS2 spectra, vendor-neutral | The source archive of a [MassBank-data release](https://github.com/MassBank/MassBank-data/releases) (`MassBank-data-<tag>.tar.gz`), read without unpacking, or a file of records. Not the release's MSP files, which leave the licence out | Per record: CC0, CC BY, CC BY-SA, CC BY-NC, CC BY-NC-SA and others, stored as `CC-BY-NC-SA` and so on |
| `mona` [MoNA](https://mona.fiehnlab.ucdavis.edu/downloads) | Metadata-rich community and imported libraries | An MSP export (`MoNA-export-<library>.msp`, unzipped) | Per record where one is stated (`license=` in `Comments`); `mona-unstated` where none is, which is most of its libraries. In-silico spectra are skipped |
| `gnps` [GNPS](https://external.gnps2.org/gnpslibrary) | Community MS/MS, natural products | A library MGF (`GNPS-LIBRARY.mgf`, `ALL_GNPS_NO_PROPOGATED.mgf`) | `CC0` for GNPS's own libraries (`ORGANISM=GNPS-...`); `gnps-unstated` for the ones it imports. Library classes other than 1, 2 and 3 are skipped |

Each spectrum records its precursor m/z, adduct (in Mascope's standard
notation where it can be written in it), polarity, the collision energy as a
number with its kind (`nce` or `ev`) where the library names one value and its
unit and as written always, the centroid list, the compound's name, canonical
formula, structure and InChIKey where the library gives them, and its licence.

**Deliberately excluded**, because they are not free to use: the NIST MS
library (paid), mzCloud (browse-only, not redistributable), METLIN
(restricted), CAS/SciFinder (paid) and ChemSpider (non-commercial key). KEGG
is conditional - its web API is free for academic use, but bulk FTP is a paid
subscription and commercial use is restricted - and is treated as not free.

## Ownership boundary

The `reference_source` / `reference_compound` / `reference_spectrum` tables are
defined by the backend ORM models (single source of truth for Alembic). This library addresses them by
column name through lightweight Core handles ([`schema.py`](src/mascope_reference/schema.py))
so the CLI can ingest and the backend can query without either importing the
other. The backend's `tests/migrations/test_reference_schema_parity.py` asserts the two
stay in lockstep. A `reference_source` row says which kind of load it is
(`compound`, `universe` or `spectrum`), and a name holds loads of one kind
only, so a library loaded under a compound source's name is refused rather
than allowed to deactivate it, and so is a universe-only list loaded under
one.

## Ingesting a source

Fetch a dump out of band, then:

```sh
mascope reference sync pubchem /path/to/Compound.sdf.gz --version 2026-07
mascope reference sync massbank /path/to/MassBank-data-2026.03.tar.gz --version 2026.03
mascope reference status
```

To author your own reference data from a published peak list (e.g. atmospheric
compounds not yet in the public databases), use the `custom` adapter - see the
user guide [Reference compound lists](../../docs/user/guides/reference-lists.md).

## Loading the shipped lists

```sh
mascope reference seed --list    # what ships, and what loads by default
mascope reference seed           # load the default lists
```

Nothing loads them unasked except the local demo. `tests/test_seed_lists.py`
holds every shipped list to the format's checks.
