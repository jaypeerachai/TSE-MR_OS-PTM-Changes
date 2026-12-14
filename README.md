# Replication Package

## 🧠📦 When AI Models Become Dependencies: Studying the Evolution of Pre-Trained Model Reuse in Downstream Software Systems

This repository contains the replication package for a study submitted to IEEE Transactions on Software Engineering (TSE) on how downstream developers change their use of pre-trained models (PTMs) over time and what reasons they document for those changes.

> [!TIP]
> To reproduce the analyses offline, install the Python packages under **Environment setup** and start at **Step 4** of **Reproducing the study**. The released data include the inputs from Steps 1–3.

---

## 📝 Abstract (short version)

Software systems increasingly depend on pre-trained models (PTMs). However, it remains unclear how developers maintain these dependencies over time and which practices they share with traditional library maintenance. We track additions, removals, and migrations of references to open-source Hugging Face PTMs in Python loading calls across consecutive releases.

Our dataset covers 4,988 releases from 323 GitHub repositories. We detected 1,402 PTM reference changes in 400 of the 2,814 release pairs analyzed (14.21%). In the first year of observed dependency age, additions accounted for a larger share of PTM changes than library changes, and the mean removal frequency was about 60% lower for PTMs. Developers documented library changes more often. Among documented changes, they gave a reason more often for PTMs. Evaluation and testing accounted for the largest share of PTM changes with a documented rationale.

---

## 🗂️ What is in this package?

- **Online appendix**
- **Validation, annotation, and qualitative analysis workbooks**
- **Data files and result figures**
- **Database documentation and archive link**
- **Source code**

---

## 🧭 Repository structure

```text
.
├── README.md
├── online_appendix.pdf
├── 📊 data_analysis/
│   ├── result_figures/
│   ├── manual_inspection_on_samples_for_ptm_mapping_fp.xlsx
│   ├── rq1_migration_manual_validation_ptm.xlsx
│   ├── rq1_removal_manual_validation_ptm.xlsx
│   ├── rq1_manual_validation_lib.xlsx
│   ├── rq2_manual_validation_lib.xlsx
│   ├── rq2_annotation_lib.xlsx
│   ├── rq2_annotation_ptm.xlsx
│   ├── rq2_qualitative_lib.xlsx
│   └── rq2_qualitative_ptm.xlsx
├── 📁 data_files/
│   ├── final_repo_release_pairs.csv
│   ├── library_import_inputs.zip
│   ├── library_snapshots.csv
│   ├── ptm_snapshots.csv
│   ├── release_line_library_change_events_after_validation.csv
│   ├── release_line_library_change_overview_after_validation.csv
│   ├── rq1_lib_changes.xlsx
│   ├── rq1_library_history.csv
│   ├── rq1_ptm_changes.xlsx
│   └── rq1_release_metrics.csv
├── 🗄️ database/
│   ├── README.md
│   └── data_dictionary.md
└── 🔧 src/
    ├── requirements.txt
    ├── 📚 libs/               # Library collection, validation, and sampling
    ├── 🤖 ptms/               # PTM collection, change detection, and validation
    ├── 📈 stat_tests/         # RQ1 statistical analyses
    └── ⚙️ utils/              # Shared utilities
```

### 📁 Folder guide

