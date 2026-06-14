import os
import ast
import requests
from git import Repo, GitCommandError
from langchain_core.tools import tool

def generate_repo_map(root_dir: str = ".") -> str:
    """Scans the repository and builds a lightweight structural skeleton of classes and functions."""
    ignore_dirs = {".git", "__pycache__", "node_modules", ".venv", "dist", "build"}
    repo_map = []

    for root, dirs, files in os.walk(root_dir):
        # Filter out ignored directories dynamically
        dirs[:] = [d for d in dirs if d not in ignore_dirs and not d.endswith(".egg-info")]

        for file in files:
            if file.endswith(".py"):
                file_path = os.path.relpath(os.path.join(root, file), root_dir)
                repo_map.append(f"📄 {file_path}")

                try:
                    with open(os.path.join(root, file), "r", encoding="utf-8") as f:
                        source = f.read()
                    
                    # Parse the file into an Abstract Syntax Tree node
                    tree = ast.parse(source, filename=file)

                    # Extract top-level definitions
                    for node in tree.body:
                        if isinstance(node, ast.ClassDef):
                            repo_map.append(f"  class {node.name}:")
                            # Look inside the class for methods
                            for sub_node in node.body:
                                if isinstance(sub_node, ast.FunctionDef):
                                    repo_map.append(f"    def {sub_node.name}()")
                                    
                        elif isinstance(node, ast.FunctionDef):
                            repo_map.append(f"  def {node.name}()")

                except Exception as e:
                    repo_map.append(f"  [dim]⚠️ failed to parse structural tokens: {str(e)}[/dim]")

    return "\n".join(repo_map) if repo_map else "No tracking codebase structures detected."

def get_repo() -> Repo:
    try:
        return Repo(os.getcwd(), search_parent_directories=True)
    except Exception:
        raise ValueError("The current directory is not a valid Git repository.")

@tool
def get_git_status() -> str:
    """Returns the current git status, including staged, unstaged, and untracked files."""
    try:
        repo = get_repo()
        status_msg = f"On branch: {repo.active_branch.name}\n"
        
        diff_staged = repo.git.diff("--cached", name_status=True)
        diff_unstaged = repo.git.diff(name_status=True)
        untracked = repo.untracked_files
        
        status_msg += f"Staged changes:\n{diff_staged or 'None'}\n\n"
        status_msg += f"Unstaged changes:\n{diff_unstaged or 'None'}\n\n"
        status_msg += f"Untracked files:\n{', '.join(untracked) or 'None'}"
        return status_msg
    except Exception as e:
        return f"Error gathering git status: {str(e)}"

@tool
def create_and_checkout_branch(branch_name: str) -> str:
    """Creates a brand new git branch and hooks the environment to it immediately."""
    try:
        repo = get_repo()
        # Clean naming schema optimization
        clean_branch = branch_name.strip().replace(" ", "-").lower()
        new_branch = repo.create_head(clean_branch)
        new_branch.checkout()
        return f"Successfully created and checked out branch: '{clean_branch}'"
    except GitCommandError as e:
        return f"Git Error: Branch might already exist. Details: {str(e)}"

@tool
def commit_all_changes(message: str) -> str:
    """Stages genuine modifications while completely ignoring development artifacts via .gitignore rules."""
    try:
        repo = get_repo()
        repo.git.add(".") 
        
        # Double check if anything was actually staged to avoid empty commit crashes
        if not repo.index.diff("HEAD") and not repo.untracked_files:
            return "No valid code modifications detected to commit."
            
        commit = repo.index.commit(message)
        return f"Committed structural modifications cleanly. Commit SHA: {commit.hexsha}"
    except Exception as e:
        return f"Commit processing failure: {str(e)}"

@tool
def create_merge_request(title: str, description: str, base_branch: str = "main") -> str:
    """
    Pushes the active branch to origin and creates a GitHub Pull Request using the REST API.
    Requires GITHUB_TOKEN environment variable.
    """
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        return "Error: GITHUB_TOKEN environment variable is not set."

    try:
        repo = get_repo()
        active_branch = repo.active_branch.name
        
        # Push branch up to origin remote server
        origin = repo.remote(name="origin")
        origin.push(active_branch)
        
        # Parse owner and repo from remote URL
        remote_url = origin.url
        # Support both ssh and https formats
        if remote_url.startswith("git@"):
            parts = remote_url.split(":")[1].replace(".git", "").split("/")
        else:
            parts = remote_url.replace("https://github.com/", "").replace(".git", "").split("/")
        
        owner, repo_name = parts[0], parts[1]
        
        api_url = f"https://api.github.com/repos/{owner}/{repo_name}/pulls"
        headers = {
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json"
        }
        data = {
            "title": title,
            "head": active_branch,
            "base": base_branch,
            "body": description
        }
        
        response = requests.post(api_url, json=data, headers=headers)
        
        if response.status_code == 201:
            pr_data = response.json()
            pr_url = pr_data.get("html_url")
            return f"🚀 Pull Request created successfully!\n👉 {pr_url}"
        else:
            error_data = response.json()
            message = error_data.get("message", "Unknown error")
            errors = error_data.get("errors", [])
            return f"Failed to create PR (Status {response.status_code}): {message}. Details: {errors}"

    except Exception as e:
        return f"Error creating Pull Request: {str(e)}"
