# WeChat_control Skill package

This directory contains the portable Skill entrypoint and a bundled compatibility snapshot.

## Working inside the repository

The active project implementation is at the repository root:
- runtime: scripts/
- tests: tests/
- configuration: config/
- current documentation: docs/

The copied scripts/, tests/, config/, and docs/ inside this package are distribution snapshots. They are not authoritative for the active repository runtime and may be older. Do not load, test, or synchronize the entire bundle during ordinary repository work.

Start with repository AGENTS.md and docs/REPO_MAP.md, then load only the relevant root documentation and source ranges.

## Using the Skill as a standalone package

The Skill entrypoint is SKILL.md. The selected documents under docs/ provide the bundled reference material. Verify any described behavior against the version of code actually being used.

The workflow is draft-only. Publication, scheduled publication, and fan mass-send are not supported Skill actions.
