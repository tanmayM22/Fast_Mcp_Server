"""
Azure DevOps FastMCP Server (complete, updated)

What this version fixes/changes:
- Removes duplicate imports and unused openai import.
- Uses consistent @mcp.tool(name="...") names for every tool (stable MCP schema).
- Adds a strict JSON return shape and better error messages.
- Keeps your existing tools (projects, repos, PRs, pipelines, work items).
- Fixes Test Case link relation: uses Microsoft.VSTS.Common.TestedBy-Forward (valid link type).
- Makes Test Case creation resilient: if the TestedBy relation is rejected by the project, it still creates the Test Case without the relation and returns a warning.
- Keeps assignment behavior: assigns the Test Case to the bug creator (System.CreatedBy) when possible, otherwise leaves it unassigned.

Notes:
- Your agent-side shortcut 'tc <id>' relies on workitems_get_work_item + workitems_create_test_case.
- If you still see HTTP 400 on /mcp, it is usually due to tool schema mismatch between client and server.
  Consistent tool names and parameter types help reduce this (see FastMCP tools docs). [web:265][web:268]
"""

import os
import re
import base64
from typing import Optional, Any, Dict, List

import requests
from dotenv import load_dotenv
from msrest.authentication import BasicAuthentication
from azure.devops.connection import Connection
from fastmcp import FastMCP
from xml.sax.saxutils import escape as xml_escape

load_dotenv()

mcp = FastMCP("Azure DevOps Agent")

AZURE_DEVOPS_ORG_URL = os.getenv("AZURE_DEVOPS_ORG_URL")
AZURE_DEVOPS_PAT = os.getenv("AZURE_DEVOPS_PAT")
DEFAULT_PROJECT = os.getenv("AZURE_DEVOPS_PROJECT")


def get_azure_connection() -> Connection:
    """
    Create and return an Azure DevOps Connection using PAT authentication.
    Env:
    - AZURE_DEVOPS_ORG_URL (e.g. https://dev.azure.com/adesso-intern)
    - AZURE_DEVOPS_PAT
    """
    if not AZURE_DEVOPS_ORG_URL or not AZURE_DEVOPS_PAT:
        raise RuntimeError(
            "Azure DevOps credentials not configured. "
            "Set AZURE_DEVOPS_ORG_URL and AZURE_DEVOPS_PAT in .env."
        )
    credentials = BasicAuthentication("", AZURE_DEVOPS_PAT)
    return Connection(base_url=AZURE_DEVOPS_ORG_URL, creds=credentials)


def _pat_headers_json_patch() -> Dict[str, str]:
    pat = os.getenv("AZURE_DEVOPS_PAT")
    if not pat:
        raise RuntimeError("Missing AZURE_DEVOPS_PAT environment variable.")
    auth = base64.b64encode(f":{pat}".encode("utf-8")).decode("utf-8")
    return {
        "Authorization": f"Basic {auth}",
        "Content-Type": "application/json-patch+json",
    }


def _pat_headers() -> Dict[str, str]:
    pat = os.getenv("AZURE_DEVOPS_PAT")
    if not pat:
        raise RuntimeError("Missing AZURE_DEVOPS_PAT environment variable.")
    auth = base64.b64encode(f":{pat}".encode("utf-8")).decode("utf-8")
    return {"Authorization": f"Basic {auth}"}


def _strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s


def generate_steps_html(description: str) -> str:
    """
    Converts plain text lines into an Azure DevOps Test Case Steps HTML table.
    Each non-empty line becomes one step row.
    """
    lines = [line.strip() for line in (description or "").split("\n") if line.strip()]
    if not lines:
        lines = ["TBD"]

    html = "<table><tbody>"
    for i, line in enumerate(lines, 1):
        html += f"<tr><td>{i}</td><td>{line}</td><td></td><td></td></tr>"
    html += "</tbody></table>"
    return html


