# Azure DevOps MCP Server

A Python-based **Model Context Protocol (MCP)** server that exposes Azure DevOps operations as AI-consumable tools. Built on the [FastMCP](https://github.com/jlowin/fastmcp) framework, it enables AI agents to interact with Azure DevOps projects, repositories, pipelines, work items, test cases, and test plans.

---

## Features

- **Project & Team Management** — List projects and teams
- **Repository & PR Inspection** — Browse repos and pull requests across a project
- **Pipeline Monitoring** — List build pipeline definitions
- **Work Item Lifecycle** — List, get, create, and update work items (Bugs, Tasks, User Stories, Epics)
- **Test Case Management** — Generate, create, and inspect test cases with full Azure DevOps Steps XML support
- **Test Plan Generation** — Auto-generate complete test plans from Epics with suite-per-child architecture
- **Dual API Approach** — Uses both the Azure DevOps Python SDK and direct REST API where SDK coverage is limited

---

## Project Structure

```
├── server.py                  # Main MCP server (all 18 tools)
├── test_mcp_client.py         # MCP server smoke test client
├── TECHNICAL_DOCUMENTATION.md # Full API reference & architecture docs
├── requirements.txt           # Python dependencies
├── .env.example               # Environment variable template
└── .gitignore
```

---

## Prerequisites

- Python 3.10+
- Azure DevOps organization and project
- Azure DevOps Personal Access Token (PAT) with scopes:
  - Work Items (Read & Write)
  - Code (Read)
  - Build (Read)
  - Test Management (Read & Write)
  - Project & Team (Read)

---

## Quick Start

### 1. Clone and set up the environment

```bash
git clone https://github.com/tanmayM22/Fast_Mcp_Server.git
cd Fast_Mcp_Server

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
# Edit .env with your Azure DevOps credentials
```

Required variables:

| Variable | Description | Example |
|----------|-------------|---------|
| `AZURE_DEVOPS_ORG_URL` | Azure DevOps organization URL | `https://dev.azure.com/your-org` |
| `AZURE_DEVOPS_PAT` | Personal Access Token | `BUD7WZ...` |
| `AZURE_DEVOPS_PROJECT` | Default project name | `My Project` |

### 3. Start the server

```bash
python server.py
```

The server starts on `http://0.0.0.0:8001/mcp` using Streamable HTTP transport. Connect any MCP-compatible client to this endpoint.

---

## Exposed Tools (18)

| # | Tool | Category | Description |
|---|------|----------|-------------|
| 1 | `projects_list_projects` | Projects | List all visible projects |
| 2 | `projects_list_project_teams` | Projects | List teams for a project |
| 3 | `repositories_list_repos_by_project` | Repos | List Git repositories |
| 4 | `pullrequests_list_pull_requests_by_project` | PRs | List PRs across all repos |
| 5 | `pipelines_list_pipelines` | Pipelines | List build pipeline definitions |
| 6 | `workitems_list_work_items` | Work Items | List recent work items (WIQL) |
| 7 | `workitems_get_work_item` | Work Items | Get full work item details |
| 8 | `workitems_create_work_item` | Work Items | Create Bug/Task/User Story/etc. |
| 9 | `workitems_update_work_item` | Work Items | Update via JSON Patch (REST) |
| 10 | `workitems_generate_test_cases` | Test Cases | Generate Markdown test case table |
| 11 | `update_tc_steps` | Test Cases | Update test case steps (compact format) |
| 12 | `workitems_create_test_case` | Test Cases | Create Test Case with Steps XML |
| 13 | `workitems_get_test_case_details` | Test Cases | Parse and return test steps |
| 14 | `testplans_create_from_epic` | Test Plans | Auto-generate test plan from Epic |
| 15 | `workitems_assign_user` | Work Items | Assign a work item to a user |
| 16 | `workitems_link_parent_child` | Work Items | Link two work items as parent-child |
| 17 | `workitems_create_epic` | Work Items | Create an Epic with sprint dates |
| 18 | `workitems_daily_overview` | Work Items | Active items sorted by deadline urgency |
| 19 | `workitems_search_similar` | Work Items | Fuzzy-search for similar work items |
| 20 | `workitems_echo` | Utility | Connectivity test |

For detailed API reference, parameters, and return schemas, see [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md).

---

## Architecture

```
AI Agent / MCP Client
        │
        │  Streamable HTTP (port 8001, /mcp)
        ▼
┌─────────────────────────────┐
│      FastMCP Framework      │
│   20 registered @mcp.tool   │
│         functions            │
├──────────┬──────────────────┤
│ Azure DevOps │ Azure DevOps │
│ Python SDK   │ REST API v7.1│
└──────────┴──────────────────┘
        │
        ▼
  Azure DevOps Services
```

---

## License

This project is provided as-is for educational and internal use.
