- **The web server image runs the current stable nginx, 1.30.9.** It was built
  on nginx 1.27, which has had no security fixes since April 2025. The new
  base brings nginx's fixes since then, among them ones for HTTP/2 and for the
  way the documentation pages are served, and newer OpenSSL. The released images
  now also include the security updates Alpine has published since the base
  image was made.