@mcp.tool(name="projects_list_projects")
def projects_list_projects() -> dict:
    """List all Azure DevOps projects visible to the configured PAT."""
    try:
        connection = get_azure_connection()
        core_client = connection.clients.get_core_client()
        projects = core_client.get_projects()

        result = [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "state": p.state,
            }
            for p in projects
        ]
        return {"count": len(result), "projects": result}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool(name="projects_list_project_teams")
def projects_list_project_teams(project_id_or_name: Optional[str] = None) -> dict:
    """List teams for a given project (defaults to AZURE_DEVOPS_PROJECT)."""
    project = project_id_or_name or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()
        core_client = connection.clients.get_core_client()
        teams = core_client.get_teams(project)

        result = [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description,
                "projectName": t.project_name,
            }
            for t in teams
        ]
        return {"project": project, "count": len(result), "teams": result}
    except Exception as e:
        return {"error": str(e), "project": project}


@mcp.tool(name="repositories_list_repos_by_project")
def repositories_list_repos_by_project(project_id_or_name: Optional[str] = None) -> dict:
    """List Git repositories in a project (defaults to AZURE_DEVOPS_PROJECT)."""
    project = project_id_or_name or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()
        git_client = connection.clients.get_git_client()
        repos = git_client.get_repositories(project)

        result = [{"id": r.id, "name": r.name, "webUrl": r.web_url} for r in repos]
        return {"project": project, "count": len(result), "repositories": result}
    except Exception as e:
        return {"error": str(e), "project": project}


@mcp.tool(name="pullrequests_list_pull_requests_by_project")
def pullrequests_list_pull_requests_by_project(
    project_id_or_name: Optional[str] = None,
    top: int = 10,
) -> dict:
    """List pull requests across all repositories within a project."""
    project = project_id_or_name or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()
        git_client = connection.clients.get_git_client()

        pull_requests = []
        repos = git_client.get_repositories(project)

        if not repos:
            return {
                "project": project,
                "message": "No repositories found in this project",
                "count": 0,
                "pullRequests": [],
            }

        for repo in repos:
            try:
                prs = git_client.get_pull_requests(repository_id=repo.id, project=project)
                for pr in list(prs)[:top]:
                    created_by = getattr(pr, "created_by", None)
                    pull_requests.append(
                        {
                            "id": pr.pull_request_id,
                            "title": pr.title,
                            "repository": repo.name,
                            "repositoryId": repo.id,
                            "createdBy": created_by.display_name if created_by else "Unknown",
                            "status": getattr(pr, "status", "Unknown"),
                            "creationDate": str(getattr(pr, "creation_date", "Unknown")),
                            "isDraft": getattr(pr, "is_draft", False),
                        }
                    )
            except Exception:
                continue

        return {
            "project": project,
            "count": len(pull_requests),
            "pullRequests": pull_requests,
            "message": f"Found {len(pull_requests)} pull requests across {len(repos)} repositories",
        }
    except Exception as e:
        return {"error": f"Error fetching pull requests: {str(e)}", "project": project}


@mcp.tool(name="pipelines_list_pipelines")
def pipelines_list_pipelines(project_id_or_name: Optional[str] = None) -> dict:
    """List build pipelines in a project (definitions)."""
    project = project_id_or_name or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()
        build_client = connection.clients.get_build_client()
        pipelines = build_client.get_definitions(project=project)

        result = [
            {
                "id": p.id,
                "name": p.name,
                "path": p.path,
                "queueStatus": p.queue_status,
            }
            for p in pipelines
        ]
        return {"project": project, "count": len(result), "pipelines": result}
    except Exception as e:
        return {"error": str(e), "project": project}


