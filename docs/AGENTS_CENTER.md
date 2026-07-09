# Agents Center

Agents Center provides published, purpose-built conversational agents alongside
the existing application-wide chat runtime.

## Runtime boundaries

An agent revision uses exactly one runtime:

- `mcp`: a configured LLM can see and invoke only the MCP tools assigned to the
  published revision.
- `a2a`: an in-scope message is delegated to the configured remote agent and its
  response is returned without local rewriting.

Agent conversations are pinned to an immutable published revision. Publishing a
new revision or archiving an agent leaves existing history available but makes
those conversations read-only.

## Scope enforcement

Every message is classified as `allow`, `clarify`, or `refuse` before execution.
For MCP agents, substantive answers additionally require a successful assigned
tool invocation. Model text is buffered until that evidence check succeeds, so
an ungrounded answer is replaced by the configured refusal message rather than
being streamed to the user.

The tool allowlist, configured model, parameter bindings, attachment policy, and
web-search policy are enforced by the backend. Hiding controls in the web client
is only a presentation concern.

## Parameter bindings

MCP parameters may be supplied by:

- `fixed_json`
- `environment` using an explicitly named `AGENT_PARAM_*` variable
- `conversation_attribute` (currently `user_name`)

Trusted values overwrite model-generated arguments immediately before tool
invocation. Top-level bound fields are removed from OCI-compatible tool schemas.
Do not use bindings for sensitive values until a supported secret manager is
available.

## Human approval

An agent assignment may require approval even when the MCP tool does not require
approval globally. A global approval requirement cannot be weakened by an agent
configuration.

## Administration and identity

Administration endpoints live below `/api/admin/agents`, but this release does
not enforce authentication or authorization. All published agents are visible to
all users. The API boundary is intentionally retained so identity-provider roles
and group visibility can be added later.

## Worker import

Existing supervisor workers can be imported as Agents Center drafts. Import is a
one-time copy and does not synchronize later worker changes. Imported drafts must
be reviewed and explicitly published.
