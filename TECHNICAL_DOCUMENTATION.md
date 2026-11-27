# Azure DevOps FastMCP Server — Technical Documentation

> **Version**: 1.2  
> **Last Updated**: November 27, 2026  
> **Primary File**: `server.py` (~1590 lines, 20 tools)

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Design Layers](#design-layers)
4. [Security Model](#security-model)
5. [Configuration & Environment](#configuration--environment)
6. [Authentication](#authentication)
7. [Helper Functions (Internal)](#helper-functions-internal)
8. [MCP Tools Reference](#mcp-tools-reference)
   - [Projects](#projects)
   - [Repositories](#repositories)
   - [Pull Requests](#pull-requests)
   - [Pipelines](#pipelines)
   - [Work Items](#work-items)
   - [Test Cases](#test-cases)
   - [Test Plans](#test-plans)
   - [Utility](#utility)
9. [Server Startup & Transport](#server-startup--transport)
10. [Error Handling Patterns](#error-handling-patterns)
11. [Known Limitations](#known-limitations)
12. [Test Client](#test-client)
13. [Dependencies](#dependencies)
14. [Changelog](#changelog)
15. [Quick Reference: All Tools](#quick-reference-all-tools)

---

## Overview

The **Azure DevOps FastMCP Server** is a Python-based MCP (Model Context Protocol) server that exposes Azure DevOps operations as AI-consumable tools. Built on the [`fastmcp`](https://github.com/jlowin/fastmcp) framework, the server enables AI agents to interact with Azure DevOps projects, repositories, pipelines, work items, test cases, and test plans through a standard MCP interface.

### Key Capabilities
- **Full work-item lifecycle**: List, get, create, and update work items (Bugs, Tasks, User Stories, Epics)
- **Test case management**: Generate, create, and inspect test cases with full Azure DevOps Steps XML support
- **Test plan generation**: Automatically create test plans from Epics with suite-per-child architecture
- **Project / repo / PR / pipeline introspection**: Query organizational structure and CI/CD state
- **Duplicate detection**: Keyword candidate retrieval followed by similarity ranking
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
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────────────┐ │
│  │  @mcp.tool   │ │  @mcp.tool   │ │     @mcp.tool        │ │
│  │  projects_*  │ │ workitems_*  │ │  testplans_*         │ │
│  └──────┬───────┘ └──────┬───────┘ └──────────┬───────────┘ │
│         │                │                     │            │
│  ┌──────▼────────────────▼─────────────────────▼──────────┐ │
│  │                  Helper Functions                      │ │
│  │  get_azure_connection()   _pat_headers_json_patch()    │ │
│  │  _wiql_str()  _resolve_project_name()  _html_url()     │ │
│  │  _build_steps_xml()  _strip_html()  _ok()              │ │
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
  │        Azure DevOps Services          │
  │      (dev.azure.com/<organization>)   │
  └───────────────────────────────────────┘
```

### Dual API Strategy

| Approach | Used By | Reason |
|----------|---------|--------|
| **Azure DevOps Python SDK** (`azure.devops.connection.Connection`) | `projects_*`, `repositories_*`, `pullrequests_*`, `pipelines_*`, `workitems_list_work_items`, `workitems_get_work_item`, `workitems_create_work_item`, `workitems_generate_test_cases`, `workitems_create_test_case`, `workitems_get_test_case_details`, `workitems_daily_overview`, `workitems_search_similar` | Strongly typed, handles pagination |
| **Direct REST API** (`requests.patch` / `requests.post`) | `workitems_update_work_item`, `workitems_assign_user`, `workitems_link_parent_child`, `workitems_create_epic`, `testplans_create_from_epic` | Test Plan APIs and JSON Patch operations are not fully supported by the SDK |

All REST calls share one auth path (`_basic_auth_value()`) and one success predicate (`_ok()`, which accepts any `2xx` rather than only `200`).

---

## Design Layers

The server is deliberately built in three layers that fail in different ways and are therefore tuned separately. This separation is the main organising idea of the codebase.

| Layer | What it is | Failure mode |
|-------|-----------|--------------|
| **1. Tool implementations** | The Azure DevOps calls themselves, SDK or REST | Wrong result, exception, API rejection |
| **2. Call contracts** | Each tool's type signature, which FastMCP turns into the JSON schema the model must satisfy | The model is *permitted* to send something the tool cannot handle |
| **3. Tool descriptions** | The docstrings the model reads when choosing a tool | The model picks the wrong tool, or the right tool for the wrong reason |

A description is a request; a schema is a constraint. Most of the reliability work on this server has been at layers 2 and 3. Concretely:

- `workitems_update_work_item` is typed `List[Dict[str, Any]]`, not `Any`, so the schema itself rejects a scalar or a bare object.
- Its docstring explicitly redirects the model to the narrower tools (`workitems_assign_user`, `workitems_link_parent_child`, `workitems_update_test_case_steps`) rather than relying on the model to prefer them.
- `pullrequests_list_pull_requests_by_project` names its limit `top_per_repo`, because the previous name `top` described a per-repository cap while reading as a total.

---

## Security Model

Arguments to these tools are not written by a developer. They are generated by a model from text a user pasted into a chat box, so the trust boundary sits at the tool signature, not at the application edge. Three consequences are handled explicitly.

### 1. WIQL string escaping

Every value interpolated into a WIQL query passes through `_wiql_str()`, which doubles single quotes (WIQL's escape form). This matters most in `workitems_search_similar`, whose documented purpose invites a user to paste code or an error message — both of which routinely contain apostrophes.

Without escaping, a single `'` produces a malformed query, and a crafted value can close the string literal early and append its own predicates, dropping the `System.TeamProject` and `System.State` filters that scope the result set.

```python
def _wiql_str(value: Any) -> str:
    return str(value if value is not None else "").replace("'", "''")
```

Escaped call sites: `workitems_list_work_items`, `workitems_daily_overview` (project and assignee), `workitems_search_similar` (project and all keywords, title and description), `testplans_create_from_epic`. Numeric identifiers are coerced with `int()` rather than escaped.

### 2. JSON Patch validation

`workitems_update_work_item` is the only tool that can write arbitrary fields, so its payload is validated before transmission rather than forwarded:

| Check | Rejects |
|-------|---------|
| `op ∈ {add, replace, remove}` | `test`, `move`, `copy`, and anything unrecognised |
| `path` starts with `/fields/` or `/relations/` | `/rev`, `/id`, and other document-level paths |
| `add` / `replace` carry a `value` | Silently no-op operations |

The one `test` op the server itself emits is the optimistic-concurrency check on `/rev`, added from the `expected_rev` parameter — callers cannot supply it directly.

### 3. Credential handling

The PAT is read from the environment only, never from a tool argument, and never echoed in a return value or error message. REST failures return `status_code` and a truncated `response` body; request headers are not included. `.env` must stay gitignored, and `.env.example` must contain a placeholder rather than a token prefix.

### Timeouts

Every `requests` call sets `timeout=30`. An MCP tool that hangs indefinitely blocks the calling agent's turn with no error to act on, so a failed request is strictly better than a stalled one.

---

## Configuration & Environment

The server reads configuration from a `.env` file at the project root via `python-dotenv`.

| Variable | Required | Description | Example |
|----------|----------|-------------|---------|
| `AZURE_DEVOPS_ORG_URL` | ✅ | Full URL to the Azure DevOps organization | `https://dev.azure.com/your-org` |
| `AZURE_DEVOPS_PAT` | ✅ | Personal Access Token with the scopes below | `<your-pat-here>` |
| `AZURE_DEVOPS_PROJECT` | ✅ | Default project name, used when a tool's project parameter is omitted | `My Project` |

> Never commit a real PAT, and never place one in `.env.example` or in this table. If a token has ever been committed, revoke it in Azure DevOps and issue a new one — rewriting the file does not remove it from git history.

### Required PAT Scopes

| Scope | Permission | Used By |
|-------|-----------|---------|
| Work Items | Read & Write | All `workitems_*` tools, `testplans_create_from_epic` |
| Code | Read | `repositories_*`, `pullrequests_*` |
| Build | Read | `pipelines_*` |
| Test Management | Read & Write | `testplans_create_from_epic` |
| Project & Team | Read | `projects_*` |

### Project resolution

Tools accept either a project name or a project GUID. `_resolve_project_name()` detects a GUID by shape (36 characters, four hyphens) and translates it to a name via the Core client, because WIQL's `System.TeamProject` predicate matches on name. Non-GUID values pass through unchanged, and a failed lookup falls back to the original value rather than raising.

---

## Authentication

The server uses two authentication mechanisms depending on the API approach.

### 1. SDK Authentication (`get_azure_connection`)

```python
credentials = BasicAuthentication("", AZURE_DEVOPS_PAT)
connection = Connection(base_url=AZURE_DEVOPS_ORG_URL, creds=credentials)
```

Returns a `Connection` providing typed clients (`get_core_client()`, `get_git_client()`, `get_build_client()`, `get_work_item_tracking_client()`). Raises `RuntimeError` if either credential is missing.

### 2. REST API Authentication

One encoder, three header variants, so Content-Type is set in the helper rather than mutated at each call site:

```python
def _basic_auth_value() -> str:
    pat = AZURE_DEVOPS_PAT or os.getenv("AZURE_DEVOPS_PAT")
    if not pat:
        raise RuntimeError("Missing AZURE_DEVOPS_PAT environment variable.")
    return base64.b64encode(f":{pat}".encode("utf-8")).decode("utf-8")
```

| Helper | Headers |
|--------|---------|
| `_pat_headers()` | `Authorization` only |
| `_pat_headers_json()` | `Authorization` + `Content-Type: application/json` — Test Plan endpoints |
| `_pat_headers_json_patch()` | `Authorization` + `Content-Type: application/json-patch+json` — all work item writes |

All five REST tools use these helpers. `HTTPBasicAuth` is no longer used anywhere; three tools previously authenticated through it, which meant two mechanisms for the same thing.

---

## Helper Functions (Internal)

Internal utilities, **not** exposed as MCP tools.

| Function | Signature | Purpose |
|----------|-----------|---------|
| `get_azure_connection()` | `() → Connection` | Creates an Azure DevOps SDK connection. Raises `RuntimeError` if credentials are missing. |
| `_basic_auth_value()` | `() → str` | Base64-encodes `:<PAT>` for Basic auth. Single source for PAT encoding. |
| `_pat_headers()` | `() → Dict[str, str]` | `Authorization` header only. |
| `_pat_headers_json()` | `() → Dict[str, str]` | `Authorization` + `application/json`. |
| `_pat_headers_json_patch()` | `() → Dict[str, str]` | `Authorization` + `application/json-patch+json`. |
| `_org_url()` | `() → str` | Organization URL with any trailing slash removed. |
| `_ok(response)` | `(Response) → bool` | True for any `2xx`. Replaces scattered `== 200` checks that treated `201 Created` as failure. |
| `_wiql_str(value)` | `(Any) → str` | Escapes a value for a single-quoted WIQL literal by doubling quotes. See [Security Model](#security-model). |
| `_looks_like_guid(value)` | `(str) → bool` | Shape test: 36 characters with four hyphens. |
| `_resolve_project_name(connection, project)` | `(Connection, Optional[str]) → Optional[str]` | Translates a GUID project ID to its name for WIQL. Passes names through; falls back to the input on lookup failure. |
| `_html_url(work_item)` | `(Any) → Optional[str]` | Reads the browser URL from the SDK's private `_links.additional_properties` without assuming it is present. |
| `_strip_html(s)` | `(Any) → str` | Strips tags and collapses whitespace. Used on descriptions. |
| `_display_name(field_value)` | `(Any) → Optional[str]` | Extracts `displayName` from an identity field, or `None` if it is not a dict. |
| `_build_steps_xml(pairs)` | `(List[Tuple[str, str]]) → str` | Builds classic Azure DevOps Steps XML from `(action, expected)` pairs, XML-escaping both. Shared by `workitems_create_test_case` and `workitems_update_test_case_steps`. |

### Module constants

```python
_ALLOWED_PATCH_OPS      = {"add", "replace", "remove"}
_ALLOWED_PATCH_PREFIXES = ("/fields/", "/relations/")
```

---

## MCP Tools Reference

All tools are registered via the `@mcp.tool(name="...")` decorator and every tool has a docstring, because for an MCP server the docstring **is** the tool description the model reads. Each returns a `dict` (or `str`) with structured results. On error, the return includes an `"error"` key.

---

### Projects

#### `projects_list_projects`

| Property | Value |
|----------|-------|
| **Parameters** | None |
| **Returns** | `{ count, projects: [{ id, name, description, state }] }` |
| **Description** | Lists all Azure DevOps projects visible to the configured PAT. |

#### `projects_list_project_teams`

| Property | Value |
|----------|-------|
| **Parameters** | `project_id_or_name: Optional[str]` (defaults to `AZURE_DEVOPS_PROJECT`) |
| **Returns** | `{ project, count, teams: [{ id, name, description, projectName }] }` |
| **Description** | Lists teams for a given project. |

---

### Repositories

#### `repositories_list_repos_by_project`

| Property | Value |
|----------|-------|
| **Parameters** | `project_id_or_name: Optional[str]` |
| **Returns** | `{ project, count, repositories: [{ id, name, webUrl }] }` |
| **Description** | Lists all Git repositories within a project. |

---

### Pull Requests

#### `pullrequests_list_pull_requests_by_project`

| Property | Value |
|----------|-------|
| **Parameters** | `project_id_or_name: Optional[str]`, `top_per_repo: int = 10`, `max_total: int = 100` |
| **Returns** | `{ project, count, truncated, pullRequests: [{ id, title, repository, repositoryId, createdBy, status, creationDate, isDraft }], message }` |
| **Description** | Lists pull requests across **all repositories** within a project. Iterates over each repo and aggregates results, silently skipping repos that error. |

**Note on the limits.** `top_per_repo` caps results *per repository*; `max_total` caps the combined result. Both are needed: a project with 6 repositories and `top_per_repo=10` yields up to 60 items, which is not what a caller reading a single `top` parameter expects. When the combined cap is hit, `truncated` is `true` and the message says so.

---

### Pipelines

#### `pipelines_list_pipelines`

| Property | Value |
|----------|-------|
| **Parameters** | `project_id_or_name: Optional[str]` |
| **Returns** | `{ project, count, pipelines: [{ id, name, path, queueStatus }] }` |
| **Description** | Lists build pipeline definitions. |

---

### Work Items

#### `workitems_list_work_items`

| Property | Value |
|----------|-------|
| **Parameters** | `project_id: Optional[str]`, `top: int = 10` |
| **Returns** | `{ project, count, items: [{ id, title, state, type, assignedTo }] }` |
| **Description** | Lists most recent work items using a WIQL query ordered by `CreatedDate DESC`. Resolves GUID project IDs to names via `_resolve_project_name()`. |

#### `workitems_get_work_item`

| Property | Value |
|----------|-------|
| **Parameters** | `work_item_id: int` |
| **Returns** | `{ id, title, description, reproSteps, state, type, assignedTo, createdBy, createdDate, changedDate, priority, url }` |
| **Description** | Retrieves full details for a single work item with `expand=All`. The browser URL is read defensively via `_html_url()`. |

#### `workitems_create_work_item`

| Property | Value |
|----------|-------|
| **Parameters** | `work_item_type: str`, `title: str`, `description: Optional[str]`, `project_id_or_name: Optional[str]`, `assigned_to: Optional[str]`, `priority: Optional[int]` |
| **Returns** | `{ id, title, type, state, url }` |
| **Description** | Creates a work item (Bug, Task, User Story, etc.) via the SDK. Supports optional description, assignment, and priority 1–4. |

#### `workitems_update_work_item`

| Property | Value |
|----------|-------|
| **Parameters** | `work_item_id: int`, `patch_ops: List[Dict[str, Any]]`, `expected_rev: Optional[int]` |
| **Returns** | `{ id, rev, url, updated_fields }` |
| **Description** | Updates a work item using JSON Patch via `PATCH /_apis/wit/workitems/{id}?api-version=7.1`. |

**Key behaviours:**
- **Validates before sending.** Operations outside `add`/`replace`/`remove`, paths outside `/fields/` and `/relations/`, and `add`/`replace` without a `value` are rejected with a descriptive `error` rather than forwarded. See [Security Model](#security-model).
- **Optimistic concurrency.** Supplying `expected_rev` prepends a `test` op on `/rev`, so the update fails rather than overwriting a concurrent edit. Pass the `rev` from a prior read.
- **Backwards compatible.** A JSON *string* for `patch_ops` is still parsed, so older callers continue to work; the declared type is the list form so the schema steers the model correctly.
- **Docstring redirects.** It names `workitems_assign_user`, `workitems_link_parent_child` and `workitems_update_test_case_steps` as the preferred tools, because this one is the general escape hatch.

#### `workitems_assign_user`

| Property | Value |
|----------|-------|
| **Parameters** | `work_item_id: int`, `user_email: str` |
| **Returns** | `{ message, id }` or `{ error, status_code, response }` |
| **Description** | Assigns an existing work item to a user by email, via REST with `_pat_headers_json_patch()`. |

#### `workitems_link_parent_child`

| Property | Value |
|----------|-------|
| **Parameters** | `parent_id: int`, `child_id: int` |
| **Returns** | `{ message }` or `{ error, status_code, response }` |
| **Description** | Creates a parent-child hierarchy link using `System.LinkTypes.Hierarchy-Reverse` on the child. |

#### `workitems_create_epic`

| Property | Value |
|----------|-------|
| **Parameters** | `title: str`, `description: str?`, `assigned_to: str?`, `priority: int = 2`, `parent_id: int?`, `start_date: str?`, `end_date: str?`, `sprint_days: int = 7`, `project_id: str?` |
| **Returns** | `{ id, title, state, type, startDate, endDate, sprintDays, url, message, parentId? }` |
| **Description** | Creates an Epic with automatic sprint date calculation. If `end_date` is omitted it defaults to `start_date + sprint_days`; if `start_date` is omitted it defaults to today. Optionally links to a parent. |

**Key behaviours:**
- Uses **`POST`** against `/_apis/wit/workitems/$Epic`, which is the documented method for creating a work item. Earlier versions sent `PATCH`.
- Rejects `end_date` earlier than `start_date`.
- A malformed date returns `{"error": "Invalid date format, expected YYYY-MM-DD: ..."}` rather than a raw `ValueError` string.

#### `workitems_daily_overview`

| Property | Value |
|----------|-------|
| **Parameters** | `assigned_to: str?`, `project_id: str?` |
| **Returns** | `{ project, date, totalItems, overdue, dueToday, dueSoon, items: [...], message }` |
| **Description** | Returns all active (non-Closed/Removed/Done) work items sorted by deadline proximity. Items carry an urgency label: `OVERDUE`, `DUE TODAY`, `DUE SOON`, `UPCOMING`, or `NO DEADLINE`. Items with a deadline sort first, nearest leading; undated items last. |

#### `workitems_search_similar`

| Property | Value |
|----------|-------|
| **Parameters** | `search_text: str`, `project_id: str?`, `top: int = 10` |
| **Returns** | `{ project, searchKeywords, candidatesConsidered, count, items: [{ id, title, type, state, priority, assignedTo, similarity }], message }` |
| **Description** | Finds existing work items similar to the given text, **ranked** by similarity. Useful for duplicate detection before creating a new item. |

**Two-stage retrieval:**
1. **Candidate gathering.** Up to 8 keywords are extracted (≥3 characters, stop words removed) and used in a WIQL `Contains` query over title and description, scoped to the project and excluding Closed and Removed. The candidate pool is `min(200, max(top * 5, 50))` — deliberately wider than `top`.
2. **Ranking.** Each candidate is scored against the *full* `search_text` with `rapidfuzz.fuzz.token_set_ratio` over its title plus HTML-stripped description. Results sort by `similarity` (0–100) descending and are truncated to `top`.

Stage 2 is why the tool is called *similar* rather than *matching*: ranking against the whole input means a candidate resembling the query overall outranks one that happened to contain a single common keyword. `candidatesConsidered` reports the pool size so a caller can tell whether the keyword stage was the limiting factor.

---

### Test Cases

#### `workitems_generate_test_cases`

| Property | Value |
|----------|-------|
| **Parameters** | `work_item_id: int` |
| **Returns** | `str` (Markdown table) |
| **Description** | Generates a Markdown test case table from a work item's title and description. Returns three template cases (reproduce, normal flow, edge cases). On fetch failure it still returns a fallback table with the error appended, so the caller always receives a usable document. |

#### `workitems_update_test_case_steps`

| Property | Value |
|----------|-------|
| **Parameters** | `tc_id: int`, `steps: str` |
| **Returns** | `dict` (result from `workitems_update_work_item`) |
| **Description** | Updates a Test Case's steps from a compact pipe-delimited string. Steps are separated by `|`; within a step, action and expected result are separated by `;`. With no `;`, the expected result defaults to `"Verify"`. Builds Steps XML via `_build_steps_xml()` and delegates to `workitems_update_work_item`. |

**Example input:**
```
"Click login;Login page loads | Enter credentials;Form validates | Submit;Dashboard shown"
```

**Renamed from `update_tc_steps`.** It was the only tool not following the `<area>_<action>` convention, which made it harder for the model to find among its siblings. Its step text is now XML-escaped — previously a step containing `&` or `<` produced a malformed `Microsoft.VSTS.TCM.Steps` field that the Azure DevOps Steps grid refuses to render.

#### `workitems_create_test_case`

| Property | Value |
|----------|-------|
| **Parameters** | `title: str`, `description: str`, `parent_bug_id: int`, `project: Optional[str]`, `area_path: Optional[str]`, `iteration_path: Optional[str]`, `priority: int = 2` |
| **Returns** | `{ id, url, title, bug_id, steps_count }` |
| **Description** | Creates a Test Case work item with properly formatted Steps XML. |

**Key behaviours:**
- **Defaults are derived, not hardcoded.** `project` falls back to `AZURE_DEVOPS_PROJECT`, `area_path` to the project, and `iteration_path` to `<project>\Sprint 1`. Earlier versions carried a specific project name as a literal default in the signature.
- Parses each non-empty description line into one step.
- Strips leading numbering and bullets (`1. `, `- `, `• `) to prevent double numbering in the Steps grid.
- Drops markdown headings and section labels (`### Steps`, `Expected result:`) so LLM-formatted input does not become a step.
- XML-escapes action and expected text via `_build_steps_xml()`.
- **Auto-assigns** the Test Case to the parent item's creator (`System.CreatedBy`) — best-effort.
- **Links** to the parent via `Microsoft.VSTS.Common.TestedBy-Forward` — best-effort; the Test Case is still created if the link is rejected.

#### `workitems_get_test_case_details`

| Property | Value |
|----------|-------|
| **Parameters** | `test_case_id: int` |
| **Returns** | `{ id, rev, title, state, area_path, iteration_path, priority, steps_parse_ok, steps_count, steps: [{ num, id, type, action, expected }] }` |
| **Description** | Retrieves and parses Test Case steps from `Microsoft.VSTS.TCM.Steps`. |

**Key behaviours:**
- Supports **both XML and JSON** step formats, dispatching on the first character of the field.
- XML: parses `<steps><step><parameterizedString>` elements.
- JSON: handles `[{action, expected}]` and `{steps: [{...}]}`.
- Converts HTML-ish step content to plain text (`<br>` → newline, tags stripped, blank runs collapsed).
- Splits a trailing `Expected result:` out of the action when the expected field is empty.
- Filters empty placeholder steps (action and expected both blank) and renumbers.
- **Explicit contract**: an empty Steps field is *not* a parse error — `steps_parse_ok` stays `true` with `steps_count: 0`. Only a genuinely unparseable field sets it `false` and adds `error` and `raw_steps_field`.

> Do **not** pass `expand` together with `fields` to `get_work_item`; the SDK rejects the combination. This tool requests `fields` only.

---

### Test Plans

#### `testplans_create_from_epic`

| Property | Value |
|----------|-------|
| **Parameters** | `epic_id: int`, `project_id_or_name: Optional[str]`, `area_path: Optional[str]`, `iteration: Optional[str]` |
| **Returns** | `{ plan_id, plan_name, epic_id, epic_title, children_found, suites_created, test_cases_linked, suites: [...], url }` |
| **Description** | Auto-generates a complete test plan from an Epic. This is a **composite / orchestration tool** performing multiple API calls. |

**Execution steps:**
1. **Fetch Epic** — title and relations, `expand=Relations`
2. **Discover children** — WIQL over `WorkItemLinks` with `System.LinkTypes.Hierarchy-Forward`, `MODE (MustContain)`, up to 200
3. **Create Test Plan** — `POST /_apis/testplan/plans`, named `TP – <Epic Title>`
4. **Create Test Suites** — one `staticTestSuite` per child under the plan's root suite, name truncated to 256 characters
5. **Link Test Cases** — for each child, finds Test Case items via `TestedBy` relations and adds them to the matching suite
6. **Return summary** — counts plus per-suite detail

A suite that fails to create yields `suiteId: null` in its entry and is excluded from `suites_created`, rather than aborting the whole run. `epic_id` is coerced with `int()` before interpolation into WIQL.

---

### Utility

#### `workitems_echo`

| Property | Value |
|----------|-------|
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

### Startup validation

All three required environment variables (`AZURE_DEVOPS_ORG_URL`, `AZURE_DEVOPS_PAT`, `AZURE_DEVOPS_PROJECT`) are checked before the server starts. If any is missing it prints the expected `.env` shape and exits with code 1.

> The server binds `0.0.0.0` and performs no authentication of its own. Anything that can reach port 8001 can act with the full authority of the configured PAT. Bind to a loopback or private interface, or place it behind an authenticating proxy, before exposing it beyond localhost.

---

## Error Handling Patterns

All tools follow a consistent pattern:

```python
@mcp.tool(name="tool_name")
def tool_function(params) -> dict:
    try:
        # ... operation ...
        return {"key": "value"}
    except Exception as e:
        return {"error": str(e), "context_key": context_value}
```

**Conventions:**
- **Never raises to the MCP framework** — every error is captured and returned as `{"error": "..."}`, so the agent receives a result it can reason about instead of a transport failure.
- **Context keys** (`project`, `work_item_id`, `epic_id`) accompany errors to aid debugging.
- **Validation errors are returned, not raised** — a rejected patch operation names the offending op or path.
- **REST failures** include `status_code` and a `response` body truncated to 2000 characters. Request headers are never included, so the PAT cannot leak through an error path.
- **Best-effort operations** (auto-assign, relation links) use nested `try`/`except Exception` and skip silently; the primary creation still succeeds.
- **No bare `except:`** — all handlers catch `Exception`, so `KeyboardInterrupt` and `SystemExit` propagate and Ctrl-C works during a slow call.
- `workitems_generate_test_cases` returns a **fallback Markdown table** even on error, with the error appended.

---

## Known Limitations

Recorded deliberately; these are the next things worth changing.

1. **`workitems_create_test_case` only parses actions.** Every step's expected result is the literal `"Expected result"`. `workitems_update_test_case_steps` accepts both halves via `;`, so applying the same split here is the obvious improvement.
2. **WIQL predicates are escaped, not parameterised.** Escaping closes the injection path, but WIQL offers no bound-parameter form, so the queries remain string-built.
3. **`workitems_search_similar` depends on keyword recall.** Stage 2 can only rank what stage 1 retrieved; an item phrased entirely differently from the query is never a candidate. `candidatesConsidered` exposes this.
4. **No pagination on listing tools.** Work item queries cap at 200 (WIQL `top`); there is no continuation token.
5. **`_html_url()` reads a private SDK attribute.** It is guarded with `getattr`, so it degrades to `None` rather than raising, but it is not a supported interface.
6. **No server-side authentication.** See the note under [Startup validation](#startup-validation).

---

## Test Client

`test_mcp_client.py` is a smoke test that verifies:
1. **Session initialization** — sends `initialize` JSON-RPC to the server
2. **Tool discovery** — calls `tools/list` and prints available tools
3. **Echo round-trip** — calls `workitems_echo` and verifies the response
4. **Project listing** — calls `projects_list_projects` (requires a valid PAT)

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
| `fastmcp` | MCP server framework (tool registration, transport, schema generation from type hints) |
| `azure-devops` | Azure DevOps Python SDK (typed clients for projects, repos, work items) |
| `msrest` | `BasicAuthentication` for the Azure SDK |
| `python-dotenv` | Loads `.env` into the environment |
| `requests` | Direct REST calls (work item writes, test plan creation) |
| `rapidfuzz` | Similarity ranking in `workitems_search_similar` (`fuzz.token_set_ratio`) |

### Standard library usage
- `os` — environment variable access
- `re` — HTML stripping, step parsing, marker removal
- `base64` — PAT encoding for Basic auth
- `json` — JSON step format parsing, `patch_ops` string coercion
- `datetime` — sprint date arithmetic, deadline urgency
- `xml.etree.ElementTree` — XML step format parsing
- `xml.sax.saxutils.escape` — XML escaping in `_build_steps_xml()`
- `typing` — `Optional`, `Any`, `Dict`, `List`, `Tuple`

---

## Changelog

### 1.2 — November 27, 2026

**Security**
- Added `_wiql_str()` and applied it at all seven WIQL interpolation sites
- `workitems_update_work_item`: typed `List[Dict[str, Any]]` instead of `Any`, with op/path/value validation before transmission
- Removed a sample PAT prefix and a specific organization URL from configuration examples
- `timeout=30` on every `requests` call

**Correctness**
- `workitems_update_test_case_steps` (renamed from `update_tc_steps`) now XML-escapes step text; previously `&` or `<` produced a malformed Steps field
- `workitems_create_epic` uses `POST` rather than `PATCH` to create
- `_ok()` accepts any `2xx`; several tools previously treated `201 Created` as a failure
- `pullrequests_list_pull_requests_by_project`: `top` renamed to `top_per_repo`, plus `max_total` and a `truncated` flag
- `workitems_create_epic` validates the date range and reports a malformed date clearly
- Replaced two bare `except:` handlers with `except Exception`

**Features**
- `workitems_search_similar` now ranks candidates with `rapidfuzz.fuzz.token_set_ratio` and returns a `similarity` score and `candidatesConsidered`; previously `rapidfuzz` was imported but never called

**Refactoring**
- New shared helpers: `_resolve_project_name()`, `_html_url()`, `_build_steps_xml()`, `_display_name()`, `_org_url()`, `_basic_auth_value()`, `_pat_headers_json()`
- Removed `generate_steps_html()` (dead code), the `HTTPBasicAuth` second auth mechanism, an unreachable `AZUREDEVOPSORGURL` env fallback, and redundant function-local imports
- Test case defaults derive from `AZURE_DEVOPS_PROJECT` rather than hardcoded literals
- Every tool has a docstring; `workitems_update_work_item` previously had none
- Removed the undocumented-and-unused `LOG_LEVEL` variable from the configuration table

### 1.1 — March 2, 2026
Initial documented release, 20 tools.

---

## Quick Reference: All Tools

| # | Tool Name | Category | Method | Parameters |
|---|-----------|----------|--------|------------|
| 1 | `projects_list_projects` | Projects | SDK | — |
| 2 | `projects_list_project_teams` | Projects | SDK | `project_id_or_name?` |
| 3 | `repositories_list_repos_by_project` | Repos | SDK | `project_id_or_name?` |
| 4 | `pullrequests_list_pull_requests_by_project` | PRs | SDK | `project_id_or_name?`, `top_per_repo?`, `max_total?` |
| 5 | `pipelines_list_pipelines` | Pipelines | SDK | `project_id_or_name?` |
| 6 | `workitems_list_work_items` | Work Items | SDK | `project_id?`, `top?` |
| 7 | `workitems_get_work_item` | Work Items | SDK | `work_item_id` |
| 8 | `workitems_create_work_item` | Work Items | SDK | `work_item_type`, `title`, `description?`, `project_id_or_name?`, `assigned_to?`, `priority?` |
| 9 | `workitems_update_work_item` | Work Items | REST | `work_item_id`, `patch_ops`, `expected_rev?` |
| 10 | `workitems_assign_user` | Work Items | REST | `work_item_id`, `user_email` |
| 11 | `workitems_link_parent_child` | Work Items | REST | `parent_id`, `child_id` |
| 12 | `workitems_create_epic` | Work Items | REST | `title`, `description?`, `assigned_to?`, `priority?`, `parent_id?`, `start_date?`, `end_date?`, `sprint_days?`, `project_id?` |
| 13 | `workitems_daily_overview` | Work Items | SDK | `assigned_to?`, `project_id?` |
| 14 | `workitems_search_similar` | Work Items | SDK | `search_text`, `project_id?`, `top?` |
| 15 | `workitems_generate_test_cases` | Test Cases | SDK | `work_item_id` |
| 16 | `workitems_update_test_case_steps` | Test Cases | REST | `tc_id`, `steps` |
| 17 | `workitems_create_test_case` | Test Cases | SDK | `title`, `description`, `parent_bug_id`, `project?`, `area_path?`, `iteration_path?`, `priority?` |
| 18 | `workitems_get_test_case_details` | Test Cases | SDK | `test_case_id` |
| 19 | `testplans_create_from_epic` | Test Plans | REST+SDK | `epic_id`, `project_id_or_name?`, `area_path?`, `iteration?` |
| 20 | `workitems_echo` | Utility | — | `message` |
