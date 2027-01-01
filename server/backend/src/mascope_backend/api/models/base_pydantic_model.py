from pydantic import BaseModel, Field, field_validator, model_validator


class QueryParamsModel(BaseModel):
    """
    Custom base model for query parameter models.

    Reads a space in a polarity field as the plus sign a client left
    unencoded (``decode_plus_sign``).
    """

    @field_validator(
        "polarity",
        "ionization_mechanism_polarity",
        check_fields=False,  # allows the validator to work across models without requiring these fields
        mode="before",
    )
    @classmethod
    def decode_plus_sign(cls, value):
        """
        Read every space in a polarity field as a ``+``, alone or in a list.

        A ``+`` written bare into a query string (``?polarity=+``, as curl or
        a hand-built URL sends it) arrives as a space, since a query string
        reads ``+`` as one. Both shipped clients encode it as ``%2B``, but
        this tolerance stays on purpose: a polarity is made of the symbols
        ``+`` and ``-`` alone, so a space in one can only be a plus that was
        not encoded, and reading it so costs a correct client nothing.

        ``filename``, ``method_file`` and ``ionization_mechanism`` were once
        rewritten the same way and no longer are: a space can be meant in
        them, and the rewrite turned a correct client's space into a ``+``.
        A caller sends a plus in those fields as ``%2B``. See
        [#1076](https://github.com/ultra-trace-systems/mascope/issues/1076).
        """
        if isinstance(value, str) and value:
            return value.replace(" ", "+")
        elif isinstance(value, list):
            return [
                item.replace(" ", "+") if isinstance(item, str) and item else item
                for item in value
            ]
        return value


class PagedQueryParamsModel(QueryParamsModel):
    """
    Base model for the query parameters of a list a caller may page.

    Bounds ``page`` and ``limit`` so that a negative one, or a limit of 0, is
    refused with 422. Unbounded they reach the query as ``OFFSET`` and
    ``LIMIT``, and Postgres refuses a negative one, which answered 500.
    """

    page: int | None = Field(
        None,
        ge=0,
        description="The page, counted from 0. Leave out for no pagination.",
    )
    limit: int | None = Field(
        None,
        ge=1,
        description="The number of results per page. Leave out for no pagination.",
    )


class RequestBodyModel(BaseModel):
    """
    Base model for request body models.
    Can be combined with CommonValidators when validation is needed.
    """

    pass


class CommonValidators:
    """
    Mixin class with common validators.
    """

    @field_validator("polarity", mode="after", check_fields=False)
    @classmethod
    def validate_polarity(cls, polarity: str | None) -> str | None:
        """
        Validates that polarity is either '+' or '-'.
        This should run after URL decoding for query parameters.
        check_fields=False tells Pydantic that it's OK if the model doesn't have a polarity field

        :param polarity: The polarity value to validate
        :raises ValueError: If polarity is not '+' or '-'
        :return: The validated polarity value
        """
        if polarity is not None and polarity not in ["+", "-"]:
            raise ValueError("Polarity must be '+' or '-'")
        return polarity

    @model_validator(mode="after")
    def validate_time_range(self):
        """
        Validates that t_max is greater than t_min when both are provided.
        Safely handles models that don't have these fields.

        :param values: The model instance with all field values
        :raises ValueError: If t_max is not greater than t_min
        :return: The validated model instance
        """
        # Safely get time values using getattr with None defaults
        t_min = getattr(self, "t_min", None)
        t_max = getattr(self, "t_max", None)

        # Only validate if both fields exist and both have values
        if t_min is not None and t_max is not None:
            if t_max <= t_min:
                raise ValueError(
                    "Maximum time limit must be greater than minimum time limit"
                )

        return self

    # Future common validators can be added here
