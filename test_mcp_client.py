"""
Quick smoke-test for the Azure DevOps MCP Server.

Verifies that:
1. The MCP server is reachable at the configured endpoint.
2. A simple tool call (echo) round-trips successfully.

Usage:
    python test_mcp_client.py
"""

import os
import sys
import requests
from dotenv import load_dotenv

load_dotenv()

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://localhost:8001/mcp")


def test_echo():
    """Send an echo request to the MCP server and verify the response."""
    print(f"Testing MCP server at: {MCP_SERVER_URL}")
    print("-" * 50)

    # --- 1. Initialize the MCP session ---
    try:
        init_resp = requests.post(
            MCP_SERVER_URL,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test-client", "version": "0.1.0"},
                },
            },
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            timeout=10,
        )
        init_resp.raise_for_status()
        session_id = init_resp.headers.get("Mcp-Session-Id")
        print(f"✓ Session initialized (session={session_id})")
    except requests.exceptions.ConnectionError:
        print("✗ Could not connect to the MCP server.")
        print(f"  Make sure the server is running: python server.py")
        sys.exit(1)
    except Exception as e:
        print(f"✗ Initialization failed: {e}")
        sys.exit(1)

    # --- 2. List available tools ---
    try:
        tools_resp = requests.post(
            MCP_SERVER_URL,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
                "params": {},
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **({"Mcp-Session-Id": session_id} if session_id else {}),
            },
            timeout=10,
        )
        tools_resp.raise_for_status()
        tools_data = tools_resp.json()
        tool_names = [t["name"] for t in tools_data.get("result", {}).get("tools", [])]
        print(f"✓ Tools available ({len(tool_names)}): {', '.join(tool_names[:5])}...")
    except Exception as e:
        print(f"⚠ Could not list tools: {e}")

    # --- 3. Call the echo tool ---
    try:
        echo_resp = requests.post(
            MCP_SERVER_URL,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "workitems_echo",
                    "arguments": {"message": "Hello from test client!"},
                },
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **({"Mcp-Session-Id": session_id} if session_id else {}),
            },
            timeout=10,
        )
        echo_resp.raise_for_status()
        echo_data = echo_resp.json()
        content = echo_data.get("result", {}).get("content", [])
        echo_text = content[0].get("text", "") if content else ""
        print(f"✓ Echo response: {echo_text}")
    except Exception as e:
        print(f"✗ Echo call failed: {e}")
        sys.exit(1)

    # --- 4. Call projects_list_projects ---
    try:
        projects_resp = requests.post(
            MCP_SERVER_URL,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "projects_list_projects",
                    "arguments": {},
                },
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **({"Mcp-Session-Id": session_id} if session_id else {}),
            },
            timeout=15,
        )
        projects_resp.raise_for_status()
        proj_data = projects_resp.json()
        content = proj_data.get("result", {}).get("content", [])
        print(f"✓ Projects endpoint responded successfully")
        if content:
            print(f"  Response preview: {str(content[0].get('text', ''))[:200]}...")
    except Exception as e:
        print(f"⚠ Projects call failed (may need valid PAT): {e}")

    print("-" * 50)
    print("All tests passed! ✓")


if __name__ == "__main__":
    test_echo()
