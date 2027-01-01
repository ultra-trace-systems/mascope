- **Acquisition metadata on the raw file.** The value of a registry field, such
  as a site or an environment, can be stored on a raw file, and every sample of
  the file reads it in every batch, copies included; a correction reaches them
  all at once, and re-processing keeps it. A value on one part of a file
  overrides the file's, and a cleared value stops what would be inherited.
  Editors of the file's instrument workspace write it; a batch editor without
  that role reads it. `/api/metadata/acquisition` reads and writes the values,
  one file or many, and each sample of the samples listing (`GET /api/samples`)
  carries its effective `acquisition_metadata`.
