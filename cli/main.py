import sys
import os
import typer
from datetime import datetime
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from prompt_toolkit import prompt

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

from memory.manager import MemoryManager
from core.orchestrator import OrchestratorAgent
from execution.dispatcher import Dispatcher

app = typer.Typer(help="Electrify AI Workflow Orchestrator")
memory = MemoryManager()
console = Console()

def handle_slash_commands(user_input: str) -> bool:
    """Handles slash commands. Returns True if execution should stop, False otherwise."""
    if user_input.startswith('/'):
        command = user_input.split()[0].lower()
        if command == '/quit':
            typer.secho("Goodbye! ⚡", fg=typer.colors.BRIGHT_BLUE)
            return True
        else:
            typer.secho(f"Unknown command: {command}", fg=typer.colors.RED)
            return False
    return False

def display_summary_card(telemetry=None):
    """Displays a Claude-style resource summary card."""
    table = Table(box=None, expand=True)
    table.add_column("Metric", style="dim")
    table.add_column("Value", justify="right")
    
    if telemetry:
        # Extract the rich token data
        token_usage = telemetry.get('token_usage', {})
        prompt_tokens = token_usage.get('prompt_tokens', 0)
        comp_tokens = token_usage.get('completion_tokens', 0)
        total_tokens = token_usage.get('total_tokens', 0)
        
        # Extract operational telemetry
        latency = telemetry.get('total_duration_seconds', 0.0)
        agents = telemetry.get('agents_used', 1)
        
        # Build the updated UI rows
        table.add_row("Agents Deployed", f"{agents}")
        table.add_row("Prompt Tokens", f"{prompt_tokens:,}")
        table.add_row("Completion Tokens", f"{comp_tokens:,}")
        table.add_row("Total Tokens", f"{total_tokens:,}", style="bold white")
        table.add_row("Execution Latency", f"{latency:.2f}s")
    else:
        table.add_row("Tokens Consumed", "0")
        table.add_row("Execution Latency", "0.00s")
    
    console.print(Panel(
        table,
        title="[bold yellow]⚡ Execution Summary",
        border_style="yellow",
        padding=(0, 1)
    ))

def display_welcome():
    logo = Text("⚡", style="bold yellow")
    title = Text(" ELECTRIFY AI ", style="bold bright_blue")
    
    creds_text = Text()
    creds_text.append("Credentials: ", style="bold")
    creds_text.append(f"{os.getenv('USER', 'Guest')}", style="italic green")
    
    welcome_panel = Panel(
        Text.assemble(logo, title, "\n\n", creds_text),
        title="Welcome",
        subtitle="AI Workflow Orchestrator",
        border_style="bright_blue"
    )
    console.print(welcome_panel)

@app.callback(invoke_without_command=True)
def start():
    display_welcome()
    
    try:
        sessions = memory.get_all_sessions()
    except Exception as e:
        typer.secho(f"Failed to connect to MongoDB: {e}", fg=typer.colors.RED)
        typer.secho("Ensure MongoDB is running locally on port 27017 or set MONGO_URI.", fg=typer.colors.YELLOW)
        raise typer.Exit(1)
    
    session_id = None
    
    if sessions:
        typer.secho("\n📋 Existing Sessions:", fg=typer.colors.CYAN)
        for idx, s in enumerate(sessions):
            if idx >= 5:
                break
            date_str = s['updated_at'].strftime("%Y-%m-%d %H:%M")
            typer.echo(f"  [{idx}] {s['name']} (Last updated: {date_str}) - ID: {s['_id']}")
        
        choice = typer.prompt("\nChoose a session number to resume, or press Enter to create a new one", default="", show_default=False)
        if choice.isdigit() and int(choice) < len(sessions):
            selected_session = sessions[int(choice)]
            session_id = str(selected_session['_id'])
            typer.secho(f"Resuming session: {selected_session['name']}", fg=typer.colors.GREEN)
            
    if not session_id:
        session_name = typer.prompt("Enter a name for the new session", default=f"Session_{datetime.utcnow().strftime('%Y%m%d_%H%M%M')}")
        session_id = memory.create_session(session_name)
        typer.secho(f"Created new session: {session_name}", fg=typer.colors.GREEN)

    orchestrator = OrchestratorAgent()

    while True:
        try:
            console.print("\n[bold bright_blue](electrify) You[/bold bright_blue] [dim](Press Alt+Enter to submit)[/dim]")
            user_input = prompt("❯ ", multiline=True).strip()
            
            if handle_slash_commands(user_input):
                break
            
            if not user_input:
                continue
            
            session_data = memory.get_session(session_id)
            history = session_data.get("history", [])[-10:] if session_data else []
            memory.save_to_session(session_id, role="user", content=user_input)
            
            decision = orchestrator.decide(user_input, history)
            
            typer.secho("\n[Electrify]", fg=typer.colors.BRIGHT_BLUE, bold=True)
            console.print(Markdown(decision.message))
            
            artifacts = {}
            if decision.action != "chat":
                artifacts = Dispatcher.run(decision)
                if "telemetry" in artifacts:
                    memory.save_to_session(session_id, role="system", content=f"Telemetry: {artifacts['telemetry']}", telemetry=artifacts['telemetry'])
                    display_summary_card(artifacts['telemetry'])
            
            memory.save_to_session(session_id, role="assistant", content=decision.message, workflow_results=artifacts)
            
        except typer.Abort:
            typer.secho("\nGoodbye! ⚡", fg=typer.colors.BRIGHT_BLUE)
            break
        except KeyboardInterrupt:
            typer.secho("\nOperation canceled by user.", fg=typer.colors.YELLOW)
            continue

if __name__ == "__main__":
    app()
