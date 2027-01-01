// Many-category series colours for the batch charts, and the grounds they are
// drawn on.
//
// The two glasbey lists are colorcet's (https://colorcet.holoviz.org/),
// `glasbey_light` and `glasbey_dark`, 256 colours each. As published, a third
// to two thirds of them cannot be seen well against the app's grounds: a chart
// line is a graphic, and WCAG 2.2 (1.4.11, non-text contrast) asks 3:1 of it
// against what it is drawn on. So each list the charts read, `glasbey.light`
// and `glasbey.dark`, keeps only the colours that reach 3:1 against every
// ground of its own theme, in colorcet's order
// (docs/dev/frontend_design_system.md, section 3).

// The grounds a chart colour is drawn on, per theme (the same three as
// `mascope_viz.render.theme`'s LIGHT and DARK):
// - content: the panels' and content's ground, PrimeVue's `content.background`
//   (`surface.0` on light, `surface.900` = charcoal 10 % on dark; theme.js);
// - body: the page's ground, `surface.50` = offwhite 95 % on light and
//   `surface.950` = charcoal 5 % on dark (theme.js, palette.json);
// - plot: a chart's plot area, the chip ground (`surface.100` on light,
//   `surface.800` on dark, `--chart-plot-ground` in style.css) at 30 % over
//   the content ground (BaseChartPlotly.vue, `.bg`), rounded to the nearest
//   colour.
export const chartGrounds = Object.freeze({
  light: Object.freeze({ content: '#ffffff', body: '#f1f1ee', plot: '#f7f7f6' }),
  dark: Object.freeze({ content: '#1b1c1d', body: '#101112', plot: '#212223' })
})

// The contrast a graphic needs against its ground (WCAG 2.2, 1.4.11).
export const GRAPHIC_CONTRAST = 3

// The contrast a grid line keeps against its ground, at its alpha: enough to
// be seen, and well short of the series it sits under. A grid only helps the
// eye across to an axis; the series and the tick labels carry the values, so
// 1.4.11's 3:1 does not ask it of the grid. At 3:1 a grid reads as strongly as
// the faintest series and crowds a chart of thirty of them (MAS-159). The
// floor is above the 1.1 to 1.2:1 at which the old dark grid could not be
// seen; the ceiling keeps it clearly under the series' 3:1. Each theme's grid
// in `ink` was chosen by eye inside the range, on a thirty-series batch chart.
export const GRID_CONTRAST = Object.freeze({ min: 1.3, max: 2 })

