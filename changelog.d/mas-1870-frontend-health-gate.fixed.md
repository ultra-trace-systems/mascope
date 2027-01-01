- **An update that leaves the web server down is reported as failed.** Both
  `mascope prod update` and the update timer now wait for the frontend as well
  as the backend to report healthy before they delete the previous release's
  images; the manual update used to wait for neither. When one does not come
  up, the manual update exits 1 and the timer holds the release and exits 2,
  with the old images still on disk. The frontend container has a healthcheck
  for it, which `mascope prod doctor` reports too (#4242).
