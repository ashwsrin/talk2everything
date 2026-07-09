'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useApiConfig } from '../contexts/ApiConfigContext';

type AdminAgent = {
  id: number;
  name: string;
  slug: string;
  status: 'draft' | 'published' | 'archived';
  current_revision_id?: number | null;
  draft: AgentDraft;
};

type ToolInfo = {
  name: string;
  full_name?: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
  require_approval?: boolean;
};

type AgentDraft = {
  slug: string;
  name: string;
  description: string;
  icon_key: string;
  category: string;
  display_order: number;
  runtime_type: 'mcp' | 'a2a';
  system_prompt: string;
  scope_instructions: string;
  allowed_examples: string[];
  denied_examples: string[];
  refusal_message: string;
  model_id: string | null;
  require_capability_evidence: boolean;
  tools: Array<{
    mcp_server_id: number;
    original_tool_name: string;
    runtime_tool_name: string;
    schema_hash?: string | null;
    approval_required: boolean;
    primary_action_label: string;
    secondary_action_label: string;
    bindings: Array<{
      parameter_path: string;
      source_type: 'fixed_json' | 'environment' | 'conversation_attribute';
      value?: unknown;
      source_key?: string;
    }>;
  }>;
  a2a: Record<string, unknown> | null;
};

const emptyDraft = (): AgentDraft => ({
  slug: '',
  name: '',
  description: '',
  icon_key: 'sparkles',
  category: 'General',
  display_order: 0,
  runtime_type: 'mcp',
  system_prompt: '',
  scope_instructions: '',
  allowed_examples: [],
  denied_examples: [],
  refusal_message: 'I’m sorry, but that request is outside the capabilities assigned to this agent.',
  model_id: 'openai.gpt-4o',
  require_capability_evidence: true,
  tools: [],
  a2a: null,
});

