# Instructions for repository work

Use English for all repository content: code identifiers, comments, filenames,
documentation, command output, error messages and test descriptions.

Before changes or code review, read [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md).
Use its relevant product contracts and lifecycle checks when planning,
implementing and reviewing work. Read the selected backlog item's instructions
as well; planned behavior is not evidence that a feature already exists.

For code changes, review both the diff and the affected end-to-end flow. Challenge
demo-specific assumptions with focused fixtures. Complete the guide's
understandability review before declaring implementation complete. Keep work
scoped: unrelated known gaps belong in the backlog, not incidental refactoring.

In the final report state: contracts checked; actual test results, separating
product/unit tests, acceptance-harness tests and real Podman/systemd
verification; verification gaps; the understandability review outcome; what
became simpler; and what complexity was added and why it is necessary. Never
substitute older lab results for verification of the current change.
`acceptance/RESULTS.md` holds only the latest real results; older evidence stays
in the git history.

Keep the guide's contracts and known-gap references current when behavior changes.
Add meaningful regression coverage for fixed gaps; documentation alone is not a
regression gate. Use existing test/CI conventions. For documentation-only changes,
check consistency, relative links and `git diff --check`; runtime tests are not
required unless the documentation change depends on unverified runtime behavior.

## Simplicity is an acceptance criterion

Optimize for an operator with limited Linux experience and a developer
with basic Python knowledge. A working solution is not complete if its
ordinary use or maintenance requires unnecessary concepts or steps.
A moderately experienced Python developer must be able to understand,
debug, change and test the solution without relying on an advanced AI agent.

- Start the operator's work on a working Oracle Linux 9 server. The site
  installs the OS, configures storage and networking, and provides access
  to approved OS packages. An administrator with limited Linux experience
  should be able to prepare the server for the product, install it and
  verify HTTPS using the printed manual without coaching or an AI agent.
- Implement current, explicitly supported requirements. Do not add
  flexibility, extension points or configuration for hypothetical needs.
- Prefer one supported way to perform each ordinary task. Additional
  modes, fallbacks and automatic detection need a concrete current use case.
- Keep one authoritative source for each value. Do not persist information
  that can be reliably obtained from existing authoritative state unless
  correctness or recovery requires it.
- Before the first customer installation, do not add migration code,
  old-format detection or compatibility aliases.
- Prefer explicit data and ordinary control flow. Introduce an abstraction
  when it makes the current code easier to understand or change, not merely
  to prepare for future reuse.
- Use `argparse` for Python commands with options or subcommands. Reuse the
  project's existing argument conventions (`deployment/arguments.py`) where
  they apply. Keep substantial Python logic in `.py` files so developers can
  find and test it directly. When a delivery requirement calls for embedded
  code, identify the workflow that requires it in the review.
- Validate at the boundary where information becomes trusted. Reuse shared
  checks; additional checks must protect a distinct failure boundary.
- Preserve required security, data retention and interruption/retry behavior.
  A finding alone does not require automated recovery. For unusual failures,
  weigh the evidence, consequences and recovery options against the ongoing
  cost of extra state and branches. Follow section 6 of the review guide.
  Only the product owner can accept a new risk or relax a requirement.
- Treat proposed mechanisms in plans as proposals unless explicitly decided.
  Distinguish required outcomes from implementation choices.

For each new configuration file, setting, persistent state record, operating
mode or architectural abstraction, briefly identify the current requirement
it serves and why a simpler existing mechanism is insufficient. Answer the
question "What concretely stops working if we do not build this now?" with a
need the product owner has decided, and name where that decision is recorded.

Before declaring completion, in addition to the guide's understandability
review, review one ordinary operator task and one likely developer change.
Compare the whole affected flow before and after the change. Name the
decisions, files and state a developer must follow. Remove unnecessary steps
and indirection within scope, including earlier ones the change makes redundant.

Do not optimize for minimum line count or minimum diff at the expense of
clarity. Do not introduce a framework or a new review document to satisfy
these instructions.

## Source code comments and documentation

Do not reference backlog items, internal task numbers, work packages,
implementation phases, product owner decisions or their dates in
source code comments or docstrings.

Source code must be understandable without access to the project's
backlog or development history. Explain the current behavior, the
reason for a decision or a non-obvious constraint directly.

Preserve important explanations of security, data retention,
validation order and recovery requirements. Remove comments that
merely repeat the code or describe completed implementation work.

Keep references to backlog items and implementation history in
the backlog, commit messages and relevant project documentation.

This rule applies to product code, scripts, configuration examples,
templates, demo applications, tests and the acceptance harness.
Technical identifiers, protocol versions, standards, external
references and numbers that describe current behavior are allowed.
