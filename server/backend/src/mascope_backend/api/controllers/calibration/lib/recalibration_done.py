"""
Which batches a batch **Recalibrate** did the recalibration of.

A batch waits at ``recalibrate`` until each of its files is fitted again on
the calibration collection its samples' mode offers. A batch **Recalibrate**
(``calibration_mz_calibrate_batch``) re-fits the files of its own batch, and
another batch that holds only files of it may owe nothing more after the run.
Such a batch goes from ``recalibrate`` to ``rematch``: the recalibration is
done, the rematch it ends in is still to be asked for.

A batch counts as done when each of its samples is a sample of a file the run
re-fitted, in the mode the file was fitted in, on the collection that mode
offers when the run ends:

- **The mode.** A fit is made on the collection of the sample's mode
  (``calibration_mz_fit``), so a fit through one mode says nothing of a
  sample of the same file in another. A sample bound under an earlier version
  of the mode the file was fitted in counts: the rematch moves it onto the
  current version (``versions.advance_to_current_versions``), whose
  collection the fit was made on. A mode edited since the fit has another
  current version, so the sample does not count.
- **The collection.** An edit of the collection's compounds makes no new
  version of the mode, and it flags a batch already at ``recalibrate`` with
  nothing new, so the status cannot say that one came while the run went on.
  A TOF record names the collection version it was fitted on
  (``collection_version.recorded_version``), which is compared with what the
  mode offers now. A record that names none, an Orbitrap fit's, counts only
  when the mode offered the same version when the run started as when it
  ended (``offered_versions``).
- **The optional anchors.** Which compounds of the collection are optional
  anchors (``TargetCompoundInTargetCollection.optional_anchor``) sets the bar
  a fit is held to, and an edit of them flags ``recalibrate`` too
  (``update_target_collection``), but the collection version hashes the
  isotopes alone and a TOF record names no anchor. So every file, TOF or not,
  counts only when the mode's collection had the same optional anchors when
  the run started as when it ended.
- **The file's last fit.** A file fitted twice in a run, through two samples
  of it in two modes, keeps the record of the later fit, so it counts in that
  mode alone (``refitted_files``).

A batch with a sample of no mode does not count. The batches judged are
those of the re-fitted files' samples, so each holds one.
"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.api.controllers.calibration.lib.collection_version import (
    collection_stale,
    collection_version,
    recorded_version,
)
from mascope_backend.api.new.ionization.modes.versions import current_versions
from mascope_backend.db import (
    IonizationMode,
    SampleFile,
    SampleItem,
    TargetCompoundInTargetCollection,
    async_session,
)


#: The key under which ``calibration_mz_calibrate_samples`` gives the files it
#: re-fitted, on success (in ``data``) and in its warning's payload: the id of
#: each mode a file was fitted in, and the ids of the files fitted in it.
REFITTED_FILES_KEY = "refitted_sample_files"


def refitted_files(fitted: dict[str, str]) -> dict[str, list[str]]:
    """The files a run re-fitted, grouped by the mode each was fitted in.

    :param fitted: Each re-fitted file's id, and the mode of its last fit.
    :return: Each mode's id, and the ids of the files fitted in it: one id
        per file, so the payload grows by a short id per file.
    """
    grouped: dict[str, list[str]] = {}
    for file_id, mode_id in fitted.items():
        grouped.setdefault(mode_id, []).append(file_id)
    return grouped


def read_refitted_files(payload: dict | None) -> dict[str, str]:
    """Each re-fitted file's id and its mode, from a run's result or warning.

    :param payload: The ``data`` of the run's result, or its warning's
        payload. One without :data:`REFITTED_FILES_KEY`, an error that says
        nothing of the files, gives none.
    """
    grouped = payload.get(REFITTED_FILES_KEY) if isinstance(payload, dict) else None
    if not isinstance(grouped, dict):
        return {}
    return {
        file_id: mode_id
        for mode_id, file_ids in grouped.items()
        for file_id in file_ids
    }


#: The key under which :func:`offered_versions` gives, beside the collection
#: version, the ids of the collection's optional anchors.
ANCHORS_KEY = "optional_anchor_ids"


async def optional_anchor_ids(collection_id: str) -> list[str]:
    """The ids of the collection's optional anchors, sorted."""
    async with async_session() as session:
        ids = await session.scalars(
            select(TargetCompoundInTargetCollection.target_compound_id).where(
                TargetCompoundInTargetCollection.target_collection_id == collection_id,
                TargetCompoundInTargetCollection.optional_anchor.is_(True),
            )
        )
        return sorted(ids)