export default function AgentsCenterSettings() {
  const { apiBaseUrl } = useApiConfig();
  const [agents, setAgents] = useState<AdminAgent[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [draft, setDraft] = useState<AgentDraft>(emptyDraft());
  const [servers, setServers] = useState<Array<{ id: number; name: string }>>([]);
  const [serverTools, setServerTools] = useState<Record<string, ToolInfo[]>>({});
  const [models, setModels] = useState<Array<{ model_id: string; enabled: boolean }>>([]);
  const [workers, setWorkers] = useState<Array<{ id: number; name: string; runtime_type: string; tool_count: number }>>([]);
  const [selectedWorkers, setSelectedWorkers] = useState<number[]>([]);
  const [bindingTexts, setBindingTexts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [agentsRes, serversRes, toolsRes, modelsRes, workersRes] = await Promise.all([
      fetch(`${apiBaseUrl}/api/admin/agents`),
      fetch(`${apiBaseUrl}/api/servers`),
      fetch(`${apiBaseUrl}/api/servers/tools`),
      fetch(`${apiBaseUrl}/api/admin/models`),
      fetch(`${apiBaseUrl}/api/admin/agents/import/workers`),
    ]);
    if (!agentsRes.ok) throw new Error('Failed to load Agents Center configuration');
    const agentRows = await agentsRes.json();
    setAgents(Array.isArray(agentRows) ? agentRows : []);
    setServers(serversRes.ok ? await serversRes.json() : []);
    const toolsPayload = toolsRes.ok ? await toolsRes.json() : {};
    setServerTools(toolsPayload.server_tools || {});
    setModels(modelsRes.ok ? await modelsRes.json() : []);
    setWorkers(workersRes.ok ? await workersRes.json() : []);
  }, [apiBaseUrl]);

  useEffect(() => {
    load().catch((e) => setError(e instanceof Error ? e.message : 'Failed to load agents'));
  }, [load]);

  const selected = useMemo(() => agents.find((agent) => agent.id === selectedId), [agents, selectedId]);

  const chooseAgent = (agent: AdminAgent) => {
    setSelectedId(agent.id);
    setDraft({ ...emptyDraft(), ...agent.draft });
    setBindingTexts({});
    setNotice(null);
    setError(null);
  };

  const startNew = () => {
    setSelectedId(null);
    setDraft(emptyDraft());
    setBindingTexts({});
    setNotice(null);
    setError(null);
  };

  const update = <K extends keyof AgentDraft>(key: K, value: AgentDraft[K]) => {
    setDraft((current) => ({ ...current, [key]: value }));
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const tools = draft.tools.map((tool) => {
        const raw = bindingTexts[tool.runtime_tool_name];
        if (raw === undefined) return tool;
        const parsed = JSON.parse(raw);
        if (!Array.isArray(parsed)) throw new Error(`Bindings for ${tool.original_tool_name} must be a JSON array.`);
        return { ...tool, bindings: parsed };
      });
      const payloadDraft = { ...draft, tools };
      const response = await fetch(
        selectedId ? `${apiBaseUrl}/api/admin/agents/${selectedId}/draft` : `${apiBaseUrl}/api/admin/agents`,
        {
          method: selectedId ? 'PUT' : 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payloadDraft),
        },
      );
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Unable to save agent');
      setSelectedId(payload.id);
      setNotice('Draft saved.');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to save agent');
    } finally {
      setBusy(false);
    }
  };

  const validateOrPublish = async (publish: boolean) => {
    if (!selectedId) return;
    if (publish && selected?.current_revision_id && !confirm('Publishing a new revision will make conversations on the current revision read-only. Continue?')) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/agents/${selectedId}/${publish ? 'publish' : 'validate'}`, { method: 'POST' });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = payload.detail;
        const errors = detail?.errors || payload.errors;
        throw new Error(Array.isArray(errors) ? errors.join(' ') : (detail?.message || detail || 'Validation failed'));
      }
      if (!publish && payload.valid === false) throw new Error((payload.errors || []).join(' '));
      setNotice(publish
        ? `Published revision ${payload.revision_number}.${payload.warning ? ` ${payload.warning}` : ''}`
        : 'Configuration is valid.');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Operation failed');
    } finally {
      setBusy(false);
    }
  };

  const archive = async () => {
    if (!selectedId || !confirm('Archive this agent? Existing conversations will become read-only.')) return;
    const response = await fetch(`${apiBaseUrl}/api/admin/agents/${selectedId}/archive`, { method: 'POST' });
    if (response.ok) {
      setNotice('Agent archived.');
      await load();
    } else {
      setError('Unable to archive agent.');
    }
  };

  const toggleTool = (serverId: number, serverName: string, tool: ToolInfo) => {
    const runtimeName = tool.full_name || `${serverName}_${tool.name}`;
    const exists = draft.tools.some((item) => item.runtime_tool_name === runtimeName);
    update('tools', exists
      ? draft.tools.filter((item) => item.runtime_tool_name !== runtimeName)
      : [...draft.tools, {
        mcp_server_id: serverId,
        original_tool_name: tool.name,
        runtime_tool_name: runtimeName,
        approval_required: Boolean(tool.require_approval),
        primary_action_label: 'Approve',
        secondary_action_label: 'Reject',
        bindings: [],
      }]);
  };

  const patchTool = (runtimeName: string, changes: Partial<AgentDraft['tools'][number]>) => {
    update('tools', draft.tools.map((item) => item.runtime_tool_name === runtimeName ? { ...item, ...changes } : item));
  };

  const importWorkers = async () => {
    if (!selectedWorkers.length) return;
    setBusy(true);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/agents/import/workers`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ worker_ids: selectedWorkers }),
      });
      if (!response.ok) throw new Error('Worker import failed');
      setSelectedWorkers([]);
      setNotice('Workers imported as drafts. Review their scope before publishing.');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Worker import failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-[280px_minmax(0,1fr)]">
      <aside className="rounded-lg border border-app-border bg-app-surface p-3 h-fit">
        <div className="flex items-center justify-between gap-2 mb-3">
          <div>
            <h2 className="font-semibold text-app-text">Agents Center</h2>
            <p className="text-xs text-app-text-muted">Published capability agents</p>
          </div>
          <button type="button" onClick={startNew} className="rounded bg-app-accent px-2.5 py-1.5 text-xs text-white">New</button>
        </div>
        <div className="space-y-1">
          {agents.map((agent) => (
            <button key={agent.id} type="button" onClick={() => chooseAgent(agent)} className={`w-full rounded-md px-3 py-2 text-left ${selectedId === agent.id ? 'bg-app-selected-bg' : 'hover:bg-app-sidebar-item-hover'}`}>
              <span className="block text-sm font-medium text-app-text">{agent.name}</span>
              <span className="text-xs text-app-text-muted capitalize">{agent.status}</span>
            </button>
          ))}
          {!agents.length && <p className="px-2 py-4 text-sm text-app-text-muted">No agents configured.</p>}
        </div>
        {workers.length > 0 && (
          <div className="mt-5 border-t border-app-border pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-app-text-muted">Import workers</h3>
            <div className="mt-2 space-y-2">
              {workers.map((worker) => (
                <label key={worker.id} className="flex items-start gap-2 text-xs text-app-text">
                  <input type="checkbox" checked={selectedWorkers.includes(worker.id)} onChange={(e) => setSelectedWorkers((current) => e.target.checked ? [...current, worker.id] : current.filter((id) => id !== worker.id))} />
                  <span>{worker.name}<span className="block text-app-text-muted">{worker.runtime_type.toUpperCase()} · {worker.tool_count} tools</span></span>
                </label>
              ))}
            </div>
            <button type="button" disabled={!selectedWorkers.length || busy} onClick={importWorkers} className="mt-3 w-full rounded border border-app-border px-2 py-1.5 text-xs text-app-text disabled:opacity-50">Import selected</button>
          </div>
        )}
      </aside>

      <section className="space-y-5">
        {notice && <div className="rounded border border-green-300 bg-green-50 p-3 text-sm text-green-800 dark:border-green-800 dark:bg-green-950/30 dark:text-green-200">{notice}</div>}
        {error && <div className="rounded border border-red-300 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/30 dark:text-red-200">{error}</div>}

        <div className="rounded-lg border border-app-border bg-app-surface p-5">
          <div className="mb-4 flex items-start justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold text-app-text">{selected ? `Edit ${selected.name}` : 'Create an agent'}</h2>
              <p className="text-sm text-app-text-muted">Draft changes do not affect users until published.</p>
            </div>
            {selected && <span className="rounded-full border border-app-border px-2 py-1 text-xs capitalize text-app-text-muted">{selected.status}</span>}
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Field label="Name"><input value={draft.name} onChange={(e) => update('name', e.target.value)} className="settings-input" /></Field>
            <Field label="Slug"><input value={draft.slug} onChange={(e) => update('slug', e.target.value.toLowerCase().replace(/\s+/g, '-'))} className="settings-input" /></Field>
            <Field label="Category"><input value={draft.category} onChange={(e) => update('category', e.target.value)} className="settings-input" /></Field>
            <Field label="Display order"><input type="number" value={draft.display_order} onChange={(e) => update('display_order', Number(e.target.value))} className="settings-input" /></Field>
          </div>
          <Field label="Description"><textarea rows={2} value={draft.description} onChange={(e) => update('description', e.target.value)} className="settings-input" /></Field>
        </div>

        <div className="rounded-lg border border-app-border bg-app-surface p-5 space-y-4">
          <h2 className="text-lg font-semibold text-app-text">Scope and behavior</h2>
          <Field label="Allowed scope"><textarea rows={5} value={draft.scope_instructions} onChange={(e) => update('scope_instructions', e.target.value)} className="settings-input" placeholder="Describe exactly what this agent is allowed to handle." /></Field>
          <Field label="System prompt"><textarea rows={5} value={draft.system_prompt} onChange={(e) => update('system_prompt', e.target.value)} className="settings-input" /></Field>
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Allowed examples (one per line)"><textarea rows={4} value={draft.allowed_examples.join('\n')} onChange={(e) => update('allowed_examples', e.target.value.split('\n').map((v) => v.trim()).filter(Boolean))} className="settings-input" /></Field>
            <Field label="Denied examples (one per line)"><textarea rows={4} value={draft.denied_examples.join('\n')} onChange={(e) => update('denied_examples', e.target.value.split('\n').map((v) => v.trim()).filter(Boolean))} className="settings-input" /></Field>
          </div>
          <Field label="Refusal message"><input value={draft.refusal_message} onChange={(e) => update('refusal_message', e.target.value)} className="settings-input" /></Field>
        </div>

        <div className="rounded-lg border border-app-border bg-app-surface p-5 space-y-4">
          <h2 className="text-lg font-semibold text-app-text">Runtime</h2>
          <div className="flex gap-3">
            {(['mcp', 'a2a'] as const).map((type) => (
              <button key={type} type="button" onClick={() => setDraft((current) => ({ ...current, runtime_type: type, tools: type === 'a2a' ? [] : current.tools, a2a: type === 'mcp' ? null : (current.a2a || {}) }))} className={`rounded-lg border px-4 py-3 text-left ${draft.runtime_type === type ? 'border-app-accent bg-app-selected-bg' : 'border-app-border'}`}>
                <span className="block font-medium uppercase text-app-text">{type}</span>
                <span className="text-xs text-app-text-muted">{type === 'mcp' ? 'Configured MCP tools' : 'Direct remote agent'}</span>
              </button>
            ))}
          </div>

          {draft.runtime_type === 'mcp' ? (
            <>
              <Field label="LLM model">
                <select value={draft.model_id || ''} onChange={(e) => update('model_id', e.target.value)} className="settings-input">
                  {models.filter((model) => model.enabled).map((model) => <option key={model.model_id} value={model.model_id}>{model.model_id}</option>)}
                </select>
              </Field>
              <label className="flex items-center gap-2 text-sm text-app-text"><input type="checkbox" checked={draft.require_capability_evidence} onChange={(e) => update('require_capability_evidence', e.target.checked)} />Require a successful assigned tool before answering</label>
              <div className="space-y-3">
                {servers.map((server) => (
                  <div key={server.id} className="rounded border border-app-border p-3">
                    <h3 className="mb-2 text-sm font-semibold text-app-text">{server.name}</h3>
                    <div className="space-y-2">
                      {(serverTools[server.name] || []).map((tool) => {
                        const runtime = tool.full_name || `${server.name}_${tool.name}`;
                        const assignment = draft.tools.find((item) => item.runtime_tool_name === runtime);
                        return (
                          <div key={runtime} className="rounded bg-app-bg p-2">
                            <label className="flex items-start gap-2 text-sm text-app-text">
                              <input type="checkbox" checked={Boolean(assignment)} onChange={() => toggleTool(server.id, server.name, tool)} />
                              <span><span className="font-medium">{tool.name}</span><span className="block text-xs text-app-text-muted">{tool.description}</span></span>
                            </label>
                            {assignment && (
                              <div className="ml-6 mt-3 space-y-2 border-l border-app-border pl-3">
                                <label className="flex items-center gap-2 text-xs text-app-text"><input type="checkbox" checked={assignment.approval_required} onChange={(e) => patchTool(runtime, { approval_required: e.target.checked })} />Require approval for this agent</label>
                                <label className="block text-xs text-app-text-muted">Parameter bindings (JSON array)</label>
                                <textarea
                                  rows={4}
                                  value={bindingTexts[runtime] ?? JSON.stringify(assignment.bindings, null, 2)}
                                  onChange={(e) => {
                                    const text = e.target.value;
                                    setBindingTexts((current) => ({ ...current, [runtime]: text }));
                                    try { patchTool(runtime, { bindings: JSON.parse(text) }); } catch { /* validate after JSON becomes complete */ }
                                  }}
                                  className="settings-input font-mono text-xs"
                                  placeholder='[{"parameter_path":"$.businessUnit","source_type":"fixed_json","value":"US"}]'
                                />
                                <p className="text-[11px] text-amber-700 dark:text-amber-300">Only non-sensitive fixed values are supported. Environment bindings must use AGENT_PARAM_* variables.</p>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Discovery URL"><input value={String(draft.a2a?.a2a_discovery_url || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_discovery_url: e.target.value })} className="settings-input" /></Field>
              <Field label="Catalog URL"><input value={String(draft.a2a?.a2a_catalog_url || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_catalog_url: e.target.value })} className="settings-input" /></Field>
              <Field label="Catalog query"><input value={String(draft.a2a?.a2a_search_query || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_search_query: e.target.value })} className="settings-input" /></Field>
              <Field label="Authentication">
                <select value={String(draft.a2a?.a2a_auth_type || 'None')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_auth_type: e.target.value })} className="settings-input"><option>None</option><option>Api-Key</option><option>Bearer</option></select>
              </Field>
              <Field label="Token / API key"><input type="password" value={String(draft.a2a?.a2a_auth_token || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_auth_token: e.target.value })} className="settings-input" /></Field>
              <Field label="Token URL"><input value={String(draft.a2a?.a2a_token_url || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_token_url: e.target.value })} className="settings-input" /></Field>
              <Field label="Token user"><input value={String(draft.a2a?.a2a_user || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_user: e.target.value })} className="settings-input" /></Field>
              <Field label="Token password"><input type="password" value={String(draft.a2a?.a2a_password || '')} onChange={(e) => update('a2a', { ...(draft.a2a || {}), a2a_password: e.target.value })} className="settings-input" /></Field>
            </div>
          )}
        </div>

        <div className="sticky bottom-3 flex flex-wrap justify-end gap-2 rounded-lg border border-app-border bg-app-surface/95 p-3 shadow-lg backdrop-blur">
          {selectedId && <button type="button" onClick={archive} disabled={busy} className="rounded border border-red-300 px-4 py-2 text-sm text-red-700 disabled:opacity-50">Archive</button>}
          <button type="button" onClick={save} disabled={busy} className="rounded border border-app-border px-4 py-2 text-sm text-app-text disabled:opacity-50">Save draft</button>
          {selectedId && <button type="button" onClick={() => validateOrPublish(false)} disabled={busy} className="rounded border border-app-border px-4 py-2 text-sm text-app-text disabled:opacity-50">Validate saved draft</button>}
          {selectedId && <button type="button" onClick={() => validateOrPublish(true)} disabled={busy} className="rounded bg-app-accent px-4 py-2 text-sm text-white disabled:opacity-50">Publish saved draft</button>}
        </div>
      </section>
      <style jsx global>{`.settings-input { width: 100%; border: 1px solid var(--app-border); border-radius: .5rem; background: var(--app-bg); color: var(--app-text); padding: .55rem .7rem; }`}</style>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block space-y-1.5 text-sm text-app-text"><span className="font-medium">{label}</span>{children}</label>;
}
