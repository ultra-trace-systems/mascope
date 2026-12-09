import { describe, it, expect } from 'vitest'

import {
  IN_FIT,
  c13ShiftText,
  calibrationPointRows,
  calibrationPoints,
  calibrationSpanText
} from '@/lib/calibrationPoints'

// A TOF fit lists every calibrant line it chose from, kept or left out. The
// calibration dialog shows them in the columns it shows the lines a fit keeps,
// so the rest of a row follows from the point, and from the fit's own row for
// a line it kept.

const KEPT = {
  ion: 'NO3-',
  target_mz: 100.0,
  observed_mz: 100.005,
  residual_ppm: -0.5,
  snr: 310.0,
  retained: true
}
const LEFT_OUT = {
  ion: 'H2N3O9-',
  target_mz: 200.0,
  observed_mz: 200.002,
  residual_ppm: 40.0,
  snr: 21.0,
  retained: false
}
const fit = (quality) => ({ mode: 0, par: [1, 2], quality })
const SUMMARY = { match_mz_error: 50.0, calibration_mz_error: 0.5, calibrant_to_tic: 0.07 }

describe('calibrationPoints', () => {
  it('reads the points of a fit or a record, and none where there are none', () => {
    expect(calibrationPoints(fit({ points: [KEPT] }))).toEqual([KEPT])
    expect(calibrationPoints(fit({ n_points: 4 }))).toBe(null)
    expect(calibrationPoints(fit(null))).toBe(null)
    expect(calibrationPoints(null)).toBe(null)
  })
})

