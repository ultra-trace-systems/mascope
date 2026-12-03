- **The hosting guide's egress allow-list names GitHub's release download
  host.** `github.com` redirects the download of a release's manifest to
  `release-assets.githubusercontent.com`, which the list left out. At a site
  that allowed only the listed names, a wheel install's unattended update
  could not read the manifest and exited with an error every night. The
  list now names the host, says what fails without it, and points to
  GitHub's own list, since the host has moved before.
