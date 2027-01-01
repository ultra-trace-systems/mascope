import { useAcquisition } from './modules/acquisition'
import { useBatch } from './modules/batch'
import {
  useBatchPeakLedger,
  useBatchPeakRun,
  useBatchPeakSampleStatus,
  useBatchPeakVerification,
  useBatchPeakWindow
} from './modules/batchPeak'
import { useEnvironment } from './modules/environment'
import { useFinder } from './modules/finder'
import { useInstrument } from './modules/instrument'
import { useIonizationMechanism, useIonizationMode } from './modules/ionization'
import { useMetadataField } from './modules/metadataField'
import {
  useMatchCollection,
  useMatchIon,
  useMatchParams,
  useMatchVisualized
} from './modules/match'
import { usePeak } from './modules/peak'
import {
  usePeakAssignment,
  usePeakAssignmentAnchorContext,
  usePeakAssignmentQueue,
  usePeakAssignmentRun,
  usePeakAssignmentVerification
} from './modules/peakAssignment'
import { useReference } from './modules/reference'
import { useSample } from './modules/sample'
import { useTargetCollection, useTargetCompound } from './modules/target'
import { useTemplate } from './modules/template'
import { useUser } from './modules/user'
import { useDataset } from './modules/dataset'
import { useWorkspace } from './modules/workspace'

export const useData = () => ({
  workspace: useWorkspace(),
  dataset: useDataset(),
  ionization: {
    mechanism: useIonizationMechanism(),
    mode: useIonizationMode()
  },
  instrument: useInstrument(),
  template: useTemplate(),
  metadataField: useMetadataField(),
  environment: useEnvironment(),
  batch: useBatch(),
  batchPeak: useBatchPeakLedger(),
  batchPeakVerification: useBatchPeakVerification(),
  batchPeakRun: useBatchPeakRun(),
  batchPeakSampleStatus: useBatchPeakSampleStatus(),
  batchPeakWindow: useBatchPeakWindow(),
  sample: useSample(),
  peak: usePeak(),
  peakAssignment: {
    run: usePeakAssignmentRun(),
    peak: usePeakAssignment(),
    verification: usePeakAssignmentVerification(),
    anchorContext: usePeakAssignmentAnchorContext(),
    queue: usePeakAssignmentQueue()
  },
  target: {
    collection: useTargetCollection(),
    compound: useTargetCompound()
  },
  user: useUser(),
  reference: useReference(),
  match: {
    params: useMatchParams(),
    collection: useMatchCollection(),
    ion: useMatchIon(),
    visualized: useMatchVisualized()
  },
  acquisition: useAcquisition(),
  finder: useFinder()
})
