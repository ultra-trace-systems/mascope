// TARGETS lists compounds of interest: a match is a finding. SCREENING lists
// compounds that should not be present: a match is an alarm (the server's
// APP_ALARMING_COLLECTION_TYPES, which flags such matches `alarming`).
export const collectionTypes = ['TARGETS', 'SCREENING', 'DIAGNOSTICS', 'CALIBRANTS']

export const alarmCollectionTypes = ['SCREENING']

export const isAlarmCollectionType = (type) => alarmCollectionTypes.includes(type)

export const collectionTypeIcons = {
  TARGETS: 'pi ph ph-target',
  SCREENING: 'pi ph ph-siren',
  DIAGNOSTICS: 'pi ph ph-stethoscope',
  CALIBRANTS: 'pi ph ph-scales'
}

export const batchTypes = ['ACQUISITION', 'ANALYSIS']
export const DEFAULT_SAMPLE_BATCH_TYPE = 'ANALYSIS' // TODO should read from api configs DEFAULT_SAMPLE_BATCH_TYPE?
export const ACQUISITION_POLARITY = ['+', '-']
export const ANALYSIS_POLARITY = '+-'

// Collection type constraints for sample batch types
export const collectionBatchTypes = {
  TARGETS: ['ANALYSIS', 'ACQUISITION'],
  SCREENING: ['ANALYSIS', 'ACQUISITION'],
  DIAGNOSTICS: ['ACQUISITION', 'ANALYSIS'],
  CALIBRANTS: ['ANALYSIS']
}

export const batchCollectionTypes = {
  ANALYSIS: ['TARGETS', 'SCREENING', 'DIAGNOSTICS', 'CALIBRANTS'],
  ACQUISITION: ['DIAGNOSTICS', 'TARGETS', 'SCREENING']
}

export const getAllowedDatasetTypes = (collectionType) => {
  return collectionBatchTypes[collectionType] || []
}

export const getAllowedBatchTypes = (collectionType) => {
  return collectionBatchTypes[collectionType] || []
}

export const getAllowedCollectionTypes = (batchType) => {
  return batchCollectionTypes[batchType] || []
}

// Sample types by filter ID requirement
export const sampleTypesFilterIdRequired = ['FILTER_REGENERATION', 'FILTER_BACKGROUND']
export const sampleTypesFilterIdOptional = ['ACQUISITION', 'BLANK', 'SAMPLE', 'UNKNOWN']
export const sampleTypesFilterIdNotAllowed = ['INSTRUMENT_BACKGROUND', 'ONLINE']

// The type of an ingested sample, which only the system sets. The server
// refuses an update that carries it.
export const INGESTED_SAMPLE_TYPE = 'ACQUISITION'

// Combined sample types for validation
export const sampleTypes = [
  ...sampleTypesFilterIdRequired,
  ...sampleTypesFilterIdOptional,
  ...sampleTypesFilterIdNotAllowed
]