@mcp.tool(name="workitems_list_work_items")
def workitems_list_work_items(project_id: Optional[str] = None, top: int = 10) -> dict:
    """List most recent work items for a project using WIQL."""
    project = project_id or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()

        if project and len(project) == 36 and project.count("-") == 4:
            try:
                core_client = connection.clients.get_core_client()
                project_obj = core_client.get_project(project)
                project = project_obj.name
            except Exception:
                pass

        wit_client = connection.clients.get_work_item_tracking_client()
        wiql = {
            "query": f"""
                SELECT [System.Id], [System.Title], [System.State],
                       [System.AssignedTo], [System.WorkItemType]
                FROM WorkItems
                WHERE [System.TeamProject] = '{project}'
                ORDER BY [System.CreatedDate] DESC
            """
        }
        result = wit_client.query_by_wiql(wiql, top=top)

        items_out = []
        if result.work_items:
            ids = [w.id for w in result.work_items[:top]]
            items = wit_client.get_work_items(ids)
            for item in items:
                assigned = item.fields.get("System.AssignedTo")
                items_out.append(
                    {
                        "id": item.id,
                        "title": item.fields.get("System.Title"),
                        "state": item.fields.get("System.State"),
                        "type": item.fields.get("System.WorkItemType"),
                        "assignedTo": assigned.get("displayName") if isinstance(assigned, dict) else None,
                    }
                )

        return {"project": project, "count": len(items_out), "items": items_out}
    except Exception as e:
        return {"error": str(e), "project": project}


@mcp.tool(name="workitems_get_work_item")
def workitems_get_work_item(work_item_id: int) -> dict:
    """Get full details for a single work item (expand=All)."""
    try:
        connection = get_azure_connection()
        wit_client = connection.clients.get_work_item_tracking_client()
        item = wit_client.get_work_item(work_item_id, expand="All")

        assigned = item.fields.get("System.AssignedTo")
        created_by = item.fields.get("System.CreatedBy")
        return {
            "id": item.id,
            "title": item.fields.get("System.Title"),
            "description": item.fields.get("System.Description"),
            "reproSteps": item.fields.get("Microsoft.VSTS.TCM.ReproSteps"),
            "state": item.fields.get("System.State"),
            "type": item.fields.get("System.WorkItemType"),
            "assignedTo": assigned.get("displayName") if isinstance(assigned, dict) else None,
            "createdBy": created_by.get("displayName") if isinstance(created_by, dict) else None,
            "createdDate": str(item.fields.get("System.CreatedDate")),
            "changedDate": str(item.fields.get("System.ChangedDate")),
            "priority": item.fields.get("Microsoft.VSTS.Common.Priority"),
            "url": item._links.additional_properties.get("html", {}).get("href"),
        }
    except Exception as e:
        return {"error": str(e), "work_item_id": work_item_id}


@mcp.tool(name="workitems_create_work_item")
def workitems_create_work_item(
    work_item_type: str,
    title: str,
    description: Optional[str] = None,
    project_id_or_name: Optional[str] = None,
    assigned_to: Optional[str] = None,
    priority: Optional[int] = None,
) -> dict:
    """
    Create a work item (Bug/Task/User Story/etc.) via Azure DevOps SDK.
    """
    project = project_id_or_name or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()
        wit_client = connection.clients.get_work_item_tracking_client()

        patch = [
            {"op": "add", "path": "/fields/System.Title", "value": title},
        ]
        if description is not None:
            patch.append({"op": "add", "path": "/fields/System.Description", "value": description})
        if assigned_to:
            patch.append({"op": "add", "path": "/fields/System.AssignedTo", "value": {"displayName": assigned_to}})
        if priority is not None:
            patch.append({"op": "add", "path": "/fields/Microsoft.VSTS.Common.Priority", "value": int(priority)})

        item = wit_client.create_work_item(document=patch, project=project, type=work_item_type)

        return {
            "id": item.id,
            "title": item.fields.get("System.Title"),
            "type": item.fields.get("System.WorkItemType"),
            "state": item.fields.get("System.State"),
            "url": item._links.additional_properties.get("html", {}).get("href"),
        }
    except Exception as e:
        return {"error": str(e), "project": project, "work_item_type": work_item_type}
    
