// Per-request override for operations that legitimately take long on large
// inputs (e.g. creating a target collection computes ion/isotope patterns for
// every new compound). Pass as `timeout` in the request config. In a file of
// its own, so a store can name it without loading the http client.
export const API_SLOW_RESPONSE_TIMEOUT = 300_000 // 5 minutes
