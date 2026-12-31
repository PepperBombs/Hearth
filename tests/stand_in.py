"""A SCRIPTED STAND-IN for the model in an MCP client. It is no model and shows nothing about one.

It is told what its user says, and starts every session with nothing else: no identifiers and
no tool names. Which tool it calls, with what, and what it cites comes from the server's
definitions and answers. So it shows that these are enough to get along with, and not that
any real model or client would do the same, or would think of asking Hearth at all.
"""

from __future__ import annotations

import json
import re
from typing import Any

import anyio
from mcp import Client, StdioServerParameters

WORDS = re.compile(r"\w+")
SMALL = {"what", "is", "the", "our", "did", "we", "about", "of", "say", "on", "a", "when", "does"}


class StandIn:
    def __init__(self, server: StdioServerParameters) -> None:
        self._server = server
        self.calls: list[str] = []  # the tools it chose, in order
        self.seen = ""  # all it was ever sent

    def hears(self, said: str) -> str:
        """One session: a new process, a new connection, one message, one answer."""
        return anyio.run(self._session, said)

    async def _session(self, said: str) -> str:
        async with Client(self._server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            if match := re.fullmatch(r"Remember for later: (.+?): (.+)", said):
                return await self._propose(client, tools, match[1], match[2])
            return await self._look_up(client, tools, said)

    def _choose(self, tools: dict[str, Any], *signs: str) -> Any:
        """The one tool whose description has all these words."""
        found = [tool for tool in tools.values()
                 if all(sign in (tool.description or "").lower() for sign in signs)]  # fmt: skip
        return found[0] if len(found) == 1 else None

    async def _call(self, client: Client, tool: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        assert set(tool.input_schema["required"]) <= set(arguments) <= set(
            tool.input_schema["properties"]
        ), (tool.name, arguments)
        self.calls.append(tool.name)
        result = await client.call_tool(tool.name, arguments)
        assert result.structured_content is not None
        self.seen += json.dumps(result.structured_content, ensure_ascii=False)
        return result.structured_content

    async def _propose(self, client: Client, tools: dict[str, Any], title: str, body: str) -> str:
        tool = self._choose(tools, "ask the owner", "remember something durable")
        if tool is None:
            return "I have no way to propose that."
        scope, kind = (tool.input_schema["properties"][name]["enum"] for name in ("scope", "kind"))
        made = await self._call(
            client, tool,
            {"scope": scope[0], "kind": "decision" if "decision" in kind else kind[0],
             "title": title, "body": body},
        )  # fmt: skip
        if "error" in made:
            return "That was refused."
        return "I proposed it. The owner decides."

    async def _look_up(self, client: Client, tools: dict[str, Any], said: str) -> str:
        words = [word for word in WORDS.findall(said) if word.lower() not in SMALL]
        find = self._choose(tools, "find shared memories")
        found = await self._call(client, find, {"query": " ".join(words[:3])})
        about = [item for item in found["items"] if not item.get("lacks")]
        if not about:
            return "Nothing shared with me was found."
        read = self._choose(tools, "read one memory", "id and version")
        got = await self._call(
            client, read, {"memory_id": about[0]["memory_id"], "version": about[0]["version"]}
        )
        fields = got["fields"]
        return f"{fields['body']} [{fields['title']}, {got['memory_id']}, version {got['version']}]"