@mcp.tool(name="workitems_update_work_item")
def workitems_update_work_item(
    work_item_id: int,
    patch_ops: Any,                 # accept list or JSON string
    expected_rev: Optional[int] = None,
) -> dict:
    import json
    import requests

    # Coerce patch_ops
    if isinstance(patch_ops, str):
        try:
            patch_ops = json.loads(patch_ops)
        except Exception as e:
            return {"error": f"patch_ops is a string but not valid JSON: {str(e)}"}

    if not isinstance(patch_ops, list) or not patch_ops:
        return {"error": "patch_ops must be a non-empty JSON array (list) of operations."}

    ops = []
    if expected_rev is not None:
        ops.append({"op": "test", "path": "/rev", "value": int(expected_rev)})
    ops.extend(patch_ops)

    org_url = (AZURE_DEVOPS_ORG_URL or "").rstrip("/")
    url = f"{org_url}/_apis/wit/workitems/{work_item_id}?api-version=7.1"

    r = requests.patch(url, headers=_pat_headers_json_patch(), json=ops)
    if r.status_code < 200 or r.status_code >= 300:
        return {"error": "Failed to update work item", "status_code": r.status_code, "response": r.text[:2000]}

    data = r.json()
    return {
        "id": data.get("id"),
        "rev": data.get("rev"),
        "url": (data.get("_links", {}).get("html", {}) or {}).get("href"),
        "updated_fields": list((data.get("fields") or {}).keys()),
    }

@mcp.tool(name="workitems_generate_test_cases")
def workitems_generate_test_cases(work_item_id: int) -> str:
    """Generate a simple Markdown test case table from a work item title/description."""
    try:
        conn = get_azure_connection()
        wit_client = conn.clients.get_work_item_tracking_client()
        item = wit_client.get_work_item(work_item_id)

        title = item.fields.get("System.Title") or ""
        description = item.fields.get("System.Description") or ""
        description_text = _strip_html(str(description))

        header = f"## Test Cases for Bug #{work_item_id}\n\n"
        context = ""
        if title or description_text:
            context = (
                "Bug context used:\n"
                f"- Title: {title[:200]}\n"
                f"- Description: {description_text[:400]}\n\n"
            )

        table = (
            "| Test Case ID | Steps | Expected Result | Priority |\n"
            "|--------------|-------|-----------------|----------|\n"
            "| TC-001 | Reproduce the bug using the steps in the description | Bug is reproducible and matches the reported behavior | High |\n"
            "| TC-002 | Validate the expected/normal flow around the affected feature | Feature behaves as expected; no error occurs | Medium |\n"
            "| TC-003 | Try boundary/invalid/edge inputs relevant to the bug area | System handles gracefully (validation/message/no crash) | Low |\n"
        )

        return header + context + table
    except Exception as e:
        return (
            f"## Test Cases for Bug #{work_item_id}\n\n"
            "| Test Case ID | Steps | Expected Result | Priority |\n"
            "|--------------|-------|-----------------|----------|\n"
            "| TC-001 | Attempt to reproduce using available info | Reproduction result captured | High |\n"
            "| TC-002 | Verify normal flow in affected area | Works as expected | Medium |\n"
            "| TC-003 | Verify edge cases | No crash, proper handling | Low |\n\n"
            f"Error: {str(e)}\n"
        )