// colorcet's lists as published, before the contrast filter.
export const glasbeySource = {
  light: [
    '#d60000',
    '#018700',
    '#b500ff',
    '#05acc6',
    '#97ff00',
    '#ffa52f',
    '#ff8ec8',
    '#79525e',
    '#00fdcf',
    '#afa5ff',
    '#93ac83',
    '#9a6900',
    '#366962',
    '#d3008c',
    '#fdf490',
    '#c86e66',
    '#9ee2ff',
    '#00c846',
    '#a877ac',
    '#b8ba01',
    '#f4bfb1',
    '#ff28fd',
    '#f2cdff',
    '#009e7c',
    '#ff6200',
    '#56642a',
    '#953f1f',
    '#90318e',
    '#ff3464',
    '#a0e491',
    '#8c9ab1',
    '#829026',
    '#ae083f',
    '#77c6ba',
    '#bc9157',
    '#e48eff',
    '#72b8ff',
    '#c6a5c1',
    '#ff9070',
    '#d3c37c',
    '#bceddb',
    '#6b8567',
    '#916e56',
    '#f9ff00',
    '#bac1df',
    '#ac567c',
    '#ffcd03',
    '#ff49b1',
    '#c15603',
    '#5d8c90',
    '#c144bc',
    '#00753f',
    '#ba6efd',
    '#00d493',
    '#00ff75',
    '#49a150',
    '#cc9790',
    '#00ebed',
    '#db7e01',
    '#f77589',
    '#b89500',
    '#c84248',
    '#00cff9',
    '#755726',
    '#85d401',
    '#ebffd4',
    '#a77b87',
    '#db72c8',
    '#cae256',
    '#8abf5d',
    '#a1216b',
    '#855b89',
    '#89bacf',
    '#ffbad6',
    '#b6cfaa',
    '#97414d',
    '#67aa00',
    '#fde1b1',
    '#ff3628',
    '#80793d',
    '#d6e8ff',
    '#a795c6',
    '#7ea59a',
    '#d182a3',
    '#54823b',
    '#e6a872',
    '#9cffff',
    '#da5480',
    '#05b3aa',
    '#ffaaf6',
    '#d1afef',
    '#da015d',
    '#ac1a13',
    '#60b385',
    '#d442fd',
    '#acaa59',
    '#fb9ca7',
    '#b3723b',
    '#f26952',
    '#aed1d4',
    '#9affc3',
    '#dbb333',
    '#eb01c3',
    '#9900c4',
    '#cfff9e',
    '#a55949',
    '#3b6d01',
    '#008579',
    '#959167',
    '#89dbb3',
    '#6d7400',
    '#aa5dca',
    '#07ef00',
    '#804f3d',
    '#d88052',
    '#ffc862',
    '#b8009e',
    '#99acdd',
    '#904f00',
    '#8c4470',
    '#4f6e52',
    '#ff8734',
    '#c68ecd',
    '#d4e29e',
    '#b1826d',
    '#9cfb75',
    '#56dd77',
    '#f90087',
    '#a1cdff',
    '#13cad1',
    '#118e54',
    '#d154a5',
    '#00dfc3',
    '#a3832f',
    '#77975b',
    '#baaa80',
    '#70a3af',
    '#d6fbff',
    '#e8013a',
    '#d84621',
    '#ff82ed',
    '#b63862',
    '#b6cd72',
    '#97626b',
    '#897490',
    '#00a316',
    '#00f4a1',
    '#bf90f2',
    '#89e4d8',
    '#a34d95',
    '#6e5d00',
    '#8cc68e',
    '#95aa2a',
    '#c672dd',
    '#b33b01',
    '#d69a36',
    '#dfacb6',
    '#009aa0',
    '#599000',
    '#97bca8',
    '#ac8ca8',
    '#dad4ff',
    '#547c72',
    '#00ba69',
    '#ffc38e',
    '#b800d4',
    '#dfcf5b',
    '#629a7b',
    '#bfedbc',
    '#c1bdfd',
    '#80d3dd',
    '#e2857e',
    '#f9eb4d',
    '#bf6d82',
    '#caff4f',
    '#ef72aa',
    '#ed67ff',
    '#9946ae',
    '#6d6942',
    '#e25660',
    '#dd662d',
    '#9cdb5d',
    '#e29ccf',
    '#b87500',
    '#c6002d',
    '#dfbcda',
    '#59b5df',
    '#ff59da',
    '#38c1a1',
    '#9e698c',
    '#acaac8',
    '#95622f',
    '#b55662',
    '#2b7e60',
    '#b1e400',
    '#eda590',
    '#95fde2',
    '#ff548e',
    '#bd6ea1',
    '#aa3b36',
    '#d8cf00',
    '#aa80cd',
    '#a08052',
    '#e100e8',
    '#c35b3d',
    '#b53a85',
    '#8c7700',
    '#dbbc95',
    '#529e93',
    '#afbc82',
    '#91b5b6',
    '#a75423',
    '#ffd4ef',
    '#79ae6b',
    '#5db54b',
    '#80fb9a',
    '#48ffef',
    '#979548',
    '#9387a7',
    '#31d400',
    '#6ee956',
    '#b6d4eb',
    '#705470',
    '#f2db8a',
    '#aad4c1',
    '#7ecdf2',
    '#89ba00',
    '#64b6ba',
    '#ffb500',
    '#c38285',
    '#caaa5e',
    '#647748',
    '#59e2ff',
    '#df4dcd',
    '#e9ff79',
    '#bc66b8',
    '#c395a5',
    '#64c674',
    '#d19570',
    '#70cf4f',
    '#aa6e66',
    '#9c60a5',
    '#00b800',
    '#e299b3',
    '#bc006b',
    '#b3e8ef',
    '#cdbfe4',
    '#77a342',
    '#856277',
    '#568e5b',
    '#9eafc4',
    '#e82fa0',
    '#247c2a',
    '#826723',
    '#bfbc4d',
    '#ddd3a5'
  ],
  dark: [
    '#d60000',
    '#8c3bff',
    '#018700',
    '#00acc6',
    '#e6a500',
    '#ff7ed1',
    '#6b004f',
    '#573b00',
    '#005659',
    '#15e18c',
    '#0000dd',
    '#a17569',
    '#bcb6ff',
    '#bf03b8',
    '#645472',
    '#790000',
    '#0774d8',
    '#729a7c',
    '#ff7752',
    '#004b00',
    '#8e7b01',
    '#f2007b',
    '#8eba00',
    '#a57bb8',
    '#5901a3',
    '#e2afaf',
    '#a03a52',
    '#a1c8c8',
    '#9e4b00',
    '#546744',
    '#bac389',
    '#5e7b87',
    '#60383b',
    '#8287ff',
    '#380000',
    '#e252ff',
    '#2f5282',
    '#7ecaff',
    '#c4668e',
    '#008069',
    '#919eb6',
    '#cc7407',
    '#7e2a8e',
    '#00bda3',
    '#2db152',
    '#4d33ff',
    '#00e400',
    '#ff00cd',
    '#c85748',
    '#e49cff',
    '#1ca1ff',
    '#6e70aa',
    '#c89a69',
    '#77563b',
    '#03dae6',
    '#c1a3c3',
    '#ff6989',
    '#ba00fd',
    '#915280',
    '#9e0174',
    '#93a14f',
    '#364424',
    '#af6dff',
    '#596d00',
    '#ff3146',
    '#828056',
    '#006d2d',
    '#8956af',
    '#5949a3',
    '#773416',
    '#85c39a',
    '#5e1123',
    '#d48580',
    '#a32818',
    '#0087b1',
    '#ca0044',
    '#ffa056',
    '#eb4d00',
    '#6b9700',
    '#528549',
    '#755900',
    '#c8c33f',
    '#91d370',
    '#4b9793',
    '#4d230c',
    '#60345b',
    '#8300cf',
    '#8a0031',
    '#9e6e31',
    '#ac8399',
    '#c63189',
    '#015438',
    '#086b83',
    '#87a8eb',
    '#6466ef',
    '#c35dba',
    '#019e70',
    '#805059',
    '#826e8c',
    '#b3bfda',
    '#b89028',
    '#ff97b1',
    '#a793e1',
    '#698cbd',
    '#4b4f01',
    '#4801cc',
    '#60006e',
    '#446966',
    '#9c5642',
    '#7bacb5',
    '#cd83bc',
    '#0054c1',
    '#7b2f4f',
    '#fb7c00',
    '#34bf00',
    '#ff9c87',
    '#e1b669',
    '#526077',
    '#5b3a7c',
    '#eda5da',
    '#ef52a3',
    '#5d7e69',
    '#c3774f',
    '#d14867',
    '#6e00eb',
    '#1f3400',
    '#c14103',
    '#6dd4c1',
    '#46709e',
    '#a101c3',
    '#0a8289',
    '#afa501',
    '#a55b6b',
    '#fd77ff',
    '#8a85ae',
    '#c67ee8',
    '#9aaa85',
    '#876bd8',
    '#01baf6',
    '#af5dd1',
    '#59502a',
    '#b5005e',
    '#7cb569',
    '#4985ff',
    '#00c182',
    '#d195aa',
    '#a34ba8',
    '#e205e2',
    '#16a300',
    '#382d00',
    '#832f33',
    '#5d95aa',
    '#590f00',
    '#7b4600',
    '#6e6e31',
    '#335726',
    '#4d60b5',
    '#a19564',
    '#623f28',
    '#44d457',
    '#70aacf',
    '#2d6b4d',
    '#72af9e',
    '#fd1500',
    '#d8b391',
    '#79893b',
    '#7cc6d8',
    '#db9036',
    '#eb605d',
    '#eb5ed4',
    '#e47ba7',
    '#a56b97',
    '#009744',
    '#ba5e21',
    '#bcac52',
    '#87d82f',
    '#873472',
    '#aea8d1',
    '#e28c62',
    '#d1b1eb',
    '#36429e',
    '#3abdc1',
    '#669c4d',
    '#9e0399',
    '#4d4d79',
    '#7b4b85',
    '#c33431',
    '#8c6677',
    '#aa002d',
    '#7e0175',
    '#01824d',
    '#724967',
    '#727790',
    '#6e0099',
    '#a0ba52',
    '#e16e31',
    '#c46970',
    '#6d5b95',
    '#a33b74',
    '#316200',
    '#87004f',
    '#335769',
    '#ba8c7c',
    '#1859ff',
    '#909101',
    '#2b8ad4',
    '#1626ff',
    '#21d3ff',
    '#a390af',
    '#8a6d4f',
    '#5d213d',
    '#db03b3',
    '#6e56ca',
    '#642821',
    '#ac7700',
    '#a3bff6',
    '#b58346',
    '#9738db',
    '#b15093',
    '#7242a3',
    '#878ed1',
    '#8970b1',
    '#6baf36',
    '#5979c8',
    '#c69eff',
    '#56831a',
    '#00d6a7',
    '#824638',
    '#11421c',
    '#59aa75',
    '#905b01',
    '#f64470',
    '#ff9703',
    '#e14231',
    '#ba91cf',
    '#34574d',
    '#f7807c',
    '#903400',
    '#b3cd00',
    '#2d9ed3',
    '#798a9e',
    '#50807c',
    '#c136d6',
    '#eb0552',
    '#b8ac7e',
    '#487031',
    '#839564',
    '#d89c89',
    '#0064a3',
    '#4b9077',
    '#8e6097',
    '#ff5238',
    '#a7423b',
    '#006e70',
    '#97833d',
    '#dbafc8'
  ]
}

