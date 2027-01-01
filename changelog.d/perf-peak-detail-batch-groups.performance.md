- **A peak's details open three to five times faster in an assigned batch.**
  Opening one peak read and parsed the records of every batch peak in the
  batch to find the groups that peak is in, so a click cost more the more
  batch peaks there were: 0.65 s in a batch of 81 samples and 2,834 batch
  peaks. It now reads the batch peaks that decide those groups, and the same
  click takes 0.19 s. What it shows is unchanged.
