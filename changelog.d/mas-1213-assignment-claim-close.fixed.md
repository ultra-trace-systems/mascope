- **A cancelled assignment returns its database connection.** A peak
  assignment stopped part way released its sample's claim but left its
  connection checked out of the pool until garbage collection. It now closes
  it as it releases the claim, and drops a connection whose unlock failed
  rather than pooling it with the lock still held.
