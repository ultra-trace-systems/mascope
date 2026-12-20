from fastapi import HTTPException, status
from sqlalchemy import (
    delete,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.exceptions.api_exceptions import NotFoundException
from mascope_backend.api.lib.sorting import count_rows, order_by_clauses
from mascope_backend.api.models.attribute_templates.attribute_template_pydantic_model import (
    AttributeTemplateCreateBody,
    AttributeTemplateSortColumn,
    AttributeTemplateUpdateBody,
)
from mascope_backend.api.new.metadata.service import (
    resolve_template_fields,
    template_field_keys,
)
from mascope_backend.db import AttributeTemplate, AttributeTemplateField, async_session
from mascope_backend.db.id import gen_id
from mascope_backend.socket.records.service import emit_record_reload


async def _records(session: AsyncSession, templates) -> list[dict]:
    """The templates as the API returns them, each with the keys of the
    registry fields it selects, in order, under ``fields``."""
    keys = await template_field_keys(
        session, [t.attribute_template_id for t in templates]
    )
    return [
        {**t.to_dict(), "fields": keys.get(t.attribute_template_id, [])}
        for t in templates
    ]


async def _select_fields(
    session: AsyncSession, template_id: str, keys: list[str]
) -> None:
    """Make the registry fields the template selects these, in this order.

    :raises HTTPException: 422 for an unknown key, or a retired field the
        template did not already select (``resolve_template_fields``).
    """
    kept = set(
        (
            await session.execute(
                select(AttributeTemplateField.metadata_field_id).where(
                    AttributeTemplateField.attribute_template_id == template_id
                )
            )
        ).scalars()
    )
    fields = await resolve_template_fields(session, keys, kept)
    await session.execute(
        delete(AttributeTemplateField).where(
            AttributeTemplateField.attribute_template_id == template_id
        )
    )
    session.add_all(
        AttributeTemplateField(
            attribute_template_id=template_id,
            metadata_field_id=field.metadata_field_id,
            position=position,
        )
        for position, field in enumerate(fields)
    )


@api_controller()
async def get_attribute_templates(
    sort: str = "name",
    order: str = "asc",
    page: int | None = None,
    limit: int | None = None,
):
    """
    Retrieves a paginated list of attribute templates, optionally sorted.

    Steps:
    1. Construct the query.
    2. Calculate total count for pagination.
    3. Sort, and fetch the paginated results.
    4. Return the results and total count.

    :param sort: Column name to sort the results by.
    :type sort: str
    :param order: Order of sorting ('asc' or 'desc').
    :type order: str
    :param page: Page number for pagination, defaults to None (no pagination).
    :type page: int | None
    :param limit: Number of results per page, defaults to None (no pagination).
    :type limit: int | None
    :raises ApiException: For handling any exceptions that occur during the process.
    :return: Dictionary containing total count and paginated attribute templates.
    :rtype: dict
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )
    async with async_session() as session:
        # Step 1: Construct query
        stmt = select(AttributeTemplate)
        # Step 2: Count before ordering: a count needs no order, and counting an
        # ordered statement sorts every row it keeps.
        total = await count_rows(session, stmt)

        # A paged request is ordered even with no sort, by the row's key, so
        # its pages neither repeat nor skip a row (order_by_clauses says why).
        paged = page is not None and limit is not None
        if sort or paged:
            stmt = stmt.order_by(
                *order_by_clauses(
                    AttributeTemplate, sort, order, AttributeTemplateSortColumn
                )
            )
        # Step 3: Fetch paginated results
        if paged:
            stmt = stmt.offset(page * limit).limit(limit)
        result = await session.execute(stmt)
        attribute_templates = result.scalars().all()
        records = await _records(session, attribute_templates)

    # Step 4: Return results
    return {
        "message": "Attribute templates retrieved successfully.",
        "results": total,
        "data": records,
    }


@api_controller()
async def get_attribute_template(attribute_template_id: str):
    """
    Retrieves a single attribute template by its ID.

    Steps:
    1. Execute a query to fetch the attribute template with the specified ID.
    2. Check if the attribute template exists. If not, raise a NotFoundException.
    3. Return the attribute template's details as a dictionary.

    :param attribute_template_id: ID of the attribute template to retrieve.
    :type attribute_template_id: str
    :raises NotFoundException: If the attribute template is not found.
    :raises ApiException: For handling any other exceptions that occur.
    :return: The attribute template data.
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Fetch attribute template by ID
        template = await session.get(AttributeTemplate, attribute_template_id)
        # Step 2: If attribute template not found, raise exception
        if not template:
            raise NotFoundException(
                f"AttributeTemplate with ID '{attribute_template_id}' not found"
            )
        (record,) = await _records(session, [template])
    # Step 3: Return attribute template details
    return {
        "message": f"Attribute template '{template.name}' retrieved successfully.",
        "data": record,
    }


@api_controller()
async def create_attribute_template(template_data: AttributeTemplateCreateBody):
    """
    Creates a new attribute template with the given data.

    Steps:
    1. Convert template fields to a dictionary.
    2. Construct a new AttributeTemplate object and add it to the session.
    3. Commit the transaction and refresh the instance.
    4. Emit an 'template_reload' event.
    5. Return the created attribute template data.

    :param template_data: Data for creating the attribute template.
    :type template_data: AttributeTemplateCreateBody
    :raises ApiException: For handling any exceptions that occur.
    :return: The created attribute template data.
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Convert each TemplateField object in the template list to a dictionary
        template_dicts = [field.model_dump() for field in template_data.template]

        # Step 2: Construct new template
        new_template = AttributeTemplate(
            attribute_template_id=gen_id(16),
            name=template_data.name,
            type=template_data.type,
            template=template_dicts,
        )
        session.add(new_template)
        await session.flush()
        if template_data.fields:
            await _select_fields(
                session, new_template.attribute_template_id, template_data.fields
            )

        # Step 3: Commit and refresh
        await session.commit()
        await session.refresh(new_template)
        (record,) = await _records(session, [new_template])

    # Step 4: Emit the event to inform the clients about the new template
    await emit_record_reload(record_type="template")

    # Step 5: Return created template
    return {
        "message": f"Attribute template '{new_template.name}' created successfully.",
        "data": record,
    }


@api_controller()
async def update_attribute_template(
    attribute_template_id: str, template_data: AttributeTemplateUpdateBody
):
    """
    Updates an existing attribute template with new data.

    Steps:
    1. Fetch the existing attribute template from the database using the provided ID.
    2. Update the template's properties with the new data.
    3. Commit the changes to the database.
    4. Emit an "template_reload" event to notify clients about the updated template.
    5. Return the updated template as a dictionary.

    :param attribute_template_id: The ID of the attribute template to update.
    :type attribute_template_id: str
    :param template_data: New data for updating the attribute template.
    :type template_data: AttributeTemplateUpdateBody
    :raises NotFoundException: Raised if the attribute template with the given ID is not found.
    :raises process_exception: Handles any exceptions that occur during the update process.
    :return: The updated attribute template as a dictionary.
    :rtype: dict
    """
    async with async_session() as session:
        # Step 1: Fetch the existing attribute template from the database using the provided ID.
        template = await session.get(AttributeTemplate, attribute_template_id)
        if not template:
            raise NotFoundException(
                f"AttributeTemplate with ID '{attribute_template_id}' not found"
            )

        # Step 2: Update the template's properties with the new data. The
        # registry fields it selects are rows of their own, replaced only when
        # the body names them.
        changes = template_data.model_dump(exclude_unset=True)
        fields = changes.pop("fields", None)
        for key, value in changes.items():
            setattr(template, key, value)
        if fields is not None:
            await _select_fields(session, attribute_template_id, fields)
        await session.flush()
        (record,) = await _records(session, [template])
        if not template.template and not record["fields"]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Template is empty: it needs a label or a metadata field.",
            )

        # Step 3: Commit the changes to the database.
        await session.commit()

    # Step 4: Emit an "template_reload" event to notify clients about the updated template.
    await emit_record_reload(record_type="template")

    # Step 5: Return the updated template as a dictionary.
    return {
        "message": f"Attribute template '{template.name}' updated successfully.",
        "data": record,
    }


@api_controller()
async def delete_attribute_template(attribute_template_id: str):
    """
    Deletes an attribute template by its ID.

    Steps:
    1. Fetch the attribute template from the database using the provided ID.
    2. Delete the fetched template from the session and commit the changes to the database.
    3. Emit an "template_reload" event to notify clients about the deletion.

    :param attribute_template_id: The ID of the attribute template to delete.
    :type attribute_template_id: str
    :raises NotFoundException: Raised if the attribute template with the given ID is not found.
    :raises process_exception: Handles any exceptions that occur during the deletion process.
    """
    async with async_session() as session:
        # Step 1: Fetch the attribute template from the database using the provided ID.
        template = await session.get(AttributeTemplate, attribute_template_id)
        if not template:
            raise NotFoundException(
                f"AttributeTemplate with ID '{attribute_template_id}' not found"
            )

        # Step 2: Delete the fetched template from the session and commit the changes to the database.
        await session.delete(template)
        await session.commit()

    # Step 3: Emit an "template_reload" event to notify clients about the deletion.
    await emit_record_reload(record_type="template")

    return {
        "message": f"Attribute template '{template.name}' deleted successfully.",
    }
