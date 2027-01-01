- **Help cards show names as text.** The help cards of the sample browser's
  Datasets, Batches and Samples lists name the open workspace, dataset or
  batch. A name written with HTML markup was rendered as markup in the card
  for every member who hovered the list with help mode on. The name is now
  escaped, and a lint rule refuses any new `v-html` in the frontend.
