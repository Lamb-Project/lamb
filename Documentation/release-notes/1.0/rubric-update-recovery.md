# Rubric edits in two windows

The editor and command clients send the revision they read. A second save of the same content returns the committed copy. If another window saved different content first, LAMB leaves it in place and the editor keeps the unsaved changes for comparison or copying. Existing API clients can include the revision from GET with their PUT. Older clients without it only detect changes during the request.
