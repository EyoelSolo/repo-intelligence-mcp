"""Interactive Ollama/Qwen chat client for this repository's MCP server (terminal).

The browser UI is `repo-intelligence-ui`; both use the same tool loop in app/qwen_loop.py.
"""

import argparse
import asyncio
import os
from pathlib import Path
import sys
import traceback

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.qwen_loop import _ollama_tools, build_server_env, new_conversation, run_turn

PROJECT_ROOT = Path(__file__).resolve().parent.parent


async def _chat(model: str, ollama_url: str, server_env: dict[str, str]) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from repo_intelligence_mcp import main; main()"],
        cwd=str(PROJECT_ROOT),
        env=server_env,
    )
    print("Connecting Qwen to Repository Intelligence MCP...")
    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            available = await session.list_tools()
            tools = _ollama_tools(available.tools)
            print(f"Connected. Qwen can use {len(tools)} MCP tools.")
            print("Type /exit to quit or /clear to start a fresh conversation.\n")

            messages = new_conversation()
            while True:
                try:
                    user_text = await asyncio.to_thread(input, "You: ")
                except (EOFError, KeyboardInterrupt):
                    print("\nGoodbye.")
                    return
                user_text = user_text.strip()
                if not user_text:
                    continue
                if user_text.lower() in {"/exit", "/quit"}:
                    print("Goodbye.")
                    return
                if user_text.lower() == "/clear":
                    messages = new_conversation()
                    print("Conversation cleared.\n")
                    continue

                before = len(messages)
                messages.append({"role": "user", "content": user_text})
                try:
                    answer = await run_turn(
                        session,
                        messages,
                        tools,
                        model=model,
                        ollama_url=ollama_url,
                        on_tool_call=lambda name, _args: print(f"[Qwen calls {name}]"),
                    )
                except RuntimeError as exc:
                    print(f"\nOllama request failed: {exc}\n")
                    del messages[before:]
                    continue
                print(f"\nQwen: {answer}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with Qwen using Repository Intelligence MCP tools.")
    parser.add_argument(
        "--model",
        default=os.environ.get("QWEN_MODEL", "qwen3:8b"),
        help="Ollama model name (default: QWEN_MODEL or qwen3:8b)",
    )
    parser.add_argument(
        "--ollama-url",
        default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        help="Ollama API base URL (default: OLLAMA_HOST or http://localhost:11434)",
    )
    args = parser.parse_args()
    try:
        asyncio.run(_chat(args.model, args.ollama_url, build_server_env(args.model)))
    except KeyboardInterrupt:
        print("\nGoodbye.")
    except Exception as exc:
        print(f"Qwen MCP chat failed: {exc}", file=sys.stderr)
        traceback.print_exception(exc, file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
