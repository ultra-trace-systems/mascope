- **The sample table keeps a layout changed after Reset.** Pressing **Reset**
  in the sample table's column picker left every later change, a column added
  or removed, a header moved or a new sort, unsaved: after a reload the table
  was back to the server's defaults. Such a change is saved again
  (mascope#4054).