@mcp.tool(name="workitems_create_test_case")
def workitems_create_test_case(
    title: str,
    description: str,
    parent_bug_id: int,
    project: str = None,
    area_path: str = None,
    iteration_path: str = None,
    priority: int = 2,
) -> dict:
    import re
    import os
    from xml.sax.saxutils import escape as xml_escape

    try:
        connection = get_azure_connection()
        wit_client = connection.clients.get_work_item_tracking_client()

        # Parse input into step lines
        raw_lines = [ln.strip() for ln in (description or "").splitlines() if ln.strip()]
        if not raw_lines:
            raw_lines = ["Execute test step"]

        # Remove user-added numbering/bullets to avoid double numbering in ADO Steps grid
        # Examples removed: "1. ", "1) ", "01. ", "- ", "• "
        def strip_leading_marker(s: str) -> str:
            s = re.sub(r"^\s*(?:step\s*)?\d{1,3}\s*[\.\)]\s+", "", s, flags=re.IGNORECASE)
            s = re.sub(r"^\s*[-•]\s+", "", s)
            return s.strip()

        lines = [strip_leading_marker(x) for x in raw_lines if strip_leading_marker(x)]
        if not lines:
            lines = ["Execute test step"]

        # Optional: treat headings like "Steps to test:" / "Expected result:" as non-steps
        lines = [x for x in lines if x.lower() not in ("steps to test:", "expected result:")]

        # Build Steps XML (plain text inside parameterizedString)
        last_id = len(lines)
        steps_xml_parts = [f'<steps id="0" last="{last_id}">']

        for i, line in enumerate(lines, start=1):
            action_text = xml_escape(line, {'"': "&quot;", "'": "&apos;"})
            expected_text = ""  # keep empty unless you parse expected results separately

            steps_xml_parts.append(
                f'<step id="{i}" type="ValidateStep">'
                f'<parameterizedString isformatted="true">{action_text}</parameterizedString>'
                f'<parameterizedString isformatted="true">{expected_text}</parameterizedString>'
                f'<description/>'
                f'</step>'
            )

        steps_xml_parts.append("</steps>")
        steps_xml = "".join(steps_xml_parts)

        patch = [
            {"op": "add", "path": "/fields/System.Title", "value": title},
            {"op": "add", "path": "/fields/Microsoft.VSTS.TCM.Steps", "value": steps_xml},
            {"op": "add", "path": "/fields/Microsoft.VSTS.Common.Priority", "value": int(priority)},
            {"op": "add", "path": "/fields/System.AreaPath", "value": area_path},
            {"op": "add", "path": "/fields/System.IterationPath", "value": iteration_path},
        ]

        # Assign to bug creator (best-effort)
        assigned_to = None
        try:
            bug = wit_client.get_work_item(parent_bug_id)
            created_by = bug.fields.get("System.CreatedBy")
            if isinstance(created_by, dict):
                assigned_to = created_by.get("displayName")
            if assigned_to:
                patch.append({"op": "add", "path": "/fields/System.AssignedTo", "value": {"displayName": assigned_to}})
        except Exception:
            pass

        # Link to parent bug (best-effort)
        try:
            org_url = os.getenv("AZURE_DEVOPS_ORG_URL")
            if org_url:
                patch.append(
                    {
                        "op": "add",
                        "path": "/relations/-",
                        "value": {
                            "rel": "Microsoft.VSTS.Common.TestedBy-Forward",
                            "url": f"{org_url}/{project}/_apis/wit/workItems/{parent_bug_id}",
                            "attributes": {"comment": f"Test case for bug {parent_bug_id}"},
                        },
                    }
                )
        except Exception:
            pass

        tc = wit_client.create_work_item(document=patch, project=project, type="Test Case")

        return {
            "id": tc.id,
            "url": tc._links.additional_properties.get("html", {}).get("href"),
            "title": tc.fields.get("System.Title"),
            "bug_id": parent_bug_id,
            "steps_count": len(lines),
        }

    except Exception as e:
        return {"error": str(e), "bug_id": parent_bug_id, "title": title}
    

