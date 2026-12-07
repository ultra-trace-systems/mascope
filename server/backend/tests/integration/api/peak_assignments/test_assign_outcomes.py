"""
Integration tests for the synchronous outcomes of the assign endpoint.

The endpoint decides before it answers, so what a caller learns is a response
body rather than a socket notification a headless client cannot receive: 202
with the run it created (and the engine adopts that run), 409 naming the run
already in flight, or 422 naming why the sample cannot be assigned.

These bodies have to survive the app's error sanitizer, which is why the refusal
tests assert the *content* of `detail`, not just the status code.

The feature flag is forced through the ``MASCOPE_PEAK_ASSIGNMENT`` env override,
like the other write tests, so these do not depend on the test environment's
``[meta]`` config.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from asyncpg.exceptions import TooManyConnectionsError
from sqlalchemy import delete, select, update

from mascope_backend.api.new.peak_assignments import routes as routes_module
from mascope_backend.api.new.peak_assignments import service as service_module
from mascope_backend.api.new.peak_assignments.admission import (
    assignment_claim,
    in_flight_run_id,
)
from mascope_backend.api.new.peak_assignments.service import (
    assign_sample_peaks,
    create_pending_run,
)
from mascope_backend.db import (
    Dataset,
    InstrumentFunction,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
    retry,
)
from mascope_backend.db.id import gen_id


BLANK_REASON = "blank sample (no peaks)"
UNCALIBRATED_REASON = "m/z calibration not verified"


@pytest.fixture
def feature_enabled(monkeypatch):
    """Force the peak assignment feature on for the test."""
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")


def _sample_url(sample_item_id: str) -> str:
    return f"/api/peak-assignments/sample/{sample_item_id}/assign"


async def _add_run(session_factory, sample_item_id: str, status: str) -> str:
    """Seed a run for a sample in the given state, and return its id."""
    run_id = gen_id()
    async with session_factory() as session:
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=run_id,
                sample_item_id=sample_item_id,
                engine="mascope",
                engine_version="test",
                status=status,
                peak_assignment_run_utc_created=datetime.now(timezone.utc),
            )
        )
        await session.commit()
    return run_id


async def _runs_of(session_factory, sample_item_ids) -> list[PeakAssignmentRun]:
    async with session_factory() as session:
        return list(
            (
                await session.execute(
                    select(PeakAssignmentRun).where(
                        PeakAssignmentRun.sample_item_id.in_(tuple(sample_item_ids))
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest_asyncio.fixture
async def assign_batch(async_session_factory, pa_test_data):
    """A batch of this workspace holding one measured sample and one blank.

    Its own dataset and batch, not ``pa_test_data``'s: the partition an endpoint
    reports covers every sample of the batch, so a shared one would make these
    assertions depend on what other suites seeded into it. Removed afterwards, so
    runs one test leaves behind cannot decide another's admission.
    """
    now = datetime.now(timezone.utc)
    dataset_id = gen_id()
    sample_batch_id = gen_id()
    instrument_function_id = gen_id(32)
    measured_file_id = gen_id()
    blank_file_id = gen_id()
    measured_id = gen_id()
    blank_id = gen_id()

    async with async_session_factory() as session:
        session.add(
            Dataset(
                dataset_id=dataset_id,
                workspace_id=pa_test_data["workspace_id"],
                dataset_name="Assign Outcomes Dataset",
                dataset_utc_created=now,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=sample_batch_id,
                dataset_id=dataset_id,
                sample_batch_name="Assign Outcomes Batch",
                sample_batch_utc_created=now,
            )
        )
        session.add(
            InstrumentFunction(
                instrument_function_id=instrument_function_id,
                instrument="orbi-test",
                method_file="assign-outcomes.meth",
                datetime_utc=now,
            )
        )
        # A sample counts as measured precisely by having an instrument function;
        # without one it is a blank, which is the eligibility rule under test.
        session.add(
            SampleFile(
                sample_file_id=measured_file_id,
                instrument_function_id=instrument_function_id,
                filename=f"assign-measured-{measured_file_id}.zarr",
                instrument="orbi-test",
                datetime=datetime(2026, 8, 19, 12, 0, 0),
                datetime_utc=now,
                length=60.0,
                range=[50.0, 500.0],
                polarity="+",
            )
        )
        session.add(
            SampleFile(
                sample_file_id=blank_file_id,
                filename=f"assign-blank-{blank_file_id}.zarr",
                instrument="orbi-test",
                datetime=datetime(2026, 8, 19, 12, 30, 0),
                datetime_utc=now,
                length=60.0,
                range=[50.0, 500.0],
                polarity="+",
            )
        )
        # Names order the batch: "A ..." before "B ...", which is the order the
        # partition reports and the task visits.
        session.add(
            SampleItem(
                sample_item_id=measured_id,
                sample_batch_id=sample_batch_id,
                sample_file_id=measured_file_id,
                sample_item_name="A Measured Sample",
                sample_item_type="sample",
                polarity="+",
                t0=0.0,
                t1=60.0,
                sample_item_utc_created=now,
            )
        )
        session.add(
            SampleItem(
                sample_item_id=blank_id,
                sample_batch_id=sample_batch_id,
                sample_file_id=blank_file_id,
                sample_item_name="B Blank Sample",
                sample_item_type="blank",
                polarity="+",
                sample_item_utc_created=now,
            )
        )
        await session.commit()

    yield {
        "sample_batch_id": sample_batch_id,
        "measured": measured_id,
        "blank": blank_id,
        "measured_file_id": measured_file_id,
        "blank_file_id": blank_file_id,
        "instrument_function_id": instrument_function_id,
    }

    async with async_session_factory() as session:
        await session.execute(
            delete(SampleItem).where(
                SampleItem.sample_item_id.in_((measured_id, blank_id))
            )
        )
        await session.execute(
            delete(SampleFile).where(
                SampleFile.sample_file_id.in_((measured_file_id, blank_file_id))
            )
        )
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id == instrument_function_id
            )
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == sample_batch_id)
        )
        await session.execute(delete(Dataset).where(Dataset.dataset_id == dataset_id))
        await session.commit()


@pytest.fixture
def launched_samples(monkeypatch):
    """Record the per-sample background task instead of running the engine.

    The engine needs a real peak file; what these tests are about is the handover
    - which run id the route creates and passes on - so the task is recorded.
    """
    calls: list[dict] = []

    async def _assign(**kwargs):
        calls.append(kwargs)
        return {"status": "success", "message": "stubbed"}

    monkeypatch.setattr(routes_module, "assign_sample_peaks", _assign)
    return calls


class TestSampleAccepted:
    """202 names the run this request created, before the engine starts."""

    @pytest.mark.asyncio
    async def test_the_response_carries_the_new_run_id(
        self,
        editor_client,
        assign_batch,
        feature_enabled,
        launched_samples,
        async_session_factory,
    ):
        response = await editor_client.post(_sample_url(assign_batch["measured"]))

        assert response.status_code == 202
        record = response.json()["data"][0]
        assert record["sample_item_id"] == assign_batch["measured"]
        assert record["run_status"] == "pending"

        run = (await _runs_of(async_session_factory, [assign_batch["measured"]])).pop()
        assert run.peak_assignment_run_id == record["peak_assignment_run_id"]
        assert run.status == "pending"
        assert run.engine == "mascope"

    @pytest.mark.asyncio
    async def test_the_engine_adopts_that_run_rather_than_minting_its_own(
        self, editor_client, assign_batch, feature_enabled, launched_samples
    ):
        response = await editor_client.post(_sample_url(assign_batch["measured"]))

        run_id = response.json()["data"][0]["peak_assignment_run_id"]
        assert len(launched_samples) == 1
        assert launched_samples[0]["run_id"] == run_id
        assert launched_samples[0]["sample_item_id"] == assign_batch["measured"]

    @pytest.mark.asyncio
    async def test_the_created_run_holds_the_sample_against_a_second_request(
        self, editor_client, assign_batch, feature_enabled, launched_samples
    ):
        """The window the synchronous answer opens is closed by the run itself.

        The background task has not started, so nothing in-process holds the
        sample; the durable run created in the request is what refuses the next
        caller.
        """
        first = await editor_client.post(_sample_url(assign_batch["measured"]))
        second = await editor_client.post(_sample_url(assign_batch["measured"]))

        assert second.status_code == 409
        assert (
            second.json()["detail"]["peak_assignment_run_id"]
            == first.json()["data"][0]["peak_assignment_run_id"]
        )
        assert second.json()["detail"]["code"] == "assignment_in_flight"


class TestSampleRefused:
    """409 and 422 carry what a client needs, past the error sanitizer.

    The app genericizes error bodies to an opaque ``error_id``. A refusal whose
    run id or reason is sanitized away tells a headless client nothing it can
    act on, so these assert the payload, not only the status.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["pending", "running", "importing"])
    async def test_a_run_in_flight_is_refused_and_named(
        self,
        editor_client,
        assign_batch,
        feature_enabled,
        launched_samples,
        async_session_factory,
        status,
    ):
        run_id = await _add_run(async_session_factory, assign_batch["measured"], status)

        response = await editor_client.post(_sample_url(assign_batch["measured"]))

        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "assignment_in_flight"
        assert response.json()["detail"]["peak_assignment_run_id"] == run_id
        assert response.json()["detail"]["sample_item_id"] == assign_batch["measured"]
        # A run to follow is no held claim to wait out.
        assert "claim_held" not in response.json()["detail"]
        # Refused before a second run could be created.
        assert len(launched_samples) == 0

    @pytest.mark.asyncio
    async def test_a_held_claim_with_no_run_in_flight_says_claim_held(
        self, editor_client, assign_batch, feature_enabled, launched_samples
    ):
        """The window after a run reads ``completed``, while it folds (#3691).

        The run's task still holds the sample's claim with no run in flight, as
        a run-less fold does. The 409 keeps its code and names no run, and says
        the claim is held, so a client sends the same request again.
        """
        sample_item_id = assign_batch["measured"]
        async with assignment_claim("sample", sample_item_id) as held:
            assert held is True
            response = await editor_client.post(_sample_url(sample_item_id))

        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["code"] == "assignment_in_flight"
        assert detail["peak_assignment_run_id"] is None
        assert detail["sample_item_id"] == sample_item_id
        assert detail["claim_held"] is True
        assert "still finishing" in response.json()["error"]
        assert len(launched_samples) == 0

        # Once the holder is done, the same request goes through.
        again = await editor_client.post(_sample_url(sample_item_id))
        assert again.status_code == 202

    @pytest.mark.asyncio
    async def test_a_held_claim_with_a_run_in_flight_names_the_run(
        self,
        editor_client,
        assign_batch,
        feature_enabled,
        launched_samples,
        async_session_factory,
    ):
        sample_item_id = assign_batch["measured"]
        run_id = await _add_run(async_session_factory, sample_item_id, "running")
        async with assignment_claim("sample", sample_item_id):
            response = await editor_client.post(_sample_url(sample_item_id))

        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["peak_assignment_run_id"] == run_id
        assert "claim_held" not in detail
        assert "already running" in response.json()["error"]

    @pytest.mark.asyncio
    async def test_a_refusal_creates_no_run(
        self,
        editor_client,
        assign_batch,
        feature_enabled,
        launched_samples,
        async_session_factory,
    ):
        await _add_run(async_session_factory, assign_batch["measured"], "running")

        await editor_client.post(_sample_url(assign_batch["measured"]))

        runs = await _runs_of(async_session_factory, [assign_batch["measured"]])
        assert len(runs) == 1

    @pytest.mark.asyncio
    async def test_a_blank_sample_is_refused_with_its_reason(
        self, editor_client, assign_batch, feature_enabled, launched_samples
    ):
        response = await editor_client.post(_sample_url(assign_batch["blank"]))

        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "sample_ineligible"
        assert detail["reason"] == BLANK_REASON
        assert detail["sample_item_id"] == assign_batch["blank"]
        # The prose says the same thing, for a user reading a toast.
        assert BLANK_REASON in response.json()["error"]
        assert len(launched_samples) == 0

    @pytest.mark.asyncio
    async def test_an_unverified_calibration_is_refused_with_its_reason(
        self,
        editor_client,
        assign_batch,
        feature_enabled,
        launched_samples,
        async_session_factory,
    ):
        async with async_session_factory() as session:
            await session.execute(
                update(SampleFile)
                .where(SampleFile.sample_file_id == assign_batch["blank_file_id"])
                .values(
                    instrument_function_id=assign_batch["instrument_function_id"],
                    mz_calibration={"verified": False},
                )
            )
            await session.commit()

        response = await editor_client.post(_sample_url(assign_batch["blank"]))

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "sample_ineligible"
        assert response.json()["detail"]["reason"] == UNCALIBRATED_REASON

    @pytest.mark.asyncio
    async def test_a_body_it_cannot_read_is_a_422_without_the_code(
        self, editor_client, assign_batch, feature_enabled, launched_samples
    ):
        """The ineligibility code is what tells the two 422s apart."""
        response = await editor_client.post(
            _sample_url(assign_batch["measured"]),
            json={"config": {"max_alternatives": -1}},
        )

        assert response.status_code == 422
        assert "code" not in response.json()["detail"]
        assert len(launched_samples) == 0

    @pytest.mark.asyncio
    async def test_an_ineligible_sample_creates_no_run(
        self,
        editor_client,
        assign_batch,
        feature_enabled,
        launched_samples,
        async_session_factory,
    ):
        await editor_client.post(_sample_url(assign_batch["blank"]))

        assert await _runs_of(async_session_factory, [assign_batch["blank"]]) == []


