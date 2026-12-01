- **Edit sample is no longer offered on an ingested sample.** Saving the edit
  failed, with a validation message meant for a developer, unless the sample's
  type was changed too. The entry is now disabled and says why. To change the
  type of an ingested sample, use the API and set `sample_item_type` to a user
  type. As before, only an owner can do this while the sample is locked. A
  request that carries the type `ACQUISITION` is refused as before, and the
  refusal now says what to do.
