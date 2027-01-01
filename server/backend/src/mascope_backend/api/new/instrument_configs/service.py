from sqlalchemy import (
    and_,
    func,
    select,
)

from mascope_backend.api.lib.api_features import (
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.lib.exceptions.api_exceptions import (
    NotFoundException,
)
from mascope_backend.api.lib.sorting import count_rows, order_by_clauses
from mascope_backend.api.new.instrument_configs.lender import find_lender
from mascope_backend.api.new.instrument_configs.lib import (
    fetch_instrument_config_by_filename,
)
from mascope_backend.api.new.instrument_configs.schemas import (
    CreateInstrumentConfigBody,
    InstrumentConfigFitParams,
    InstrumentConfigSortColumn,
    InstrumentFunctionData,
    LenderQueryParams,
    PeakShape,
)
from mascope_backend.api.new.instruments.registry import instrument_id_for
from mascope_backend.db import InstrumentFunction as InstrumentConfig
from mascope_backend.db import SampleFile, async_session
from mascope_backend.db.id import gen_id
from mascope_file.name import get_instrument_name, get_instrument_type
from mascope_signal.instrument_func.fit import fit_instrument_functions


# An instrument config belongs to one sample file: ingest fits and inserts a
# new row for every file it converts, and analysis resolves a file's config
# only through the file's own foreign key. Rows therefore repeat an
# (instrument, method_file) pair freely. Listing reports the most recent row
# per pair; deleting removes the one row it names.


@api_controller()
async def get_instrument_configs(
    filename: str | None = None,
    instrument: str | None = None,
    method_file: str | None = None,
    datetime_utc: str | None = None,
    sort: str | None = None,
    order: str | None = None,
    page: int | None = None,
    limit: int | None = None,
    allowed_instruments: set[str] | None = None,
) -> dict:
    """
    Retrieves a paginated list of instrument configs, optionally filtered by instrument and sorted by a specified column.

    Steps:
    - Construct select query.
    - Apply filtering if specified.
    - Group by method_file and instrument to enforce uniqueness
    - Apply sorting if specified
    - Apply pagination based on page/limit args
    - Execute the query and fetch the results
    - Serialize results for the API

    :param instrument: Filter by instrument name.
    :param config_name: Filter by config name.
    :param datetime_utc: Filter by datetime utc
    :param sort: Column name to sort by.
    :param order: Sorting order ('asc' for ascending, 'desc' for descending).
    :param page: Page number for pagination, defaults to None (no pagination).
    :param limit: Number of items per page, defaults to None (no pagination).
    :param allowed_instruments: The instruments the caller may read
        (``accessible_acquisition_instruments``); None lists every instrument's.
    :return: A dictionary containing total results count and a list of instrument functions.
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )

    if filename and (instrument or method_file):
        raise ValueError(
            "get instrument configs: when providing a filename, you may not provide an instrument or method_file"
        )

    async with async_session() as session:
        # Subquery: get latest datetime_utc for each (method_file, instrument) pair
        latest_subq = (
            select(
                InstrumentConfig.method_file,
                InstrumentConfig.instrument,
                func.max(InstrumentConfig.datetime_utc).label("max_datetime_utc"),
            )
            .group_by(InstrumentConfig.method_file, InstrumentConfig.instrument)
            .subquery()
        )

        # Main query: join to get full records for latest configs
        stmt = select(InstrumentConfig).join(
            latest_subq,
            and_(
                InstrumentConfig.method_file == latest_subq.c.method_file,
                InstrumentConfig.instrument == latest_subq.c.instrument,
                InstrumentConfig.datetime_utc == latest_subq.c.max_datetime_utc,
            ),
        )

        # -- Keep what the caller may read --
        # Matched as the workspace is, on the trimmed lower case: a function
        # recorded as "orbihel" belongs to "Acquisitions OrbiHel" too.
        if allowed_instruments is not None:
            stmt = stmt.where(
                func.lower(func.trim(InstrumentConfig.instrument)).in_(
                    {name.strip().lower() for name in allowed_instruments}
                )
            )

        # -- Apply filters if provided --
        if instrument:
            stmt = stmt.where(InstrumentConfig.instrument == instrument)
        if method_file:
            stmt = stmt.where(InstrumentConfig.method_file == method_file)
        if filename:
            instrument = get_instrument_name(filename)
            stmt = stmt.where(InstrumentConfig.instrument == instrument)
        if datetime_utc:
            stmt = stmt.where(InstrumentConfig.datetime_utc == datetime_utc)

        # Count before ordering: a count needs no order, and counting an
        # ordered statement sorts every row it keeps.
        total = await count_rows(session, stmt)

        # -- Apply sorting --
        # A paged request is ordered even with no sort, by the row's key, so
        # its pages neither repeat nor skip a row (order_by_clauses says why).
        paged = page is not None and limit is not None
        if sort or paged:
            stmt = stmt.order_by(
                *order_by_clauses(
                    InstrumentConfig, sort, order, InstrumentConfigSortColumn
                )
            )

        # -- Apply pagination --
        if paged:
            stmt = stmt.offset(page * limit).limit(limit)

        # -- Execute the query --
        result = await session.execute(stmt)
        instrument_configs = result.scalars().all()

        # -- Serialize results to dict --
        return {
            "message": "Instrument functions retrieved successfully.",
            "results": total,
            "data": [config.to_dict() for config in instrument_configs],
        }


@api_controller()
async def get_instrument_config(
    filename: str | None = None,
    instrument_function_id: str | None = None,
) -> dict:
    """
    Retrieves a single instrument config either by the filename of a sample file or by its unique instrument function ID.

    Steps:
    1. Validate input parameters to ensure that either a filename or an instrument_function_id is provided, but not both.
    2A. If a filename is provided, fetch the latest valid instrument function, filtering by method file is the sample file has one set.
    2B. If an instrument_function_id is provided, construct a query to fetch the instrument function directly by its ID.
    3B. Execute the query and fetch the result.
    4. Check if the instrument function exists. If not, raise a NotFoundException with an appropriate message based on the provided parameters.
    5. Return the instrument function's details as a dictionary, including relevant fields such as resolution, peak shape parameters, etc.

    :param filename: Filename to query for the latest instrument function, based on the file's creation date and time.
    :type filename: str, optional
    :param instrument_function_id: Unique ID of the instrument function to retrieve directly.
    :type instrument_function_id: str, optional
    :raises ValueError: If both a filename and an instrument_function_id are provided, indicating an ambiguous request.
    :raises NotFoundException: If no sample file with the provided filename is found in the database.
    :raises NotFoundException: If no instrument function is found based on the given filename or instrument_function_id.
    :return: The requested instrument function's details, including parameters like resolution and peak shape.
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Validate input parameters
        if filename and instrument_function_id:
            raise ValueError(
                "Provide either filename or instrument_function_id, not both."
            )

        # Step 2: Construct query based on parameters
        instrument_config = None
        if filename:
            # 2A: Fetch instrument function by filename
            instrument_config = await fetch_instrument_config_by_filename(filename)
        elif instrument_function_id:
            # 2B: Fetch instrument function by ID
            stmt = select(InstrumentConfig).where(
                InstrumentConfig.instrument_function_id == instrument_function_id
            )

            # Step 3B: Execute query
            results = await session.execute(stmt)
            instrument_config = results.scalar_one_or_none()

        # Step 4: Check existence
        if not instrument_config:
            label = ""
            if filename:
                label = f"for filename {filename}"
            elif instrument_function_id:
                label = f"with ID {instrument_function_id}"
            raise NotFoundException(f"Instrument config {label} not found")

        # Step 5: Return details
        return {
            "message": "Instrument config retrieved successfully.",
            "data": instrument_config.to_dict(),
        }


@api_controller()
async def get_lender(params: LenderQueryParams) -> dict:
    """The file a TOF file not yet stored may take its instrument function
    from (``lender.find_lender``), for the converter.

    :param params: The file's instrument, polarity, start and length.
    :return: The lender's file, the time between the two files' centres and
        its instrument function under ``data``; ``data`` None where there is
        none.
    """
    lender = await find_lender(
        params.instrument, params.polarity, params.datetime_utc, params.length
    )
    return {
        "message": "No lender found." if lender is None else "Lender found.",
        "data": None if lender is None else lender.to_dict(),
    }


@api_controller()
async def create_instrument_config(
    instrument_config: CreateInstrumentConfigBody,
) -> dict:
    """
    Creates a new instrument function with the provided details.

    NOTE: Always creates a new record with unique ID, even if instrument/method_file
    combination exists. Each sample file has its own instrument config.

    :param config: Data for creating the instrument function.
    :type config: InstrumentConfigCreateBody
    :return: A dictionary containing the created instrument function data.
    :rtype: dict
    """

    async with async_session() as session:
        new_instrument_config = InstrumentConfig(
            instrument_function_id=gen_id(32),
            **instrument_config.model_dump(),  # Unpack the Pydantic model's data
            instrument_id=await instrument_id_for(
                session, instrument_config.instrument
            ),
        )

        session.add(new_instrument_config)
        await session.commit()
        await session.refresh(new_instrument_config)

        return {
            "message": "Instrument config created successfully.",
            "data": new_instrument_config.to_dict(),
        }


@api_controller()
async def delete_instrument_config(instrument_function_id: str):
    """
    Deletes one instrument function by its unique identifier.

    Only the named row goes. Other configs that share its instrument and method
    file are left alone: every sample file has a config of its own, so sharing
    that pair does not make them the same config. A sample file that pointed at
    the deleted row loses the link (``ondelete="SET NULL"``).

    :param instrument_function_id: The unique identifier of the instrument function to delete.
    :type instrument_function_id: str
    :raises NotFoundException: If no instrument function is found with the provided ID.
    """
    async with async_session() as session:
        instrument_config = await session.get(InstrumentConfig, instrument_function_id)
        if not instrument_config:
            raise NotFoundException(
                f"Instrument config with ID '{instrument_function_id}' not found"
            )
        await session.delete(instrument_config)
        await session.commit()

    return {
        "message": "Instrument function deleted successfully.",
    }


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def fit_instrument_config(
    sample_file: SampleFile,
    fit_params: InstrumentConfigFitParams = InstrumentConfigFitParams(),
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """Fit instrument functions for the sample file.

    Steps:
    1. Fit instrument functions using the filename in the provided sample file and threshold.
    2. Convert the peak shape data from numpy arrays to lists for serialization.
    3. Extract resolution function coefficients based on the instrument type.
    4. Create an InstrumentConfigCreateBody object with the instrument type,
    datetime, peak shape, and resolution function.
    5. Return the instrument function data along with fitting statistics.

    :param sample_file: The sample file containing spectrum for fitting instrument functions.
    :type sample_file: SampleFile
    :param fit_params: Instrument function fitting parameters.
    :type fit_params: InstrumentConfigFitParams
    :param independent_transaction: Flag to indicate if the operation should be treated as an independent transaction.
    :type independent_transaction: bool, optional
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process identifier for progress tracking
    :type process_id: str | None, optional
    :param parent_id: Parent process identifier
    :type parent_id: str | None, optional
    :return: A dict containing the fitted instrument function data and statistics.
    :rtype: dict
    """
    instrument_type = get_instrument_type(sample_file.filename)
    dmz = 0.01 if instrument_type == "orbi" else 0.5

    (
        peakshape_numpy,
        resolution_function_partial,
        stats,
    ) = fit_instrument_functions(
        sample_file.filename, r_sq_thres=fit_params.threshold, dmz=dmz
    )

    # Convert peakshape to lists to be serialized
    peakshape = PeakShape(
        x=peakshape_numpy["x"].tolist(), y=peakshape_numpy["y"].tolist()
    )

    # Get resolution function coefficients
    partial_coefficients = resolution_function_partial.keywords
    if instrument_type == "tof":
        resolution_function = [partial_coefficients["a"], partial_coefficients["b"]]
    else:
        resolution_function = [partial_coefficients["a"]]

    instrument_function_data = InstrumentFunctionData(
        instrument=sample_file.instrument,
        datetime_utc=sample_file.datetime_utc,
        peakshape=peakshape,
        resolution_function=resolution_function,
    )

    instrument_functions = instrument_function_data.model_dump()
    instrument_functions["datetime_utc"] = instrument_functions[
        "datetime_utc"
    ].isoformat()

    return {
        "message": f"Instrument functions succesfully fitted for {sample_file.filename}",
        "data": {
            "instrument_functions": instrument_function_data,
            "statistics": stats,
        },
        "_notification_data": {
            "instrument_functions": instrument_functions,
            "statistics": stats,
        },
    }
