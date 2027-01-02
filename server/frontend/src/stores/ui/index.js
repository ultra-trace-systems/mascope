import { useChart } from './chart'
import { useDarkmode } from './darkmode'
import { useDensity } from './density'
import { useSplit } from './split'
import { useSidebar } from './sidebar'
import { useDestination } from './destination'
import { useScope } from './scope'
import { useRecent } from './recent'
import { useTab } from './tab'
import { useHelp } from './help'
import { useNotification } from './notification'
import { useInbox } from './inbox'
import { useSampleStrip } from './sampleStrip'
import { useAssignmentStages } from './assignmentStages'
import { useSpectrumView } from './spectrumView'

export const useUi = () => ({
  chart: useChart(),
  darkmode: useDarkmode(),
  density: useDensity(),
  split: useSplit(),
  sidebar: useSidebar(),
  destination: useDestination(),
  scope: useScope(),
  recent: useRecent(),
  tab: useTab(),
  help: useHelp(),
  notification: useNotification(),
  inbox: useInbox(),
  sampleStrip: useSampleStrip(),
  assignmentStages: useAssignmentStages(),
  spectrumView: useSpectrumView()
})
