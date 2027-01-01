- **The sidebar says when new samples match a batch's filter.** A batch built
  from a filter shows an orange number at the end of its row in the outline:
  how many samples a refresh of the batch would add, among the instruments you
  can see. It is counted when the dataset is opened in the outline and again
  once the batch is refreshed. `GET /api/sample/batches/refresh/counts` answers
  the same counts for a dataset (#4108).
