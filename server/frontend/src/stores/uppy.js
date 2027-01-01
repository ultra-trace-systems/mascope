import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'

import Uppy from '@uppy/core'
import Tus from '@uppy/tus'

import { useAuth } from './auth'
import { useInstrument } from './data/modules/instrument'
import { useIonizationMode } from './data/modules/ionization'
import { useWorkspace } from './data/modules/workspace'
import { TOKENLESS_UPLOADS, useServer } from './server'
import { useUi } from './ui'

import { api } from '@/api'
import { browserTimezone } from '@/lib/browserTimezone'
import { maxUploadBytes } from '@/lib/features'
import { hasIonizationToken } from '@/lib/ionizationModes'
import { instrumentUploadBlockedReason, uploadBlockedReason } from '@/lib/permissions'
import { runtime } from '@/lib/runtime.js'
import { genId, isValidInstrumentName } from '@/lib/utils'

// TODO_configuration Default sample file upload params
const FILE_UPLOAD_EXTENSIONS = ['.h5', '.raw']

function validateFile(file) {
  const validInstrument = validateInstrument(file)
  const validIonization = validateIonization(file)
  // The upload dialog says which role is missing. The server refuses the
  // upload in any case.
  const allowed = !blockedReasonFor(file.meta?.instrument || file.name.split('_')[0])
  return validInstrument && validIonization && allowed
}

// The caller's workspaces, or null while they are not known: an empty list
// that did load says the account belongs to none.
function knownWorkspaces() {
  const { list, pending, error } = useWorkspace()
  return !list.length && (pending || error) ? null : list
}

/**
 * Why the account may not upload files of an instrument, or null.
 *
 * @param {string} instrument - the instrument's name
 * @returns {string|null}
 */
function blockedReasonFor(instrument) {
  return instrumentUploadBlockedReason(
    knownWorkspaces(),
    useAuth().user,
    instrument,
    useInstrument().list
  )
}

function validateInstrument(file) {
  // A file the upload dialog assigned to an instrument reports it with the
  // upload, and the server files a reported instrument under any valid name.
  // Such a file's name is not asked to name the instrument, or its class.
  if (file.meta?.instrument) return isValidInstrumentName(file.meta.instrument)
  // parse filename. The prefix names the instrument, and the instrument's
  // class is the one recorded for its files - a name need not say it, so a
  // name the server does not know is what makes a file invalid here.
  const prefix = file.name.split('_')[0]
  const prefixType = useInstrument().typeOf(prefix)
  const ext = file.name.split('.').slice(-1)[0].toLowerCase()
  // check filename validity
  if (ext === 'h5' && prefixType !== 'tof') {
    return false
  } else if (ext === 'raw' && prefixType !== 'orbi') {
    return false
  } else {
    return true
  }
}

function validateIonization(file) {
  return (
    hasIonizationToken(file.name, useIonizationMode().list) || useServer().can(TOKENLESS_UPLOADS)
  )
}

