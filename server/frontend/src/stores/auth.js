import { computed, ref, watch, onMounted } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'

// How long a page that could not be told whose session it has waits to ask again
const IDENTIFY_RETRY_DELAY = 5_000

export const useAuth = defineStore('app.auth', () => {
  const user = ref(null)
  const requiresOwner = ref(null)

  // A user held behind the mandatory password change is authenticated but not
  // yet "in" the app. Derived from the user object rather than tracked
  // separately, so the template branch and the watch below read one source and
  // cannot disagree. /users/me stays reachable while it is set, and is the only
  // thing that clears it.
  const mustChangePassword = computed(() => !!user.value?.must_change_password)
  const passwordChangeReason = computed(() => user.value?.password_change_reason ?? null)

  // The deployment requires a second factor at this account's role and it has
  // none yet. Authenticated but not yet "in" the app, like the password gate,
  // and ordered after it: the server enforces the same order, so an account
  // owing both is shown the password screen first.
  const mustEnrollMfa = computed(
    () => !mustChangePassword.value && !!user.value?.mfa_enrollment_required
  )

  // One-shot latch for the "you need a new password" notice, so a burst of
  // store syncs all being refused at once yields one message rather than
  // twenty.
  const gateNoticeShown = ref(false)

  // Initial auth checks
  onMounted(async () => {
    await identifyAtLoad()
  })

  /**
   * Read the profile as the page opens, until the server can answer.
   *
   * It refuses every web session with a 503 while it cannot check one. An open
   * page just tries again with its next request, but one that has no answer yet
   * shows only "Identifying user..." and would stay there. So it asks again by
   * itself. Only the first refusal raises a notification.
   *
   * The page's socket connected during the same outage, so the server could not
   * sign it in either and it would hear no live updates. Once there is an
   * account it gets a new connection, which is signed in from the cookie.
   */
  const identifyAtLoad = async () => {
    let options = {}
    while (user.value === null) {
      try {
        await identify(options)
        if (options.errors && user.value) {
          await api.socket.renew()
          api.socket.resubscribe()
        }
      } catch (error) {
        if (error?.response?.status !== 503) throw error
        options = { errors: 'inline' }
        await new Promise((resolve) => setTimeout(resolve, IDENTIFY_RETRY_DELAY))
      }
    }
  }

  const identify = async ({ errors } = {}) => {
    user.value =
      (await api.http.get('/users/me', {
        type: 'identify_user',
        use: 'auth',
        errors,
        validateStatus: (status) => status < 500
      })) ?? false
    if (!user.value || !user.value.must_change_password) {
      gateNoticeShown.value = false
    }
  }

  // The profile re-read in flight for the gate, if any. A sweep refuses every
  // open store sync at once, and each rejection lands here - one re-read
  // serves them all.
  let gateIdentify = null

  /**
   * React to an API call refused because the account owes a password change.
   *
   * Re-reads the profile so the app swaps to the password screen, sharing one
   * in-flight read across a burst of rejections. A failed re-read is caught
   * and forgotten: the /users/me failure raises its own notification, and the
   * next refused call retries. Deliberately not cleared by identify() while
   * the flag is still set: a late rejection arriving after the re-read would
   * otherwise re-arm the notice.
   *
   * @returns {boolean} True only for the first rejection, so the caller
   * notifies once.
   */
  const requirePasswordChange = () => {
    const first = !gateNoticeShown.value
    gateNoticeShown.value = true
    if (!gateIdentify) {
      gateIdentify = identify()
        .catch(() => {})
        .finally(() => {
          gateIdentify = null
        })
    }
    return first
  }

  /**
   * React to an API call refused because the account owes an enrolment.
   *
   * Shares the in-flight profile re-read with the password gate: a sweep
   * refuses every open store sync at once, and one re-read serves them all.
   * No notice latch - unlike a password change, which can be imposed
   * mid-session, this state is visible from the moment the account signs in,
   * so a toast would only repeat the screen the user is already looking at.
   */
  const requireMfaEnrollment = () => {
    if (!gateIdentify) {
      gateIdentify = identify()
        .catch(() => {})
        .finally(() => {
          gateIdentify = null
        })
    }
  }

  // A sign-in that passed the password step and owes a verification code. The
  // server holds the half-finished attempt in its own short-lived cookie, so
  // nothing about it is tracked here beyond which screen to show.
  const mfaPending = ref(false)

  // The site's Turnstile site key, when it has the human check on the sign-in
  // form; null when it has not, and until the options are read.
  const turnstileSiteKey = ref(null)

  /**
   * Read what the sign-in form needs before anyone has signed in.
   *
   * A failed read leaves the form without the widget. On a site with
   * Turnstile on, the server then refuses the sign-in and says why, which is
   * better than a form that cannot be submitted at all.
   */
  const loadLoginOptions = async () => {
    const options = await api.http
      .get('/auth/login/options', { type: 'login_options', use: 'read', errors: 'inline' })
      .catch(() => null)
    turnstileSiteKey.value = options?.turnstile_site_key ?? null
  }

  /**
   * Sign in with a password.
   *
   * @param {object} credentials
   * @param {string} credentials.email
   * @param {string} credentials.password
   * @param {string} [credentials.turnstileToken] The Turnstile widget's token,
   * sent under the field name Cloudflare's widget gives its own input.
   */
  const login = async ({ email, password, turnstileToken }) => {
    const params = new URLSearchParams()
    params.append('grant_type', 'password')
    params.append('username', email)
    params.append('password', password)
    if (turnstileToken) {
      params.append('cf-turnstile-response', turnstileToken)
    }

    const result = await api.http.post('/auth/login', params, {
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      type: 'user_sign_in',
      use: 'auth'
    })
    if (result?.mfaRequired) {
      mfaPending.value = true
      return
    }
    mfaPending.value = false
    // The sign-in authenticated this tab's socket; its rooms were left at
    // the last sign-out.
    api.socket.resubscribe()
    await identify()
  }

  /**
   * Complete a sign-in by submitting a verification or recovery code.
   *
   * Errors are rendered by the caller, so they are re-thrown rather than
   * notified. A 401 means the half-finished attempt is gone (expired, or spent
   * by too many wrong codes), which is the one case that returns to the
   * credentials step - a wrong code is a 400 and leaves the user where they are.
   *
   * @param {string} code Verification code or recovery code.
   */
  const verifyMfa = async (code) => {
    try {
      await api.http.post(
        '/auth/mfa/verify',
        { code },
        { type: 'user_sign_in', use: 'auth', errors: 'inline' }
      )
    } catch (error) {
      if (error?.response?.status === 401) {
        mfaPending.value = false
      }
      throw error
    }
    mfaPending.value = false
    api.socket.resubscribe()
    await identify()
  }

  /** Abandon a half-finished sign-in and return to the credentials step. */
  const cancelMfa = () => {
    mfaPending.value = false
  }

  // Set while this tab signs out: the server tells its socket so as well, and
  // the tab is already doing what that event asks for.
  let signingOut = false

  const logout = async () => {
    signingOut = true
    try {
      await api.http.post(
        `/auth/logout`,
        {},
        {
          type: 'user_sign_out',
          use: 'auth'
        }
      )
      // A new connection, whose handshake carries no session cookie: the old
      // socket would otherwise stay signed in on the realtime channel.
      await api.socket.renew()
      await identify()
    } finally {
      signingOut = false
    }
  }

  // The handling of a sign-out another tab made, if one is in flight.
  let signedOutElsewhere = null

  /**
   * React to the server signing this tab's socket out.
   *
   * Another tab of the browser signed out, which ended this tab's session
   * too. Nothing else tells this tab: once any tab signs in again the cookie
   * works for all of them, so its requests never fail and its socket would
   * stay without a session, hearing no live updates. So it does what a
   * sign-out does here: a new connection, then the profile. That shows the
   * sign-in screen, or, when the browser has signed in again meanwhile, finds
   * the account with the new connection signed in from the cookie, which
   * asks for its rooms again.
   *
   * @returns {Promise<void>}
   */
  const onSignedOut = () => {
    if (signingOut) return Promise.resolve()
    if (!signedOutElsewhere) {
      signedOutElsewhere = (async () => {
        await api.socket.renew()
        await identify()
        if (user.value) api.socket.resubscribe()
      })()
        .catch(() => {})
        .finally(() => {
          signedOutElsewhere = null
        })
    }
    return signedOutElsewhere
  }

  // --- First owner management ---
  const checkFirstOwner = async () => {
    const response = await api.http.get('/users/first-owner/status', {
      type: 'first_owner_status',
      use: 'auth'
    })
    requiresOwner.value = response?.status === 'available'
  }

  const signupFirstOwner = async ({ email, username, password, serverSecret }) => {
    await api.http.post(
      '/users/first-owner',
      { email, username, password, server_secret: serverSecret },
      {
        type: 'first_owner_sign_up',
        use: 'create'
      }
    )
    await checkFirstOwner()
  }
  // --- Login callback system (pub-sub pattern) ---
  // Stores register callbacks via auth.onLogin(() => sync())
  // When user actually logs in, all registered callbacks fire
  const handlers = ref([])

  function onLogin(callback) {
    handlers.value.push({ callback })
  }

  // The ID of a user who may actually use the app. A user held behind either
  // gate - the mandatory password change or the enrolment requirement - is
  // authenticated but gated, so their stores must not load behind that screen,
  // and must load exactly once when it clears.
  const sessionId = (candidate) =>
    candidate &&
    typeof candidate === 'object' &&
    !candidate.must_change_password &&
    !candidate.mfa_enrollment_required
      ? candidate.id
      : null

  // Watch user changes for side effects
  watch(
    () => user.value,
    async (newUser, oldUser) => {
      // Compare by ID, not object references (prevents false positives on profile updates)
      const oldId = oldUser && typeof oldUser === 'object' ? oldUser.id : null
      const newId = newUser && typeof newUser === 'object' ? newUser.id : null
      // Fire login callbacks ONLY when the user becomes able to use the app:
      // either a plain sign-in, or a gated user completing their password change.
      if (sessionId(newUser) && !sessionId(oldUser)) {
        handlers.value.forEach(({ callback }) => callback())
        // A tab held mid-session had its socket taken out of its rooms, and
        // the app asks for a room only where the focus changes.
        if (oldId === newId) api.socket.resubscribe()
      }

      // Socket subscriptions to user room - if user ID changed. Keyed on the
      // raw ID, not sessionId: a gated tab must stay in its own room, since
      // that is how it hears about the change that lets it back in.
      if (oldId !== newId) {
        if (oldId) {
          api.socket.removeSubscription(`user-${oldId}`)
        }
        if (newId) {
          api.socket.addSubscription(`user-${newId}`)
        }
      }

      // Check first owner status only when no authenticated user found
      if (newUser === false && requiresOwner.value === null) {
        await checkFirstOwner()
      }
    }
  )

  // Listen for profile updates via socket and refresh user data
  api.socket.on('user_me_updated', () => identify())
  // The server signed this tab's socket out, with the session another tab
  // ended.
  api.socket.on('signed_out', onSignedOut)

  return {
    user,
    requiresOwner,
    mustChangePassword,
    passwordChangeReason,
    mustEnrollMfa,
    identify,
    requirePasswordChange,
    requireMfaEnrollment,
    login,
    turnstileSiteKey,
    loadLoginOptions,
    mfaPending,
    verifyMfa,
    cancelMfa,
    logout,
    checkFirstOwner,
    signupFirstOwner,
    onLogin
  }
})
