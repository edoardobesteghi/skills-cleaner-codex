# Skills Cleaner for Codex

> **[amebahead](https://github.com/amebahead) created the original [Skills Cleaner for Claude Code](https://github.com/amebahead/skills-cleaner).** Full credit for the idea and the workflow for listing skills, searching by name, profiling usage, and reviewing duplicates belongs to amebahead.

This community adaptation brings that workflow to Codex. It uses Python to read Codex skill directories and local activity records, and it can archive a selected skill so you can restore it later.

## Install

Requires Git and Python 3.9+ on macOS or Linux. Clone this repository, then run the local installer. You can also open the cloned project in Codex to use the repository-scoped skill directly.

```sh
git clone https://github.com/edoardobesteghi/skills-cleaner-codex.git
cd skills-cleaner-codex
sh Installa-Skills-Cleaner.command
```

The standalone installer writes to `~/.agents/skills/skills-cleaner`. Use `--directory PATH` for a different skills directory. Re-running it verifies the existing files. If an older or customized copy exists, move it aside before installing the new version.

## Use in Codex

- `Use $skills-cleaner to find skills with duplicate instructions.`
- `Use $skills-cleaner to show observed skill usage over the last week.`
- `Use $skills-cleaner to search for skills related to presentations.`

To run the CLI directly after installing:

```sh
python3 ~/.agents/skills/skills-cleaner/scripts/cleaner.py duplicates --threshold 70
python3 ~/.agents/skills/skills-cleaner/scripts/cleaner.py profile --period week --html usage.html
```

The inventory includes project, personal, managed and system definitions and locally cached plugin versions. Cached versions can be inactive. Identical instructions can still have different scripts or resources. A duplicate report is read-only. Archiving requires an exact local skill path and `--confirm`. The CLI prints a restore command.

The profile reads local Codex activity metadata from SQLite or compatible JSONL session logs. It covers all local projects and counts observed reads, explicit selections and distinct sessions. Counts depend on the available logs. Token usage and duration cannot be attributed to individual skills. Exported reports contain local paths and usage information.

## Verification

Run `python3 -m unittest discover -s tests -v` from the repository root. The tests use temporary directories and synthetic history records.
