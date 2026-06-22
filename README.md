# Electrify

## Overview
Electrify is an intelligent agentic framework designed for autonomous code development and project management. It leverages LLMs to orchestrate complex tasks, manage workspace state, and handle Git version control, enabling a more efficient and automated software development lifecycle.

## Getting Started
You can interact with the agent through the CLI. Special commands can be invoked by typing "/" followed by the command (e.g., "/help", "/status").

## Prerequisites

Before setting up the project, ensure you have the following:

- **Python 3.8+**
- **Git**
- **API Tokens**:
    - **OpenAI API Key** - Required for agentic orchestration.
    - **GitHub Token** (optional) - Required for Git-related automation features.

## Setup Guide

To set up the project, follow these steps:

1. Clone the repository:
   ```bash
   git clone <repository-url>
   cd electrify
   ```

2. Install the dependencies:
   ```bash
   pip install -r requirements.txt
   pip install -e .
   ```

3. Configure environment variables:
   Create a `.env` file or export the following in your shell:
   ```bash
   export OPENAI_API_KEY="your-api-key"
   export GITHUB_TOKEN="your-github-token"
   ```

## Starting the CLI

To start interacting with the Electrify agent, run the following command from the project root:

```bash
python3 -m cli.main
```

## Welcome
Welcome to the Electrify project. Donations are well appreciated!

## Owner
Repository Owner: Margin Petrisor-Victor