// WCAG 2.2's relative luminance of an sRGB hex colour.
function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

// WCAG 2.2's contrast ratio between two hex colours, 1 to 21.
export function contrastRatio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

const readsOn = (grounds) => (colour) =>
  Object.values(grounds).every((ground) => contrastRatio(colour, ground) >= GRAPHIC_CONTRAST)

// The lists the charts read: each theme's own list, filtered to the colours
// that reach 3:1 on all of that theme's grounds, in colorcet's order. A
// series takes its colour by its index modulo the list's length.
export const glasbey = Object.freeze({
  light: Object.freeze(glasbeySource.light.filter(readsOn(chartGrounds.light))),
  dark: Object.freeze(glasbeySource.dark.filter(readsOn(chartGrounds.dark)))
})

// The fixed colours the charts draw, per theme: every colour a chart under
// lib/charts names, beside the glasbey lists. A chart reads the set of the
// theme in use, `chartInk(app.ui.darkmode.active)`, and names no colour of its
// own, so it cannot draw a light theme's grey on the dark ground
// (tests/unit/lib/charts/colors.spec.js reads the charts' sources for one).
// Each colour is measured against its theme's `chartGrounds` there, a grid's
// over each ground at its alpha, against `GRID_CONTRAST`.
//
// Every colour of both sets but the grid reads at 3:1 or more on all of its
// theme's grounds. The ratios in the comments below are the lowest and highest
// over those grounds.

