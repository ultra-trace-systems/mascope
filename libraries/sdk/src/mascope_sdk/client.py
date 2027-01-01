"""Mascope API Client.

This module provides the main client class for interacting with the Mascope API.
"""

import copy
import json
import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import dotenv_values, find_dotenv
from loguru import logger
from tqdm import tqdm

from .exceptions import ConfigurationError, MascopeAPIError, NotFoundError


# Track whether we've already configured the SDK's loguru handler
_log_handler_id: int | None = None

#: The ID loguru gives the stderr handler it installs on import
_DEFAULT_HANDLER_ID = 0

#: (connect, read) timeout of the provenance request a loader makes once it
#: has its frame. Its failure is tolerated, so it gets this and one attempt
#: rather than the load's own budget, and cannot hold a finished frame back.
_STAMP_TIMEOUT = (5, 10)


def _configure_logging(env_vars: dict[str, str | None]) -> None:
    """Configure the SDK's loguru handler (env var > .env > default INFO)."""
    global _log_handler_id

    level = (
        os.environ.get("MASCOPE_SDK_LOG_LEVEL")
        or env_vars.get("MASCOPE_SDK_LOG_LEVEL")
        or "INFO"
    ).upper()

    # The first call drops loguru's default stderr handler (ID 0), which would
    # print every SDK line a second time; a later one drops the handler the
    # last client added. Either may be gone already: the application removed
    # it, or every handler (``logger.remove()``). Handlers the application
    # added itself are left in place.
    try:
        logger.remove(
            _DEFAULT_HANDLER_ID if _log_handler_id is None else _log_handler_id
        )
    except ValueError:
        pass

    _log_handler_id = logger.add(
        lambda msg: tqdm.write(
            msg, end="", file=sys.stderr
        ),  # Use tqdm.write for clean logging alongside progress bars
        level=level,
        filter="mascope_sdk",
        colorize=True,
    )