- **[online_appendix.pdf](online_appendix.pdf)** describes dataset construction and validation (A–C), the comparison by dependency age and within projects (D), comparisons by PTM task and project size (E), and the study samples and library weights (F).
- **[data_analysis/](data_analysis/)** contains manual validation decisions, documentation and rationale annotations, qualitative coding, and [Figures 6–11](data_analysis/result_figures/).
- **[data_files/](data_files/)** contains the release pairs, snapshots, saved import evidence, change records, and inputs for the statistical analyses.
- **[database/](database/)** documents the database and links to the [SQL archive on Zenodo](https://doi.org/10.5281/zenodo.19312247).
- **[src/ptms/](src/ptms/)** collects project histories, extracts PTM references, and detects and validates changes.
- **[src/libs/](src/libs/)** tracks library declarations, checks imports, applies manual corrections, and reproduces the RQ2 sample.
- **[src/stat_tests/](src/stat_tests/)** implements dependency-age matching, paired tests, growth analysis, and conditional logistic regression for RQ1.
- **[src/utils/](src/utils/)** contains shared database, API, and file utilities.

---

## ⚙️ Environment setup

### 🐍 1) Python

We tested the offline analyses with Python **3.10.12**. Run the commands from the package root, the directory containing this README.

### 📥 2) Install dependencies

```bash
python3.10 -m venv .venv
source .venv/bin/activate
python -m pip install -r src/requirements.txt
```

With the released files, Steps 4–7 run offline without a database, repository clones, or API tokens.

### 🔐 3) Database and API configuration for fresh collection

The collection scripts use MySQL, local repository histories, and API access. See [database/README.md](database/README.md) for the archived database.

Use `src/config.json` for the settings below. The database utility also accepts a configuration path in `MODEL_UPDATE_DB_CONFIG`.

```json
{
	"db": {
		"host": "localhost",
		"port": 3306,
		"user": "<your_user>",
		"password": "<your_password>",
		"database": "model_changes",
		"folder": "raw_data"
	},
	"gh": {
		"api": ["<github_token_1>"]
	},
	"hf": {
		"api": ["<huggingface_token_1>"]
	}
}
```

#### Obtaining API tokens

- **GitHub token** — Visit [github.com/settings/tokens](https://github.com/settings/tokens) and create a personal access token with read access to public repositories.
- **Hugging Face token** — Visit [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) and create a read-only API token.

> [!NOTE]
> Some collection scripts are interactive and may ask you to pick a token at runtime.

> [!WARNING]
> Repositories may be deleted, metadata may change, and API rate limits may interrupt collection. To reproduce the published results, use the released artifacts in [data_files/](data_files/).

---

## 🔁 Reproducing the study

Steps 1–3 describe how we collected the data. To reproduce the published results, use the files in [data_files/](data_files/) and [data_analysis/](data_analysis/) and run Steps 4–7 from the package root. Generated files go into `results/`.

1. **Collect downstream repositories, metadata, and development histories.** The scripts in `src/ptms/collect_*.py` collect releases, tags, commits, issues, pull requests, and comments. We filtered candidates with `preliminary_filter_repos.py` and `release_filtering.py` and mapped PTM loading calls with `static_analysis_fp_mapping.py`. The [mapping workbook](data_analysis/manual_inspection_on_samples_for_ptm_mapping_fp.xlsx) records the review of 383 files.

2. **Extract release lines and map files to releases.** We used `extract_reached_branches.py`, `extract_release_lines.py`, and `extract_file_to_releases.py`. The file [final_repo_release_pairs.csv](data_files/final_repo_release_pairs.csv) identifies the 2,814 consecutive release pairs analyzed across 451 release lines in 310 projects.

3. **Build PTM snapshots across files and releases.** We used `extract_files_to_model_snapshots.py` and `extract_file_to_model_snapshots_for_releases.py`. In [ptm_snapshots.csv](data_files/ptm_snapshots.csv), `file_path` and `file_sha` identify the source file and its revision. The entries in `review_case_ids` follow the order of `model_id`.

4. **Detect and validate PTM changes.** The database script `detect_release_line_model_changes.py` compares reference counts for each PTM ID in consecutive releases. It records when an ID first appears in a release line and when its last reference disappears. Adding another reference to a known ID counts as an addition. A migration requires evidence that one ID replaced another in the same role.

   Run the offline check below. Omit `--output` to check the counts in memory. To export a workbook, choose a new filename each time.

   ```sh
   mkdir -p results
   python src/ptms/apply_ptm_validation.py --output results/rq1_ptm_changes.xlsx
   ```

   - The [removal workbook](data_analysis/rq1_removal_manual_validation_ptm.xlsx) records 119 apparent removals, including 41 false removals.
   - The [migration workbook](data_analysis/rq1_migration_manual_validation_ptm.xlsx) records 45 confirmed migrations across 25 release pairs.
   - The script reproduces [rq1_ptm_changes.xlsx](data_files/rq1_ptm_changes.xlsx) with **1,279 additions, 78 removals, and 45 migrations**. Use the last row for each release pair (`event_id`) to see all PTM references in the later release.

5. **Construct and validate the library baseline.** In `src/libs/`, `data_collection.py` reads `requirements.txt`, `Pipfile`, `pyproject.toml`, and `environment.yml`. The detector in `change_detection.py` compares declarations across releases and excludes version-only updates. When an addition and removal occurred in the same file and commit, `migration_validation.py` checked the candidate against the [saved list of library pairs](src/libs/libpair/analogous_pairs.csv). It accepted 58 of 397 candidates. Other pairs remained separate additions and removals.

   The two `release_line_library_change_*_after_validation.csv` files describe this initial migration check. Run the import checks and manual corrections next.

   ```sh
   python src/libs/import_validation.py --events data_files/release_line_library_change_events_after_validation.csv --output results
   python src/libs/apply_library_validation.py --ledger results/library_event_ledger.csv --output results
   ```

   - **Import checks.** Of 13,436 changes, 5,451 had matching Python imports. Additions require evidence in the later release, removals in the earlier release, and migrations on both sides.
   - **Manual review.** The [RQ1.1 workbook](data_analysis/rq1_manual_validation_lib.xlsx) covers 280 removal candidates and 10 migrations. We identified 117 false removals and six missed migrations. The script removes linked additions for declarations that moved between files. It writes `corrected_library_event_ledger.csv` for Step 6 and `library_candidates_rq2.csv` with 5,212 candidates for Step 7.
   - **Optional fresh scan.** To scan local Git clones under `OWNER/REPO`, install `fawltydeps==0.20.0` and `isort==9.0.2` with Python 3.10 and add `--repos /path/to/clones` to the import command. Both modes use the release-specific mappings in `library_import_inputs.zip`.

6. **Run the RQ1 statistical analyses.** The scripts read the packaged PTM workbook and the corrected library data from Step 5.

   ```sh
   python src/stat_tests/rq1_dependency_age.py --ledger results/corrected_library_event_ledger.csv --output results
   python src/stat_tests/rq1_wilcoxon_test.py --input results --output results
   python src/stat_tests/rq1_growth_sign_test.py --output results
   python src/stat_tests/rq1_temporal_wilcoxon_test.py --output results
   python src/stat_tests/rq1_cooccurrence_regression.py --ledger results/corrected_library_event_ledger.csv --output results
   ```

   **RQ1.1.** The scripts compare PTM and library changes within the same project, release line, and dependency-age group (Table II and Appendix D). Use [rq1_lib_changes.xlsx](data_files/rq1_lib_changes.xlsx) to check the library counts in Table II.

   **RQ1.2.** The scripts use [release metrics](data_files/rq1_release_metrics.csv) to track PTM reference growth over time and examine how often developers add PTM references and libraries together.

7. **Reproduce the RQ2 sample, coverage rates, and qualitative analysis.** The script sorts candidates by event ID before sampling with a fixed random seed. Omitting `--candidates` rebuilds the candidates from the packaged evidence.

   ```sh
   python src/libs/sampling_rq2.py --candidates results/library_candidates_rq2.csv --output results
   ```

   **Library sampling (Appendix F.2).** We grouped candidates by original change type and whether they already had annotations. The initial draw included all 124 previously annotated candidates. The [sampling review workbook](data_analysis/rq2_manual_validation_lib.xlsx) links these cases and records the checks for file moves and missed migrations.

   | Output in `results/` | Contents |
   | --- | --- |
   | `initial_sample.csv` | 358 candidates drawn from 5,212, including all 34 identified migrations |
   | `selected_events.csv` | 358 validated changes with case IDs and weights, comprising 214 additions, 108 removals, and 36 migrations |
   | `sampling_strata.csv` | Population, initial, retained, and final counts, estimated eligible totals, and weights for the six sampling groups |

   File moves accounted for 26 false removals and seven apparent additions in the initial draw. We retained 325 cases and drew seven more eligible additions and 26 more eligible removals. Two sampled removals became migrations and kept their original removal-group weights. Use `sampling_event_id` to trace these cases.

   Each group’s weight equals its estimated eligible population divided by its final sample size. For example, among previously unannotated removal candidates, 53 of 71 initially drawn were eligible. The weight is `(1,602 × 53 / 71) / 79 ≈ 15.14`. Use the full precision of `sampling_weight` for event rates.

   **Documentation and rationale (Appendix F.1, Table 8).** In both annotation workbooks, `doc_overview` has one row per change. For PTMs, `model_change_event_row_id` links to `id` in `rq1_ptm_changes.xlsx`. For libraries, match `Case ID` and `event_id` to `case` and `event_id` in `selected_events.csv`. Run the following from the package root to calculate the three event rates.

   ```sh
   python - <<'PY'
   import pandas as pd

   ptm = pd.read_excel("data_analysis/rq2_annotation_ptm.xlsx", sheet_name="doc_overview")
   lib = pd.read_excel("data_analysis/rq2_annotation_lib.xlsx", sheet_name="doc_overview")
   sample = pd.read_csv("results/selected_events.csv")
   lib = lib.merge(sample[["case", "event_id", "sampling_weight"]],
                   left_on=["Case ID", "event_id"], right_on=["case", "event_id"],
                   how="left", validate="one_to_one")
   assert len(lib) == len(sample) == 358 and lib["sampling_weight"].notna().all()
   ptm["sampling_weight"] = 1

   for name, changes in [("PTM", ptm), ("Library", lib)]:
       weight = changes["sampling_weight"]
       documented = weight[changes["Doc?"]].sum()
       explained = weight[changes[f"{name}-specific rationale?"]].sum()
       print(name, f"{documented / weight.sum():.2%}", f"{explained / weight.sum():.2%}",
             f"{explained / documented:.2%}")
   PY
   ```

   | Dependency | Documented | With rationale | With rationale among documented changes |
   | --- | ---: | ---: | ---: |
   | PTM | 47.22% | 31.81% | 67.37% |
   | Library | 71.61% | 27.45% | 38.33% |

   Use **unweighted counts** for release pairs and artifacts. A pair counts as documented if any change is documented. Count each artifact once per metric.

   **Qualitative analysis.** Follow the artifact IDs to `note_of_raw_text_with_urls` for PTMs or `raw_text_with_url` for libraries. Only explanations specific to the dependency change enter the taxonomies. One artifact can yield several key points. Count each change once per theme, even if multiple artifacts explain it.

   - [PTM workbook](data_analysis/rq2_qualitative_ptm.xlsx) — 308 key points, 79 codes, 20 sub-themes, and five themes covering 446 changes. Use `Latex ID` in `themes` to match Table III.
   - [Library workbook](data_analysis/rq2_qualitative_lib.xlsx) — 95 key points, 24 codes, and six themes covering 83 sampled changes. Use the unweighted sample counts in `theme` for Table IV.

---

## 📌 Notes on reproducibility

- API snapshots can drift over time (deleted/private repos, updated metadata, rate limits).
- Re-running collection today may not produce byte-identical raw data.
- The PTM analysis measures changes to downstream references. An upstream weight update under the same ID can leave every reference count unchanged.

---

## 👥 Authors

- Peerachai Banyongrakkul  
- Mansooreh Zahedi 
- Christoph Treude 
- Haoyu Gao 
- Patanamon Thongtanunam

---

## 📚 Citation

If you use this package, please cite our paper:

```text

```

---

