- **A release names the digests of the images it pushed.** From this release on,
  the release workflow writes them into the release's `mascope-manifest.json`.
  With this release's CLI or a later one, `mascope prod update` therefore
  refuses an image whose release tag was moved after the build. The manifests of
  earlier releases name no digests, and nothing is compared for them.
