- **`mascope-viz list`, `describe` and `chart`.** `list` names every chart
  kind with its tier and the question it answers; `describe CHART` gives
  its parameters (options, types, defaults, allowed values), the series it
  draws and its summary fields, and with `--json` the arguments that pass
  each default. `chart CHART` draws one kind over a scope's campaign store
  (`--sync` brings the store up to date first), writes it as PNG, SVG, HTML
  or the Figure's JSON, with its frame as CSV beside it, and prints its
  summary, its notes and the paths written as JSON. A list parameter is the
  option repeated and a window `FROM..TO`. A wrong parameter, a species the
  store does not hold, a chart limit passed, a normaliser it cannot divide
  by and an empty store each exit 1 with JSON that names the parameter.
