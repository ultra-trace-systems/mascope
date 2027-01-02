- **Ionicon PTR-TOF files can be imported.** An `.h5` file that Ionicon's
  acquisition software IoniTOF wrote is converted beside Tofwerk's `.h5` files.
  Mascope tells the two apart by what is in the file. The start time, the UTC
  offset and the mass calibration are the file's own, and its peak areas are in
  the unit of a Tofwerk file's. A file whose instrument switched its reagent ion
  is converted whole, and its status detail under **Raw files** names the
  reagents its spectrum pools (`docs/user/how-it-works/index.md`, *Reading an
  Ionicon PTR-TOF file*).

  An `.h5` file that lost its attributes when a program copied or repacked it is
  refused as before, with a message that names every one that is missing.