class MascopeClient:
    """Client for interacting with the Mascope API.

    The client can be configured in several ways:

    1. **Environment variables** (recommended for production):
        Set `MASCOPE_URL` and `MASCOPE_ACCESS_TOKEN` environment variables.

    2. **`.env` file** (recommended for Jupyter notebooks):
        Create a `.env` file in your working directory or any parent directory::

            MASCOPE_URL=https://example.mascope.app
            MASCOPE_ACCESS_TOKEN=your-api-token

    3. **Explicit parameters**:
        Pass `url` and `access_token` directly to the constructor.

    Configuration priority (highest to lowest):
        1. Constructor parameters
        2. Environment variables
        3. `.env` file

    :ivar url: The base URL of the Mascope instance.
    :vartype url: str
    :ivar access_token: The API access token.
    :vartype access_token: str
    :ivar workspace_id: The resolved workspace ID.
    :vartype workspace_id: str
    :ivar workspace_name: The resolved workspace name.
    :vartype workspace_name: str
    :ivar workspaces: Resource for workspace operations.
    :vartype workspaces: WorkspacesResource
    :ivar datasets: Resource for dataset operations.
    :vartype datasets: DatasetsResource
    :ivar batches: Resource for sample batch operations.
    :vartype batches: BatchesResource
    :ivar samples: Resource for sample operations.
    :vartype samples: SamplesResource
    :ivar sample_files: Resource for sample file operations.
    :vartype sample_files: SampleFilesResource
    :ivar matching: Resource for compound matching operations.
    :vartype matching: MatchingResource
    :ivar collections: Resource for target collections.
    :vartype collections: CollectionsResource
    :ivar compounds: Resource for target compound writes.
    :vartype compounds: CompoundsResource
    :ivar cheminfo: Resource for chemical information queries.
    :vartype cheminfo: ChemInfoResource
    :ivar peak_assignments: Resource for reading peak-centric assignment results.
    :vartype peak_assignments: PeakAssignmentsResource
    :ivar batch_peaks: Resource for reading a batch's batch ledger.
    :vartype batch_peaks: BatchPeaksResource
    :ivar reference: Resource for the reference lists the server has loaded.
    :vartype reference: ReferenceResource

    Example::

        from mascope_sdk import MascopeClient

        # Auto-configure from .env, auto-selects workspace if only one
        mascope = MascopeClient()

        # Explicit workspace selection
        mascope = MascopeClient(workspace="My Workspace")

        # List all datasets of the selected workspace
        datasets = mascope.datasets.list()

        # Get samples from a batch
        samples = mascope.samples.list(batch="My Batch")

        # Get spectrum data
        spectrum = mascope.samples.get_spectrum(sample_id="sample-123")

        # Which deployment and build the loaders' frames came from
        peaks = mascope.load_peaks(dataset="My Dataset")
        peaks.attrs["provenance"]["produced_with"]["mascope_version"]
    """

    def __init__(
        self,
        url: str | None = None,
        access_token: str | None = None,
        *,
        workspace: str | None = None,
        env_file: Path | str | None = None,
        verify_ssl: bool | None = None,
        timeout: float | tuple[int, int] | None = None,
        service_name: str = "mascope_sdk",
    ):
        """Initialize the Mascope client.

        :param url: The base URL of the Mascope instance.
                    Falls back to ``MASCOPE_URL`` environment variable.
        :type url: str, optional
        :param access_token: The API access token.
                            Falls back to ``MASCOPE_ACCESS_TOKEN`` environment variable.
        :type access_token: str, optional
        :param workspace: Workspace name, substring, or ID to select. If not
                          provided and the user belongs to exactly one workspace,
                          it is auto-selected. If the user belongs to multiple
                          workspaces, a ``ConfigurationError`` is raised listing
                          the available options.
        :type workspace: str, optional
        :param env_file: Optional path to a ``.env`` file. If not provided, searches
                        for ``.env`` in the current directory and parent directories.
        :type env_file: Path | str | None, optional
        :param verify_ssl: Whether to verify SSL certificates. Defaults to True.
        :type verify_ssl: bool, optional
        :param timeout: Request timeout in seconds. A single number sets the READ
                        timeout (connect stays at the default); a (connect, read)
                        tuple is used as-is. Falls back to the ``MASCOPE_SDK_TIMEOUT``
                        environment variable, else (30, 300). Raise it for slow
                        servers (e.g. heavy match_compounds scoring).
        :type timeout: float | tuple[int, int], optional
        :param service_name: Service name for request headers.
        :type service_name: str, optional
        :raises ConfigurationError: If URL or access token cannot be determined,
                                    or if workspace cannot be resolved.

        Example::

            # Using .env file (automatic), auto-selects workspace
            mascope = MascopeClient()

            # Explicit workspace selection
            mascope = MascopeClient(workspace="My Workspace")

            # Explicit configuration
            mascope = MascopeClient(
                url="https://example.mascope.app",
                access_token="your-token",
                workspace="My Workspace",
            )

            # Custom .env file location
            mascope = MascopeClient(env_file="/path/to/.env")
        """
        # Load .env file
        dotenv_path = (
            str(env_file) if env_file is not None else find_dotenv(usecwd=True)
        )
        env_vars = dotenv_values(dotenv_path) if dotenv_path else {}

        # Resolve URL (parameter > env var > .env file)
        self._url = url or os.environ.get("MASCOPE_URL") or env_vars.get("MASCOPE_URL")
        if not self._url:
            raise ConfigurationError(
                "Mascope URL not configured. "
                "Set MASCOPE_URL environment variable, create a .env file, "
                "or pass url parameter to MascopeClient()."
            )

        # Normalize URL (remove trailing slash)
        self._url = self._url.rstrip("/")

        # Resolve access token (parameter > env var > .env file)
        self._access_token = (
            access_token
            or os.environ.get("MASCOPE_ACCESS_TOKEN")
            or env_vars.get("MASCOPE_ACCESS_TOKEN")
        )
        if not self._access_token:
            raise ConfigurationError(
                "Mascope access token not configured. "
                "Set MASCOPE_ACCESS_TOKEN environment variable, create a .env file, "
                "or pass access_token parameter to MascopeClient()."
            )

        # Resolve verify_ssl (parameter > env var > .env > default True)
        if verify_ssl is None:
            env_val = os.environ.get("MASCOPE_SDK_VERIFY_SSL") or env_vars.get(
                "MASCOPE_SDK_VERIFY_SSL"
            )
            self._verify_ssl = (
                env_val.lower() not in ("0", "false", "no") if env_val else True
            )
        else:
            self._verify_ssl = verify_ssl

        # Resolve timeout (parameter > env var > default (30, 300)). A single number
        # is the READ timeout (connect stays at the default); a (connect, read) tuple
        # is used as-is. $MASCOPE_SDK_TIMEOUT raises it for slow servers without code
        # changes (mirrors MASCOPE_SDK_VERIFY_SSL).
        from ._http import DEFAULT_TIMEOUT

        if timeout is None:
            env_val = os.environ.get("MASCOPE_SDK_TIMEOUT") or env_vars.get(
                "MASCOPE_SDK_TIMEOUT"
            )
            try:
                self._timeout = (
                    (DEFAULT_TIMEOUT[0], float(env_val)) if env_val else DEFAULT_TIMEOUT
                )
            except (TypeError, ValueError):
                self._timeout = DEFAULT_TIMEOUT
        elif isinstance(timeout, (int, float)):
            self._timeout = (DEFAULT_TIMEOUT[0], float(timeout))
        else:
            self._timeout = tuple(timeout)

        self._service_name = service_name

        # Configure loguru log level (env var > .env > default INFO)
        _configure_logging(env_vars)

        # Metadata cache for dataset/batch/sample listings
        self._cache: dict[str, pd.DataFrame] = {}

        # Initialize resource objects (lazy imports to avoid circular dependencies)
        self._workspaces: Any = None
        self._datasets: Any = None
        self._batches: Any = None
        self._samples: Any = None
        self._sample_files: Any = None
        self._matching: Any = None
        self._collections: Any = None
        self._compounds: Any = None
        self._cheminfo: Any = None
        self._ionization: Any = None
        self._peak_assignments: Any = None
        self._batch_peaks: Any = None
        self._reference: Any = None

        # False once the server has answered that it has no provenance route
        self._server_has_provenance = True
        # False once the server has answered that it reads no batch's peak
        # lists in one request (load_peaks then reads each sample on its own)
        self._server_has_batch_peak_lists = True
        # False once the server has answered that it computes no chunk of
        # peak timeseries in one request (compute_peak_timeseries then asks
        # for one peak per request)
        self._server_has_bulk_compute = True
        # The first block received per deployment and build, which the loaders
        # stamp (see _stamp_for)
        self._stamps: dict[str, dict[str, Any]] = {}

        # Resolve workspace (fetch list, then resolve or auto-select)
        self._workspace_id, self._workspace_name = self._resolve_workspace(workspace)

    @property
    def url(self) -> str:
        """The base URL of the Mascope instance."""
        return self._url  # type: ignore

    @property
    def access_token(self) -> str:
        """The API access token."""
        return self._access_token  # type: ignore

    @property
    def workspace_id(self) -> str:
        """The resolved workspace ID."""
        return self._workspace_id

    @property
    def workspace_name(self) -> str:
        """The resolved workspace name."""
        return self._workspace_name

    @property
    def workspaces(self) -> "WorkspacesResource":
        """Resource for workspace operations."""
        if self._workspaces is None:
            from .resources.workspaces import WorkspacesResource

            self._workspaces = WorkspacesResource(self)
        return self._workspaces

    @property
    def datasets(self) -> "DatasetsResource":
        """Resource for dataset operations."""
        if self._datasets is None:
            from .resources.datasets import DatasetsResource

            self._datasets = DatasetsResource(self)
        return self._datasets

    @property
    def batches(self) -> "BatchesResource":
        """Resource for sample batch operations."""
        if self._batches is None:
            from .resources.batches import BatchesResource

            self._batches = BatchesResource(self)
        return self._batches

    @property
    def samples(self) -> "SamplesResource":
        """Resource for sample operations."""
        if self._samples is None:
            from .resources.samples import SamplesResource

            self._samples = SamplesResource(self)
        return self._samples

    @property
    def sample_files(self) -> "SampleFilesResource":
        """Resource for sample file operations: a file's scan table."""
        if self._sample_files is None:
            from .resources.sample_files import SampleFilesResource

            self._sample_files = SampleFilesResource(self)
        return self._sample_files

    @property
    def matching(self) -> "MatchingResource":
        """Resource for compound matching operations."""
        if self._matching is None:
            from .resources.matching import MatchingResource

            self._matching = MatchingResource(self)
        return self._matching

    @property
    def collections(self) -> "CollectionsResource":
        """Resource for target collections: list, read and write them."""
        if self._collections is None:
            from .resources.collections import CollectionsResource

            self._collections = CollectionsResource(self)
        return self._collections

    @property
    def compounds(self) -> "CompoundsResource":
        """Resource for target compound writes."""
        if self._compounds is None:
            from .resources.compounds import CompoundsResource

            self._compounds = CompoundsResource(self)
        return self._compounds

    @property
    def cheminfo(self) -> "ChemInfoResource":
        """Resource for chemical information queries."""
        if self._cheminfo is None:
            from .resources.cheminfo import ChemInfoResource

            self._cheminfo = ChemInfoResource(self)
        return self._cheminfo

    @property
    def ionization(self) -> "IonizationResource":
        """Resource for ionization mechanism operations."""
        if self._ionization is None:
            from .resources.ionization import IonizationResource

            self._ionization = IonizationResource(self)
        return self._ionization

    @property
    def peak_assignments(self) -> "PeakAssignmentsResource":
        """Resource for reading peak-centric assignment results."""
        if self._peak_assignments is None:
            from .resources.peak_assignments import PeakAssignmentsResource

            self._peak_assignments = PeakAssignmentsResource(self)
        return self._peak_assignments

    @property
    def batch_peaks(self) -> "BatchPeaksResource":
        """Resource for reading a batch's batch ledger: its batch peaks and
        their members."""
        if self._batch_peaks is None:
            from .resources.batch_peaks import BatchPeaksResource

            self._batch_peaks = BatchPeaksResource(self)
        return self._batch_peaks

    @property
    def reference(self) -> "ReferenceResource":
        """Resource for the reference lists the server has loaded: its
        sources and their compounds."""
        if self._reference is None:
            from .resources.reference import ReferenceResource

            self._reference = ReferenceResource(self)
        return self._reference

    def provenance(self) -> dict[str, Any] | None:
        """The provenance block of the server this client talks to.

        Names the deployment and the software it runs, as ``GET
        /api/provenance`` reports them: ``deployment_id``, and under
        ``produced_with`` the ``mascope_version``, ``match_score_version`` and
        ``peak_assignment_engine_version`` - with ``generated_utc``, the moment
        the server answered. The high-level loaders stamp it onto the frames
        they return, as ``df.attrs["provenance"]``.

        Asked afresh on every call, so ``generated_utc`` says when it was
        asked and a server updated in the meantime is reported as it now is.

        :return: The block, or None from a server that predates the route.
        :rtype: dict | None
        :raises MascopeAPIError: If the server answers with any other error, or
            with something that is not a provenance block.

        Example::

            mascope.provenance()["produced_with"]["mascope_version"]
        """
        return self._fetch_provenance(self._timeout, max_attempts=None)

    def _fetch_provenance(
        self, timeout: tuple[float, float], max_attempts: int | None
    ) -> dict[str, Any] | None:
        """Ask ``GET /api/provenance`` within the given budget.

        :param timeout: (connect, read) timeout of the request.
        :param max_attempts: Attempts at a transient failure; None for the
            HTTP layer's default.
        :return: The block, or None from a server that predates the route.
        :raises MascopeAPIError: If the request fails, or the answer is not a
            provenance block.
        """
        if not self._server_has_provenance:
            return None
        from ._http import http_get

        url = f"{self._url}/api/provenance"
        try:
            response = http_get(
                url=self._url,
                path="provenance",
                access_token=self._access_token,
                timeout=timeout,
                verify_ssl=self._verify_ssl,
                service_name=self._service_name,
                max_attempts=max_attempts,
            )
        except NotFoundError:
            # An older server: it will not grow the route while this client
            # talks to it, so it is not asked again.
            self._server_has_provenance = False
            logger.debug("The server predates GET /api/provenance")
            return None
        # A proxy in front of the server can answer 200 with a page of its own
        try:
            body = response.json()
        except ValueError as e:
            raise MascopeAPIError(f"The answer is not JSON: {e}", url=url) from e
        block = body.get("data") if isinstance(body, dict) else None
        if not isinstance(block, dict):
            raise MascopeAPIError("The answer holds no provenance block", url=url)
        return block

    def _with_provenance(self, frame: pd.DataFrame | None) -> pd.DataFrame | None:
        """Stamp the server's provenance block onto a loader's frame.

        Best effort: a frame is never withheld for want of its provenance, nor
        held up - the request gets a short timeout and a single attempt. An
        older server leaves the frame without ``attrs["provenance"]``, and any
        other failure to ask is logged and does the same.

        :param frame: What a loader returned.
        :return: The same frame, stamped where the server said.
        """
        if frame is None:
            return None
        try:
            block = self._fetch_provenance(_STAMP_TIMEOUT, max_attempts=1)
        except Exception as e:
            logger.warning("Returning the frame without its provenance: {}", e)
            return frame
        if block is not None:
            frame.attrs["provenance"] = self._stamp_for(block)
        return frame

    def _stamp_for(self, block: dict[str, Any]) -> dict[str, Any]:
        """The block to stamp: the first this client received from that build.

        ``pd.concat`` keeps ``attrs`` only when every input's are equal, and
        two answers from one deployment and build differ in ``generated_utc``
        alone - so stamping each answer as received would make concatenating
        two loads drop the block every time. Frames from one build carry the
        same block instead, ``generated_utc`` included, and concat keeps it;
        frames from different builds carry different ones, and concat rightly
        drops it.

        :param block: The block the server just answered.
        :return: A copy of its own, so editing one frame's block changes no
            other frame's.
        """
        build = {key: value for key, value in block.items() if key != "generated_utc"}
        key = json.dumps(build, sort_keys=True, default=str)
        first = self._stamps.setdefault(key, copy.deepcopy(block))
        return copy.deepcopy(first)

    def _resolve_workspace(self, workspace: str | None) -> tuple[str, str]:
        """Resolve workspace argument to a workspace ID and name.

        If *workspace* is provided, resolves it by exact ID or name match.
        If not provided, auto-selects when exactly one workspace is available.

        :param workspace: Workspace name or literal substring (or ID); a
            compiled ``re.Pattern`` matches by regex.
        :raises ConfigurationError: If resolution fails.
        :return: Tuple of (workspace_id, workspace_name).
        """
        from ._resolve import resolve_id

        ws_df = self.workspaces.list()

        if ws_df is None or ws_df.empty:
            raise ConfigurationError("No workspaces found for the current user.")

        if workspace is not None:
            try:
                ws_id = resolve_id(
                    workspace, ws_df, "workspace_id", "workspace_name", "workspace"
                )
            except ValueError as exc:
                raise ConfigurationError(str(exc)) from exc
        elif len(ws_df) == 1:
            ws_id = ws_df.iloc[0]["workspace_id"]
        else:
            available = ws_df["workspace_name"].tolist()
            raise ConfigurationError(
                f"Multiple workspaces available: {available}. "
                f"Please specify one with MascopeClient(workspace=...)."
            )

        ws_name = ws_df.loc[ws_df["workspace_id"] == ws_id, "workspace_name"].iloc[0]
        logger.info("Selected workspace '{}' ({})", ws_name, ws_id)
        return ws_id, ws_name

    def load_peaks(
        self,
        dataset: "str | re.Pattern",
        batches: "str | re.Pattern | None" = None,
        *,
        samples: "str | re.Pattern | None" = None,
        exact: bool = False,
        matches: bool | None = None,
        areas: bool = True,
        heights: bool = True,
        average: bool = True,
        confirm_above: int | None = 100,
        max_workers: int = 8,
        save_path: "str | os.PathLike[str] | None" = None,
    ) -> pd.DataFrame | None:
        """Load peaks for all samples across one or more batches.

        This is a high-level convenience method that handles the typical workflow
        of selecting a dataset, filtering batches by name, iterating all samples,
        and concatenating peak data into a single DataFrame enriched with batch and
        sample metadata.

        Each batch is read a hundred samples per request from a server that
        offers it; from an older one, each sample is read on its own,
        concurrently. A progress bar counts the requests.

        :param dataset: Dataset name or literal substring (or ID); pass a
                        compiled ``re.Pattern`` to match by regex.
        :type dataset: str | re.Pattern
        :param batches: Optional case-insensitive filter on batch names. A string
                        is a literal substring and may select several batches at
                        once (e.g. ``"blank"`` matches every batch whose name
                        contains "blank"); pass a compiled ``re.Pattern`` to match
                        by regex. If not provided, all batches in the dataset are
                        loaded.
        :type batches: str | re.Pattern, optional
        :param samples: Optional case-insensitive filter on sample names, same
                        semantics as ``batches``.
        :type samples: str | re.Pattern, optional
        :param exact: Match a string ``batches`` / ``samples`` against the whole
                      name instead of as a substring. Use this to select a single
                      named batch. Not valid with a compiled pattern. Defaults to
                      False.
        :type exact: bool
        :param matches: Include matched compounds/ions/isotopes. By default
                        they are left out where batches are read through
                        the batch read, and included where an older server
                        has each sample read on its own, as they always were.
                        Pass True or False to have the same columns from
                        either.
        :type matches: bool | None
        :param areas: Include peak areas. Defaults to True.
        :type areas: bool
        :param heights: Include peak heights. Defaults to True.
        :type heights: bool
        :param average: Return averaged data across time. Defaults to True.
        :type average: bool
        :param confirm_above: If the number of samples exceeds this threshold,
                              an interactive confirmation prompt is shown before
                              loading starts; a caller with no interactive input
                              gets :class:`~mascope_sdk.ConfirmationRequiredError`
                              instead. Set to ``None`` to disable.
                              Defaults to 100.
        :type confirm_above: int | None
        :param max_workers: Maximum number of concurrent requests. Defaults to 8.
                            Batch reads go at most two at a time, as the
                            server reads several samples of each at once.
        :type max_workers: int
        :param save_path: Also write the frame to this path as a Parquet
                          file, ``attrs`` included: a snapshot of the load
                          that ``pd.read_parquet`` reads back, with no server
                          or credentials. Nothing is written when the load
                          returns None.
        :type save_path: str | os.PathLike, optional
        :return: A DataFrame containing all peaks enriched with columns:

            - ``sample_batch_name``: Name of the batch the sample belongs to
            - ``sample_item_name``: Name of the sample
            - ``datetime_utc``: Measurement start timestamp (UTC)

            Plus all columns from
            :meth:`~mascope_sdk.resources.samples.SamplesResource.get_peaks`,
            and ``is_satellite`` (False throughout: satellite peaks are left
            out) where batches were read through the batch read.

            When a peak matches multiple isotopes it is expanded
            into one row per match.  Use ``target_ion_id`` /
            ``target_compound_id`` for grouping to avoid
            double-counting peaks whose matches share the same
            formula.

            Returns None if no peaks are found and nothing was warned
            about.

            ``df.attrs["warnings"]`` lists what the server warned about
            the samples' reads, each warning once; empty when it warned
            about none.

            ``df.attrs["complete"]`` is False when the read of some
            sample failed, and ``df.attrs["failures"]`` names each
            one and its error ([] when none did). When every read
            failed the result is an empty frame carrying them.

            ``df.attrs["segments"]`` maps each sample read, by
            ``sample_item_id``, to its ``attrs["segments"]`` from
            ``get_peaks``: the scan streams of a stitched sample, None for
            one that is not stitched.
        :rtype: pd.DataFrame | None
        :raises ValueError: If the dataset or batches cannot be resolved.
        :raises KeyboardInterrupt: If the user declines the confirmation prompt.
        :raises ConfirmationRequiredError: If the prompt has no interactive
            input to read.

        Example::

            mascope = MascopeClient()

            # Load all peaks from batches containing "Uronium"
            peaks = mascope.load_peaks(
                dataset="My Dataset",
                batches="Uronium",
            )

            # Filter samples by regex (compiled pattern)
            import re

            peaks = mascope.load_peaks(
                dataset="My Dataset",
                samples=re.compile("blank|control", re.IGNORECASE),
            )

            # Load all peaks, skip confirmation
            peaks = mascope.load_peaks(
                dataset="My Dataset",
                confirm_above=None,
            )

            # Keep a snapshot to work on offline
            peaks = mascope.load_peaks(
                dataset="My Dataset",
                batches="Uronium 2026-01",
                exact=True,
                save_path="uronium.parquet",
            )
            peaks = pd.read_parquet("uronium.parquet")  # later, anywhere
        """
        from ._loaders import load_peaks as _load_peaks
        from ._loaders import save_snapshot

        peaks = self._with_provenance(
            _load_peaks(
                self,
                dataset,
                batches,
                samples=samples,
                exact=exact,
                matches=matches,
                areas=areas,
                heights=heights,
                average=average,
                confirm_above=confirm_above,
                max_workers=max_workers,
            )
        )
        if save_path is not None and peaks is not None:
            save_snapshot(peaks, save_path)
        return peaks

    def load_peak_timeseries(
        self,
        dataset: "str | re.Pattern",
        batches: "str | re.Pattern | None" = None,
        *,
        samples: "str | re.Pattern | None" = None,
        exact: bool = False,
        compound: str | list[str] | None = None,
        ion: str | list[str] | None = None,
        isotope: str | list[str] | None = None,
        confirm_above: int | None = 20,
        max_workers: int = 8,
    ) -> pd.DataFrame | None:
        """Load intra-sample peak timeseries for matched peaks across batches.

        Resolves a compound, ion, or isotope formula to the corresponding peak
        IDs via match data, then fetches the per-scan timeseries for each peak
        in each sample. The hierarchy is:
        compound -> ions -> isotopes -> peaks (1:1).

        Provide exactly one of ``compound``, ``ion``, or ``isotope``. Each
        accepts a single string or a list of strings to load timeseries for
        multiple targets in a single pass.

        Requests are made concurrently for better performance. Two progress bars
        are displayed: one for peak discovery and one for timeseries loading.

        :param dataset: Dataset name or literal substring (or ID); pass a
                        compiled ``re.Pattern`` to match by regex.
        :type dataset: str | re.Pattern
        :param batches: Optional case-insensitive filter on batch names. A string
                        is a literal substring; pass a compiled ``re.Pattern`` for
                        regex.
        :type batches: str | re.Pattern, optional
        :param samples: Optional case-insensitive filter on sample names, same
                        semantics as ``batches``.
        :type samples: str | re.Pattern, optional
        :param exact: Match a string ``batches`` / ``samples`` against the whole
                      name instead of as a substring. Not valid with a compiled
                      pattern. Defaults to False.
        :type exact: bool
        :param compound: Target compound name(s) or formula(s).
        :type compound: str | list[str], optional
        :param ion: Target ion formula(s).
        :type ion: str | list[str], optional
        :param isotope: Target isotope formula(s).
        :type isotope: str | list[str], optional
        :param confirm_above: If the number of samples exceeds this threshold,
                              an interactive confirmation prompt is shown before
                              loading starts; a caller with no interactive input
                              gets :class:`~mascope_sdk.ConfirmationRequiredError`
                              instead. Set to ``None`` to disable.
                              Defaults to 20.
        :type confirm_above: int | None
        :param max_workers: Maximum number of concurrent requests. Defaults to 8.
        :type max_workers: int
        :return: A DataFrame with one row per time point per peak, containing:

                 - ``sample_batch_name``: Batch name
                 - ``sample_item_id``: Sample ID
                 - ``sample_item_name``: Sample name
                 - ``datetime_utc``: Absolute datetime per data point (UTC)
                 - ``peak_id``: Peak identifier
                 - ``mz``: Actual m/z of the peak
                 - ``target_compound_name``, ``target_compound_formula``,
                   ``target_ion_formula``, ``target_isotope_formula``: Match metadata
                 - ``time``: Relative time in seconds within the sample
                 - ``height``: Intensity at each time point

                 Returns None if no matching peaks are found.

                 ``df.attrs["complete"]`` is False when the read of some
                 sample or peak failed, and ``df.attrs["failures"]`` names each
                 one and its error ([] when none did). When every read
                 failed the result is an empty frame carrying them.
        :rtype: pd.DataFrame | None
        :raises ValueError: If zero or more than one formula parameter is provided.
        :raises KeyboardInterrupt: If the user declines the confirmation prompt.
        :raises ConfirmationRequiredError: If the prompt has no interactive
            input to read.

        Example::

            mascope = MascopeClient()

            # Single compound
            ts = mascope.load_peak_timeseries(
                dataset="My Dataset",
                batches="Uronium",
                compound="CH4N2O",
            )

            # Multiple compounds in one call
            ts = mascope.load_peak_timeseries(
                dataset="My Dataset",
                compound=["CH4N2O", "Lactic acid"],
            )
        """
        from ._loaders import load_peak_timeseries as _load_peak_timeseries

        return self._with_provenance(
            _load_peak_timeseries(
                self,
                dataset,
                batches,
                samples=samples,
                exact=exact,
                compound=compound,
                ion=ion,
                isotope=isotope,
                confirm_above=confirm_above,
                max_workers=max_workers,
            )
        )

    def load_peaks_by_stage(
        self,
        sample: str,
        stages: list[tuple[float, float] | tuple[float, float, str]],
        *,
        matches: bool = True,
        areas: bool = True,
        heights: bool = True,
        max_workers: int = 8,
    ) -> pd.DataFrame | None:
        """Load averaged peaks for each time-range stage of a single sample.

        For each stage (time range), requests the averaged peak list and
        concatenates everything into a single DataFrame. Useful when a
        measurement has distinct phases (e.g. blank, sample introduction, wash).

        :param sample: Sample name or sample ID.
        :type sample: str
        :param stages: List of time-range tuples. Each element can be
                       ``(t_min, t_max)`` or ``(t_min, t_max, name)`` where
                       *name* is a human-readable label for the stage.
        :type stages: list[tuple[float, float] | tuple[float, float, str]]
        :param matches: Include matched compounds/ions/isotopes. Defaults to True.
        :type matches: bool
        :param areas: Include peak areas. Defaults to True.
        :type areas: bool
        :param heights: Include peak heights. Defaults to True.
        :type heights: bool
        :param max_workers: Maximum number of concurrent requests. Defaults to 8.
        :type max_workers: int
        :return: A DataFrame with stage-enriched peak data. Extra columns:

                 - ``stage``: 0-based stage index
                 - ``stage_name``: Stage label (or None)
                 - ``t_min`` / ``t_max``: Time range in seconds

                 Returns None if no peaks are found and nothing was warned
                 about.

                 ``df.attrs["warnings"]`` lists what the server warned about
                 the stages, each warning once; it is empty when no stage was
                 warned about.

                 ``df.attrs["complete"]`` is False when the read of some
                 stage failed, and ``df.attrs["failures"]`` names each
                 one and its error ([] when none did). When every read
                 failed the result is an empty frame carrying them.

                 ``df.attrs["segments"]`` is the sample's, as ``get_peaks``
                 gives it: the scan streams of a stitched sample, None for
                 one that is not stitched.
        :rtype: pd.DataFrame | None

        .. note::

            A stage is a time-ranged read, which leaves out every peak whose
            time series the server has not computed yet - typically the peaks
            no target matched. The frame is then short without its rows
            showing it. Each such read logs a warning and the frame carries it
            in ``df.attrs["warnings"]``; have the missing series computed with
            ``mascope.samples.compute_peak_timeseries(sample_id)`` and load
            again.

            When *every* peak is left out - a sample that was detected and
            never matched - the result is an empty frame carrying the
            warnings, not None.

            To combine the stages of several samples use :meth:`concat`:
            ``pd.concat`` drops ``attrs`` that differ between frames, and two
            samples short by different numbers of peaks differ.

        Example::

            mascope = MascopeClient()

            stages = [
                (0, 30, "blank"),
                (30, 120, "sample"),
                (120, 180, "wash"),
            ]

            peaks = mascope.load_peaks_by_stage(
                sample="my-sample-id",
                stages=stages,
            )

            peaks.groupby("stage_name")["area"].sum()

            # Were peaks left out for want of a time series?
            if peaks.attrs["warnings"]:
                mascope.samples.compute_peak_timeseries("my-sample-id")
                peaks = mascope.load_peaks_by_stage(
                    sample="my-sample-id",
                    stages=stages,
                )
        """
        from ._loaders import load_peaks_by_stage as _load_peaks_by_stage

        return self._with_provenance(
            _load_peaks_by_stage(
                self,
                sample,
                stages,
                matches=matches,
                areas=areas,
                heights=heights,
                max_workers=max_workers,
            )
        )

    def load_batch_ledger(
        self,
        dataset: "str | re.Pattern",
        batches: "str | re.Pattern | None" = None,
        *,
        exact: bool = False,
        members: bool = True,
    ) -> pd.DataFrame | None:
        """Load the batch ledger of one or more batches into a single DataFrame.

        The batch-primary counterpart of :meth:`load_assignments`: rather than
        one run per sample, a batch's assignment lives in its **batch ledger** -
        one batch peak per species across the batch's samples, with the
        consensus formula and tier the samples vote for, and one member per
        sample the species was seen in. Every processed sample folds in as it
        arrives, so the ledger is the complete record of a batch.

        With ``members`` (the default) the result is the whole ledger as flat
        rows - one per member, the anchor's consensus beside the member's own
        reading - which is one line from CSV or any other format, and the
        species table (one row per batch peak) rides on
        ``df.attrs["batch_peaks"]``. With ``members=False`` the result is the
        species table alone. Where an import gave a batch peak its engine's
        own verdict, both shapes carry it as ``engine_tier`` and
        ``engine_claim`` beside ``consensus_tier``.

        :param dataset: Dataset name or literal substring (or ID); pass a
                        compiled ``re.Pattern`` to match by regex.
        :type dataset: str | re.Pattern
        :param batches: Optional case-insensitive filter on batch names. A
                        string is a literal substring; pass a compiled
                        ``re.Pattern`` to match by regex. If not provided, all
                        batches in the dataset are loaded.
        :type batches: str | re.Pattern, optional
        :param exact: Match a string ``batches`` against the whole name instead
                      of as a substring. Defaults to False.
        :type exact: bool
        :param members: Return the member rows (default) rather than the
                        species table.
        :type members: bool
        :return: A DataFrame with ``sample_batch_name`` first, then the columns
                 of :meth:`~mascope_sdk.resources.batch_peaks.BatchPeaksResource.members`
                 (or of
                 :meth:`~mascope_sdk.resources.batch_peaks.BatchPeaksResource.list`
                 with ``members=False``). Returns None if no batch has a ledger.
        :rtype: pd.DataFrame | None
        :raises ValueError: If the dataset cannot be resolved.

        Example::

            ledger = mascope.load_batch_ledger(dataset="My Dataset", batches="Uronium")
            ledger.to_csv("ledger.csv", index=False)

            # The species table, one row per batch peak
            species = ledger.attrs["batch_peaks"]
            species.groupby("sample_batch_name")["consensus_tier"].value_counts()
        """
        from ._loaders import load_batch_ledger

        return self._with_provenance(
            load_batch_ledger(self, dataset, batches, exact=exact, members=members)
        )

    def load_assignments(
        self,
        dataset: "str | re.Pattern",
        batches: "str | re.Pattern | None" = None,
        *,
        samples: "str | re.Pattern | None" = None,
        exact: bool = False,
        run: str = "latest",
        tier: str | None = None,
        source: str | None = None,
        confirm_above: int | None = 100,
        max_workers: int = 8,
    ) -> pd.DataFrame | None:
        """Load peak assignments for all samples across one or more batches.

        The peak-assignment counterpart of :meth:`load_peaks`: resolves the
        dataset/batch/sample selection, reads each sample's latest completed
        peak assignment run via
        :meth:`~mascope_sdk.resources.peak_assignments.PeakAssignmentsResource.get`,
        and concatenates everything into a single DataFrame enriched with batch
        and sample metadata.

        Read-only: it returns whatever runs already exist. Samples without a
        completed assignment run contribute nothing (and are logged) rather
        than being assigned on the fly - launch runs from the Mascope app.

        Requests are made concurrently for better performance. A progress bar
        is displayed during loading.

        :param dataset: Dataset name or literal substring (or ID); pass a
                        compiled ``re.Pattern`` to match by regex.
        :type dataset: str | re.Pattern
        :param batches: Optional case-insensitive filter on batch names. A
                        string is a literal substring and may select several
                        batches at once; pass a compiled ``re.Pattern`` to
                        match by regex. If not provided, all batches in the
                        dataset are loaded.
        :type batches: str | re.Pattern, optional
        :param samples: Optional case-insensitive filter on sample names, same
                        semantics as ``batches``.
        :type samples: str | re.Pattern, optional
        :param exact: Match a string ``batches`` / ``samples`` against the
                      whole name instead of as a substring. Not valid with a
                      compiled pattern. Defaults to False.
        :type exact: bool
        :param run: Which run to read per sample. Only ``"latest"`` (the
                    latest completed run of each sample) is supported; run IDs
                    are per-sample and cannot be given across samples.
        :type run: str
        :param tier: Filter by confidence tier: ``assigned`` | ``candidate``
                     | ``below_assignability`` | ``unassigned``. The server
                     still accepts the legacy spelling ``identified`` for
                     ``assigned``.
        :type tier: str, optional
        :param source: Filter by assignment source: ``database`` (Stage A) |
                       ``untargeted`` (Stage B) | ``manual`` (a person assigned
                       this row by hand). A curated row leaves the two engine
                       sources rather than joining them, so ``database`` plus
                       ``untargeted`` no longer covers every assigned peak.
        :type source: str, optional
        :param confirm_above: If the number of samples exceeds this threshold,
                              an interactive confirmation prompt is shown
                              before loading starts; a caller with no
                              interactive input gets
                              :class:`~mascope_sdk.ConfirmationRequiredError`
                              instead. Set to ``None`` to disable. Defaults
                              to 100.
        :type confirm_above: int | None
        :param max_workers: Maximum number of concurrent requests. Defaults to 8.
        :type max_workers: int
        :return: A DataFrame containing all assignments enriched with columns:

            - ``sample_batch_name``: Name of the batch the sample belongs to
            - ``sample_item_name``: Name of the sample
            - ``datetime_utc``: Measurement start timestamp (UTC)

            Plus all columns from
            :meth:`~mascope_sdk.resources.peak_assignments.PeakAssignmentsResource.get`
            (one row per observed peak; core rows only - fetch
            ``alternatives`` / ``provenance`` per assignment with
            :meth:`~mascope_sdk.resources.peak_assignments.PeakAssignmentsResource.detail`).

            Returns None if no assignments are found.

            ``df.attrs["complete"]`` is False when the read of some
            sample failed, and ``df.attrs["failures"]`` names each
            one and its error ([] when none did). When every read
            failed the result is an empty frame carrying them.
        :rtype: pd.DataFrame | None
        :raises ValueError: If the dataset or batches cannot be resolved, or
                            ``run`` is not ``"latest"``.
        :raises KeyboardInterrupt: If the user declines the confirmation prompt.
        :raises ConfirmationRequiredError: If the prompt has no interactive
            input to read.

        Example::

            mascope = MascopeClient()

            # Assignments of every sample in matching batches
            assignments = mascope.load_assignments(
                dataset="My Dataset",
                batches="Uronium",
            )

            # Assigned, untargeted-sourced peaks only
            assignments = mascope.load_assignments(
                dataset="My Dataset",
                tier="assigned",
                source="untargeted",
            )
        """
        from ._loaders import load_assignments as _load_assignments

        return self._with_provenance(
            _load_assignments(
                self,
                dataset,
                batches,
                samples=samples,
                exact=exact,
                run=run,
                tier=tier,
                source=source,
                confirm_above=confirm_above,
                max_workers=max_workers,
            )
        )

    @staticmethod
    def concat(
        frames: Iterable[pd.DataFrame | None], *, ignore_index: bool = True
    ) -> pd.DataFrame | None:
        """Stack frames the SDK returned, keeping what their ``attrs`` say.

        Use it in place of ``pd.concat`` to combine loads - one per sample,
        say. ``pd.concat`` keeps ``attrs`` only when every frame's are equal,
        and two peak reads short by different numbers of peaks differ in
        ``attrs["warnings"]``: it then drops the warnings and
        ``attrs["provenance"]`` with them.

        Here every frame's warnings are kept, each once, and every frame's
        ``failures``; the result is ``complete`` unless some frame says it is
        not. Any other entry of ``attrs`` is kept when every frame carries it
        with the same value - the provenance of loads from one build - and
        dropped otherwise. It
        also stacks frames ``pd.concat`` raises on: those whose ``attrs``
        hold a frame, as a batch ledger's ``attrs["batch_peaks"]`` is.

        :param frames: The frames to stack. None entries - a load that found
                       nothing - are skipped.
        :type frames: Iterable[pd.DataFrame | None]
        :param ignore_index: Number the rows afresh. Defaults to True.
        :type ignore_index: bool
        :return: The stacked frame, or None when there was no frame to stack.
        :rtype: pd.DataFrame | None

        Example::

            peaks = mascope.concat(
                mascope.load_peaks_by_stage(sample=name, stages=stages)
                for name in sample_names
            )
            peaks.attrs["warnings"]  # what any of the loads warned
            peaks.attrs["provenance"]
        """
        from ._loaders import concat_frames

        return concat_frames(frames, ignore_index=ignore_index)

    def clear_cache(self) -> None:
        """Clear the metadata cache.

        Call this when datasets, batches, or samples have changed on the
        server and you want subsequent calls to fetch fresh data.

        Example::

            mascope.clear_cache()
        """
        self._cache.clear()

    def __repr__(self) -> str:
        return f"MascopeClient(url='{self._url}', workspace='{self._workspace_name}')"


# Type hints for lazy-loaded resources
from typing import TYPE_CHECKING  # noqa: E402


if TYPE_CHECKING:
    from .resources.batch_peaks import BatchPeaksResource
    from .resources.batches import BatchesResource
    from .resources.cheminfo import ChemInfoResource
    from .resources.collections import CollectionsResource
    from .resources.compounds import CompoundsResource
    from .resources.datasets import DatasetsResource
    from .resources.ionization import IonizationResource
    from .resources.matching import MatchingResource
    from .resources.peak_assignments import PeakAssignmentsResource
    from .resources.reference import ReferenceResource
    from .resources.sample_files import SampleFilesResource
    from .resources.samples import SamplesResource
    from .resources.workspaces import WorkspacesResource