// The sample spectrum's peaks by assignment tier (ChartSampleSpectrum). The
// themes share the assigned, reagent and unassigned colours and differ in the
// other two, whose dark values are too faint on light (#4105).
const tiersLight = Object.freeze({
  assigned: '#1f9d63',
  // `--state-warning` of the light theme (style.css), 4.85 to 5.49:1. The dark
  // theme's #d99a2b is 2.16 to 2.44:1 here, and this one 2.90:1 there.
  candidate: '#8a6200',
  // A slate, 3.39 to 3.84:1, bluer than the dark theme's #8a94a6 (2.70 to
  // 3.06:1 here) so that it stays apart from the unassigned grey.
  below_assignability: '#6f83a6',
  reagent: '#8a5ed0',
  unassigned: '#808080'
})

const tiersDark = Object.freeze({
  ...tiersLight,
  // 6.53 to 7.75:1.
  candidate: '#d99a2b',
  // 5.21 to 6.18:1.
  below_assignability: '#8a94a6'
})

export const ink = Object.freeze({
  light: Object.freeze({
    // An axis's grid lines: black at 15 %, 1.41:1 on every light ground. Until
    // MAS-159 it was #333333 at 60 %, 3.5 to 3.7:1, as strong as the faintest
    // series.
    grid: '#00000026',
    // The TIC's open diamonds in the two batch charts.
    tic: '#222222',
    // The dotted Sum line of the assignment time series: the guide's Grey 600,
    // 5.86:1 or more on the light grounds. The dark theme's #9aa2b1 is 2.27 to
    // 2.57:1 here.
    sum: '#5c5d5a',
    // The matched peak a match spectrum highlights. The backend sends it white,
    // 1.0 to 1.13:1 on the light grounds; the batch charts' neutral reads at 14:1
    // or more.
    matchedPeak: '#222222',
    // The sample spectrum's peaks before an assignment run colours them.
    peak: '#808080',
    // The sample spectrum's focused peak, and the batch chart's line at the
    // focused sample: a coral, 3.15 to 3.56:1. The dark theme's #fb8f74 is 2.00
    // to 2.26:1 here.
    focusedPeak: '#cf6b59',
    // The peak a preview draws.
    previewPeak: '#ff0000',
    // The theoretical and not-found peaks of a match or an assignment.
    theoretical: '#d1345b',
    // The dotted line where two scan ranges of a stitched spectrum meet
    // (lib/segments.js): 3.13 to 3.54:1 here, 4.50 to 5.33:1 on dark. At the
    // 60 % it was drawn at until #4105 it was 1.9 to 2.0:1 and 2.5 to 2.7:1.
    boundary: '#888888',
    tiers: tiersLight
  }),
  dark: Object.freeze({
    // White at 18 %, 1.71 to 1.79:1 on the dark grounds. #333333 at 60 %, the
    // grid both themes drew before MAS-159, is 1.1 to 1.2:1 here and hides it.
    grid: '#ffffff2e',
    tic: '#888888',
    sum: '#9aa2b1',
    // White, as the backend sends it.
    matchedPeak: '#ffffff',
    peak: '#808080',
    // 7.04 to 8.36:1.
    focusedPeak: '#fb8f74',
    previewPeak: '#ff0000',
    theoretical: '#d1345b',
    boundary: '#888888',
    tiers: tiersDark
  })
})

