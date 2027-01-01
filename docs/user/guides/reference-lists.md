# Reference compound lists

A reference list is a list of known compounds with their neutral formulas: a
peak list published with a paper, a set of tracers, a laboratory's own
standards, or a public database such as PubChem, EPA CompTox or ChEBI.
[Peak assignment](../how-it-works/peak-assignment.md) names the formulas it
assigns after the lists loaded on your server
([The two stages](../how-it-works/peak-assignment.md#the-two-stages)). Where
it matched a row's formula to a compound of a list, the ledger's **Compound**
column shows the compound's name under the formula; hover the name for its
list.

**A name from a list is a candidate for the formula, not an identification.**
Every isomer has the same formula, and a list says only that a compound of
that formula is known. The name does not raise the row's
[identification level](../how-it-works/peak-assignment.md#identification-level),
unless the list marks the formula as having one plausible structure
([below](#the-lists-that-ship-with-mascope)).

To see which lists your server has loaded, open the **Reference lists** dialog
([See the loaded lists in the app](#see-the-loaded-lists-in-the-app)). The
next section describes the lists Mascope ships. The rest of this guide is for
whoever authors a list or loads one. Loading needs access to the server that
runs Mascope: if you have none, send the list to your administrator.

## The lists that ship with Mascope

Mascope ships a small set of curated lists for atmospheric CIMS. None of them
is loaded until your administrator loads it, so the **Reference lists** dialog
says which of them your server has.

| List | Source name | Polarity | Declares |
| --- | --- | --- | --- |
| Monoterpene OH-oxidation HOM, closed-shell | `monoterpene-hom-kang2021` | Both | Regimes `monoterpene_ox`, `limonene_ox`, `ap_ox`, `biogenic_soa` |
| Monoterpene OH-oxidation radicals, RO and RO2 | `monoterpene-ro2-kang2021` | Negative | The same regimes. Radicals; opt-in |
| Isoprene gas-phase oxidation products | `isoprene-oxidation-wennberg2018` | Negative | Regimes `isoprene_ox`, `biogenic_soa` |
| Atmospheric organic tracers | `atmospheric-organics` | Both | |
| Atmospheric inorganics measured by CIMS | `atmospheric-inorganics` | Both | Radicals |
| Nitrated phenols, brown-carbon tracers | `nitroaromatics` | Negative | |
| Reactive iodine species | `reactive-iodine` | Negative | Radicals |
| Perfluorocarboxylic acids, C2 to C12 | `perfluorocarboxylic-acids` | Negative | |
| Organophosphate flame retardants and plasticizers | `organophosphate-esters` | Positive | |
| Organophosphorus insecticides observed in air | `organophosphorus-insecticides` | Positive | |
| Linear volatile methylsiloxanes, L3 to L5 | `linear-siloxanes` | Positive | |
| Cyclic volatile methylsiloxanes, D3 to D8 | `cyclic-siloxanes` | Positive | Always active; `background` |
| Caprolactam, the nylon-6 monomer | `caprolactam` | Positive | Always active; `background` |
| Mass spectrometry background contaminants (Keller 2008) | `contaminants-keller2008` | Both | Always active |

What a list declares:

- **Polarity.** A list is matched only against samples measured in the
  polarity its compounds are detected in. *Both* matches either.
- **Regimes** are the kinds of chemistry a list's species come from, from a
  fixed vocabulary:

    | Regime | What it names |
    |---|---|
    | `biogenic_soa` | Secondary organic aerosol from biogenic precursors |
    | `monoterpene_ox` | Oxidation of monoterpenes |
    | `ap_ox` | Oxidation of alpha-pinene |
    | `limonene_ox` | Oxidation of limonene |
    | `isoprene_ox` | Oxidation of isoprene |

    A sample is tagged with environments, and an environment names regimes
    from the same vocabulary
    ([Environments](../concepts/index.md#environments)).

- **Always active** marks a list that applies to every sample: the
  contaminant list, the cyclic siloxanes and caprolactam, which are a
  background of every inlet. Peak assignment reads a list that declares
  regimes only for a batch whose environments name one of them; an always
  active list, and one that declares none, is read for every sample of its
  polarity.
- **Radicals.** A radical is matched only from a list that allows radicals.
  The monoterpene RO2 list is opt-in, loaded only when it is asked for,
  because a radical competes with the closed-shell molecule for the same
  peak.
- **The `background` tag** says how to take a list's compounds. The cyclic
  siloxanes and caprolactam carry it, because they are a background of most
  inlets and an analyte of indoor air. A row they name shows the tag beside
  the list's name. The tag does not change the row's tier, and whether the
  compounds are background in a dataset is for the batch and its blanks to
  say. The same two lists supply the background calibrants of the shipped
  Uronium, positive chemistry
  ([What the shipped chemistries calibrate on](import-files.md#what-the-shipped-chemistries-calibrate-on)).
- **A one-structure mark** says a formula has one plausible structure in the
  chemistry the list covers, as the formulas of trifluoroacetic acid and
  sulfuric acid have, and cites the work that says so. A row assigned a
  marked formula at
  [identification level](../how-it-works/peak-assignment.md#identification-level)
  4a states the structure at 2b, naming the list and the work. No shipped
  list marks a formula today.

The lists are files in
[`libraries/reference/src/mascope_reference/lists/`](https://github.com/ultra-trace-systems/mascope/tree/master/libraries/reference/src/mascope_reference/lists),
one list per file, in [the list file format](#the-list-file-format). From a
monorepo checkout:

```sh
mascope reference seed --list                      # what ships, and what loads by default
mascope reference seed                             # load the default lists
mascope reference seed monoterpene-ro2-kang2021    # load an opt-in list by its id
```

Each list becomes its own source, named by its id and versioned by its
`data_version`, and seeding again loads only the lists whose version changed.
On a server, your administrator runs the seeding inside the backend container
([Loading reference chemistry data](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#loading-reference-chemistry-data)).

## Author a list of your own

The public sources (PubChem,
EPA CompTox, ChEBI, ...) cover a lot, but not everything: in atmospheric science
in particular, whole families of compounds have been characterized in the
literature - published as **peak lists** in papers and supplements - long before
they land in a public database. HOMs (highly oxygenated organic molecules),
specific oxidation schemes, tracer lists, and in-house standards are common
examples.

To load such a list, you need a table of compounds with, at minimum, a
**neutral molecular formula** per row.
Anything else - name, structure, identifiers, the citation - is optional and
carried through to the annotation if present. Authoring the list needs
nothing but a spreadsheet.

Mascope reads it through the built-in **`custom`** adapter, which takes a flat
CSV or TSV with this column schema (headers are case-insensitive; common aliases
are accepted):

| Column | Required | Meaning |
| --- | --- | --- |
| `formula` | **yes** | Neutral molecular formula, e.g. `C10H16O3`. Alias: `molecular_formula`. |
| `name` | no | Preferred compound name (shown in the assignment UI). Aliases: `compound`, `compound_name`. |
| `inchikey` | no | InChIKey. Enables cross-source de-duplication. |
| `smiles` | no | SMILES structure. |
| `inchi` | no | InChI structure. |
| `cas` | no | CAS number. Aliases: `cas_number`, `casrn`. |
| `reference` | no | Citation / DOI of the source list. Aliases: `citation`, `doi`. |
| `id` | no | Your identifier for the row. Falls back to `name`, then a row number. Aliases: `identifier`, `compound_id`. |
| `license` | no | Per-record license (defaults to `custom`). |

Only `formula` is needed. Rows without a formula are skipped.

### Formula notes

- **Neutral formula**, not the detected ion. Mascope compares against the neutral
  formula peak assignment assigns, so give `C10H16O3`, not `C10H15O3-`
  or the reagent adduct `C10H16O3.NO3`.
- **Any element order** works - formulas are canonicalized to Hill order on
  ingest (`C10H16O3`, `O3C10H16`, and `H16C10O3` all become `C10H16O3`).
- **Isotopes** are collapsed to the base element (`[13C]` -> `C`).
- The **monoisotopic mass** is computed for you on ingest - you do not need a
  mass column.

## Example: an atmospheric HOM peak list

Say a paper reports α-pinene highly oxygenated products. Put them in a CSV
(`apinene_hom.csv`):

```csv
name,formula,reference,inchikey
Pinonic acid,C10H16O3,10.5194/acp-example-2019,BFKGXSVWFIQNJS-UHFFFAOYSA-N
Pinic acid,C9H14O4,10.5194/acp-example-2019,
C10 HOM (C10H16O5),C10H16O5,10.5194/acp-example-2019,
C10 HOM (C10H16O7),C10H16O7,10.5194/acp-example-2019,
C10 dimer (C20H32O9),C20H32O9,10.5194/acp-example-2019,
```

Names are free-form - use the accepted trivial name where one exists, or a
descriptive label (`C10 HOM (C10H16O5)`) where the exact structure is unresolved.
Every row is still matched by its formula.

!!! tip "A ready-to-load example"
    A larger example ships in the repository as
    [`libraries/reference/examples/atmospheric_organics.csv`](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/reference/examples/atmospheric_organics.csv)
    (79 atmospheric organics - dicarboxylic acids, terpene and isoprene oxidation
    products, biomass-burning tracers) with a
    [README](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/reference/examples/README.md)
    documenting its provenance. It is a good template to start from.

!!! warning "Watch for commas in names"
    A plain CSV splits on every comma, so a name like
    `2-methyl-1,3,4-trihydroxybutene` would break the row. Quote such fields
    (`"2-methyl-1,3,4-..."`) or use a comma-free label.

## Load it

Loading a list needs access to the server that runs Mascope - either a monorepo
checkout with the developer CLI, or a shell on the server itself
([On a server](#on-a-server)).
From a monorepo checkout (the `reference` command is a developer command):

```sh
mascope reference sync custom apinene_hom.csv --name apinene-hom-2019 --version 2019
```

- `custom` selects the flat-file adapter (`mascope reference sources` lists all).
- `--name` gives the load its **own provenance name**. Always set it for custom
  lists: it is what appears as the source of an annotation, and it keeps several
  lists from colliding (see below).
- `--version` tags the load for reproducibility (a DOI, a date, `v1` - your
  choice).

Check what is loaded:

```sh
mascope reference status
```

The list also shows in the app's **Reference lists** dialog
([See the loaded lists in the app](#see-the-loaded-lists-in-the-app)). A peak
assignment run made after the load names the formulas it matches from the
list, in the ledger's **Compound** column. A run made before the load does
not change: assign the sample again to match it against the new list.

### How a loaded source may be matched

Every load records three things about how its compounds may be
matched:

- **A window**: the elements a formula may carry, its largest carbon count and
  its largest monoisotopic mass. Any of the three can be unbounded.
- **Whether its radicals may be matched**, read from each formula (a half-integer
  DBE), never from a flag on the row.
- **The polarity its compounds are detected in**: `positive`, `negative`, or both.

What a load writes depends on what the source is. A list someone authored - a
`custom` CSV, a list file, the lists Mascope ships - is its own bound and loads
unbounded, because every formula in it was chosen. A public database is not: it
holds hundreds of thousands of formulas no sample of these chemistries carries,
so `pubchem`, `comptox`, `chebi`, `hmdb`, `lipidmaps`, `coconut` and `norman`
load at the atmospheric window, C, H, N, O and S with at most 40 carbons and
700 Da. `mascope reference sources` names the window each adapter writes, and
`mascope reference status` shows what each load recorded.

Flags on the sync set any of it:

```sh
# Bound a hand-authored list to the elements it should match in.
mascope reference sync custom siloxanes.csv --name my-siloxanes -v 1 --elements C,H,O,Si --max-carbon 20

# Let a database's silicon and phosphorus formulas through; 'any' lifts a bound.
mascope reference sync norman susdat.csv -v 2024 --elements C,H,N,O,S,Si,P --max-mass any

# A CSV of radicals, matched as radicals.
mascope reference sync custom ro2.csv --name my-ro2 -v 1 --allow-radicals

# A list measured in positive mode.
mascope reference sync custom esi_background.csv --name my-background -v 1 --polarity positive
```

A list file's header says `allow_radicals` and `polarity` itself, and its
radicals are held back at ingest unless the header allows them, whatever the
flag says.

Stage A of peak assignment reads all three for every source:

- **A formula is matched only inside the source's window**, intersected with a
  ceiling the sample's
  [chemistry context](../how-it-works/peak-assignment.md#the-chemistry-a-run-searches-under)
  sets. Every shipped context opens C, H, N, O, S, Si, P, F, Cl, Br and I at
  40 carbons and 700 Da, so a list brings its siloxanes, organophosphates,
  perfluorinated acids and iodine species in, while a database mirror stays
  inside its own window. The context **No context** sets no ceiling.
- **A radical is matched only from a source that allows radicals.**
- **A source detected in one polarity is not matched against a sample measured
  in the other.** A list that says `both`, and a CSV, are matched in either.

A formula is named only from the sources that pass all three.

### Citing the list's publication

A load also records the publications the source comes from, and the
**Reference lists** dialog shows them under **References**. A list file's header
names them in its `references`, and its load records them.
A CSV names none, so give its publication when you load it: a citation with
its DOI, or its ISBN for a book.

```sh
mascope reference sync custom apinene_hom.csv --name apinene-hom-2019 -v 2019 \
    --citation "A. Author et al., A paper on HOMs. J. Example 1 (2019) 1-10." \
    --doi 10.1234/example.2019
```

The flags take the place of what a list file's header cites. A citation with
neither a DOI nor an ISBN, or a DOI or ISBN that is not a valid one, is refused
before anything is loaded.

### On a server

`mascope reference` is a developer command, and a server installed without a
monorepo checkout does not have it. There, your administrator runs the same
ingest inside the backend container, as the operator documentation describes
([Loading reference chemistry data](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#loading-reference-chemistry-data)).
It takes the same arguments as `mascope reference sync`, each flag written
out in full (`--version`, not `-v`). The same page covers seeding the shipped
lists, deactivating a source, and the licence settings that can keep a source
out of peak assignment.

On a server that runs from a monorepo checkout, the commands of this guide
work with `--env prod`:

```sh
mascope --env prod reference sync custom /path/to/list.csv --name my-list -v 2024
```

## Managing lists over time

**Several lists coexist.** Each `--name` is an independent source, so you can
load as many peak lists as you like and they all annotate together:

```sh
mascope reference sync custom apinene_hom.csv    --name apinene-hom-2019 -v 2019
mascope reference sync custom pfas_suspects.csv  --name norman-pfas       -v 2023
mascope reference sync custom lab_standards.csv  --name inhouse-standards -v 2024
```

**Re-loading replaces, versioned.** Syncing the same `--name` again creates a new
active version and deactivates the previous one; annotations immediately use the
new load. The old version stays on disk for reproducibility unless you pass
`--prune` (which deletes it):

```sh
mascope reference sync custom apinene_hom.csv --name apinene-hom-2019 -v 2020 --prune
```

**Stage without exposing.** `--stage` ingests a load without activating it (it
does not replace the current version) - useful to prepare an update and flip it
in later with `mascope reference activate <name> --version <version>`.

**Take a source out.** `mascope reference deactivate <name>` leaves no version of
the source active, so annotation and peak assignment stop reading it. Nothing is
deleted: `mascope reference activate <name> --version <version>` brings the load
back, and `mascope reference seed` loads a shipped list again.

**See what is loaded.** `mascope reference status` lists the sources on your
own machine. On a server, any signed-in user can see them in the app
([See the loaded lists in the app](#see-the-loaded-lists-in-the-app)) or read
them with the Python SDK ([Reference lists](../sdk/index.md#reference-lists)).
Both list compound sources only: a spectral library loaded for MS/MS matching
holds spectra, not compounds, so it is not listed.

**License / attribution.** Set a per-record `license` column if the list carries
one; it is carried through to every annotation, so results stay attributable.
Put the paper's DOI in a `reference` column and it travels with each compound.

## See the loaded lists in the app

Open the home menu, choose **Settings**, and press **Reference lists** under
**Data**. Any signed-in user can open it: the lists belong to the deployment,
not to a workspace, so everyone sees the same ones.

Each row is one loaded list:

- **List**: its label, and the source name it loads as under it.
- **Version** and **Licence**, as the load recorded them.
- **Polarity**: the polarity its compounds are matched in. *Both* matches
  samples of either.
- **Radicals**: whether its radicals may be matched.
- **Window**: the formulas it may contribute, as described in
  [How a loaded source may be matched](#how-a-loaded-source-may-be-matched).
  A list someone authored is *Unbounded*.
- **Regimes**: the kinds of chemistry the list's header says it applies to,
  such as `monoterpene_ox`, and **Always active** on a list read for every
  sample. Empty for a list that declares neither
  ([Environments](../concepts/index.md#environments)).
- **Species** and **Loaded**: how many compounds it holds, and when it was
  loaded.
- **References**: the publications the list comes from, each with its DOI
  linked to doi.org, or its ISBN. A reference's note shows under it, with
  any web address in it as a link: a thesis cited by its ISBN notes where it
  is open access. A list citing more than two shows the rest behind a button. They are what the list's load recorded: a list file's own
  references, or the publication a sync was given
  ([Citing the list's publication](#citing-the-lists-publication)). A list
  loaded with neither cites none.

Open a row with its arrow to page through its species by mass: name, formula,
monoisotopic mass and the DOI the list cites for it, linked to doi.org.

A list the server's licence settings leave out still shows, with its licence
and a note that peak assignment does not match against it. Your administrator
sets them
([Reference licence gating](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#reference-licence-gating)).

With no list loaded, the dialog says so and links this guide. Your
administrator loads the lists on the server, as described above.

## When to use a public-source adapter instead

If your data already comes as a public-database dump (a PubChem SDF, a CompTox
CSV, a ChEBI SDF, ...), use that source's adapter directly - it understands the
native format and identifiers:

```sh
mascope reference sync comptox DSSTox.csv --version 2024
```

Reach for `custom` when the compounds are **hand-authored or paper-derived** and
do not fit a public source's schema. The two live side by side; a formula matched
by both a public source and your custom list shows both identities (collapsed on
InChIKey where available).

The public sources, their licences and where to obtain their dumps are listed in
[`public_database_integration.md`](https://github.com/ultra-trace-systems/mascope/blob/master/docs/dev/public_database_integration.md#2-databases).

## The list file format

The lists Mascope ships are curated in a JSON format (schema 2), and a list of
your own can use it too. A list's header says what
belongs to the whole list, and its species are neutral formulas:

```json
{
  "schema_version": 2,
  "id": "monoterpene-hom-kang2021",
  "label": "Monoterpene OH-oxidation HOM, closed-shell (alpha-pinene proxy)",
  "data_version": "2026.09",
  "license": "CC-BY-4.0",
  "references": [{"citation": "S. Kang, ... 2021.", "isbn": "978-3-95806-596-3"}],
  "polarity": "both",
  "native_detection": "[M+NO3]-",
  "applies_to_contexts": ["monoterpene_ox", "limonene_ox", "ap_ox", "biogenic_soa"],
  "species": [
    {"formula": "C10H16O7", "conditions": ["pure", "NOx"], "evidence": "formula"}
  ]
}
```

- **The header.**
    - `id` is the source name: lower-case words joined by hyphens, and the file's
      name as well.
    - `license` is one of the licence tags the server's licence settings know
      ([Reference licence gating](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#reference-licence-gating)).
    - Every entry in `references` carries a DOI or an ISBN.
- **A species** may add a `name`, its own `reference`, an `evidence` grade
  (`standard`, `ms2` or `formula`), `conditions`, a `note` and a
  `one_structure` mark.
    - Its own `reference` is a DOI, for a list compiled from several papers.
    - Only the name, that DOI, the `one_structure` mark and the list's `tags`
      are loaded. Everything else stays in the file.
- **`one_structure` marks a formula with one plausible structure**
  ([above](#the-lists-that-ship-with-mascope)). It cites the work that says
  so, written as a header reference is: a
  `citation` and its `doi` or `isbn`.

    ```json
    {
      "formula": "C2HF3O2",
      "name": "Trifluoroacetic acid",
      "one_structure": {"citation": "A. Author et al., ... 2025.", "doi": "10.1234/example"}
    }
    ```

    A marked species needs a `name`, and its formula is listed once in its
    list: an isomer beside it would say the formula has two. Mascope's own
    lists are checked for all three. A list you load yourself keeps a mark
    that cites no DOI or ISBN, but no row states 2b from it.

- **`tags`** come from a fixed vocabulary, whose one tag is `background`
  ([above](#the-lists-that-ship-with-mascope)). A tag is loaded with every
  compound of the list, so changing it needs a new `data_version`.
- **Radical status is read from the formula.** A neutral with a half-integer
  DBE has an unpaired electron.
    - Only a list that says `"allow_radicals": true` may hold one. In any other
      list such a formula is held back at ingest.
    - A `"radical"` field on a species is only the author's claim: the formula
      decides.
- **`"load_by_default": false` makes a list opt-in.** The monoterpene RO2
  radicals are opt-in, because a radical competes with the closed-shell molecule
  for the same peak.
- **`provenance` says where the list came from:** what it was extracted or
  compiled from, its caveats, and, for a list taken from one work, the licence
  statement its `license` tag rests on. It stays in the file: of a list's
  origin, a load records only its `references`.
- **`polarity`** is the polarity the list's compounds are detected in. The
  list is matched only against samples measured in it, and `both` matches
  either.
- **`applies_to_contexts` names the list's regimes**, from the vocabulary
  [above](#the-lists-that-ship-with-mascope). Despite the key's name, its
  values are regimes.
- **`"always_active": true`** says the list applies to every sample.
- **Regimes and `always_active` are recorded when a list file is loaded**, by
  `reference seed` or by `reference sync`. A list that declares no regimes,
  and every database and CSV, records neither.

- **Peak assignment reads a list by them.** A list is read for a batch when
  any of these holds: a sample of the batch has no environment; the list is
  always active; it declares no regimes; or one of its regimes is one the
  batch's environments name. So only a list that declares regimes can be left
  out, and only for a batch whose every sample is tagged
  ([The lists a batch's environments select](../how-it-works/peak-assignment.md#the-chemistry-a-run-searches-under)).

The `peaklist` adapter reads a list file of your own, and schema 1 files
too, which is the format peaky's lists use:

```sh
mascope reference sync peaklist my_list.json --name my-list --version 2026-09
```

A schema 1 list names no licence, so its rows carry `custom`, and its radicals
are held back.
