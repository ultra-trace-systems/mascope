- **An update refuses an image that is not the one the release built.** A
  release's manifest can now name the digest of each image it pushed
  (`mascope prod manifest --image NAME@sha256:...`). When it does,
  `mascope prod update`, by hand or with `--auto`, compares the images it
  pulled with those digests and stops on a mismatch before it recreates any
  container, and `--auto` holds the release as it does after a failed update.
  A manifest without digests updates as before.
