import sys
import os
import time
import requests
from rich.console import Console
from rich.markdown import Markdown
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field
from typing import List, Dict, Any, Optional, Set

from core.orchestrator import OrchestratorDecision
from workflows.coding import coding_graph
from core.llm import model_selector
from core.agent import PlannerAgent
from tools.git_tools import (
    get_repo,
    get_git_status,
    generate_repo_map,
    create_and_checkout_branch, 
    commit_all_changes, 
    create_merge_request
)
from tools.file_tools import execute_command

# Force a clean layout without unnecessary padding, default highlighting, or loud box borders
console = Console(highlight=False)

class SubTasks(BaseModel):
    tasks: List[str] = Field(description="A sequential pipeline list of 2 to 4 independent target execution actions.")


# ==================================================================
# METRICS & TELEMETRY HELPERS
# ==================================================================

def extract_llm_metrics(response_metadata: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extracts token usage and model information from LangChain-style 
    response_metadata objects.
    """
    token_usage = response_metadata.get("token_usage", {})
    return {
        "prompt_tokens": token_usage.get("prompt_tokens", 0),
        "completion_tokens": token_usage.get("completion_tokens", 0),
        "total_tokens": token_usage.get("total_tokens", 0),
        "model_name": response_metadata.get("model_name", "unknown")
    }

# ==================================================================
# REUSABLE GIT LIFECYCLE & UI HELPERS
# ==================================================================

def _run_qa_gate():
    """Runs a minimal test suite to verify the integrity of the changes."""
    console.print(f"[dim]── qa › running automated pre-commit gate[/dim]")
    
    # Simple check for test directory or files
    test_cmd = "pytest"
    if os.path.exists("tests"):
        result = execute_command(test_cmd)
        if result.returncode != 0:
            console.print(f"[red]✖ QA FAILED:[/red]\n{result.stdout}\n{result.stderr}")
            return False, f"{result.stdout}\n{result.stderr}"
        console.print(f"[green]✔ QA Passed[/green]")
        return True, result.stdout
    else:
        console.print("[dim]── qa › no test suite found, skipping[/dim]")
        return True, "No tests"

def _self_heal_code(errors: str, context: str):
    """Attempts to fix code based on test errors."""
    console.print(f"[yellow]── qa › attempting self-healing...[/yellow]")
    
    # We call the coding_graph again to fix the errors
    # We should ensure the agent understands it is in a healing context
    prompt = f"""
    The previous code changes caused the following test errors:
    
    {errors}
    
    Original context:
    {context}
    
    Please analyze the codebase, identify the cause of the failure, and fix it.
    """
    initial_state = {"messages": [HumanMessage(content=prompt)]}
    
    for event in coding_graph.stream(initial_state, stream_mode="values"):
        if "messages" in event:
            last_msg = event["messages"][-1]
            if hasattr(last_msg, "tool_calls") and last_msg.tool_calls:
                console.print(f"  [dim]⚡ tool ›[/dim] [white]{last_msg.tool_calls[0]['name']}[/white]")
    
    console.print(f"[dim]── qa › self-healing completed.[/dim]")
    return True

def _prepare_git_environment(prefix: str) -> str:
    """Handles Phase 1: Minimalist branch creation and context building."""
    console.print(f"[dim]── git › preparing isolated environment[/dim]")
    
    safe_branch_name = f"{prefix}/ai-{int(time.time())}" 
    branch_result = create_and_checkout_branch.invoke({"branch_name": safe_branch_name})
    
    console.print(f"[green]✔[/green] branch active [bold white]{safe_branch_name}[/bold white]")
    return get_git_status.invoke({})


def _display_workspace_diff():
    """Dynamically generates a Git diff for all files modified by the agent."""
    try:
        repo = get_repo()
        
        # Stage files natively so Git recognizes untracked/newly created files in the diff.
        # Using "." strictly respects .gitignore (e.g., skips .egg-info automatically).
        repo.git.add(".")
        
        # Compare staged changes against the baseline HEAD commit
        diff_text = repo.git.diff("--cached")
        
        if not diff_text.strip():
            return
            
        console.print("\n[bold white]› Workspace Modifications:[/bold white]")
        
        # Stream the Git diff through our Claude-style colorizer
        for line in diff_text.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                console.print(f"[green]{line}[/green]")
            elif line.startswith("-") and not line.startswith("---"):
                console.print(f"[red]{line}[/red]")
            elif line.startswith("@@"):
                console.print(f"[cyan]{line}[/cyan]")
            elif line.startswith("---") or line.startswith("+++"):
                console.print(f"[bold white]{line}[/bold white]")
            else:
                console.print(f"[dim]{line}[/dim]")
        console.print()
        
    except Exception as e:
        console.print(f"[dim]› diff generation skipped: {str(e)}[/dim]")


def _ship_git_changes(goal: str, prefix: str, detailed_summary: str) -> dict:
    """Handles Phase 3: Committing and outputting a clean MR section."""
    
    # Run QA before commit
    qa_passed, qa_logs = _run_qa_gate()
    attempts = 0
    max_attempts = 2
    
    while not qa_passed and attempts < max_attempts:
        attempts += 1
        console.print(f"[yellow]── qa › healing attempt {attempts}/{max_attempts}[/yellow]")
        if _self_heal_code(qa_logs, goal):
            qa_passed, qa_logs = _run_qa_gate()
        else:
            break
            
    if not qa_passed:
        console.print(f"[red]✖ QA FAILED after {max_attempts} attempts. Aborting shipment.[/red]")
        raise Exception("QA Failed and could not self-heal. Blocking commit.")

    console.print(f"\n[dim]── git › packaging changes[/dim]")
    
    commit_msg = f"{prefix}: autonomous implementation of '{goal}'"
    commit_result = commit_all_changes.invoke({"message": commit_msg})
    
    console.print(f"[green]✔[/green] changes committed to tracking branch")
    console.print(f"[dim]📈 pushing upstream to remote origin...[/dim]")
    
    # Manual call to PR logic to handle logic requirements in dispatcher
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise Exception("GITHUB_TOKEN environment variable is not set.")

    repo = get_repo()
    active_branch = repo.active_branch.name
    origin = repo.remote(name="origin")
    origin.push(active_branch)
    
    # Parse owner and repo from remote URL
    remote_url = origin.url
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
        "title": f"AI {prefix.capitalize()} Implementation: {goal}",
        "head": active_branch,
        "base": "main",
        "body": f"Automated merge request compiled by Electrify CLI.\n\n### Execution Summary:\n{detailed_summary}"
    }
    
    response = requests.post(api_url, json=data, headers=headers)
    
    if response.status_code == 201:
        mr_result = response.json().get("html_url")
        console.print("\n[bold white]🚀 Merge Request Created Successfully[/bold white]")
        console.print(f"  [dim]Review URL:[/dim] [cyan underline]{mr_result}[/cyan underline]\n")
    else:
        error_msg = f"Failed to create PR: {response.json().get('message')}"
        console.print(f"[red]{error_msg}[/red]")
        mr_result = error_msg
        
    return {"merge_request_deployment": mr_result}


# ==================================================================
# MAIN DISPATCHER CLASS
# ==================================================================

class Dispatcher:
    @staticmethod
    def _extract_text_content(raw_content) -> str:
        if isinstance(raw_content, str):
            return raw_content
        elif isinstance(raw_content, list):
            parts = []
            for part in raw_content:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict) and "text" in part:
                    parts.append(part["text"])
            return "".join(parts)
        return ""

    @staticmethod
    def run(decision: OrchestratorDecision) -> dict:
        start_time = time.time()
        total_tokens = {"prompt": 0, "completion": 0, "total": 0}
        
        # Track planner agents
        planner = PlannerAgent()
        
        action = decision.action
        goal = decision.parameters.get("goal", "")

        if action == "chat":
            return {}

        elif action == "single_coding":
            console.print(f"\n[bold white]› Electrify Node Engine[/bold white] [dim]• patch track[/dim]")
            console.print(f"[dim]Goal:[/dim] {goal}\n")
            
            # Phase 1: Isolated Git Setup
            git_context = _prepare_git_environment(prefix="patch")
            
            console.print("[dim]🧠 indexing codebase topology map...[/dim]")
            repo_map_context = generate_repo_map(".")
            
            enriched_prompt = (
                f"Current Repository Workspace Context:\n{git_context}\n\n"
                f"Codebase Structure Index (Classes & Functions):\n{repo_map_context}\n\n"
                f"Target Execution Objective: {goal}"
            )
            
            initial_state = {"messages": [HumanMessage(content=enriched_prompt)]}
            final_ai_reply = ""
            
            # Phase 2: Execution Loop
            for event in coding_graph.stream(initial_state, stream_mode="values"):
                if "messages" in event:
                    last_msg = event["messages"][-1]
                    # Attempt to extract usage if present
                    if hasattr(last_msg, "response_metadata") and last_msg.response_metadata:
                        metrics = extract_llm_metrics(last_msg.response_metadata)
                        total_tokens["prompt"] += metrics["prompt_tokens"]
                        total_tokens["completion"] += metrics["completion_tokens"]
                        total_tokens["total"] += metrics["total_tokens"]

                    if hasattr(last_msg, "tool_calls") and last_msg.tool_calls:
                        for tool_call in last_msg.tool_calls:
                            console.print(f"  [dim]⚡ tool ›[/dim] [white]{tool_call['name']}[/white]")
                    elif last_msg.content and last_msg.type == "ai":
                        final_ai_reply = Dispatcher._extract_text_content(last_msg.content)
            
            # Phase 3: Display Summary & Diffs
            if final_ai_reply.strip():
                console.print(f"\n[bold white]› Summary Response[/bold white]")
                console.print(Markdown(final_ai_reply))
            
            _display_workspace_diff()
            
            # Phase 4: Stage, Commit, and MR
            git_results = _ship_git_changes(
                goal=goal, 
                prefix="fix", 
                detailed_summary=f"Atomic changes applied directly:\n{final_ai_reply[:300]}..."
            )
            
            duration = time.time() - start_time
            return {
                "single_code_result": final_ai_reply, 
                **git_results,
                "telemetry": {
                    "total_duration_seconds": round(duration, 2),
                    "token_usage": total_tokens,
                    "agents_used": len(planner.agents_used)
                }
            }

        elif action == "parallel_coding":
            console.print(f"\n[bold white]› Electrify Pipeline Module[/bold white] [dim]• feature track[/dim]")
            console.print(f"[dim]Goal:[/dim] {goal}\n")
            
            # Phase 1: Isolated Git Setup
            git_context = _prepare_git_environment(prefix="feature")
            
            console.print("[dim]🧠 indexing codebase topology map...[/dim]")
            repo_map_context = generate_repo_map(".")

            console.print("[dim]🧠 computing task topology graph...[/dim]")
            llm, _ = model_selector("planning") 
            structured_planner = llm.with_structured_output(SubTasks)
            
            plan = structured_planner.invoke(
                f"Project Goal: {goal}\n\n"
                f"Current Repository Workspace Context:\n{git_context}\n\n"
                f"Codebase Structure Index (Classes & Functions):\n{repo_map_context}\n\n"
                f"Deconstruct this project workflow into a linear sequence of atomic code writing/modification tasks."
            )
            
            artifacts = {}
            
            # Phase 2: Sequential Workflow Loop
            for i, task in enumerate(plan.tasks, 1):
                console.print(f"\n[bold white]› Task {i}/{len(plan.tasks)}[/bold white] [dim]{task}[/dim]")
                
                initial_state = {"messages": [HumanMessage(content=task)]}
                final_ai_reply = ""
                
                for event in coding_graph.stream(initial_state, stream_mode="values"):
                    if "messages" in event:
                        last_msg = event["messages"][-1]
                        # Extract usage
                        if hasattr(last_msg, "response_metadata") and last_msg.response_metadata:
                            metrics = extract_llm_metrics(last_msg.response_metadata)
                            total_tokens["prompt"] += metrics["prompt_tokens"]
                            total_tokens["completion"] += metrics["completion_tokens"]
                            total_tokens["total"] += metrics["total_tokens"]

                        if hasattr(last_msg, "tool_calls") and last_msg.tool_calls:
                            for tool_call in last_msg.tool_calls:
                                console.print(f"  [dim]⚡ tool ›[/dim] [white]{tool_call['name']}[/white]")
                        elif last_msg.type == "ai":
                            final_ai_reply = Dispatcher._extract_text_content(last_msg.content)
                
                artifacts[f"parallel_task_{i}"] = final_ai_reply
            
            # Phase 3: Display Cumulative Diffs
            _display_workspace_diff()
            
            # Phase 4: Stage, Commit, and MR
            summary_list = "\n".join([f"- {t}" for t in plan.tasks])
            git_results = _ship_git_changes(goal=goal, prefix="feat", detailed_summary=summary_list)
            
            duration = time.time() - start_time
            return {
                **artifacts, 
                **git_results,
                "telemetry": {
                    "total_duration_seconds": round(duration, 2),
                    "token_usage": total_tokens,
                    "agents_used": len(planner.agents_used)
                }
            }

        else:
            console.print(f"[bold red]✖ routing sequence mismatch: {action}[/bold red]")
            return {}
