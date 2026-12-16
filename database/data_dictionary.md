# 🗄️ SQL Database Snapshot (Zenodo)

This README documents the relational schema released with the replication package of:

**When AI Models Become Dependencies: Studying the Evolution of Pre-Trained Model Reuse in Downstream Software Systems**.

The database integrates:

- downstream GitHub repository metadata,
- development history (commits/issues/pull requests/discussions/releases/tags),
- PTM static-analysis evidence,
- file/release PTM snapshots,
- and release-line PTM change outcomes.

The library baseline, including dependency snapshots, change events, import evidence, and manual validation records, is provided separately in the accompanying replication package.

## Using the revised snapshot

Import the 23 SQL files into an empty MariaDB database. The files recreate the tables they define. We tested the snapshot with MariaDB 10.6.22.

For RQ1, use the 2,814 rows with `is_study_pair = 1` in `release_line_model_changes`. The table retains all 4,431 adjacent pairs so readers can trace the release histories. The study pair IDs match `id` in `final_repo_release_pairs.csv` and `event_id` in `rq1_ptm_changes.xlsx`.

```sql
SELECT COUNT(*) AS study_pairs,
       SUM(added_count + removed_count + migrated_count > 0) AS changed_pairs,
       SUM(added_count) AS additions,
       SUM(removed_count) AS removals,
       SUM(migrated_count) AS migrations,
       SUM(introduced_model_count) AS introductions,
       SUM(disappeared_model_count) AS disappearances
FROM release_line_model_changes
WHERE is_study_pair = 1;
```

The query returns 400 changed pairs out of 2,814, with 1,279 additions, 78 removals and 45 migrations. The same pairs include 522 ID introductions and 52 disappearances.

- **References.** The change counts incorporate the manual review. Repeated IDs represent separate references. Match the source and target of each migration by position in `migrated_from_model_ids` and `migrated_to_model_ids`.
- **Distinct IDs.** `introduced_model_ids` lists IDs seen for the first time in the release line, excluding IDs already present at its first release. A returning ID does not count again. `disappeared_model_ids` lists IDs whose last reference disappeared between the two releases. The corresponding count fields give the lengths of these sorted lists. Both measures include migration endpoints.
- **File snapshots.** The archive keeps the original table name `reused_files_model_snapshots`. Of the 7,626 rows, 7,604 match the companion `ptm_snapshots.csv` by `id`. The SQL table retains 22 additional original snapshots with no PTM references. The CSV also includes releases outside the archive. A file with no detected references has `model_count = 0` and `model_id = [null]`.
- **Review evidence.** Each entry in `review_case_ids` corresponds to the same position in `model_id`. A case ID identifies a reference recovered during review. We restored 137 references across 36 existing and 22 additional snapshots. The additional snapshots use negative IDs shared with the CSV. Their original file and commit keys are unavailable, so `file_id` and `commit_id` are null. Use `review_file_id` for the CSV file key and `file_path` and `file_sha` for the source file.

## 📋 Data Dictionary

| table_name | granularity | description |
|---|---|---|
| `models` | model | Canonical PTM records (HF identity, author, popularity, timestamps, pipeline/library metadata). |
| `owners` | GitHub owner | Repository owner entities (user/org), unique by `owner_id`. |
| `downstream_repos` | repository | Core set of downstream repositories analyzed for PTM reuse. |
| `branches` | repository-branch | Branch metadata and tip-commit linkage used for release-line inference. |
| `commits` | repository-commit | Commit history with message, author/committer, verification, and diff stats. |
| `commit_comments` | commit-comment | Review/discussion comments attached to commits with file/line context. |
| `discussions` | repository-discussion | GitHub Discussions metadata, content, answer status, and reactions. |
| `downstream_repo_info` | repository snapshot | Repository-level metadata (language, stars, forks, visibility, license, etc.). |
| `issues` | repository-issue | Issues (and issue-like PR entries) with lifecycle, labels, assignees, and reactions. |
| `issue_comments` | issue-comment | Comment-level issue discussion data with author/timestamp/reactions. |
| `pull_requests` | repository-PR | Pull request lifecycle and merge/diff/review statistics. |
| `pull_requests_to_commits` | PR-commit link | Many-to-many mapping between pull requests and commits. |
| `releases` | repository-release | Release metadata (tag, timestamps, body, author, assets, links). |
| `release_line_model_changes` | release-pair-in-line | PTM reference additions, removals and migrations, distinct ID introductions and disappearances, adoption flags and study inclusion. |
| `release_lines` | release-in-line | Assignment of releases to inferred release lines with first-parent order (`fp_index`). |
| `reused_files` | repository-file | Candidate downstream files containing PTM reuse evidence. |
| `reused_files_model_snapshots` | file-release snapshot | PTM IDs and names, call sites, file paths and hashes, and review case IDs for recovered references. |
| `reused_files_to_releases` | file-release link | Mapping of reused files to release snapshots with path/SHA/size/download fields. |
| `signatures` | signature pattern | PTM usage signatures (import/call patterns) used in downstream repository collection by GitHub Search Code and static matching. |
| `reused_files_signature_matches` | file-signature match | JSON-backed static-analysis evidence for signature hits in files during data collection at recent version of repositories. |
| `reused_files_to_models` | file-model usage | Normalized file-to-model linkage with matched signature and location fields during data collection at recent version of repositories. |
| `signatures_to_reused_files` | signature-file link | Mapping between signatures and reused files during data collection at recent version of repositories. |
| `tags` | repository-tag | Tag metadata and linkage to commits/releases. |
