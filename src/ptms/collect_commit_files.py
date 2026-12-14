"""
Collect changed-file records for previously collected commits. This step expands commit metadata into per-file rows.
"""

from utils.DBConfig import DatabaseConfig
from utils.DBSchema import DBTableNames as DBT, DBFieldNames as DBF
from utils.GHConfig import GitHubConfig
from utils import GHConfig as GHConfig


def get_commit_files(gh_config, repo_name, commit_sha):
    # Use the same page size throughout, including the first page.
    api_url = GHConfig.COMMIT_INFO_URL.format(repo_name, commit_sha)
    commit_files = []
    page = 1
    while True:
        print(f"Fetching commit files from page {page}...")
        url, headers, params = gh_config.prepare_list_commit_files(api_url, page)
        response = gh_config.send_request(url, headers=headers, params=params)
        response.raise_for_status()
        commit_files.extend(response.json()["files"])
        if "next" not in response.links:
            return commit_files
        page += 1


def main():
    """
    collect commit-file rows for commits that still need file extraction
    """
    # Set up DB and GitHub access.
    db_config = DatabaseConfig()
    db_config.create_db_connection()
    gh_config = GitHubConfig()
    gh_config.init_github_access()

    # Only process repos that already have pending commit-file work.
    repos = db_config.select_from_db(
        DBT.DOWNSTREAM_REPO_INFO.value,
        columns="*",
        where=f"""
            {DBF.DownstreamRepoInfo.PRELIMINARY_FILTER_STATUS} = 1
            AND {DBF.DownstreamRepoInfo.STATIC_ANALYSIS_STATUS} = 1
            AND EXISTS (  -- must have reused files mapped to models
                SELECT 1
                FROM {DBT.FILES.value} rf
                JOIN {DBT.FILE_TO_MODEL.value} rfm
                ON rf.{DBF.Files.ID} = rfm.{DBF.FileToModel.FILE_ID}
                WHERE rf.{DBF.Files.REPO_ID} = {DBT.DOWNSTREAM_REPO_INFO.value}.{DBF.DownstreamRepoInfo.ID}
            )
            AND EXISTS (  -- must have at least one pending/failed commit to process
                SELECT 1
                FROM {DBT.COMMITS.value} c
                WHERE c.{DBF.Commits.REPO_ID} = {DBT.DOWNSTREAM_REPO_INFO.value}.{DBF.DownstreamRepoInfo.ID}
                AND c.{DBF.Commits.CHANGED_FILE_EXTRACTION_STATUS} IN (0, -1)
            )
        """,
        order_by=f"{DBF.DownstreamRepoInfo.ID} ASC",
        # limit=30,
        # offset=90,
        fetch_one=False
    )
    print(f"Total repositories to process: {len(repos)}")

    for repo in repos:
        repo_id = repo[DBF.DownstreamRepoInfo.ID]
        repo_name = repo[DBF.DownstreamRepoInfo.FULL_NAME]
        print(f"\n===============Processing repository: {repo_name} (ID: {repo_id})")
        commits = db_config.select_from_db(
            DBT.COMMITS.value,
            columns="*",
            where=f"""
                {DBF.Commits.REPO_ID} = {repo_id}
                AND {DBF.Commits.CHANGED_FILE_EXTRACTION_STATUS} IN (0, -1)
            """,
            order_by=f"{DBF.Commits.ID} ASC",
            fetch_one=False
        )

        for commit in commits:
            commit_id = commit[DBF.Commits.ID]
            commit_sha = commit[DBF.Commits.COMMIT_ID]
            print(f"Processing commit: {commit_sha} in repository: {repo_name}")
            commit_files = get_commit_files(gh_config, repo_name, commit_sha)

            for file in commit_files:
                filename = file.get("filename")
                if not filename.endswith(".py"):
                    continue

                commit_file_data = {
                    "commit_id": commit_id,
                    "file_sha": file.get("sha"),
                    "file_name": filename,
                    "status": file.get("status"),
                    "additions": file.get("additions", 0),
                    "deletion": file.get("deletions", 0),
                    "changes": file.get("changes", 0),
                    "blob_url": file.get("blob_url"),
                    "raw_url": file.get("raw_url"),
                    "contents_url": file.get("contents_url"),
                    "patch": file.get("patch", "")
                }
                if not db_config.insert_to_db_return("commit_files", data_dict=commit_file_data):
                    raise RuntimeError(f"Failed to insert {filename} in commit {commit_sha}.")

                if file.get("status") == "renamed" and file.get("previous_filename"):
                    previous_filename_data = {
                        DBF.CommitPreviousFilenames.COMMIT_FILE_ID: db_config.cursor.lastrowid,
                        DBF.CommitPreviousFilenames.PREVIOUS_FILENAME: file["previous_filename"]
                    }
                    if not db_config.insert_to_db_return(
                        DBT.COMMIT_PREVIOUS_FILENAMES.value,
                        data_dict=previous_filename_data
                    ):
                        raise RuntimeError(f"Failed to insert previous filename for {filename} in commit {commit_sha}.")

            # Mark this commit as finished once all pages are handled.
            db_config.update_db(
                DBT.COMMITS.value,
                data_dict={DBF.Commits.CHANGED_FILE_EXTRACTION_STATUS: 1},
                where=f"{DBF.Commits.ID} = %s",
                params=(commit_id,)
            )
            print(f"Updated changed file extraction status for commit {commit_sha}.")

        print(f"Finished processing repository: {repo_name} (ID: {repo_id})")

    print("All repositories processed successfully.")


if __name__ == "__main__":
    main()
