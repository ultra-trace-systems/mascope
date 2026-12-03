- **The ledger's search finds an m/z typed with few decimals in a sample's
  ledger.** A number searched within the run's own mass gate, about 2 ppm,
  so `181.07` missed the peak at 181.0707, 3.9 ppm away, while the batch's
  ledger found it. The window now widens by the rounding of what was typed,
  half a unit in its last digit, in both ledgers: an m/z typed with fewer
  decimals matches every peak it rounds to, and one typed to full precision
  is still held to the run's gate. The search box's tooltip says so.