export const useUppy = defineStore('app.uppy', () => {
  const ui = useUi()

  const invalidFiles = ref([])

  // Why the account may upload nothing at all, or null.
  const blockedReason = computed(() => uploadBlockedReason(knownWorkspaces(), useAuth().user))

  const uppy = new Uppy({
    restrictions: {
      allowedFileTypes: FILE_UPLOAD_EXTENSIONS,
      // The server's own per-upload cap, not a separate browser limit: a
      // smaller one here refused files the backend would have accepted.
      maxFileSize: maxUploadBytes,
      maxNumberOfFiles: 1000
    },
    // The zone the acquisition times of these files are read in, as a File
    // Agent sends its machine's: set on each file as its upload starts, not
    // in the global meta at app start, since a tab stays open for days and
    // the machine's zone can change under it - and a zone the browser stops
    // naming must stop being sent, which a global meta never clears. The
    // server ranks it below an agent's zone and above its own guess, and
    // records it as the browser's, since the browser is wherever the person
    // uploading sits. Nothing is sent when the browser names no geographic
    // zone, and the server then falls back as before.
    onBeforeUpload: (files) => {
      const zone = browserTimezone()
      return Object.fromEntries(
        Object.entries(files).map(([id, file]) => {
          const { browser_timezone: _stale, ...meta } = file.meta
          return [id, { ...file, meta: zone ? { ...meta, browser_timezone: zone } : meta }]
        })
      )
    },
    onBeforeFileAdded: (currentFile) => {
      let isValid = validateFile(currentFile)
      if (!isValid) {
        invalidFiles.value = [...invalidFiles.value, currentFile]
        return false
      }
    }
  }).use(Tus, {
    endpoint: `${runtime.api_path}/api/sample/files/upload/tus`,
    // settings
    retryDelays: [0, 3000, 5000, 10000, 20000],
    // 20 MiB per request: large enough that per-request overhead is minor
    // on multi-GB files, small enough to stay reliable through proxies
    // (well under Cloudflare's 100 MB body cap, and unlike the File
    // Agent's SDK client, tus-js-client cannot shrink a failing chunk).
    // Do not raise while any server may still run tuspyserver < 4.2.0,
    // which aborts request bodies over ~25 MB behind Cloudflare - that
    // bug is why this used to be 5 MiB.
    chunkSize: 20 * 1024 * 1024,
    // Every meta field a file carries goes to the server, which reads
    // `instrument` and `browser_timezone` off the upload's metadata. The
    // default, written out because the alternative looks safer and is not:
    // a list of names sends each name whether the file carries it or not,
    // an absent one as the string "undefined".
    allowedMetaFields: true,
    withCredentials: true,
    removeFingerprintOnSuccess: true,
    limit: 1, // Upload files sequentially, one by one
    onShouldRetry: (err, retryAttempt, options, next) => {
      console.log('[uppy] Upload error:', err)
      const status = err?.originalResponse?.getStatus()
      if (status === undefined || status === 0 || (status >= 500 && status < 600)) {
        // Proceed to retry unless the error is client-side
        return true
      }
      return next(err)
    },
    onBeforeRequest: (req) => {
      req.setHeader('X-SID', api.socket.id)
    }
  })
  // One note for a drop, about the files Uppy admitted - after its own checks
  // for duplicates, types and sizes - and only once the modes are known.
  uppy.on('files-added', (files) => {
    const modes = useIonizationMode()
    if (modes.pending) return
    const untokened = files.filter((file) => !hasIonizationToken(file.name, modes.list))
    if (!untokened.length) return
    ui.notification.push({
      type: 'sample_file_upload',
      status: 'info',
      message:
        untokened.length === 1
          ? `${untokened[0].name} carries no ionization mode token: check Raw ` +
            'files after processing, where it may need its chemistry chosen.'
          : `${untokened.length} files carry no ionization mode token: check Raw ` +
            'files after processing, where they may need their chemistry chosen.'
    })
  })

  // Uppy's own state is not reactive, so its files are mirrored here as it
  // replaces them.
  const files = shallowRef({})
  uppy.on('state-update', (_previous, next) => {
    files.value = next.files
  })
  // Whether a file is on its way to the server, or waits in a started upload
  // for its turn. A paused one counts. One that failed does not.
  const uploading = computed(() =>
    Object.values(files.value).some(
      ({ progress, error }) => progress.uploadStarted && !progress.uploadComplete && !error
    )
  )

  // Register event handlers to track upload progress
  let process_id

  uppy.on('upload', () => {
    process_id = genId(8)
  })
  uppy.on('progress', (progress) => {
    if (progress === 100) return
    ui.notification.push({
      type: 'sample_file_upload',
      process_id,
      status: 'pending',
      message: `Uploaded ${progress}% of sample files`,
      progress
    })
  })

  uppy.on('complete', (result) => {
    // Handle successful uploads
    if (result.successful.length > 0) {
      const message =
        result.successful.length === 1
          ? `Uploaded ${result.successful[0].name} successfully!`
          : `Uploaded ${result.successful.length} sample files successfully!`

      ui.notification.push({
        type: 'sample_file_upload',
        process_id,
        status: 'success',
        message,
        progress: 100
      })
    }

    // Handle failed uploads
    if (result.failed.length > 0) {
      const auth = useAuth()
      result.failed.forEach((file) => {
        // Extract the api error payload from the TUS error string
        const payload = (() => {
          try {
            const jsonStr = file.error?.split('response text: ')[1]?.split(', request id:')[0]
            return jsonStr ? JSON.parse(jsonStr) : null
          } catch {
            return null
          }
        })()

        // The password gate's 403 arrives here, not through the axios
        // interceptor that normally recognises it - tus speaks its own XHR.
        // Swap the app to the password screen and explain once, instead of
        // reporting a broken upload with the gate's prose as the reason.
        if (payload?.detail?.code === 'password_change_required') {
          if (auth.requirePasswordChange()) {
            ui.notification.push({
              type: 'sample_file_upload',
              process_id,
              status: 'warning',
              message: 'Your account needs a new password before you can continue.'
            })
          }
          console.error(`Upload refused for ${file.name}: password change required`)
          return
        }

        ui.notification.push({
          type: 'sample_file_upload',
          process_id,
          status: 'error',
          message: `${file.name}: ${payload?.error || 'Upload failed'}`
        })

        console.error(`Upload failed for ${file.name}:`, file.error)
      })
    }
  })
  // End event handlers

  function get() {
    // Return the Uppy instance. This is to not wrap it in a reactive ref
    return uppy
  }

  function clearInvalid() {
    invalidFiles.value = []
  }

  /**
   * Add the files the upload dialog hands back, in one call, so the note on
   * names without a token speaks for them once, as it does for a drop. Uppy
   * reports the files it refuses itself.
   *
   * @param {object[]} files - the files, as Uppy's `addFiles` takes them
   */
  function addFromDialog(files) {
    try {
      uppy.addFiles(files)
    } catch {
      // An error other than a refusal adds none of them, and Uppy said so.
    }
  }

  return {
    get,
    clearInvalid,
    addFromDialog,
    invalidFiles,
    uploading,
    blockedReason,
    blockedReasonFor
  }
})