async def _offered(mode: IonizationMode) -> dict | None:
    version = await collection_version(
        mode.calibration_collection_id, mode.ionization_mechanism_ids
    )
    if version is None:
        return None
    return {
        **version,
        ANCHORS_KEY: await optional_anchor_ids(mode.calibration_collection_id),
    }


async def offered_versions(mode_ids: Iterable[str | None]) -> dict[str, dict | None]:
    """The collection version each mode's current version offers a fit now.

    Read by a batch **Recalibrate** before it fits a file: its samples move
    onto the current version of their mode when they are fitted, so that
    version is the one each fit is made in.

    :param mode_ids: The modes of the samples the run fits, any versions.
    :return: Each current version's id, and the collection version it offers
        with its collection's optional anchors under :data:`ANCHORS_KEY`
        (None when its collection offers no isotope).
    """
    async with async_session() as session:
        currents = await current_versions(session, mode_ids)
    answer: dict[str, dict | None] = {}
    for mode in currents.values():
        if mode is not None and mode.ionization_mode_id not in answer:
            answer[mode.ionization_mode_id] = await _offered(mode)
    return answer


async def _items(session: AsyncSession, batch_ids: list[str]) -> list:
    return (
        await session.execute(
            select(
                SampleItem.sample_batch_id,
                SampleItem.sample_file_id,
                SampleItem.ionization_mode_id,
            ).where(SampleItem.sample_batch_id.in_(batch_ids))
        )
    ).all()


async def _records(session: AsyncSession, file_ids: Iterable[str]) -> dict:
    rows = (
        await session.execute(
            select(SampleFile.sample_file_id, SampleFile.mz_calibration).where(
                SampleFile.sample_file_id.in_(list(file_ids))
            )
        )
    ).all()
    return {row.sample_file_id: row.mz_calibration for row in rows}


async def recalibration_done(
    batch_ids: Iterable[str],
    fitted: dict[str, str],
    started_versions: dict[str, dict | None],
) -> set[str]:
    """The batches whose every sample a run re-fitted, on the current collection.

    :param batch_ids: The batches to judge.
    :param fitted: Each file the run re-fitted, and the mode of its last fit
        (:func:`read_refitted_files`).
    :param started_versions: What :func:`offered_versions` read when the run
        started.
    :return: The batches of ``batch_ids`` that owe no recalibration after
        the run (the module's docstring has the rule).
    """
    batch_ids = list(dict.fromkeys(batch_ids))
    if not batch_ids or not fitted:
        return set()
    async with async_session() as session:
        items = await _items(session, batch_ids)
        currents = await current_versions(
            session, {item.ionization_mode_id for item in items}
        )
        records = await _records(
            session, {item.sample_file_id for item in items if item.sample_file_id}
        )

    offered_now: dict[str, dict | None] = {}
    judged: dict[str, bool] = {}

    async def _counts(item) -> bool:
        # The file was fitted in the current version of the sample's mode, so
        # neither mode was edited into another version since the fit. A file
        # the run did not fit has no mode, a sample of no mode no version.
        mode_id = fitted.get(item.sample_file_id)
        current = currents.get(item.ionization_mode_id)
        if current is None or current.ionization_mode_id != mode_id:
            return False
        if item.sample_file_id not in judged:
            if mode_id not in offered_now:
                offered_now[mode_id] = await _offered(current)
            now = offered_now[mode_id]
            started = started_versions.get(mode_id)
            record = records.get(item.sample_file_id)
            if recorded_version(record) is not None:
                # The record names the isotopes it was fitted on, not the
                # anchors: those are compared over the run, as for any file.
                # A record that is current has a version now; one at the
                # start that offered nothing has no anchors to agree.
                judged[item.sample_file_id] = (
                    not collection_stale(record, now)
                    and (started or {}).get(ANCHORS_KEY) == now[ANCHORS_KEY]
                )
            else:
                judged[item.sample_file_id] = started is not None and started == now
        return judged[item.sample_file_id]

    done = set(batch_ids)
    for item in items:
        if item.sample_batch_id in done and not await _counts(item):
            done.discard(item.sample_batch_id)
    return done
