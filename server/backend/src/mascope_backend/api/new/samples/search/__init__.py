"""
The finder: one query over the acquisition record of every instrument a
person can read (``docs/dev/sample_filters_and_metadata.md``, sections 4.1,
4.2 and 5).

- ``filter_schema``: the sample filter, the JSON object the finder, the SDK
  and a batch's recipe share.
- ``service``: which samples a filter selects for a user, a page of them, and
  the facet counts beside it.
- ``routes``: ``POST /api/samples/search`` and ``POST /api/samples/facets``.
"""
