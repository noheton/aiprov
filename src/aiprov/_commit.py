"""Commit this source tree was archived from. `git archive` (and GitHub archives) substitute the placeholder
through export-subst (issue 82); in a plain checkout it stays unsubstituted and is read as unknown."""
COMMIT = "$Format:%H$"
