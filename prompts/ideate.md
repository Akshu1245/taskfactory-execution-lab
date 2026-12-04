You are designing feature-development tasks for a coding benchmark built on the repository in
this directory ({repo}, checked out at commit {base_commit}). Read the source in {src_dir} first.

Propose {n} NEW features. Hard rules for every feature:
- It does not exist in this repository (search the code for its names before proposing it) and it
  is a natural next feature a maintainer could accept. No bug fixes, no refactors, no renames.
- One feature per category below, rotating through them; never two features in the same category
  until every category has one.
- Implementable in 40-250 lines of library code, in {src_dir} only, with no new dependencies.
  Prefer features with real logic and interactions (several rules, edge cases, error paths,
  interplay with existing options or commands) over thin wrappers: a strong engineer should need
  to read the existing code to get it right.
- Fully testable with pytest offline: no network, no real credentials, no timing, no randomness.
- Not security-exploit related. Not a change to existing default behaviour that existing tests check.
- Exact public API: every new function, class, parameter, flag or error the tests will use, with
  signatures and the exact error type. Behaviour rules must be precise enough that two engineers
  would write the same tests.

Categories:
{categories}

Write ONLY a JSON array to the file IDEAS.json in this directory (no other files), each item:
{{"id": "kebab-case-slug", "category": "<category key before the colon>", "title": "...",
  "summary": "2-3 sentences: what and why a user wants it",
  "public_api": ["exact signature or name", ...],
  "rules": ["precise behaviour rule incl. edge cases and exact error type/message parts", ...],
  "files": ["src/... files it will touch"]}}
