import { describe, it, expect } from 'vitest'

import { calibrationStatus } from '@/lib/calibrationStatus'

describe('calibrationStatus', () => {
  it('shows an explicit not-calibrated badge when calibration was never attempted', () => {
    for (const value of [null, undefined]) {
      const status = calibrationStatus(value)
      expect(status.state).toBe('none')
      expect(status.clickable).toBe(false)
      // Fixed product copy, pinned exactly.
      expect(status.tooltip).toBe(
        'No calibration collection defined for the ionization mode, ' +
          'or no matching peaks found.'
      )
    }
  })

  it('flags a failed calibration with attempts and error in the tooltip', () => {
    const status = calibrationStatus({
      status: 'failed',
      verified: false,
      error: 'No calibration peaks found',
      attempts: 7,
      mz_error_tolerance: 320
    })

    expect(status.state).toBe('failed')
    expect(status.severity).toBe('danger')
    expect(status.tooltip).toContain('after 7 attempts')
    expect(status.tooltip).toContain('No calibration peaks found')
    expect(status.tooltip).toContain('matching is skipped')
  })

  it('reports an applied fit with its quality details', () => {
    const status = calibrationStatus({
      status: 'ok',
      verified: true,
      mode: 'one-point',
      par: { calibration_factor: 1.0000125 },
      quality: {
        n_points: 6,
        pre_fit_mz_error_ppm: 12.53,
        post_fit_mz_error_ppm: 0.42
      }
    })

    expect(status.state).toBe('ok')
    expect(status.clickable).toBe(true)
    expect(status.tooltip).toContain('6 points')
    expect(status.tooltip).toContain('12.53 ppm')
    expect(status.tooltip).toContain('0.42 ppm')
  })

  it('names the span a TOF fit covers', () => {
    const status = calibrationStatus({
      status: 'ok',
      verified: true,
      mode: 0,
      par: [10850.0, -18500.0],
      quality: {
        n_points: 5,
        pre_fit_mz_error_ppm: 82.1,
        post_fit_mz_error_ppm: 2.3,
        points: [],
        span: [41.0386, 228.1747],
        collection: { id: 'tc-1', isotopes_sha256: 'ab' },
        model: { mode: 0, equation: 'i = p1*sqrt(m) + p2' },
        node_version: 1
      }
    })

    expect(status.state).toBe('ok')
    expect(status.tooltip).toBe(
      'm/z calibrated: 5 points over m/z 41–228, 82.10 ppm → 2.30 ppm mean |m/z error|'
    )
  })

  it('names the exponent a TOF fit held for its instrument', () => {
    const fit = (model) =>
      calibrationStatus({
        status: 'ok',
        verified: true,
        mode: 2,
        par: [10850.0, -18500.0, 0.50003],
        quality: {
          n_points: 5,
          pre_fit_mz_error_ppm: 82.1,
          post_fit_mz_error_ppm: 2.3,
          span: [41.0386, 228.1747],
          model
        }
      }).tooltip

    const plain = 'm/z calibrated: 5 points over m/z 41–228, 82.10 ppm → 2.30 ppm mean |m/z error|'
    expect(fit({ mode: 2, equation: 'i = p1*m^p3 + p2', fixed_p3: 0.50003 })).toBe(
      `${plain}, on the instrument's fixed mass curve (p3 = 0.50003)`
    )
    // A p3 fitted to the file is no fixed one
    expect(fit({ mode: 2, equation: 'i = p1*m^p3 + p2' })).toBe(plain)
  })

  it('reads a TOF record from before the span as it always did', () => {
    const status = calibrationStatus({
      status: 'ok',
      verified: true,
      mode: 0,
      par: [10850.0, -18500.0],
      quality: { n_points: 5, pre_fit_mz_error_ppm: 82.1, post_fit_mz_error_ppm: 2.3 }
    })

    expect(status.tooltip).toBe('m/z calibrated: 5 points, 82.10 ppm → 2.30 ppm mean |m/z error|')
  })

  it('reports an applied fit without quality as plainly calibrated', () => {
    const status = calibrationStatus({ mode: 'one-point', verified: true })

    expect(status.state).toBe('ok')
    expect(status.tooltip).toBe('m/z calibrated')
  })

  it('treats an unverified record as needing attention', () => {
    const status = calibrationStatus({ mode: 'one-point', verified: false })

    expect(status.state).toBe('unverified')
    expect(status.tooltip).toContain('not verified')
  })

  it('uses singular wording for a single point and attempt', () => {
    expect(calibrationStatus({ status: 'failed', attempts: 1 }).tooltip).toContain(
      'after 1 attempt.'
    )
    expect(calibrationStatus({ verified: true, quality: { n_points: 1 } }).tooltip).toContain(
      '1 point'
    )
  })

  it('flags acquisition drift on a calibrated sample', () => {
    const status = calibrationStatus({
      status: 'ok',
      verified: true,
      acquisition_drift: true,
      acquisition_drift_ppm: 12.47,
      quality: { n_points: 6, pre_fit_mz_error_ppm: 12.47, post_fit_mz_error_ppm: 0.35 }
    })

    // The calibration fixed it: informational, not the warning a bad
    // calibration gets.
    expect(status.state).toBe('drifted')
    expect(status.severity).toBe('info')
    expect(status.tooltip).toContain('Acquisition drift 12.47 ppm')
    expect(status.tooltip).toContain('retuning')
    expect(status.tooltip).toContain('corrected')
  })

  it('shows the original drift after a re-calibration on the corrected axis', () => {
    const status = calibrationStatus({
      status: 'ok',
      verified: true,
      acquisition_drift: true,
      acquisition_drift_ppm: 12.6,
      quality: { n_points: 4, pre_fit_mz_error_ppm: 0.35, post_fit_mz_error_ppm: 0.3 }
    })

    expect(status.state).toBe('drifted')
    expect(status.tooltip).toContain('Acquisition drift 12.60 ppm')
  })

  const BELOW_BAR = {
    status: 'poor',
    verified: false,
    quality_issues: [
      { code: 'residual', message: 'Mean m/z error after calibration is 1.26 ppm (limit 1 ppm).' },
      {
        code: 'signal',
        message: 'Calibrants carry 0.005% of the total ion current (at least 0.01% needed).'
      }
    ],
    quality: { n_points: 2, pre_fit_mz_error_ppm: 1.26, post_fit_mz_error_ppm: 1.26 }
  }

  it('warns about a fit below the quality bar, with its reasons', () => {
    const status = calibrationStatus(BELOW_BAR)

    expect(status.state).toBe('poor')
    expect(status.severity).toBe('warn')
    expect(status.clickable).toBe(true)
    expect(status.tooltip).toContain('below the quality bar')
    expect(status.tooltip).toContain('1.26 ppm (limit 1 ppm)')
    expect(status.tooltip).toContain('of the total ion current')
    expect(status.tooltip).toContain('skipped')
  })

  it('tells a poor fit from a drifted one when both apply', () => {
    const status = calibrationStatus({
      ...BELOW_BAR,
      acquisition_drift: true,
      acquisition_drift_ppm: 14.2
    })

    expect(status.state).toBe('poor')
    expect(status.severity).toBe('warn')
    expect(status.tooltip).toContain('Acquisition drift 14.20 ppm')
  })

  it('warns about a fit below the bar that a warn-only gate let through', () => {
    const status = calibrationStatus({ ...BELOW_BAR, verified: true, quality_gate: 'warn' })

    expect(status.state).toBe('warned')
    expect(status.severity).toBe('warn')
    expect(status.tooltip).toContain('below the quality bar')
    expect(status.tooltip).toContain('Matches and assignments use it')
    expect(status.tooltip).not.toContain('skipped')
    expect(status.tooltip).not.toContain('Accepted')
  })

  it('names both spans of a TOF fit whose strong peaks reach past its calibrants', () => {
    const status = calibrationStatus({
      status: 'poor',
      verified: true,
      quality_issues: [
        {
          code: 'extrapolated',
          message: 'Calibrated on 41–148 Th; peaks to 450 Th are extrapolated.'
        }
      ],
      quality: {
        n_points: 6,
        pre_fit_mz_error_ppm: 12.0,
        post_fit_mz_error_ppm: 3.4,
        span: [41.04, 148.1],
        strong_peaks: { span: [15.0, 450.2], n_peaks: 420 }
      }
    })

    expect(status.state).toBe('warned')
    expect(status.severity).toBe('warn')
    expect(status.tooltip).toBe(
      'm/z calibration below the quality bar (6 points over m/z 41–148, ' +
        '12.00 ppm → 3.40 ppm mean |m/z error|): ' +
        'Calibrated on 41–148 Th; peaks to 450 Th are extrapolated. ' +
        'Matches and assignments use it – treat their mass errors with care. ' +
        'Click to recalibrate.'
    )
  })

  it('keeps warning about an accepted fit below the bar', () => {
    const status = calibrationStatus({ ...BELOW_BAR, verified: true, accepted_by: 7 })

    expect(status.state).toBe('accepted')
    expect(status.severity).toBe('warn')
    expect(status.tooltip).toContain('Accepted by a workspace admin')
    expect(status.tooltip).not.toContain('skipped')
  })

  it('says a TOF calibration was transferred from the two nearest fitted files', () => {
    const status = calibrationStatus({
      mode: 0,
      par: [2830.0, -9000.0],
      status: 'transferred',
      verified: true,
      transfer: {
        sources: [
          { sample_file_id: 'sf-a', gap_s: -360, weight: 0.4 },
          { sample_file_id: 'sf-b', gap_s: 240, weight: 0.6 }
        ],
        gap_s: 240,
        window_s: 1800
      }
    })

    expect(status.state).toBe('transferred')
    expect(status.severity).toBe('muted')
    expect(status.clickable).toBe(true)
    expect(status.tooltip).toBe(
      'm/z calibration transferred from the two nearest fitted files of the ' +
        'instrument, interpolated in time (the nearer 4 min away). Its ionization ' +
        'mode has no calibrants of its own. Matches and assignments use it; a fit ' +
        'of the file itself replaces it.'
    )
  })

  it('says a TOF calibration was transferred from the one fitted file in reach', () => {
    const status = calibrationStatus({
      mode: 0,
      par: [2830.0, -9000.0],
      status: 'transferred',
      verified: true,
      transfer: { sources: [{ sample_file_id: 'sf-a', gap_s: -720, weight: 1 }], gap_s: 720 }
    })

    expect(status.state).toBe('transferred')
    expect(status.tooltip).toMatch(
      /^m\/z calibration transferred from the nearest fitted file of the instrument, 12 min away\. /
    )
  })

  // MAS-1196: what each source was flagged for, and its span
  const EXTRAPOLATES =
    'One of its sources, the fitted file 4 min after it, extrapolates: it was ' +
    "calibrated on 62\u2013188 Th, and this file's m/z axis outside that span is " +
    'not checked.'
  const transferredFrom = (after, qualityIssues) => ({
    mode: 0,
    par: [2830.0, -9000.0],
    status: 'transferred',
    verified: true,
    transfer: {
      sources: [
        { sample_file_id: 'sf-a', gap_s: -360, weight: 0.4, issues: [], span: [62, 188] },
        { sample_file_id: 'sf-b', gap_s: 240, weight: 0.6, ...after }
      ],
      gap_s: 240,
      window_s: 1800
    },
    ...(qualityIssues ? { quality_issues: qualityIssues } : {})
  })

  it('says a TOF calibration came from a fit that extrapolates, with its span', () => {
    const status = calibrationStatus(
      transferredFrom({ issues: ['extrapolated'], span: [62, 188] }, [
        { code: 'extrapolated', message: EXTRAPOLATES, sources: ['sf-b'] }
      ])
    )

    expect(status.state).toBe('transferred')
    expect(status.severity).toBe('muted')
    expect(status.tooltip).toBe(
      'm/z calibration transferred from the two nearest fitted files of the ' +
        `instrument, interpolated in time (the nearer 4 min away). ${EXTRAPOLATES} ` +
        'Its ionization mode has no calibrants of its own. Matches and assignments ' +
        'use it; a fit of the file itself replaces it.'
    )
  })

  it('names the exponent a transferred calibration holds, when its sources agree on it', () => {
    const transferred = (before, after) => {
      const record = transferredFrom({ fixed_p3: after }, [
        { code: 'extrapolated', message: EXTRAPOLATES, sources: ['sf-b'] }
      ])
      record.transfer.sources[0].fixed_p3 = before
      return calibrationStatus(record).tooltip
    }
    const curve = "It is on the instrument's fixed mass curve (p3 = 0.50003)."

    expect(transferred(0.50003, 0.50003)).toContain(`(the nearer 4 min away). ${curve} One of`)
    // Between two curves, which files fitted before and after a change give
    for (const [before, after] of [
      [0.50003, undefined],
      [undefined, 0.50003],
      [0.50001, 0.50003]
    ]) {
      expect(transferred(before, after)).not.toContain('fixed mass curve')
    }
  })

  it('reads a transfer from sources that cleared the bar as before', () => {
    const status = calibrationStatus(transferredFrom({ issues: [], span: [62, 188] }))

    expect(status.state).toBe('transferred')
    expect(status.tooltip).toBe(
      'm/z calibration transferred from the two nearest fitted files of the ' +
        'instrument, interpolated in time (the nearer 4 min away). Its ionization ' +
        'mode has no calibrants of its own. Matches and assignments use it; a fit ' +
        'of the file itself replaces it.'
    )
  })

  it('shows a TOF file on its acquisition axis as not calibrated', () => {
    for (const record of [
      { mode: 0, par: [1, 2], status: 'unfitted', verified: false },
      // Registered before the status was stamped.
      { mode: 0, par: [1, 2] }
    ]) {
      const status = calibrationStatus(record)
      expect(status.state).toBe('unfitted')
      expect(status.clickable).toBe(true)
      expect(status.tooltip).toContain('Not calibrated')
      expect(status.tooltip).toContain('skipped')
    }
  })

  it('keeps plain calibrated state without the drift flag', () => {
    const status = calibrationStatus({
      status: 'ok',
      verified: true,
      quality: { n_points: 6, pre_fit_mz_error_ppm: 12.47 }
    })

    expect(status.state).toBe('ok')
  })

  describe('a stitched sample', () => {
    const segments = [
      { label: 'm/z 40-138', source: 'anchors', calibration_factor: 1.000002 },
      { label: 'm/z 66-124', source: 'overlap', calibration_factor: 1.0000016 },
      { label: 'm/z 132-460', source: 'borrowed', calibration_factor: 1.000002 }
    ]
    const applied = (extra = {}) => ({
      status: 'ok',
      verified: true,
      quality: { n_points: 2, pre_fit_mz_error_ppm: 2, post_fit_mz_error_ppm: 0.1, segments },
      ...extra
    })
    const carried =
      ' Scan ranges m/z 66-124; m/z 132-460 were not fitted on calibrants of their own ' +
      "and take a neighbouring range's calibration."

    it('names the ranges that run on another range’s calibration', () => {
      const status = calibrationStatus(applied())

      expect(status.state).toBe('ok')
      expect(status.tooltip).toBe(
        `m/z calibrated: 2 points, 2.00 ppm → 0.10 ppm mean |m/z error|.${carried}`
      )
    })

    it('says nothing more where every range was fitted on its own', () => {
      const status = calibrationStatus(
        applied({ quality: { n_points: 2, segments: segments.slice(0, 1) } })
      )

      expect(status.tooltip).toBe('m/z calibrated: 2 points')
    })

    it.each([
      ['drifted', { acquisition_drift: true, acquisition_drift_ppm: 12 }],
      ['warned', { status: 'poor', quality_issues: [{ message: 'Too far.' }] }],
      ['accepted', { status: 'poor', accepted_by: 4, quality_issues: [{ message: 'Too far.' }] }],
      ['poor', { status: 'poor', verified: false, quality_issues: [{ message: 'Too far.' }] }]
    ])('names them on a %s badge too', (state, extra) => {
      const status = calibrationStatus(applied(extra))

      expect(status.state).toBe(state)
      expect(status.tooltip).toContain(carried)
    })
  })

  describe('a fit made on an older version of the calibration collection', () => {
    const fit = (extra = {}) => ({
      status: 'ok',
      verified: true,
      mode: 0,
      par: [10850.0, -18500.0],
      quality: {
        n_points: 5,
        collection: { id: 'c1', isotopes_sha256: 'old' }
      },
      ...extra
    })

    it('reads stale and says why', () => {
      const status = calibrationStatus(fit(), true)

      expect(status.state).toBe('stale')
      expect(status.severity).toBe('warn')
      expect(status.clickable).toBe(true)
      expect(status.tooltip).toBe(
        'm/z calibrated: 5 points. Fitted on an older version of the calibration ' +
          'collection: its calibrants have changed since. Recalibrate the batch to ' +
          'fit it on the current ones.'
      )
    })

    it.each([false, null, undefined])('reads as before when the list says %s', (stale) => {
      expect(calibrationStatus(fit(), stale)).toEqual(calibrationStatus(fit()))
      expect(calibrationStatus(fit(), stale).state).toBe('ok')
    })

    it('turns a drifted fit stale, keeping the drift', () => {
      const status = calibrationStatus(fit({ acquisition_drift: true }), true)

      expect(status.state).toBe('stale')
      expect(status.tooltip).toContain('consider retuning the instrument. Fitted on an older')
    })

    it.each([
      ['warned', { status: 'poor', quality_issues: [{ message: 'Too far.' }] }],
      ['accepted', { status: 'poor', accepted_by: 4, quality_issues: [{ message: 'Too far.' }] }],
      ['poor', { status: 'poor', verified: false, quality_issues: [{ message: 'Too far.' }] }],
      ['unverified', { verified: false }]
    ])('keeps a %s badge and says it in the tooltip', (state, extra) => {
      const status = calibrationStatus(fit(extra), true)

      expect(status.state).toBe(state)
      expect(status.tooltip).toContain('Fitted on an older version of the calibration collection')
    })

    it.each([
      ['failed', { status: 'failed' }],
      ['unfitted', { status: 'unfitted' }]
    ])('leaves a %s badge alone', (state, extra) => {
      const status = calibrationStatus(fit(extra), true)

      expect(status.state).toBe(state)
      expect(status.tooltip).not.toContain('older version')
    })

    it('leaves the never-calibrated badge alone', () => {
      expect(calibrationStatus(null, true).state).toBe('none')
    })
  })
})
