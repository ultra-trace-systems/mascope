- **The SDK's example notebooks label intensities in the instrument's own
  unit.** Their axes said `[cps]` for every instrument. They now show the
  unit the server states for the samples: counts on an Orbitrap, ions/s on
  a TOF. An axis names no unit when the server is too old to state one, or
  when a batch mixes the two.

- **The clustering section of the SDK's correlation notebook runs with
  pandas 3.** It stopped with "underlying array is read-only".