class TestAdoptedRunAdmission:
    """A run handed to the engine must not be refused by its own existence."""

    @pytest.mark.asyncio
    async def test_the_adopted_run_is_excluded_from_the_in_flight_query(
        self, assign_batch, async_session_factory
    ):
        run_id = await _add_run(
            async_session_factory, assign_batch["measured"], "pending"
        )

        assert await in_flight_run_id(assign_batch["measured"]) == run_id
        assert (
            await in_flight_run_id(assign_batch["measured"], exclude_run_id=run_id)
            is None
        )

    @pytest.mark.asyncio
    async def test_the_engine_runs_the_run_it_was_handed(
        self, assign_batch, monkeypatch
    ):
        run = await create_pending_run(assign_batch["measured"])
        reached: list[str | None] = []

        async def _engine(**kwargs):
            reached.append(kwargs.get("run_id"))
            return {"status": "success", "message": "stubbed"}

        monkeypatch.setattr(service_module, "_run_sample_assignment", _engine)

        result = await assign_sample_peaks(
            sample_item_id=assign_batch["measured"],
            run_id=run.peak_assignment_run_id,
        )

        assert result["status"] == "success"
        assert reached == [run.peak_assignment_run_id]

    @pytest.mark.asyncio
    async def test_another_run_still_refuses_the_adopted_one(
        self, assign_batch, async_session_factory, monkeypatch
    ):
        """The exclusion is scoped to the caller's own run, not to the rule."""
        run = await create_pending_run(assign_batch["measured"])
        other_run_id = await _add_run(
            async_session_factory, assign_batch["measured"], "running"
        )
        reached: list[str | None] = []

        async def _engine(**kwargs):
            reached.append(kwargs.get("run_id"))
            return {"status": "success", "message": "stubbed"}

        monkeypatch.setattr(service_module, "_run_sample_assignment", _engine)

        result = await assign_sample_peaks(
            sample_item_id=assign_batch["measured"],
            run_id=run.peak_assignment_run_id,
        )

        assert result["status"] == "skipped"
        assert result["data"]["peak_assignment_run_id"] == other_run_id
        assert reached == []


