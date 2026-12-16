"""The in-app peak assignment: a sample's peaks, each given its formula and tier.

The package is layered, lowest first. A module imports only from its own
layer or a lower one, at its top: none imports a module of the package inside
a function, and no two modules import each other, however far round
(``tooling/structure.py`` checks both). Where a lower layer has to reach an
upper one, it is handed the callable - the stage list's keep stage, which
the run's lifecycle and the fold pass in - rather than importing it.

1. Records and config: ``tiers``, ``config``, ``schemas``, ``claims``,
   ``peak_ids``, ``profiles``, ``row_terms`` (a row's roles, sources and
   provenance keys), ``radical_marks`` (a radical beside a molecule, marked
   where alternatives are served), ``run_config`` (what a run records on its row),
   ``listing``, ``target_listing``, ``admission``, ``calibration_store``,
   ``uncounted_partners`` (the second channels a row does not count); the
   batch ledger's records: ``batch_peak_terms``, ``batch_marks``,
   ``batch_stage_records``, ``batch_persistence`` and, on top of those four
   and re-exporting them, ``batch_peaks`` (the consensus); ``batch_blend``,
   ``level_codes`` (what a member stores of its level), ``batch_lock``
   and ``batch_staleness`` (the stage names, their states and the marks that
   make them stale, below both the stages and their orchestrator).
2. Inputs: ``sample_inputs`` (a sample's peaks, resolving power and known
   isotopes), ``sample_mechanisms``, ``profile_preview``.
3. Stages: ``engine`` (Stage A's inversion) and, below it and re-exported
   by it, ``row_sources``, ``run_snapshot``, ``second_channel``,
   ``fit_scoring`` and ``list_election``; ``untargeted_rows``,
   ``partner_gate``; the facts, what was measured on a row's peak with no
   verdict, which the tiering pass and the identification level read and
   which import neither, lowest first ``peak_facts`` (the record, its keys,
   and the one fallback to an older row's tier reasons), then ``line_reading``
   (one line read) and ``line_facts`` (a row's predicted envelope, the lines
   asked of it and what they came to), then ``peak_separation`` (whether the
   instrument separated a row's peak) and ``rival_tests`` (each rival of a
   row and the test that put it out); ``tiering`` (the tiering pass, the
   engine's disposition) and, below it and re-exported by it, lowest first,
   ``tier_reasons`` (the reasons' names and how one cites a fact), then
   beside each other ``shape_caps`` (the formula-shape caps),
   ``envelope_rules`` (the neighbour and claim rules) and ``absent_line``
   (the absent-line rule); ``mass_gate``, ``envelope_claims``,
   ``envelope_fit``, ``cross_channel``, ``shared_lines`` (which decides
   them), ``identification_level``, ``reagent_pass``, ``artifact_pass``,
   ``prepasses``, ``stage_a_pass``, ``halogen_twins``, ``decoy``,
   ``seeded_scoring``, ``alternatives_scoring``, ``derived_evidence``,
   ``member_levels`` (a member's level, its one reader), ``fold_view``,
   ``known_species``; and ``model_readers``, the recorded
   measurement model's reader, which sits with the stages because where no
   run recorded a model it reads the reagent lines' offset again through the
   reagent pass.
4. The pipeline: ``pipeline`` (the stage list's runner and its score,
   judging and keep stages) and, below it and re-exported by it, lowest
   first, ``run_context`` (the stages, the paths and the pass they fill),
   ``stage_resolve`` (resolve and claim) and ``stage_elect`` (elect),
   ``stage_a_reads`` (Stage A's assignments and the neighbour reads it pools
   a thin file's envelope from) and ``stage_propose`` (propose);
   ``judging_loop``, and what a run reads of its batch: ``batch_decisions``,
   ``batch_lines``.
5. The batch: the ledger's fold and runs (``batch_peaks_controller``,
   ``batch_runs``, ``batch_fold``, and ``member_removal`` when samples are
   deleted), its stages (``batch_water_ladder``,
   ``batch_known_species``, ``batch_untargeted`` (the search) and, below it
   and re-exported by it, lowest first, ``batch_search_plan`` (what the
   search plans and merges) and ``batch_propagation`` (a decision measured
   on the anchor's other members), ``batch_merged_isotopologues``,
   ``batch_isotopologues``, ``batch_series``, ``batch_coherence``,
   ``continuity``, ``batch_checks``, ``batch_rejudge``) and their
   orchestrator, ``batch_stages``; and ``batch_groups`` (the rows a reading
   spans), which ``batch_series`` re-exports.
6. Entry points: the run's lifecycle (``service``), curation
   (``curation``, ``batch_curation``, ``batch_peak_verification``), imports
   (``import_service``, ``import_validation``, ``batch_import``) and an
   instrument's recalibration (``recalibration``).
7. Reads for the API, and the routes: ``ledger_reads``, ``verification``,
   ``verification_queue``, ``batch_assignment_status``,
   ``batch_peaks_records``, ``batch_export``, ``sample_status``,
   ``visualization``, ``routes``, ``batch_peaks_routes``.
"""
