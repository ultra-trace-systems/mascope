- **Error reports no longer carry what the config loader was reading.** An
  error raised while Mascope loads its settings could send an agent's access
  token to GlitchTip, since the loader holds each setting under the plain
  name `value`. The loader's stack frames are now sent without their
  variables, as those of the sign-in code are (#4046).