class TestReclamation:
    """A run created in the request must always find its way to a terminal state.

    The startup reaper's coverage of 'pending' is pinned in the reaper's own unit
    tests; what needs a database here is the one path that can strand an adopted
    run without the process dying.
    """

    @pytest.mark.asyncio
    async def test_an_adopted_run_is_finalized_when_the_sample_turns_ineligible(
        self, assign_batch, async_session_factory
    ):
        """Otherwise the eligibility race would strand the run it created.

        The endpoint checks eligibility before creating the run, so this is only
        reachable when the sample changes in between - but a run left non-terminal
        would block every later assignment of that sample until the next restart.
        """
        run = await create_pending_run(assign_batch["measured"])
        async with async_session_factory() as session:
            await session.execute(
                update(SampleFile)
                .where(SampleFile.sample_file_id == assign_batch["measured_file_id"])
                .values(instrument_function_id=None)
            )
            await session.commit()

        result = await assign_sample_peaks(
            sample_item_id=assign_batch["measured"],
            run_id=run.peak_assignment_run_id,
        )

        assert result["status"] == "skipped"
        async with async_session_factory() as session:
            reloaded = await session.get(PeakAssignmentRun, run.peak_assignment_run_id)
        assert reloaded.status == "failed"
        assert await in_flight_run_id(assign_batch["measured"]) is None

    @pytest.mark.asyncio
    async def test_a_run_whose_failure_the_database_first_refuses_is_failed(
        self, assign_batch, async_session_factory, monkeypatch
    ):
        """The incident this replays: Postgres runs out of connections, the
        engine's next call fails on that, and so do the first attempts at
        recording the failure. The run has to end failed once the database
        answers again, not stay 'running' and hold its sample for hours."""
        run = await create_pending_run(assign_batch["measured"])
        real_session = service_module.async_session
        refusals = []

        def _refusing_session():
            if len(refusals) < 2:
                refusals.append("refused")
                raise TooManyConnectionsError("sorry, too many clients already")
            return real_session()

        async def _engine_refused(ctx):
            monkeypatch.setattr(service_module, "async_session", _refusing_session)
            raise TooManyConnectionsError("sorry, too many clients already")

        monkeypatch.setattr(service_module, "run_stages", _engine_refused)
        monkeypatch.setattr(retry, "CONNECTION_RETRY_DELAYS_S", (0,) * 6)

        with pytest.raises(TooManyConnectionsError):
            await service_module._assign_sample(
                sample_item_id=assign_batch["measured"],
                run_id=run.peak_assignment_run_id,
                process_id="proc-1",
            )

        assert len(refusals) == 2
        async with async_session_factory() as session:
            reloaded = await session.get(PeakAssignmentRun, run.peak_assignment_run_id)
        assert reloaded.status == "failed"
        assert "too many clients" in reloaded.error
        assert reloaded.peak_assignment_run_utc_completed is not None
        assert await in_flight_run_id(assign_batch["measured"]) is None


class TestGating:
    """The synchronous outcomes do not open a way past the feature gate."""

    @pytest.mark.asyncio
    async def test_assign_is_still_refused_when_the_feature_is_disabled(
        self, editor_client, assign_batch, monkeypatch, async_session_factory
    ):
        monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "0")

        response = await editor_client.post(_sample_url(assign_batch["measured"]))

        assert response.status_code == 403
        # The gate runs as a dependency, so no run is created on the way out.
        assert await _runs_of(async_session_factory, [assign_batch["measured"]]) == []

    @pytest.mark.asyncio
    async def test_a_guest_cannot_launch_a_run(
        self, guest_client, assign_batch, feature_enabled, async_session_factory
    ):
        response = await guest_client.post(_sample_url(assign_batch["measured"]))

        assert response.status_code == 403
        assert await _runs_of(async_session_factory, [assign_batch["measured"]]) == []