/** The chart colours of the theme in use: `dark` is `app.ui.darkmode.active`. */
export const chartInk = (dark) => (dark ? ink.dark : ink.light)

/**
 * The legend rank of the two batch charts' TIC trace (MAS-1720). Plotly lists
 * traces in array order at its default rank of 1000, so the TIC, pushed after
 * every ion, fell below the legend's fold with about 27 series. A lower rank
 * lists it first while the trace stays last in the array: click handlers look
 * traces up by curve number, and the ion colours go by index.
 */
export const TIC_LEGEND_RANK = 1

/**
 * How far into its theme's glasbey list a match chart's first isotope starts.
 * At 0 the first isotope on light is red `#d60000`, under the red target m/z
 * marker; at 2 it is `#b500ff` on light and `#00acc6` on dark, and the first
 * five isotopes stay clear of the marker's red on both themes. Not 1: green
 * `#018700` under a red marker is lost to red-green colour blindness. Not 5,
 * the backend's own offset: the third isotope on light would be `#c86e66`.
 */
export const ISOTOPE_OFFSET = 2

/**
 * The colour of the isotope at `index` among those a match chart draws: its
 * theme's glasbey list at the index plus `ISOTOPE_OFFSET`, modulo the list's
 * length, so one isotope has one colour in the spectrum and the time series.
 * `dark` is `app.ui.darkmode.active`.
 */
export const isotopeColour = (index, dark) => {
  const list = dark ? glasbey.dark : glasbey.light
  return list[(index + ISOTOPE_OFFSET) % list.length]
}