describe('calibrationPointRows', () => {
  it('gives every point a row, with what follows from it', () => {
    const rows = calibrationPointRows(fit({ points: [KEPT, LEFT_OUT] }), [
      { mz: 100.0, sample_peak_mz: 100.005, calibrant_to_tic: 0.07 },
      SUMMARY
    ])

    expect(rows.map((row) => row.type)).toEqual(['point', 'point', 'summary'])
    const [kept, leftOut, summary] = rows
    expect(kept).toMatchObject({
      ion: 'NO3-',
      mz: 100.0,
      sample_peak_mz: 100.005,
      calibration_mz_error: -0.5,
      snr: 310.0,
      retained: true,
      calibrant_to_tic: 0.07
    })
    // 5 mDa above at 100 Th was 50 ppm before the fit, and the fit leaves it
    // 0.5 ppm below: 49.5 ppm closer
    expect(kept.match_mz_error).toBeCloseTo(50.0, 6)
    expect(kept.calibration_mz).toBeCloseTo(99.99995, 9)
    expect(kept.mz_error_diff).toBeCloseTo(-49.5, 6)
    // A line left out is in no row of the fit's, so it has no share
    expect(leftOut).toMatchObject({ ion: 'H2N3O9-', retained: false, calibrant_to_tic: null })
    expect(leftOut.match_mz_error).toBeCloseTo(10.0, 6)
    expect(leftOut.mz_error_diff).toBeCloseTo(30.0, 6)
    expect(summary).toEqual({ ...SUMMARY, type: 'summary' })
  })

  it('finds a kept line by its peak as well as its exact m/z', () => {
    // Another reading of the same exact m/z is not this point's row
    const rows = calibrationPointRows(fit({ points: [KEPT] }), [
      { mz: 100.0, sample_peak_mz: 100.009, calibrant_to_tic: 0.5 },
      SUMMARY
    ])

    expect(rows[0].calibrant_to_tic).toBe(null)
  })

  it('leaves out a summary the fit did not send', () => {
    expect(calibrationPointRows(fit({ points: [KEPT] }), null).map((row) => row.type)).toEqual([
      'point'
    ])
    expect(
      calibrationPointRows(fit({ points: [KEPT] }), [{ mz: 100.0, sample_peak_mz: 100.005 }]).map(
        (row) => row.type
      )
    ).toEqual(['point'])
  })

  it('has nothing to say of a fit that lists no points', () => {
    expect(calibrationPointRows(fit({ n_points: 2 }), [SUMMARY])).toBe(null)
  })

  it('leaves what a point does not carry empty, not NaN', () => {
    const [row] = calibrationPointRows(
      fit({ points: [{ ...KEPT, observed_mz: null, residual_ppm: null }] }),
      null
    )

    expect(row.match_mz_error).toBe(null)
    expect(row.calibration_mz).toBe(null)
    expect(row.mz_error_diff).toBe(null)
    // A record from before the readings has none
    expect(row.neighbour_fwhm).toBe(null)
    expect(row.neighbour_ratio).toBe(null)
    expect(row.c13_fwhm).toBe(null)
    expect(row.c13_shift).toBe(null)
  })

  it('says of each point whether the fit kept it', () => {
    const [kept, leftOut] = calibrationPointRows(fit({ points: [KEPT, LEFT_OUT] }), null)

    expect(kept.in_fit).toBe(IN_FIT.kept)
    expect(leftOut.in_fit).toBe(IN_FIT.leftOut)
  })

  it('shows what sits beside each point, and marks no row by it', () => {
    const point = {
      ...KEPT,
      neighbour: { mz: 100.017, offset_mz: 0.017, distance_fwhm: 0.5, ratio: 0.33 },
      c13_below: { mz: 98.99, distance_fwhm: 0.15, ratio: 5, shift_ppm: 3.24, bound: true }
    }

    const [row] = calibrationPointRows(fit({ points: [point] }), null)

    expect(row).toMatchObject({
      neighbour_fwhm: 0.5,
      neighbour_ratio: 0.33,
      c13_fwhm: 0.15,
      c13_shift: 'up to +3.2',
      retained: true,
      in_fit: IN_FIT.kept
    })
  })

  it('lists the lines the fit did not get among its points by m/z, before the summary', () => {
    const rows = calibrationPointRows(
      fit({
        points: [KEPT],
        missing: [
          { ion: 'C9H28N3+', target_mz: 178.2278, capped: false },
          { ion: 'NO3-', target_mz: 61.9884, capped: true }
        ]
      }),
      [{ mz: 100.0, sample_peak_mz: 100.005, calibrant_to_tic: 0.07 }, SUMMARY]
    )

    expect(rows.map((row) => row.type)).toEqual(['missing', 'point', 'missing', 'summary'])
    const [capped, , trimer] = rows
    expect(trimer).toMatchObject({
      ion: 'C9H28N3+',
      mz: 178.2278,
      sample_peak_mz: null,
      calibration_mz_error: null,
      snr: null,
      calibrant_to_tic: null,
      neighbour_fwhm: null,
      c13_fwhm: null,
      c13_shift: null,
      retained: false,
      in_fit: IN_FIT.notMatched
    })
    expect(capped).toMatchObject({ ion: 'NO3-', mz: 61.9884, in_fit: IN_FIT.capped })
  })

  it('lists no missing line for a record from before they were listed', () => {
    const rows = calibrationPointRows(fit({ points: [KEPT], missing: null }), null)

    expect(rows.map((row) => row.type)).toEqual(['point'])
  })
})

describe('c13ShiftText', () => {
  it('signs the shift, to a tenth of a ppm', () => {
    expect(c13ShiftText({ shift_ppm: 3.24, bound: false })).toBe('+3.2')
    expect(c13ShiftText({ shift_ppm: -1.46, bound: false })).toBe('-1.5')
    expect(c13ShiftText({ shift_ppm: 0, bound: false })).toBe('+0.0')
  })

  it('says "up to" where the shift is an upper bound', () => {
    expect(c13ShiftText({ shift_ppm: 3.24, bound: true })).toBe('up to +3.2')
  })

  it('says nothing where there is no shift', () => {
    expect(c13ShiftText({ shift_ppm: null, bound: true })).toBe(null)
    expect(c13ShiftText(null)).toBe(null)
    expect(c13ShiftText(undefined)).toBe(null)
  })
})

describe('calibrationSpanText', () => {
  it('names the span of the lines kept, in whole Th', () => {
    expect(calibrationSpanText(fit({ span: [41.0386, 228.1747] }))).toBe('m/z 41–228')
  })

  it('says nothing of a record without a span', () => {
    expect(calibrationSpanText(fit({ n_points: 3 }))).toBe(null)
    expect(calibrationSpanText(fit({ span: [null, null] }))).toBe(null)
    expect(calibrationSpanText(null)).toBe(null)
  })
})
