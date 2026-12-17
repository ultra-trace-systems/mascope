- **Each committed formula records how many compounds the reference data
  knows for it.** A run reads every loaded reference source for each neutral
  formula it commits, with no cap, and records the count of distinct
  compounds under `provenance.peak_facts.name_universe`, with the one name a
  lifting list gives where only one compound is known. Each source's role is
  declared in `mascope_reference/universe_roles.toml`. The shipped lists lift
  a name, except Wennberg 2018, which counts, and the two Kang 2021 lists,
  which only record membership. NORMAN SusDat and its single lists count,
  but S28 and S98 lift. A structure database only lends names, and a custom
  import counts for nothing. The run records the roles' digest and the
  reference data's version under `config.name_universe`. Until the sources
  only the reference engine carries are loaded, every formula reads "not
  evaluated" and says which are missing. Nothing reads the record yet: no
  level, tier or formula changes.