/** A six-digit hex colour at `alpha` (0 to 1), as an eight-digit hex. */
export const withAlpha = (hex, alpha) =>
  hex +
  Math.round(alpha * 255)
    .toString(16)
    .padStart(2, '0')

// The Figure renderer's theme (FigureRenderer.vue, figureSpec.js), per theme:
// the visual digests' package's (libraries/viz/src/mascope_viz/render/theme.py,
// LIGHT and DARK), so a Figure spec draws in the app as in the package's
// dashboard.html, and the app's grounds and grid, so it reads as one system
// with the charts beside it. Its categorical palette opens with the guide's
// five series in order (docs/dev/frontend_design_system.md, section 3); the
// states are `--state-*` of style.css. The package's grid is opaque; the
// renderer draws the app's `ink` grid instead, as the hand-written charts do.
// tests/unit/lib/charts/figureRenderer.spec.js checks every colour and mark
// here against the package's tokens (figures/theme.json).
const figureMarks = Object.freeze({
  line: 1.5,
  rule: 1,
  marker: 5,
  sizeMin: 4,
  sizeMax: 18,
  bandOpacity: 0.2,
  spanOpacity: 0.12,
  gapOpacity: 0.18,
  gapCellOpacity: 0.18,
  pointOpacity: 0.7,
  boxOpacity: 0.25,
  barWidth: 0.8
})

export const figureThemes = Object.freeze({
  light: Object.freeze({
    name: 'light',
    paper: chartGrounds.light.content,
    plot: chartGrounds.light.plot,
    text: '#474744',
    muted: '#777774',
    grid: ink.light.grid,
    axis: '#c7c7c4',
    accent: '#a23f00',
    success: '#1f7a46',
    warning: '#8a6200',
    error: '#b0281a',
    info: '#0b7e8e',
    categorical: Object.freeze([
      '#a23f00',
      '#0b7e8e',
      '#8266ea',
      '#758d03',
      '#c93a82',
      '#069763',
      '#2c87d9',
      '#644e02',
      '#793389',
      '#d55e63'
    ]),
    sequential: Object.freeze([
      '#fcf4b6',
      '#fec185',
      '#fc8a62',
      '#eb5760',
      '#c23b75',
      '#932b80',
      '#671b80',
      '#38106c',
      '#0e0b2b'
    ]),
    diverging: Object.freeze([
      '#2557a7',
      '#5379b6',
      '#7f9ac3',
      '#adbbcf',
      '#dcdcd9',
      '#d1b5a7',
      '#c48f77',
      '#b46846',
      '#a23f00'
    ]),
    // A heatmap's gap cell is heavier on light grounds, where a light tint
    // would read as the diverging ramp's grey centre (theme.py).
    marks: Object.freeze({ ...figureMarks, gapCellOpacity: 0.5 })
  }),
  dark: Object.freeze({
    name: 'dark',
    paper: chartGrounds.dark.content,
    plot: chartGrounds.dark.plot,
    text: '#ffffff',
    muted: '#8f9192',
    grid: ink.dark.grid,
    axis: '#464748',
    accent: '#dd743b',
    success: '#3fa96b',
    warning: '#e9b33b',
    error: '#e2503f',
    info: '#16b0c4',
    categorical: Object.freeze([
      '#dd743b',
      '#16b0c4',
      '#8266ea',
      '#a6c33c',
      '#c93a82',
      '#43cf91',
      '#3c95e8',
      '#8c6f04',
      '#e89cf9',
      '#fe9f9f'
    ]),
    sequential: Object.freeze([
      '#21114e',
      '#4f127b',
      '#792282',
      '#a6317d',
      '#d2426f',
      '#f3655c',
      '#fd9869',
      '#fecc8f',
      '#fcfdbf'
    ]),
    diverging: Object.freeze([
      '#7fa7ec',
      '#718ec0',
      '#627697',
      '#545e6e',
      '#464748',
      '#6b5449',
      '#905f47',
      '#b66a43',
      '#dd743b'
    ]),
    marks: figureMarks
  })
})

/** The Figure renderer's theme in use: `dark` is `app.ui.darkmode.active`. */
export const figureTheme = (dark) => (dark ? figureThemes.dark : figureThemes.light)
