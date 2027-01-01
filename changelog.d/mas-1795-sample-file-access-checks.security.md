- **A sample is made only from a raw file you may read.** Creating a
  sample, processing one and importing samples into a batch now check every
  file they name: you need at least guest in the file's instrument
  workspace, or a sample of the file in a workspace you belong to. Before,
  only the batch was checked, so an editor could make a sample of any file
  whose id they had and read its peaks, spectra and raw data. The route the
  file converter asks for the file a TOF file borrows its peak shape from
  now needs a role in that instrument's workspace too, so it no longer
  hands out other instruments' file ids and names.
