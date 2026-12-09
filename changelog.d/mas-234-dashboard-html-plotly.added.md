- **A digest's bundle holds its dashboard, `dashboard.html`.** One page
  that needs no server: the cover, the contents, the findings as the lead
  when there are some, every chart interactive (zoom, pan, hover values,
  a range slider under a series longer than a week) with its caption, and
  the manifest as the footer. It follows the reader's light or dark
  setting and reflows to a phone's width. plotly.js is inlined so the page
  opens offline; `mascope-viz digest --plotlyjs cdn` makes a file of well
  under a megabyte, and `--static` embeds the SVGs with no script, for
  mail. Names from Mascope are shown as text, never as markup. A chart
  over 5,000 marks is drawn at a coarser cadence, and its subtitle says
  so.
