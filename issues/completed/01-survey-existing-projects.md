# 01 — Survey existing "Cockpit + LLM/MCP" projects

Status: **done** (research only, no code written)

## What was asked
The user wants a plugin for the Cockpit dashboard that lets a language model connect over the MCP
protocol for server management. He did not know whether such projects already exist online, asked
for a **complete** list (not just the first few hits), asked for it to be **saved to a file**, and
asked for an analysis of each one to judge whether it could be a match.

## What was done
Searched from several angles (Cockpit + MCP, Cockpit + LLM plugin, awesome-MCP lists for Linux
sysadmin, upstream cockpit-project discussions). Read the READMEs and, where useful, the roadmap
docs of every real candidate. Deliberately kept the rejected name-collisions in the file, because
"cockpit" is heavily overloaded and a later reader should not re-search them.

Result: **`RESEARCH-existing-projects.md`** in the project root.

## Findings (short version)
- 8 real Cockpit-related projects found. Nothing official from `cockpit-project`; no upstream
  AI/MCP discussion found.
- Cockpit UI plugin + LLM: `hans00/cockpit-copilot-agent` (MCP both ways),
  `ShaoRou459/CockpitAgent` (no MCP, best UI/safety),
  `mcathereal/cockpit-ai-assistant` (MCP both ways, no build step),
  `rsimai/cockpit-chat` and `rsimai/mcphost-example-cockpit` (front-ends for `mcphost`).
- MCP server using Cockpit as host access: `bmericc/cockpit-mcp-gateway` (most complete, multi-host,
  OAuth + audit), `mslacken/cockpit-mcp` (tree-sitter parsing of Cockpit JS bundles).
- **Key technical result:** `mslacken/cockpit-mcp` documents that Cockpit ships no machine-readable
  admin actions — the bundles just wrap raw commands like `useradd`. So "Cockpit as MCP tool API"
  does not exist; you have to build the semantic layer yourself. Its author concluded plain SSH is
  better and abandoned the project.
- ~20 further hits were pure name collisions (coding-agent cockpits, Cockpit CMS, Cockpit ITSM,
  openITCOCKPIT, ...) and are listed as rejected.

## What is left
Waiting for the user's answer to the six open questions at the end of
`RESEARCH-existing-projects.md` (UI vs server, single vs fleet, model/provider, read vs write
permissions, target distro, fork vs clean start). Only then does a second issue make sense.
