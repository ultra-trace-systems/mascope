"""
Derive every stored run's identification levels again from the facts it
recorded, by this build's level rules.

The level is derived by peaky's rules (MAS-1634, decision 40), kept in one
versioned module apart from the facts they read
(``api.new.peak_assignments.level_rules``). An upgrade that bumps the rules'
version leaves every run levelled by the earlier ones until this runs: each
in-app run whose recorded rules version is not this build's is levelled again
from its rows' stored facts and its run's records, one run per transaction
(``api.new.peak_assignments.relevel``). Nothing is relabelled:

- a run that recorded every fact the rules read reads its levels by the new
  rules, with no new run;
- a row whose run did not record such a fact (a run made before the facts
  existed) states no level, its earlier level kept beside as
  ``identification_level_before``, and the run's summary says
  ``needs_rerun``: assigning the sample again records the facts.

A batch's own levels are its pass's: the next pass of its stages states them
again. Run it once after the upgrade; a second run finds nothing stale.

Usage:
    DRY_RUN=1 mascope dev db script run relevel_runs   # count only
    mascope dev db script run relevel_runs
    DRY_RUN=1 mascope prod db script run relevel_runs
    mascope prod db script run relevel_runs

Environment toggles:
- DRY_RUN=1   : level each stale run and count what would move, write nothing
- RELEVEL_LIMIT=<n> : the first n stale runs only

Date: 2026-12-31
"""

import asyncio
import os
from collections import Counter

from mascope_backend.api.new.peak_assignments.relevel import (
    notations,
    relevel_run,
    stale_runs,
)
from mascope_backend.db import async_session, configure_database_engine
from mascope_backend.runtime import runtime


async def run_relevel() -> dict:
    """Re-level every stale run, one transaction each, logging a summary.

    :return: The counts: runs read, runs marked for a re-run, and the rows
        whose level moved, by ``"<before> -> <after>"``.
    """
    await configure_database_engine()
    dry_run = os.environ.get("DRY_RUN") == "1"
    limit = (
        int(os.environ["RELEVEL_LIMIT"]) if os.environ.get("RELEVEL_LIMIT") else None
    )
    async with async_session() as session:
        runs = await stale_runs(session, limit=limit)
        notation_by_id = await notations(session)
    moved: Counter = Counter()
    rerun = 0
    for run_id in runs:
        async with async_session() as session:
            result = await relevel_run(
                session, run_id, notation_by_id=notation_by_id, dry_run=dry_run
            )
            if not dry_run:
                await session.commit()
        moved.update(result["moved"])
        rerun += bool(result["summary"].get("needs_rerun"))
    runtime.logger.info("=" * 80)
    runtime.logger.info("RELEVEL RUNS COMPLETE" + (" (dry run)" if dry_run else ""))
    runtime.logger.info(
        f"Runs re-levelled: {len(runs)}; marked for a re-run (facts missing): {rerun}"
    )
    for change, count in sorted(moved.items()):
        runtime.logger.info(f"  {change}: {count} rows")
    runtime.logger.info("=" * 80)
    return {"runs": len(runs), "needs_rerun": rerun, "moved": dict(moved)}


def main() -> None:
    """Entry point for the re-level script."""
    try:
        asyncio.run(run_relevel())
    except KeyboardInterrupt:
        runtime.logger.info("Re-level cancelled by user (Ctrl+C)")
    except Exception:
        runtime.logger.exception("Re-level failed")
        raise


if __name__ == "__main__":
    main()
