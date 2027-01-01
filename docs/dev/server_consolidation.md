`ULTRA TRACE MASCOPE - DESIGN DOC - SERVER CONSOLIDATION`

# Server consolidation: merging two Mascope databases and filestores

- **Status:** design
- **As of:** 2027-01-01
- **Tracked in:** [MAS-1125](https://linear.app/ultra-trace/issue/MAS-1125) (Linear); the original
  specification is [#1510](https://github.com/ultra-trace-systems/mascope/issues/1510), closed as not planned
- **What:** What merging two Mascope instances' databases and filestores into one would take, checked against the schema on develop: what copies as it is, what must be reconciled, and in which order.

**No consolidation is planned.** The decision on MAS-103 (2026-11-22) was
that no server instances are consolidated, so the merge tool #1510 specified
is not built. This note exists so that #1510's analysis is not lost: it was
the only written account of what such a merge would take. If the decision
changes, start here.

The statements below come from #1510's body. Each was checked against
`server/backend/src/mascope_backend/db/models.py` on develop at `eb9a8d99a`
(2026-12-31), and against the unique constraints the Alembic migrations
create. Where the schema has moved since #1510 was written, the note says
what changed. Section 5 lists what was checked and what was not.

## 1. What copies as it is

- **Most primary keys are random NanoIDs.** `mascope_backend.db.id.gen_id`
  draws 16 characters from a 62-letter alphabet; the match tables,
  `peak_assignment`, the two verification tables and `instrument_function`
  use 32. The chance that two instances drew the same key is negligible, so
  rows keyed this way can be inserted into another database without new ids.
  *Checked.*
- **The data is a tree under the workspace**, as #1510 said, but with more
  branches than it listed. *Checked, extended:*
  - `workspace` -> `dataset` -> `sample_batch` -> `sample_item`, each with an
    `ON DELETE CASCADE` foreign key to its parent.
  - Under `sample_item`: the match tables (`match_sample`,
    `match_collection`, `match_compound`, `match_ion`, `match_isotope`,
    `match_rating`), `peak_assignment_run` -> `peak_assignment`,
    `sample_measurement_model`, `assignment_verification`.
  - Under `sample_batch`: `batch_peak` -> `batch_peak_occurrence`,
    `batch_peak_run` -> `batch_peak_run_anchor`, `batch_peak_stage`,
    `batch_peak_verification`, and `target_collection_in_sample_batch`.
  - **Not in the tree:** `sample_item` also points at `sample_file` and
    `acquisition_stream`, which belong to no workspace (one raw file can
    feed samples in several workspaces), and at `ionization_mode` and
    `method_binding`, which are instance-wide. These must exist in the
    target before the items that name them.
- **Tables with no unique constraint beyond their keys** copy in foreign-key
  dependency order once their parents are in: most of the tree above.
  The exceptions are in section 2. *Checked.*

## 2. What must be reconciled

#1510's reconciliation table, with what the current schema adds. "New" marks
a row or a point #1510 did not have.

| Area | What collides | Strategy | Complexity |
|---|---|---|---|
| **Target compounds** | Nothing at the database level: `target_compound` has no unique constraint, so duplicates are possible and deduplication is the app's logic. | Pick a winner per substance with the rule the app itself uses when a compound is created, `_find_stored_compound` in `api/controllers/target/compounds/target_compounds_controller.py`: same InChIKey, else same CAS number, else same name and formula case aside. (#1510 named `lower(formula) + lower(name)` or `cas_number`; the InChIKey step is new.) The loser's `target_ion` and `target_isotope` rows fold into the winner's: ions by `ionization_mechanism_id`, isotopes by formula under their ion. Every reference then moves to the winner: `match_compound`, `match_ion`, `match_isotope`, `match_rating`, and, new, `peak_assignment.target_compound_id` and `target_ion_id`, `batch_peak_occurrence.target_compound_id` and `target_compound_in_target_collection`. New: `match_compound`, `match_ion` and `match_isotope` are unique per `(sample_item_id, target_...)`, so when one item matched both the winner and the loser, the two rows must be merged, not both moved. | **High** |
| **Users and roles** | `user.id` and `role.role_id` are auto-increment integers and collide. `user.email` and `user.username` are unique, `role.role_name` is unique. | Deduplicate users by email (and check the usernames then agree), roles by name, and remap every user id. #1510 said user ids appear only in `workspace_member`; that is no longer so. New, the user foreign keys to remap are `workspace_member.user_id` and `granted_by`, `sample_file.uploaded_by_user_id`, `batch_peak_run.created_by`, `assignment_verification.verified_by`, `batch_peak_verification.verified_by`, `agent_device.sponsor_user_id` and `machine_user_id`, `notification.user_id`, `access_token.user_id` and `user_recovery_code.user_id`. `dataset_tombstone.deleted_by` holds an email as text and needs no remap. | **High** |
| **Other integer keys** (new) | `agent_device.device_id`, `user_recovery_code.id`, `reference_source`, `reference_compound` and `reference_spectrum` ids, and `assignment_calibration` ids are auto-increment too. | Remap `agent_device.device_id` in `access_token.device_id` and `sample_file.uploaded_by_device_id`. Reference sources are mirrors of public databases: load them once in the target rather than merging rows. | **Medium** |
| **Ionization mechanisms** | `ionization_mechanism.ionization_mechanism` (the mechanism's string) is unique. | Match by that string and remap ids that differ. New: several columns hold a mechanism id with no foreign key, so no constraint catches a missed one: `ionization_mode.ionization_mechanism_ids` (a list), `assignment_verification.ionization_mechanism_id`, `batch_peak_verification.ionization_mechanism_id` and `batch_peak_run_anchor.ionization_mechanism_id`. The foreign keys are `target_ion`, `peak_assignment` and `batch_peak`. | **Medium** |
| **Ionization modes** | #1510 said modes have a unique name. They no longer do. An active mode's `ionization_mode_token` is unique per instrument name (the name compared case aside, the token as it is), an active mode with no instrument has a token unique among those, and an active mode's `system_key` is unique. | Match by token and instrument, remap ids. Modes still point at target collections (`calibration_collection_id`, `diagnostic_collection_id`), and, new, at `instrument` and the mode they supersede. References: `sample_item`, `sample_batch.collections_mode_id`, `batch_peak`, `method_binding` (two columns), and `batch_peak_run_anchor.ionization_mode_id` with no foreign key. | **Medium** |
| **Instruments and bindings** (new) | `instrument.name`, `method_binding.binding_key`, `environment.key` and `metadata_field.key` are unique. | Match by those keys and remap the NanoIDs of the loser. `instrument_id` is referenced from `dataset`, `dataset_tombstone`, `sample_file`, `instrument_function`, `ionization_mode`, `method_binding`, `agent_device` and `notification`. | **Medium** |
| **Workspace names** | `lower(workspace_name)` is unique. | Rename on conflict, or merge the two if they are the same workspace. *Checked.* New: a merged workspace then meets the dataset names below, and its memberships meet `uq_workspace_member_pair`: `workspace_member` is unique on `(workspace_id, user_id)`, so a user who was a member on both sides, once deduplicated by email, holds two memberships in one workspace. Keep one, the one with the higher `workspace_role` (owner, admin, editor, guest), and drop the other. | **Medium** |
| **Dataset and batch names** (new) | In a workspace, a non-acquisition dataset's trimmed name is unique case aside, and an acquisition dataset is unique by instrument and name. An acquisition batch is unique by dataset, name and polarity. | Only when two workspaces merge into one: rename, or merge the acquisition datasets the two instances built from the same instrument. | **Medium** |
| **Sample files** | `sample_file.filename` is unique, and, new, so is `acquisition_id`. | A collision means the same raw file was uploaded to both. Keep one `sample_file` and skip the other's filestore copy. Its streams cannot move with it: `acquisition_stream` is unique on `(sample_file_id, stream_key)` (`uq_acquisition_stream_file_key`), and `stream_key` is the stream's name inside its file, so both sides hold the same keys. New, `ms2_group` collides the same way, its primary key being `(sample_file_id, polarity, precursor_key)`. So: drop the duplicate file's `acquisition_stream` and `ms2_group` rows; map each dropped stream to the kept file's stream with the same `stream_key` (a composite's key is fixed, `composite <polarity>`, so composites map the same way); and repoint each `sample_item`'s `(sample_file_id, stream_id)` as one pair, since its foreign key is composite, onto `acquisition_stream(sample_file_id, stream_id)`. A dropped stream with no match on the kept file, for example a different census from another reader version, needs a decision, not a guess. `notification_file` rows repoint by `sample_file_id` alone. `method_binding.last_sample_file_id` has no foreign key and is a marker only ("did this file already say this?"): it can be left as it is. *Checked.* | **Medium** |
| **Target collections** | No unique constraint: they can coexist. *Checked.* | Bulk-insert, then write `target_compound_in_target_collection` and `target_collection_in_sample_batch` with the resolved compound and batch ids. New: a collection may belong to a workspace (`workspace_id`), which must be the resolved one. | **Medium** |
| **Current verdicts and open notifications** (new) | Partial unique indexes: one current `assignment_verification` per item, peak, formula and mechanism, one current `batch_peak_verification` per batch peak, formula and mechanism, and one unread `notification` per user, kind and instrument. | Only bites after a remap makes two rows equal: a merged compound or mechanism, or two users made one. Keep the newer row current and mark the other superseded (or read). | **Low** |
| **Filestore** | Raw files live at `<filestore>/<instrument>/<yyyy.mm.dd>/<filename>/` (`parse_path_from_item_filename` in `libraries/file/src/mascope_file/name.py`). Batch caches live at `sample_batches/<sample_batch_id>`. | Copy the source into the target. A conflict arises only for the same sample file on both, which the sample-file row above resolves. Batch caches are keyed by NanoID and do not collide. *Checked.* | **Low** |
| **All other tables** | NanoID keys and no unique constraint beyond their foreign keys. | Bulk-insert in foreign-key dependency order. | **Low** |

## 3. Suggested order

#1510's approach, with the reference data the schema has gained since:

1. Reconcile the instance-wide reference data and build an id map for each:
   roles, users, agent devices, instruments, environments and metadata
   fields, ionization mechanisms, then ionization modes (after target
   collections exist, or with their collection columns filled in a second
   pass), then method bindings.
2. Reconcile target compounds, fold the loser's ions and isotopes into the
   winner's, and add them to the id map.
3. Insert the sample files, their acquisition streams and their MS2
   groups. For a file both instances hold, keep the target's file, streams
   and groups, drop the source's, and map each source stream id to the
   target stream of the same `stream_key` (section 2, "Sample files"); the
   items take that map in step 4.
4. Insert the workspace trees top-down: workspace, dataset, batch, item,
   with each item's `(sample_file_id, stream_id)` pair resolved together.
   When two workspaces merge, keep one membership per user.
5. Insert target collections and their associations with the resolved ids.
6. Insert the match, assignment, batch-peak and verification rows with the
   resolved ids, merging the rows a compound merge makes equal.
7. Copy the filestore directories.
8. Verify: foreign-key integrity, and the columns in section 2 that hold ids
   with no foreign key.

#1510 estimated 300 to 500 lines of Python, most of it the compound
deduplication and its tests against real data. The schema has grown since:
the initial migration created 23 tables and `models.py` now declares 51, so
that figure is low.

## 4. What the merge must not do

- Rewrite ids in JSON columns it has not read (section 5): a NanoID that
  stays stale in a JSON record points at nothing, and no constraint says so.
- Carry over the source's sessions or secrets without deciding it: access
  tokens are stored as hashes, and whether they remain valid on the target
  depends on how the two instances hash them (not checked).

## 5. What was checked and what was not

Checked against `models.py` at `eb9a8d99a`, by reading the SQLAlchemy
metadata (every table's primary key, foreign keys, unique constraints and
unique indexes) and the code named above:

- every table, column, constraint and index the note names exists on
  develop;
- the NanoID generator and its lengths;
- which keys are auto-increment integers;
- every foreign key to `user.id`;
- columns named `*_id` that carry no foreign key;
- that the unique constraints the migrations create are those in
  `models.py`, but for two the migrations later dropped
  (`uq_ionization_mode_ionization_mode_token`,
  `uq_batch_peak_occurrence_batch_peak_id_sample_item_id`);
- the app's compound-matching rule and the filestore paths.

Not checked:

- **Ids inside JSON columns**, such as `peak_assignment.alternatives`,
  `batch_peak_occurrence.batch_written`, the provenance records and
  `sample_file.binding_evidence`. A mechanism, compound or mode id stored in
  one would need the same remap as the columns above.
- Columns that hold an id but are not named `*_id` and have no foreign key.
- Whether access tokens, recovery codes and agent pairings survive a move
  to another instance's secrets.
- The size of real data, and so how long a merge would run.
- Anything outside the database and the filestore's sample and batch-cache
  folders: settings, secrets, logs, other filestore folders.
