- **A TOF peak that is only a fit to the baseline is now flagged weak.** The
  TOF peak fit has no baseline term, so on a file whose baseline sits above
  zero it fits the baseline as peaks. Where peaks are wide, at a resolution
  of 10,000 above about m/z 1260, it tiles every unit mass with up to five of
  them. Most had no signal-to-noise, which no cutoff flags, and the rest read
  above the cutoff, so they reached the peak list, matching and assignment,
  which found formulas for them: in one published nitrate data set, 36 % of
  the readings the engine committed were on such peaks, none of them
  *assigned*. A TOF peak is now also weak when it stands less than three
  times its baseline's spread above that baseline. The baseline is read from
  the spectrum, from its most common value, so that the ions around a peak
  are not taken for it, and its part of the peak's height is taken off.

  In that data set the rule flags over 92 % of the listed peaks. Detected on
  half of a file's scans and measured on the other half, the peaks it flags
  are noise. In a second data set it flags 10 % of the list: part of those
  peaks stand on real signal, but their m/z repeats little more often than
  by chance. Files with a baseline near zero mostly keep their lists: in a
  third data set the rule flags nothing. Of ten other such files, six
  together lose 0.2 % of their peaks, three lose 0.5 %, and one in positive
  mode loses 10.8 %. The
  heights, areas and signal-to-noise of the peaks that stay do not change
  (`docs/user/how-it-works/peak-detection.md`, *Height Above the Baseline
  (TOF)*). A file detected before keeps its flags until its peaks are
  detected again, or until `reflag_tof_weak_peaks` flags them in place.
