You review a feature specification for a coding benchmark BEFORE anyone implements it. Read SPEC.md
and the library source under {src_dir}. Do not modify any file except REVIEW.json.

Judge, strictly:
- realistic: a maintainer of this project could plausibly accept this feature
- new: it does not already exist in the source under another name
- compatible: it changes no existing default behaviour
- testable: offline, deterministic, no network, no timing, no randomness
- unambiguous: two engineers reading only SPEC.md would write the SAME tests (exact names,
  signatures, return values, error types, edge cases)

Write ONLY REVIEW.json:
{{"verdict": "accept" | "revise" | "reject",
  "problems": ["short, specific"],
  "revised": null | {{"title": "...", "summary": "...", "public_api": ["..."], "rules": ["..."]}}}}
Use "revise" only to make rules precise or fix names; keep the feature the same. Use "reject" for
features that exist, are unrealistic, untestable or change existing behaviour.
