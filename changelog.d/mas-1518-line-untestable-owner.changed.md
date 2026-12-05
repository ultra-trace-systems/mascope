- **A row's isotope line found on another molecule's isotope line is not
  counted.** The check for missing isotope lines took any peak in a line's
  window as the line, whoever's it was. Now, when that peak is an isotope line
  of another molecule the run committed, found there and kept by the match,
  the run reads the next peak in the window, and with none left the line
  cannot be read. It is never called missing. On a reference-list hit with no
  other line read, that holds the row at candidate; a line that cannot be read
  also keeps the identification level at 5a at most. The card's isotope table
  names the other molecule's line. Rule set 23.
