# Run logs

The full conversation logs (`records.jsonl`), model call logs (`llm_calls.jsonl`) and manifests of the runs the paper
reports are too large for git. They are in one archive, `foodpath-eval-runs.tar.gz` (53 MB, 31 runs), attached to the
GitHub release.

```bash
# from the repository root
tar -xzf foodpath-eval-runs.tar.gz -C evaluation
shasum -a 256 -c foodpath-eval-runs.tar.gz.sha256      # optional
PYTHONPATH=backend python -m evaluation.paper_numbers  # rebuilds evaluation/reports/paper-numbers.md
```

Without the archive, everything except the run logs is already in the repository: the test cases
(`evaluation/personas/`), the per-place check results (`evaluation/checks/`), the rows a person reviewed
(`evaluation/human/`) and the reports (`evaluation/reports/`). Which run feeds which number is in `INDEX.md`.

In the runs where a chat model was given the directory of nearby food places (system names with `+data`), that
prompt is replaced by a placeholder giving its length: the directory is built from Indiana 211 records, which are not
redistributed. Token counts and timings are unchanged, and so is every reported number.

Run names keep their original ids; `all-<run>` is a run joined over the whole test set (218 untyped and 436 typed
cases, `evaluation/merge_all.py`).
