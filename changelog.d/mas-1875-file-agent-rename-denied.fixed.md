- **The File Agent says when it may not rename files in the watched folder.**
  It renames each new file to its own name to tell that the file is
  complete. In a folder its account could read but not modify, it waited
  forever, uploaded nothing and logged nothing about it. It now logs
  an error that names the folder and the Modify right to grant, and uploads
  the waiting files once the right is there (#4248).
