- **The warning about a missing number in an answer says which field held
  it.** When an API answer carries NaN or Infinity, which are sent as `null`,
  the server's log named only the route. It now lists the fields too, with a
  count for each, such as `data[].height (3)`, and error monitoring keeps one
  group per route.
