"""The steps the "AI agents" page shows to connect each agent to the MCP endpoint.

One guide per agent the sign-in serves, in the order of the tabs. An agent is
listed here only once the consent screen may send the browser back to it
(``urls.CONSENT_RETURN_SOURCES``) and its steps were read in its own
documentation: a guide that ends in a blocked sign-in is worse than none.

The texts carry their own ``<strong>`` marks and are written here, never
taken from a person, which is why they are marked safe. What a person copies
(a command, a configuration) goes in ``copy`` and is escaped by the template.
"""

from __future__ import annotations

import json

from django.utils.safestring import mark_safe
from django.utils.translation import gettext

from .metadata import mcp_url

#: The name the agent keeps the server under, in commands and configurations.
SERVER_NAME = "connektflow"


def _step(text: str, copy: str = "") -> dict:
    return {"text": mark_safe(text), "copy": copy}


def _guide(key: str, label: str, steps: list[dict], note: str) -> dict:
    return {"key": key, "label": label, "steps": steps, "note": mark_safe(note)}


def connection_guides() -> list[dict]:
    """The guides, each ``{"key", "label", "steps": [{"text", "copy"}], "note"}``."""
    url = mcp_url()
    sign_in = gettext("The browser opens: sign in to Connekt Flow, tick the brands and authorize.")
    ask = gettext("Ask it to list the brands you can work on.")
    local_note = gettext(
        "This agent receives the answer on your own computer, so the authorization screen names "
        "localhost or 127.0.0.1 as where the access goes, and it asks again every time you connect."
    )
    return [
        _guide(
            "claude",
            "Claude",
            [
                _step(
                    gettext(
                        "In Claude, on the web or in the desktop app, open <strong>Settings</strong>, then "
                        "<strong>Connectors</strong>, and choose <strong>Add custom connector</strong>."
                    )
                ),
                _step(
                    gettext("Give it the name <strong>Connekt Flow</strong> and paste the connection address above.")
                ),
                _step(
                    gettext(
                        "Choose <strong>Connect</strong>. A window opens: sign in to Connekt Flow, "
                        "tick the brands and authorize."
                    )
                ),
                _step(gettext("Start a new conversation and ask it to list the brands you can work on.")),
            ],
            gettext(
                "Custom connectors depend on your Claude plan. On Team and Enterprise plans, an owner adds the "
                "connector for the organization first, and then each person connects their own account."
            ),
        ),
        _guide(
            "claude_code",
            "Claude Code",
            [
                _step(
                    gettext("In the terminal, run this command:"),
                    f"claude mcp add --transport http {SERVER_NAME} {url}",
                ),
                _step(
                    gettext(
                        "Open Claude Code, type <strong>/mcp</strong>, choose <strong>connektflow</strong> "
                        "and then <strong>Authenticate</strong>."
                    )
                ),
                _step(sign_in),
                _step(ask),
            ],
            local_note,
        ),
        _guide(
            "chatgpt",
            "ChatGPT",
            [
                _step(
                    gettext(
                        "In ChatGPT on the web, open <strong>Plugins</strong>, select <strong>+</strong> "
                        "and choose <strong>Add custom MCP server</strong>."
                    )
                ),
                _step(
                    gettext(
                        "Give it the name <strong>Connekt Flow</strong> and, under <strong>Connection</strong>, "
                        "keep <strong>Server URL</strong> and paste the connection address above."
                    )
                ),
                _step(
                    gettext(
                        "Under <strong>Authentication</strong>, choose <strong>OAuth</strong>. ChatGPT finds the "
                        "sign-in settings by itself: there is no client ID or secret to fill in. If it asks for the "
                        "registration method, choose <strong>dynamic client registration (DCR)</strong>."
                    )
                ),
                _step(
                    gettext(
                        "Tick <strong>I understand and want to continue</strong> and select <strong>Create as a "
                        "plugin</strong>. When it asks, sign in to Connekt Flow, tick the brands and authorize."
                    )
                ),
                _step(
                    gettext(
                        "Install the plugin, start a new conversation, type <strong>@</strong>, select "
                        "Connekt Flow and ask it to list the brands you can work on."
                    )
                ),
            ],
            gettext(
                "Custom MCP servers are added on the web only and depend on your ChatGPT plan. In Business, "
                "Enterprise and Edu workspaces, an administrator or owner creates the plugin. If ChatGPT says it "
                "could not discover the OAuth settings, check the address: it must be the one above, starting "
                "with https."
            ),
        ),
        _guide(
            "codex",
            "Codex",
            [
                _step(gettext("In the terminal, run this command:"), f"codex mcp add {SERVER_NAME} --url {url}"),
                _step(gettext("Then run this one, which starts the sign-in:"), f"codex mcp login {SERVER_NAME}"),
                _step(sign_in),
                _step(ask),
            ],
            local_note,
        ),
        _guide(
            "gemini",
            "Gemini",
            [
                _step(
                    gettext("In the terminal, run this command:"),
                    f"gemini mcp add --transport http {SERVER_NAME} {url}",
                ),
                _step(gettext("Open Gemini CLI and type this command:"), f"/mcp auth {SERVER_NAME}"),
                _step(sign_in),
                _step(ask),
            ],
            gettext(
                "These steps are for Gemini CLI, which receives the answer on your own computer: the "
                "authorization screen names localhost as where the access goes, and it asks again every time "
                "you connect. The Gemini app is not supported yet."
            ),
        ),
        _guide(
            "antigravity",
            "Antigravity",
            [
                _step(
                    gettext(
                        "In Antigravity, click <strong>…</strong> at the top of the agent panel, choose "
                        "<strong>MCP Servers</strong>, then <strong>Manage MCP Servers</strong> and "
                        "<strong>View raw config</strong>."
                    )
                ),
                _step(
                    gettext("Add Connekt Flow to the file and save it:"),
                    json.dumps({"mcpServers": {SERVER_NAME: {"serverUrl": url}}}, indent=2),
                ),
                _step(
                    gettext(
                        "Back in the list of MCP servers, choose <strong>Authenticate</strong> on "
                        "<strong>connektflow</strong>: sign in to Connekt Flow, tick the brands and authorize."
                    )
                ),
                _step(ask),
            ],
            gettext(
                "The authorization screen names antigravity.google as where the access goes: it is "
                "Antigravity's own page, which hands the answer to the app on your computer."
            ),
        ),
        _guide(
            "other",
            gettext("Other agents"),
            [
                _step(
                    gettext(
                        "In your agent, add a remote MCP server (HTTP) with the connection address. "
                        "In agents configured by a file, it looks like this:"
                    ),
                    json.dumps({"mcpServers": {SERVER_NAME: {"url": url}}}, indent=2),
                ),
                _step(
                    gettext("When the agent opens the browser, sign in to Connekt Flow, tick the brands and authorize.")
                ),
                _step(ask),
            ],
            gettext(
                "Signing in works for agents installed on your computer that receive the answer on a local "
                "address. One that cannot sign in, but accepts a fixed header, can use an API key of one "
                "brand instead, created in the brand's settings, under <strong>API Keys</strong>: "
                "<code>Authorization: Bearer YOUR_KEY</code>. Agents that run on a site other than the ones "
                "listed here are not supported yet."
            ),
        ),
    ]
