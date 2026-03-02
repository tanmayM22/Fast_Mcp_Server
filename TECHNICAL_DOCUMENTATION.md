# Azure DevOps FastMCP Server — Technical Documentation

> **Version**: 1.1  
> **Last Updated**: March 2, 2026  
> **Primary File**: `server.py` (~1420 lines, 20 tools)

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Configuration & Environment](#configuration--environment)
4. [Authentication](#authentication)
5. [Helper Functions (Internal)](#helper-functions-internal)
6. [MCP Tools Reference](#mcp-tools-reference)
   - [Projects](#projects)
   - [Repositories](#repositories)
   - [Pull Requests](#pull-requests)
   - [Pipelines](#pipelines)
   - [Work Items](#work-items)
   - [Test Cases](#test-cases)
   - [Test Plans](#test-plans)
   - [Utility](#utility)
7. [Server Startup & Transport](#server-startup--transport)
8. [Error Handling Patterns](#error-handling-patterns)
9. [Test Client](#test-client)
10. [Dependencies](#dependencies)

---

## Overview

The **Azure DevOps FastMCP Server** is a Python-based MCP (Model Context Protocol) server that exposes Azure DevOps operations as AI-consumable tools. Built on the [`fastmcp`](https://github.com/jlowin/fastmcp) framework, the server enables AI agents (e.g., GitHub Copilot, GPT-based agents) to interact with Azure DevOps projects, repositories, pipelines, work items, test cases, and test plans through a standard MCP interface.

### Key Capabilities
- **Full work-item lifecycle**: List, get, create, and update work items (Bugs, Tasks, User Stories, Epics)
- **Test case management**: Generate, create, and inspect test cases with full Azure DevOps Steps XML support
- **Test plan generation**: Automatically create test plans from Epics with suite-per-child architecture
- **Project / repo / PR / pipeline introspection**: Query organizational structure and CI/CD state
- **Dual API approach**: Uses both the Azure DevOps Python SDK and direct REST API calls where SDK coverage is limited

---

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                     AI Agent / Client                       │
│              (e.g. MCP-compatible LLM agent)                │
└─────────────────────┬───────────────────────────────────────┘
                      │  Streamable HTTP (port 8001, /mcp)
                      ▼
┌─────────────────────────────────────────────────────────────┐
│                   FastMCP Framework                         │
│                  mcp = FastMCP("Azure DevOps Agent")        │
│                                                             │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────────────┐│
│  │  @mcp.tool   │ │  @mcp.tool   │ │     @mcp.tool        ││
│  │  projects_*  │ │ workitems_*  │ │  testplans_*         ││
│  └──────┬───────┘ └──────┬───────┘ └──────────┬───────────┘│
│         │                │                     │            │
│  ┌──────▼────────────────▼─────────────────────▼──────────┐ │
│  │              Helper Functions                          │ │
│  │  get_azure_connection()  _pat_headers()  _strip_html() │ │
│  │  _pat_headers_json_patch()  generate_steps_html()      │ │
│  └──────┬────────────────┬────────────────────────────────┘ │
└─────────┼────────────────┼──────────────────────────────────┘
          │                │
          ▼                ▼
  ┌───────────────┐  ┌─────────────────┐
  │ Azure DevOps  │  │ Azure DevOps    │
  │ Python SDK    │  │ REST API v7.1   │
  │ (Connection)  │  │ (requests lib)  │
  └───────┬───────┘  └────────┬────────┘
          │                   │
          ▼                   ▼
  ┌───────────────────────────────────────┐
  │     Azure DevOps Services            │
  │  (dev.azure.com/<organization>)      │
  └───────────────────────────────────────┘
```

### Dual API Strategy

| Approach | Used By | Reason |
|----------|---------|--------|
| **Azure DevOps Python SDK** (`azure.devops.connection.Connection`) | `projects_*`, `repositories_*`, `pullrequests_*`, `pipelines_*`, `workitems_list`, `workitems_get`, `workitems_create`, `workitems_create_test_case`, `workitems_get_test_case_details` | Strongly typed, handles pagination |
| **Direct REST API** (`requests.patch/post`) | `workitems_update_work_item`, `testplans_create_from_epic` | Test Plan APIs and JSON Patch operations not fully supported by the SDK |

---

## Configuration & Environment

The server reads configuration from a `.env` file at the project root via `python-dotenv`.

| Variable | Required | Description | Example |
|----------|----------|-------------|---------|
| `AZURE_DEVOPS_ORG_URL` | ✅ | Full URL to the Azure DevOps organization | `https://dev.azure.com/adesso-intern` |
| `AZURE_DEVOPS_PAT` | ✅ | Personal Access Token with appropriate scopes | `BUD7WZ...` |
| `AZURE_DEVOPS_PROJECT` | ✅ | Default project name (used when tool params omit project) | `adGPT - Project Group Paderborn` |
| `LOG_LEVEL` | ❌ | Logging verbosity | `info` |

### Required PAT Scopes

| Scope | Permission | Used By |
|-------|-----------|---------|
| Work Items | Read & Write | All `workitems_*` tools, `testplans_create_from_epic` |
| Code | Read | `repositories_*`, `pullrequests_*` |
| Build | Read | `pipelines_*` |
| Test Management | Read & Write | `testplans_create_from_epic` |
| Project & Team | Read | `projects_*` |

---

## Authentication

The server uses two authentication mechanisms depending on the API approach:

### 1. SDK Authentication (`get_azure_connection`)
```python
credentials = BasicAuthentication("", AZURE_DEVOPS_PAT)
connection = Connection(base_url=AZURE_DEVOPS_ORG_URL, creds=credentials)
```
Used for most operations. Returns a `Connection` object that provides typed clients (`get_core_client()`, `get_git_client()`, `get_build_client()`, `get_work_item_tracking_client()`).

### 2. REST API Authentication (`_pat_headers`, `_pat_headers_json_patch`)
```python
auth = base64.b64encode(f":{pat}".encode("utf-8")).decode("utf-8")
headers = {"Authorization": f"Basic {auth}"}
```
Used for direct REST API calls. Two variants exist:
- **`_pat_headers()`** — Standard `Authorization` header
- **`_pat_headers_json_patch()`** — Adds `Content-Type: application/json-patch+json` for work item update operations

---

## Helper Functions (Internal)

These are internal utility functions **not** exposed as MCP tools:

| Function | Signature | Purpose |
|----------|-----------|---------|
| `get_azure_connection()` | `() → Connection` | Creates an Azure DevOps SDK connection. Raises `RuntimeError` if credentials are missing. |
| `_pat_headers_json_patch()` | `() → Dict[str, str]` | Returns HTTP headers for JSON Patch operations (work item updates). |
| `_pat_headers()` | `() → Dict[str, str]` | Returns HTTP headers with Basic auth for standard REST calls. |
| `_strip_html(s)` | `(str) → str` | Strips HTML tags and collapses whitespace. Used to clean work item descriptions. |
| `generate_steps_html(description)` | `(str) → str` | Converts plain-text lines into an Azure DevOps Test Case Steps HTML table. Each non-empty line becomes a numbered step row. |

---

## MCP Tools Reference

All tools are registered via the `@mcp.tool(name="...")` decorator. Each returns a `dict` (or `str`) with structured results. On error, the return includes an `"error"` key.

---

### Projects

#### `projects_list_projects`

| Property | Value |
|----------|-------|
| **Tool Name** | `projects_list_projects` |
| **Parameters** | None |
| **Returns** | `{ count, projects: [{ id, name, description, state }] }` |
| **Description** | Lists all Azure DevOps projects visible to the configured PAT. |

#### `projects_list_project_teams`

| Property | Value |
|----------|-------|
| **Tool Name** | `projects_list_project_teams` |
| **Parameters** | `project_id_or_name: Optional[str]` (defaults to `AZURE_DEVOPS_PROJECT`) |
| **Returns** | `{ project, count, teams: [{ id, name, description, projectName }] }` |
| **Description** | Lists teams for a given project. |

---

### Repositories

#### `repositories_list_repos_by_project`

| Property | Value |
|----------|-------|
| **Tool Name** | `repositories_list_repos_by_project` |
| **Parameters** | `project_id_or_name: Optional[str]` |
| **Returns** | `{ project, count, repositories: [{ id, name, webUrl }] }` |
| **Description** | Lists all Git repositories within a project. |

---

### Pull Requests

#### `pullrequests_list_pull_requests_by_project`

| Property | Value |
|----------|-------|
| **Tool Name** | `pullrequests_list_pull_requests_by_project` |
| **Parameters** | `project_id_or_name: Optional[str]`, `top: int = 10` |
| **Returns** | `{ project, count, pullRequests: [{ id, title, repository, repositoryId, createdBy, status, creationDate, isDraft }], message }` |
| **Description** | Lists pull requests across **all repositories** within a project. Iterates over each repo and aggregates results. Silently skips repos that error. |

---

### Pipelines

#### `pipelines_list_pipelines`

| Property | Value |
|----------|-------|
| **Tool Name** | `pipelines_list_pipelines` |
| **Parameters** | `project_id_or_name: Optional[str]` |
| **Returns** | `{ project, count, pipelines: [{ id, name, path, queueStatus }] }` |
| **Description** | Lists build pipeline definitions. |

---

### Work Items

#### `workitems_list_work_items`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_list_work_items` |
| **Parameters** | `project_id: Optional[str]`, `top: int = 10` |
| **Returns** | `{ project, count, items: [{ id, title, state, type, assignedTo }] }` |
| **Description** | Lists most recent work items using WIQL query ordered by `CreatedDate DESC`. Auto-resolves GUID project IDs to project names. |

#### `workitems_get_work_item`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_get_work_item` |
| **Parameters** | `work_item_id: int` |
| **Returns** | `{ id, title, description, reproSteps, state, type, assignedTo, createdBy, createdDate, changedDate, priority, url }` |
| **Description** | Retrieves full details for a single work item with `expand=All`. Includes HTML link to the work item in Azure DevOps. |

#### `workitems_create_work_item`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_create_work_item` |
| **Parameters** | `work_item_type: str`, `title: str`, `description: Optional[str]`, `project_id_or_name: Optional[str]`, `assigned_to: Optional[str]`, `priority: Optional[int]` |
| **Returns** | `{ id, title, type, state, url }` |
| **Description** | Creates a new work item (Bug, Task, User Story, etc.) via the SDK. Supports optional description, assignment, and priority. |

#### `workitems_update_work_item`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_update_work_item` |
| **Parameters** | `work_item_id: int`, `patch_ops: Any` (list or JSON string), `expected_rev: Optional[int]` |
| **Returns** | `{ id, rev, url, updated_fields }` |
| **Description** | Updates a work item using JSON Patch operations via direct REST API (`PATCH /_apis/wit/workitems/{id}?api-version=7.1`). Supports optimistic concurrency via `expected_rev` (adds a `test` op on `/rev`). Accepts `patch_ops` as either a Python list or a JSON string. |

#### `workitems_generate_test_cases`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_generate_test_cases` |
| **Parameters** | `work_item_id: int` |
| **Returns** | `str` (Markdown table) |
| **Description** | Generates a Markdown test case table from a work item's title and description. Returns 3 template test cases (reproduce, normal flow, edge cases). Even if the work item fetch fails, returns a fallback table with the error appended. |

---

### Test Cases

#### `workitems_create_test_case`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_create_test_case` |
| **Parameters** | `title: str`, `description: str`, `parent_bug_id: int`, `project: str` (default: project-specific), `area_path: str`, `iteration_path: str`, `priority: int = 2` |
| **Returns** | `{ id, url, title, bug_id, steps_count }` |
| **Description** | Creates a Test Case work item in Azure DevOps with properly formatted Steps XML. |

**Key Behaviors:**
- Parses description lines into individual test steps
- Strips leading numbering/bullets (e.g., `1. `, `- `, `• `) to prevent double-numbering
- Builds Azure DevOps Steps XML format (`<steps><step><parameterizedString>...</parameterizedString></step></steps>`)
- XML-escapes special characters in step text
- **Auto-assigns** Test Case to the bug's creator (`System.CreatedBy`) — best-effort
- **Links** Test Case to parent bug via `Microsoft.VSTS.Common.TestedBy-Forward` relation — best-effort (if rejected, Test Case still created without the link)

#### `workitems_get_test_case_details`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_get_test_case_details` |
| **Parameters** | `test_case_id: int` |
| **Returns** | `{ id, rev, title, state, area_path, iteration_path, priority, steps_parse_ok, steps_count, steps: [{ num, id, type, action, expected }] }` |
| **Description** | Retrieves and parses Test Case steps from `Microsoft.VSTS.TCM.Steps`. |

**Key Behaviors:**
- Supports **both XML and JSON** step formats
- XML: Parses `<steps><step><parameterizedString>` elements
- JSON: Handles `[{action, expected}]` or `{steps: [{...}]}` structures
- Converts HTML entities in steps to plain text (`<br>` → newline, strips tags)
- Splits "Expected result:" from action text when the expected field is empty
- Filters out empty placeholder steps (both action and expected blank) and renumbers
- On parse failure: returns `steps_parse_ok: false` with `error` and `raw_steps_field`

---

### Test Plans

#### `testplans_create_from_epic`

| Property | Value |
|----------|-------|
| **Tool Name** | `testplans_create_from_epic` |
| **Parameters** | `epic_id: int`, `project_id_or_name: Optional[str]`, `area_path: Optional[str]`, `iteration: Optional[str]` |
| **Returns** | `{ plan_id, plan_name, epic_id, epic_title, children_found, suites_created, test_cases_linked, suites: [...], url }` |
| **Description** | Auto-generates a complete test plan from an Epic work item. This is a **composite/orchestration tool** that performs multiple API calls. |

**Execution Steps:**
1. **Fetch Epic** — Gets the Epic title and relations
2. **Discover children** — WIQL query using `System.LinkTypes.Hierarchy-Forward` to find all child work items (User Stories, Bugs, Tasks)
3. **Create Test Plan** — `POST /_apis/testplan/plans` with name `"TP – <Epic Title>"`
4. **Create Test Suites** — One static test suite per child work item under the plan's root suite
5. **Link Test Cases** — For each child, finds existing Test Case work items via `TestedBy` relations and adds them to the corresponding suite
6. **Return summary** — Comprehensive result with counts and suite-level detail

---

### Work Item Operations (Extended)

#### `update_tc_steps`

| Property | Value |
|----------|-------|
| **Tool Name** | `update_tc_steps` |
| **Parameters** | `tc_id: int`, `steps: str` |
| **Returns** | `dict` (result from `workitems_update_work_item`) |
| **Description** | Updates test case steps using a compact pipe-delimited format. Steps are separated by `|`; within each step, the action and expected result are separated by `;`. If no `;` is present, expected defaults to `"Verify"`. Builds Azure DevOps Steps XML and delegates to `workitems_update_work_item`. |

**Example input:**
```
"Click login;Login page loads | Enter credentials;Form validates | Submit;Dashboard shown"
```

#### `workitems_assign_user`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_assign_user` |
| **Parameters** | `work_item_id: int`, `user_email: str` |
| **Returns** | `{ message }` or `{ error }` |
| **Description** | Assigns an existing work item to a specific user by email address. Uses direct REST API with `HTTPBasicAuth`. |

#### `workitems_link_parent_child`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_link_parent_child` |
| **Parameters** | `parent_id: int`, `child_id: int` |
| **Returns** | `{ message }` or `{ error }` |
| **Description** | Creates a parent-child hierarchy link between two existing work items using `System.LinkTypes.Hierarchy-Reverse`. |

#### `workitems_create_epic`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_create_epic` |
| **Parameters** | `title: str`, `description: str?`, `assigned_to: str?`, `priority: int = 2`, `parent_id: int?`, `start_date: str?`, `end_date: str?`, `sprint_days: int = 7`, `project_id: str?` |
| **Returns** | `{ id, title, state, type, startDate, endDate, sprintDays, url, message }` |
| **Description** | Creates an Epic work item with automatic sprint date calculation. If only `start_date` is provided, `end_date` defaults to `start_date + sprint_days`. Optionally links to a parent work item. |

#### `workitems_daily_overview`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_daily_overview` |
| **Parameters** | `assigned_to: str?`, `project_id: str?` |
| **Returns** | `{ project, date, totalItems, overdue, dueToday, dueSoon, items: [...], message }` |
| **Description** | Returns all active (non-Closed/Removed/Done) work items sorted by deadline proximity. Items are labeled with urgency: `OVERDUE`, `DUE TODAY`, `DUE SOON`, `UPCOMING`, or `NO DEADLINE`. Ideal for daily standup summaries. |

#### `workitems_search_similar`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_search_similar` |
| **Parameters** | `search_text: str`, `project_id: str?`, `top: int = 10` |
| **Returns** | `{ project, searchKeywords, count, items: [...], message }` |
| **Description** | Searches for existing work items similar to the given text. Extracts up to 8 meaningful keywords (filtering stop words), then queries via WIQL with `Contains` on both title and description. Useful for duplicate detection before creating new work items. |

---

### Utility

#### `workitems_echo`

| Property | Value |
|----------|-------|
| **Tool Name** | `workitems_echo` |
| **Parameters** | `message: str` |
| **Returns** | `str` (`"ECHO: <message>"`) |
| **Description** | Simple echo tool for connectivity testing. |

---

## Server Startup & Transport

```python
if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001, path="/mcp")
```

| Setting | Value |
|---------|-------|
| **Transport** | `streamable-http` |
| **Host** | `0.0.0.0` (all interfaces) |
| **Port** | `8001` |
| **Endpoint** | `/mcp` |
| **Server Name** | `Azure DevOps Agent` |

### Startup Validation
The server validates that all three required environment variables (`AZURE_DEVOPS_ORG_URL`, `AZURE_DEVOPS_PAT`, `AZURE_DEVOPS_PROJECT`) are present before starting. If any are missing, it prints instructions and exits with code 1.

---

## Error Handling Patterns

All tools follow a consistent error-handling pattern:

```python
@mcp.tool(name="tool_name")
def tool_function(params) -> dict:
    try:
        # ... operation ...
        return { "key": "value" }
    except Exception as e:
        return { "error": str(e), "context_key": context_value }
```

**Conventions:**
- **Never raises exceptions** to the MCP framework — all errors are captured and returned as `{"error": "..."}` in the response dict
- **Context keys** (e.g., `project`, `work_item_id`) are included in error responses to aid debugging
- **Best-effort operations** (e.g., auto-assign, link relations) use nested try/except blocks and silently skip on failure
- `workitems_generate_test_cases` returns a **fallback Markdown table** even on error, appending the error message at the bottom

---

## Test Client

`test_mcp_client.py` is an MCP server smoke test that verifies:
1. **Session initialization** — Sends `initialize` JSON-RPC to the server
2. **Tool discovery** — Calls `tools/list` and prints available tools
3. **Echo round-trip** — Calls `workitems_echo` and verifies the response
4. **Project listing** — Calls `projects_list_projects` (requires valid PAT)

**Usage:**
```bash
# Start the server first
python server.py

# In another terminal
python test_mcp_client.py
```

---

## Dependencies

| Package | Purpose |
|---------|---------|
| `fastmcp` | MCP server framework (tool registration, transport) |
| `azure-devops` | Azure DevOps Python SDK (typed clients for projects, repos, work items, etc.) |
| `msrest` | Authentication (`BasicAuthentication`) for Azure SDK |
| `python-dotenv` | Load `.env` file into environment variables |
| `requests` | Direct REST API calls (work item updates, test plan creation) |
| `rapidfuzz` | Fuzzy string matching for `workitems_search_similar` |

### Standard Library Usage
- `os` — Environment variable access
- `re` — Regex for HTML stripping, step parsing
- `base64` — PAT encoding for Basic auth
- `json` — JSON step format parsing
- `xml.etree.ElementTree` — XML step format parsing
- `xml.sax.saxutils` — XML escaping (`escape`)
- `typing` — Type hints (`Optional`, `Any`, `Dict`, `List`)

---

## Quick Reference: All Tools

| # | Tool Name | Category | Method | Parameters |
|---|-----------|----------|--------|------------|
| 1 | `projects_list_projects` | Projects | SDK | — |
| 2 | `projects_list_project_teams` | Projects | SDK | `project_id_or_name?` |
| 3 | `repositories_list_repos_by_project` | Repos | SDK | `project_id_or_name?` |
| 4 | `pullrequests_list_pull_requests_by_project` | PRs | SDK | `project_id_or_name?`, `top?` |
| 5 | `pipelines_list_pipelines` | Pipelines | SDK | `project_id_or_name?` |
| 6 | `workitems_list_work_items` | Work Items | SDK | `project_id?`, `top?` |
| 7 | `workitems_get_work_item` | Work Items | SDK | `work_item_id` |
| 8 | `workitems_create_work_item` | Work Items | SDK | `work_item_type`, `title`, `description?`, `project?`, `assigned_to?`, `priority?` |
| 9 | `workitems_update_work_item` | Work Items | REST | `work_item_id`, `patch_ops`, `expected_rev?` |
| 10 | `workitems_generate_test_cases` | Test Cases | SDK | `work_item_id` |
| 11 | `update_tc_steps` | Test Cases | REST | `tc_id`, `steps` |
| 12 | `workitems_create_test_case` | Test Cases | SDK | `title`, `description`, `parent_bug_id`, `project?`, `area_path?`, `iteration_path?`, `priority?` |
| 13 | `workitems_get_test_case_details` | Test Cases | SDK | `test_case_id` |
| 14 | `testplans_create_from_epic` | Test Plans | REST+SDK | `epic_id`, `project?`, `area_path?`, `iteration?` |
| 15 | `workitems_assign_user` | Work Items | REST | `work_item_id`, `user_email` |
| 16 | `workitems_link_parent_child` | Work Items | REST | `parent_id`, `child_id` |
| 17 | `workitems_create_epic` | Work Items | REST | `title`, `description?`, `assigned_to?`, `priority?`, `parent_id?`, `start_date?`, `end_date?`, `sprint_days?`, `project_id?` |
| 18 | `workitems_daily_overview` | Work Items | SDK | `assigned_to?`, `project_id?` |
| 19 | `workitems_search_similar` | Work Items | SDK | `search_text`, `project_id?`, `top?` |
| 20 | `workitems_echo` | Utility | — | `message` |
