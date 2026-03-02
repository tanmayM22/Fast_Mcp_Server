"""
Minimal OpenAI API connectivity test.

Sends a simple chat completion request to verify that the OpenAI API key
is configured correctly. Not an MCP client — for MCP server testing,
connect an MCP-compatible client to http://localhost:8001/mcp.

Usage:
    1. Set the OPENAI_API_KEY environment variable (or add it to .env).
    2. Run: python test_mcp_client.py
"""

import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    print("ERROR: OPENAI_API_KEY environment variable is not set.")
    print("Set it in your .env file or export it in your shell.")
    raise SystemExit(1)

client = OpenAI(api_key=api_key)

try:
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "hi"}],
    )
    print("SUCCESS:", resp.choices[0].message.content)
except Exception as e:
    print("ERROR:", str(e))