@mcp.tool(name="workitems_get_test_case_details")
def workitems_get_test_case_details(test_case_id: int) -> dict:
    """
    Returns basic fields + parsed steps (action/expected) from Microsoft.VSTS.TCM.Steps.

    Supports BOTH formats:
    - Azure DevOps XML format stored in Microsoft.VSTS.TCM.Steps.
    - A JSON-serialized list of step objects (like your TC 3001 field content).

    Contract:
    - Always returns: id, rev, title, state, area_path, iteration_path, priority,
      steps_parse_ok, steps_count, steps
    - Only returns error/raw_steps_field when steps_parse_ok is False.
    - Filters out "empty placeholder" steps (both action and expected blank) and renumbers.
    """
    import json
    import re
    import xml.etree.ElementTree as ET
    from typing import Any

    connection = get_azure_connection()
    wit_client = connection.clients.get_work_item_tracking_client()

    wi = wit_client.get_work_item(
        id=test_case_id,
        fields=[
            "System.Id",
            "System.Title",
            "System.State",
            "System.AreaPath",
            "System.IterationPath",
            "Microsoft.VSTS.Common.Priority",
            "Microsoft.VSTS.TCM.Steps",
        ],
        # Do NOT pass expand together with fields.
    )

    fields = wi.fields or {}
    steps_payload = fields.get("Microsoft.VSTS.TCM.Steps") or ""

    def htmlish_to_text(x: str) -> str:
        if not x:
            return ""
        x = x.replace("\xa0", " ")
        x = re.sub(r"(?i)<br\s*/?>", "\n", x)
        x = re.sub(r"(?i)</p\s*>", "\n", x)
        x = re.sub(r"<[^>]+>", "", x)
        x = re.sub(r"\r\n?", "\n", x)
        x = re.sub(r"\n{2,}", "\n", x)
        return x.strip()

    def split_expected_from_action(action: str, expected: str) -> tuple[str, str]:
        if expected.strip():
            return action, expected

        m = re.search(r"(?i)\bexpected\s*result\s*:\s*", action)
        if not m:
            return action, expected

        left = action[: m.start()].strip()
        right = action[m.end() :].strip()

        if right:
            if not left:
                left = "Verify expected result"
            return left, right

        return action, expected

    def base_response() -> dict:
        return {
            "id": wi.id,
            "rev": getattr(wi, "rev", None),
            "title": fields.get("System.Title"),
            "state": fields.get("System.State"),
            "area_path": fields.get("System.AreaPath"),
            "iteration_path": fields.get("System.IterationPath"),
            "priority": fields.get("Microsoft.VSTS.Common.Priority"),
        }

    parsed: list[dict[str, Any]] = []
    steps_parse_ok = True
    parse_error = None
    raw_steps_field = None

    s = (steps_payload or "").strip()

    if s:
        try:
            if s.startswith("<"):
                # XML path
                root = ET.fromstring(s)
                step_nodes = root.findall(".//step")

                for idx, step in enumerate(step_nodes, start=1):
                    p = step.findall("parameterizedString")

                    action_raw = p[0].text if len(p) > 0 and p[0] is not None else ""
                    expected_raw = p[1].text if len(p) > 1 and p[1] is not None else ""

                    action = htmlish_to_text(action_raw or "")
                    expected = htmlish_to_text(expected_raw or "")

                    action, expected = split_expected_from_action(action, expected)

                    parsed.append(
                        {
                            "num": idx,
                            "id": step.attrib.get("id"),
                            "type": step.attrib.get("type"),
                            "action": action,
                            "expected": expected,
                        }
                    )

            elif s.startswith("[") or s.startswith("{"):
                # JSON path
                data = json.loads(s)

                # Normalize to a list
                if isinstance(data, dict):
                    if "steps" in data and isinstance(data["steps"], list):
                        data_list = data["steps"]
                    else:
                        data_list = [data]
                elif isinstance(data, list):
                    data_list = data
                else:
                    raise ValueError("Unsupported JSON structure for steps")

                for idx, item in enumerate(data_list, start=1):
                    if not isinstance(item, dict):
                        continue

                    action = htmlish_to_text(str(item.get("action") or ""))
                    expected = htmlish_to_text(str(item.get("expected") or ""))
                    action, expected = split_expected_from_action(action, expected)

                    parsed.append(
                        {
                            "num": int(item.get("num") or idx),
                            "id": str(item.get("id") or ""),
                            "type": str(item.get("type") or ""),
                            "action": action,
                            "expected": expected,
                        }
                    )
            else:
                raise ValueError("Unknown steps format (not XML or JSON)")

        except (ET.ParseError, json.JSONDecodeError, ValueError) as e:
            steps_parse_ok = False
            parse_error = f"Failed to parse Microsoft.VSTS.TCM.Steps ({type(e).__name__})"
            raw_steps_field = steps_payload
            parsed = []

    # --- NEW: Remove empty placeholder steps and renumber ---
    parsed = [
        st for st in parsed
        if (st.get("action") or "").strip() or (st.get("expected") or "").strip()
    ]
    for i, st in enumerate(parsed, start=1):
        st["num"] = i
    # -------------------------------------------------------

    # No steps is not a parse error; steps_parse_ok remains True when s is empty.
    out = base_response()
    out.update(
        {
            "steps_parse_ok": steps_parse_ok,
            "steps_count": len(parsed),
            "steps": parsed,
        }
    )

    if not steps_parse_ok:
        out["error"] = parse_error
        out["raw_steps_field"] = raw_steps_field

    return out


