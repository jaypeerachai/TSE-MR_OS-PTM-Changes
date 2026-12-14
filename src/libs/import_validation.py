"""
Check declared libraries against Python imports in each release.

Run without arguments to replay the saved FawltyDeps evidence. Use --output
to save the results, or --repos to scan the same commits in local clones.
For a fresh scan use Python 3.10, fawltydeps==0.20.0 and isort==9.0.2.
Both modes use the package-to-module mappings saved for each release.

library_import_inputs.zip contains the events and their original study IDs,
the Python path exclusions, and one record per release. Each record includes
the Git commit, mappings, local package information and one example location
for each distinct set of relevant import paths reported by FawltyDeps.

The input events have passed migration validation. Manual corrections for
file moves and missed migrations are applied after this step.
"""

import argparse
import ast
import csv
import json
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from packaging.utils import canonicalize_name


DATA_FILES = Path(__file__).resolve().parents[2] / "data_files"
INPUTS = DATA_FILES / "library_import_inputs.zip"
PAIR_FIELDS = ("repo_id", "release_line_id", "prev_release_id", "curr_release_id")
CHANGE_TYPES = {"added": "addition", "removed": "removal", "migration": "migration"}


def get_imports(content, path, config):
    """Keep the qualified names at locations identified by FawltyDeps."""
    from fawltydeps.extract_imports import parse_code
    from fawltydeps.types import Location

    tree = ast.parse(content, filename=path)
    detected = {(item.source.lineno, item.name) for item in
                parse_code(content, source=Location(Path(path)), local_context=config)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [[item.name] for item in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [[node.module] + [f"{node.module}.{item.name}" for item in node.names if item.name != "*"]]
        else:
            continue
        for paths in names:
            root = paths[0].split(".")[0]
            yield node.lineno, paths, (node.lineno, root) in detected


def scan_release(repo_root, release, excluded):
    """Read tracked Python files at the recorded commit without checking out or running the project."""
    import isort

    repo = repo_root / release["repo"]
    commit = release["commit"]
    git = ["git", "-C", str(repo)]
    tree = subprocess.check_output(git + ["ls-tree", "-rz", "--full-tree", commit])
    files = []
    blobs = {}
    incomplete = False
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        header, raw_path = entry.split(b"\t", 1)
        path = raw_path.decode("utf-8", errors="surrogateescape")
        if not path.endswith(".py"):
            continue
        files.append(path)
        if any(token in path.lower() for token in excluded):
            continue
        mode, kind, sha = header.split()
        if kind == b"blob" and mode in (b"100644", b"100755"):
            blobs[path] = sha
        else:
            incomplete = True

    if not blobs:
        raise ValueError(f"No Python files to scan for {repo} at {commit}")

    modules = {m.split(".")[0] for lib in release["mapping"].values()
               if lib["status"] == "mapped" for m in lib["modules"]}
    # Make mapped names visible even if a local module uses the same name.
    # Check local conflicts separately before accepting an import.
    stdlib = isort.Config(py_version="all").known_standard_library
    imports = []
    hidden = set()
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / ".isort.cfg").write_text("[settings]\n", encoding="utf-8")
        config = isort.Config(known_third_party=tuple(sorted(modules - set(stdlib))),
                              src_paths=(), py_version="all", settings_path=tmp)
        # Read Git blobs in one process, including paths with spaces or non-ASCII names.
        with tempfile.TemporaryFile() as request:
            for sha in blobs.values():
                request.write(sha + b"\n")
            request.seek(0)
            with subprocess.Popen(git + ["cat-file", "--batch"], stdin=request, stdout=subprocess.PIPE) as proc:
                for path, sha in blobs.items():
                    header = proc.stdout.readline().split()
                    if len(header) != 3 or header[:2] != [sha, b"blob"]:
                        raise ValueError(f"Missing Git object for {repo}/{path} at {commit}")
                    content = proc.stdout.read(int(header[2]))
                    if proc.stdout.read(1) != b"\n":
                        raise ValueError(f"Incomplete Git object for {repo}/{path} at {commit}")
                    try:
                        for line, names, detected in get_imports(content, path, config):
                            root = names[0].split(".")[0]
                            if detected:
                                imports.append((path, line, names))
                            elif root in modules:
                                hidden.add(root)
                    except (SyntaxError, UnicodeError, ValueError):
                        incomplete = True
            if proc.returncode:
                raise RuntimeError(f"Failed to read Git objects from {repo}")

    return {"imports": imports, "hidden": hidden, "incomplete": incomplete, "local_files": files}


def local_modules(release, files):
    """Find possible local imports and packages owned by the repository."""
    paths = set(files)
    local = set()
    for root in release["roots"]:
        prefix = "" if root == "." else root + "/"
        for path in paths:
            if path.startswith(prefix):
                local.add(path[len(prefix):].split("/")[0].removesuffix(".py"))

    owned = defaultdict(set)
    for name, folder in release.get("identities", []):
        parent = Path(folder)
        roots = {parent, parent / "src"}
        roots.update(Path(root) for root in release["roots"] if Path(root).is_relative_to(parent))
        for root in roots:
            for item in release["mapping"].values():
                if item["provider"] != name:
                    continue
                for module in item["modules"]:
                    prefix = str(root / module.replace(".", "/"))
                    if prefix + ".py" in paths or prefix + "/__init__.py" in paths:
                        owned[name].add(module)
    return local, owned


def check_imports(item, imports, providers, local, owned, scan):
    """A shared namespace alone does not establish which library was imported."""
    modules = item["modules"]
    provider = item["provider"]
    roots = {module.split(".")[0] for module in modules}
    if owned[provider].intersection(modules):
        return "repository_component", "repository_package_identity_and_source", ""
    if item["kind"] == "typing_support":
        return "typing_support", "not_a_runtime_import_provider", ""
    if not scan or item["status"] != "mapped" or not modules:
        return "unresolved", "incomplete_import_mapping", ""
    if roots & local:
        return "unresolved", "possible_local_package_collision", ""

    ambiguous = False
    for root in sorted(roots):
        for path, line, names in imports[root]:
            matched = [m for m in modules if any(n == m or n.startswith(m + ".") for n in names)]
            if matched:
                overlap = any(m == other or m.startswith(other + ".") or other.startswith(m + ".")
                              for m in matched for other, owner in providers[root] if owner != provider)
                if not overlap:
                    return "import_detected", "", f"{path}:{line}"
                ambiguous = True
            elif any(m.startswith(names[0] + ".") for m in modules):
                ambiguous = True

    if ambiguous:
        return "unresolved", "shared_or_parent_namespace_only", ""
    if roots.intersection(scan["hidden"]):
        return "unresolved", "tool_suppressed_mapped_absolute_import", ""
    if scan["incomplete"]:
        return "unresolved", "source_parse_incomplete", ""
    return "no_import_detected", "", ""


def validate_release(release, scan):
    """Check each declared distribution once, even when it appears in several files."""
    imports = defaultdict(list)
    providers = defaultdict(set)
    for path, line, names in scan.get("imports", []):
        imports[names[0].split(".")[0]].append((path, line, names))
    for item in release["mapping"].values():
        for module in item["modules"]:
            providers[module.split(".")[0]].add((module, item["provider"]))
    local, owned = local_modules(release, scan.get("local_files", []))
    for name, item in release["mapping"].items():
        status, reason, location = check_imports(item, imports, providers, local, owned, scan)
        yield name, item["provider"], status, reason, location


def provider_state(statuses):
    """Combine aliases for the same import provider within a release."""
    if "import_detected" in statuses:
        return "present"
    if statuses == {"no_import_detected"}:
        return "absent"
    return "unknown"


def check_event(event, providers, states):
    """Check additions after the change, removals before it and migrations at both ends."""
    repo, line, prev_id, curr_id = (event[k] for k in PAIR_FIELDS)
    before = (repo, line, prev_id)
    after = (repo, line, curr_id)
    kind = CHANGE_TYPES[event["change_type"]]
    name = canonicalize_name(event["changed_name"])
    target_name = canonicalize_name(event["to_name"]) if kind == "migration" else name
    if kind != "addition" and name not in providers[before]:
        raise ValueError(f"Missing source declaration for event {event['id']}")
    if kind != "removal" and target_name not in providers[after]:
        raise ValueError(f"Missing target declaration for event {event['id']}")

    source = providers[before].get(name, name)
    target = providers[after].get(target_name, target_name)
    endpoints = {
        "source_before": states[before].get(source, "absent"),
        "source_after": states[after].get(source, "absent"),
        "target_before": states[before].get(target, "absent"),
        "target_after": states[after].get(target, "absent"),
    }
    if kind == "addition":
        affected = [target]
        required = [endpoints["target_after"]]
    elif kind == "removal":
        affected = [source]
        required = [endpoints["source_before"]]
    else:
        affected = sorted({source, target})
        required = [endpoints["source_before"], endpoints["target_after"]]

    if "unknown" in required:
        support = "unresolved"
    elif all(value == "present" for value in required):
        support = "supported"
    else:
        support = "not_supported"

    return {
        "domain": "library",
        **{k: event[k] for k in PAIR_FIELDS},
        "event_id": f"library:rescan:{event['id']}",
        "original_id": event["id"],
        "original_change_type": event["change_type"],
        "change_type": kind,
        "changed_name": event["changed_name"],
        "to_name": event["to_name"],
        "changed_file_path": event["changed_file_path"],
        "associated_version": event["associated_version"],
        "to_version": event["to_version"],
        "source_identity": source,
        "target_identity": target,
        "affected_identities": json.dumps(affected),
        **endpoints,
        "source_mapping": "saved_release_provider" if name in providers[before] else "normalized_name_only",
        "target_mapping": "saved_release_provider" if target_name in providers[after] else "normalized_name_only",
        "import_support": support,
    }


def load_events(archive, event_file):
    """Keep the archived event IDs when reading a fresh export from migration_validation.py."""
    with archive.open("events.csv") as f:
        events = list(csv.DictReader(line.decode("utf-8") for line in f))
    if not event_file:
        return events

    def key(row):
        fields = (*PAIR_FIELDS, "change_type", "changed_name", "to_name", "changed_file_path")
        return tuple(row[field] or "" for field in fields)

    # The database id identifies the release pair. Several events can share it.
    with event_file.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    by_key = {key(row): row for row in rows}
    if len(rows) != len(by_key) or set(by_key) != {key(e) for e in events}:
        raise ValueError("The event export does not match the revised migration validation results")
    return [{**by_key[key(e)], "id": e["id"]} for e in events]


def save_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run_import_validation(output=None, repos=None, event_file=None, repo_id=None):
    if repos:
        from importlib.metadata import PackageNotFoundError, version

        for name, required in (("fawltydeps", "0.20.0"), ("isort", "9.0.2")):
            try:
                installed = version(name)
            except PackageNotFoundError:
                raise RuntimeError(f"Install {name}=={required} to scan local repositories") from None
            if installed != required:
                print(f"[WARN] Using {name} {installed}. The study used {required}.")

    providers = {}
    states = {}
    results = []
    with ZipFile(INPUTS) as archive:
        events = load_events(archive, event_file)
        excluded = json.loads(archive.read("excluded_paths.json"))
        with archive.open("releases.jsonl") as snapshots:
            for line in snapshots:
                release = json.loads(line)
                key = tuple(release[k] for k in ("repo_id", "release_line_id", "release_id"))
                if repo_id is not None and key[0] != str(repo_id):
                    continue
                if key in providers:
                    raise ValueError(f"Duplicate release {key}")

                # Releases without mappable declarations had no source scan.
                scan = release.get("scan", {})
                if repos and scan:
                    scan = scan_release(repos, release, excluded)
                providers[key] = {}
                statuses = defaultdict(set)
                for name, provider, status, reason, location in validate_release(release, scan):
                    providers[key][name] = provider
                    statuses[provider].add(status)
                    results.append({
                        "repo_id": key[0], "release_line_id": key[1], "release_id": key[2],
                        "distribution": name, "canonical_provider": provider, "status": status,
                        "reason": reason, "example_import": location,
                    })
                states[key] = {name: provider_state(values) for name, values in statuses.items()}

    if not providers:
        raise ValueError(f"No releases found for project {repo_id}")

    ledger = [check_event(e, providers, states) for e in events if repo_id is None or e["repo_id"] == str(repo_id)]
    supported = [row for row in ledger if row["import_support"] == "supported"]
    print(f"Release snapshots: {len(providers)}")
    print(f"Declared libraries across releases: {len(results)}")
    print(f"Library events checked: {len(ledger)}")
    print(f"Events with import evidence: {len(supported)}")
    for kind in CHANGE_TYPES.values():
        print(f"- {kind}: {sum(row['change_type'] == kind for row in supported)}")

    if output:
        output.mkdir(parents=True, exist_ok=True)
        save_csv(output / "library_imports.csv", ["repo_id", "release_line_id", "release_id", "distribution",
                                                "canonical_provider", "status", "reason", "example_import"], results)
        provider_rows = ({"repo_id": repo, "release_line_id": line, "release_id": release,
                          "dependency_id": name, "state": state}
                         for (repo, line, release), group in states.items() for name, state in group.items())
        save_csv(output / "provider_states.csv", ["repo_id", "release_line_id", "release_id", "dependency_id", "state"],
                 provider_rows)
        fields = ["domain", *PAIR_FIELDS, "event_id", "original_id", "original_change_type", "change_type",
                  "changed_name", "to_name", "changed_file_path", "associated_version", "to_version",
                  "source_identity", "target_identity", "affected_identities", "source_before", "source_after",
                  "target_before", "target_after", "source_mapping", "target_mapping", "import_support"]
        save_csv(output / "library_event_ledger.csv", fields, ledger)
        save_csv(output / "import_supported_events.csv", fields, supported)

    return ledger


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=Path, help="CSV export of the revised events after migration validation")
    parser.add_argument("--repos", type=Path, help="Scan local Git clones under OWNER/REPO using FawltyDeps")
    parser.add_argument("--repo-id", type=int, help="Check a single project")
    parser.add_argument("--output", type=Path, help="Directory for the import evidence and event CSVs")
    args = parser.parse_args()
    run_import_validation(args.output, args.repos, args.events, args.repo_id)
