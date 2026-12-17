# Patches

Patch files for changes that are also committed in the history. They are kept for
review and for applying on another checkout.

- `pterorelay-custom-triggers.patch`: the custom trigger work (commit `d844578`),
  made against `110baac`. Apply it with `git am` on that commit, not on later
  branches, where the changelog has changed.