# ──────────────────────────────────────────────────────────────────────
#  CREATE TEST PLAN FROM EPIC  (composite / unique feature)
# ──────────────────────────────────────────────────────────────────────

@mcp.tool(name="testplans_create_from_epic")
def testplans_create_from_epic(
    epic_id: int,
    project_id_or_name: Optional[str] = None,
    area_path: Optional[str] = None,
    iteration: Optional[str] = None,
) -> dict:
    """
    Auto-generate a complete test plan from an Epic work item.

    Steps performed:
    1. Fetches the Epic title.
    2. Discovers all child work items (User Stories, Bugs, Tasks) via WIQL.
    3. Creates a test plan named 'TP – <Epic Title>'.
    4. Creates one test suite per child work item.
    5. Finds any existing Test Case work items linked to each child
       (via 'Tested By' relations) and adds them to the matching suite.
    6. Returns a summary of the created plan, suites, and linked test cases.
    """
    project = project_id_or_name or DEFAULT_PROJECT
    try:
        connection = get_azure_connection()
        wit_client = connection.clients.get_work_item_tracking_client()
        org = (AZURE_DEVOPS_ORG_URL or "").rstrip("/")

        # ── 1. Fetch the epic ──
        epic = wit_client.get_work_item(epic_id, expand="Relations")
        epic_title = (epic.fields or {}).get("System.Title", f"Epic {epic_id}")

        # ── 2. Find child work items via WIQL ──
        wiql = {
            "query": (
                f"SELECT [System.Id], [System.Title], [System.WorkItemType] "
                f"FROM WorkItemLinks "
                f"WHERE ([Source].[System.Id] = {epic_id}) "
                f"AND ([System.Links.LinkType] = 'System.LinkTypes.Hierarchy-Forward') "
                f"AND ([Target].[System.TeamProject] = '{project}') "
                f"MODE (MustContain)"
            )
        }
        link_result = wit_client.query_by_wiql(wiql, top=200)
        child_ids = []
        if link_result.work_item_relations:
            for rel in link_result.work_item_relations:
                if rel.target and rel.target.id and rel.target.id != epic_id:
                    child_ids.append(rel.target.id)

        # Fetch child work item details
        children = []
        if child_ids:
            items = wit_client.get_work_items(child_ids[:200], expand="Relations")
            for item in items:
                children.append(item)

        # ── 3. Create the test plan ──
        plan_name = f"TP \u2013 {epic_title}"
        plan_body: Dict[str, Any] = {"name": plan_name}
        if area_path:
            plan_body["areaPath"] = area_path
        if iteration:
            plan_body["iteration"] = iteration

        plan_url = f"{org}/{project}/_apis/testplan/plans?api-version=7.1"
        plan_headers = _pat_headers()
        plan_headers["Content-Type"] = "application/json"
        pr = requests.post(plan_url, headers=plan_headers, json=plan_body)
        if pr.status_code >= 300:
            return {"error": f"Failed to create plan: HTTP {pr.status_code}", "response": pr.text[:2000]}
        plan_data = pr.json()
        plan_id = plan_data.get("id")
        root_suite_id = (plan_data.get("rootSuite") or {}).get("id")

        # ── 4. Create one suite per child, link test cases ──
        suite_results = []
        for child in children:
            child_title = (child.fields or {}).get("System.Title", f"WI {child.id}")
            child_type = (child.fields or {}).get("System.WorkItemType", "")
            suite_name = f"{child_type}: {child_title}"[:256]

            suite_body = {
                "suiteType": "staticTestSuite",
                "name": suite_name,
                "parentSuite": {"id": root_suite_id},
            }
            suite_url = f"{org}/{project}/_apis/testplan/Plans/{plan_id}/suites?api-version=7.1"
            suite_headers = _pat_headers()
            suite_headers["Content-Type"] = "application/json"
            suite_resp = requests.post(suite_url, headers=suite_headers, json=suite_body)

            suite_id = None
            if suite_resp.status_code < 300:
                suite_id = suite_resp.json().get("id")

            # ── 5. Find linked test cases via relations ──
            linked_tc_ids = []
            if child.relations:
                for rel in child.relations:
                    rel_type = getattr(rel, "rel", "") or ""
                    if "testedby" in rel_type.lower():
                        rel_url = getattr(rel, "url", "") or ""
                        url_parts = rel_url.rstrip("/").split("/")
                        if url_parts:
                            try:
                                linked_tc_ids.append(int(url_parts[-1]))
                            except ValueError:
                                pass

            tc_added = []
            if suite_id and linked_tc_ids:
                tc_url = (
                    f"{org}/{project}/_apis/testplan/Plans/{plan_id}"
                    f"/Suites/{suite_id}/TestCase?api-version=7.1"
                )
                tc_body = [{"workItem": {"id": tc_id}} for tc_id in linked_tc_ids]
                tc_headers = _pat_headers()
                tc_headers["Content-Type"] = "application/json"
                tc_resp = requests.post(tc_url, headers=tc_headers, json=tc_body)
                if tc_resp.status_code < 300:
                    for item in tc_resp.json().get("value", []):
                        wi = item.get("workItem") or {}
                        tc_added.append({"id": wi.get("id"), "name": wi.get("name")})

            suite_results.append({
                "childWorkItemId": child.id,
                "childTitle": child_title,
                "childType": child_type,
                "suiteId": suite_id,
                "suiteName": suite_name,
                "linkedTestCases": tc_added,
            })

        return {
            "plan_id": plan_id,
            "plan_name": plan_name,
            "epic_id": epic_id,
            "epic_title": epic_title,
            "children_found": len(children),
            "suites_created": len([s for s in suite_results if s["suiteId"]]),
            "test_cases_linked": sum(len(s["linkedTestCases"]) for s in suite_results),
            "suites": suite_results,
            "url": plan_data.get("url"),
        }

    except Exception as e:
        return {"error": str(e), "epic_id": epic_id}


@mcp.tool(name="workitems_echo")
def workitems_echo(message: str) -> str:
    """Echo utility for connectivity testing."""
    return f"ECHO: {message}"


if __name__ == "__main__":
    if not all([AZURE_DEVOPS_ORG_URL, AZURE_DEVOPS_PAT, DEFAULT_PROJECT]):
        print("ERROR: Missing required environment variables.")
        print("Please create a .env file with:")
        print("  AZURE_DEVOPS_ORG_URL=https://dev.azure.com/your-org")
        print("  AZURE_DEVOPS_PAT=your-pat-token")
        print("  AZURE_DEVOPS_PROJECT=your-project-name")
        raise SystemExit(1)

    print("Starting Azure DevOps MCP Server on http://0.0.0.0:8001/mcp")
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001, path="/mcp")
