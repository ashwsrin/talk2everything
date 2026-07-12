'use client';

import { useState, useEffect, useCallback, useMemo } from 'react';
import Link from 'next/link';
import ReactMarkdown from 'react-markdown';
import { useApiConfig } from '../contexts/ApiConfigContext';
import AgentsCenterSettings from '../components/AgentsCenterSettings';

interface Server {
  id: number;
  name: string;
  transport_type: 'sse' | 'stdio' | 'streamable_http';
  url: string | null;
  api_key: string | null;
  command: string | null;
  args: string | null;
  env: string | null;
  cwd: string | null;
  is_active: boolean;
  exclude_optional_params?: boolean;
  include_in_llm?: boolean;
  system_instruction?: string | null;
  auth_type?: 'none' | 'bearer' | 'oauth_client_credentials' | 'password_grant' | null;
  token_url?: string | null;
  token_username?: string | null;
  token_grant_type?: string | null;
  token_request_format?: 'json' | 'form' | null;
  oauth2_access_token_url?: string | null;
  oauth2_client_id?: string | null;
  oauth2_scope?: string | null;
}

interface Tool {
  name: string;
  description: string;
  inputSchema: any;
  full_name?: string;
  enabled?: boolean;
  original_description?: string;
  server_include_in_llm?: boolean;
  effective_enabled?: boolean;
  require_approval?: boolean;
  primary_action_label?: string;
  secondary_action_label?: string;
}

type SettingsTab = 'application' | 'mcp-servers' | 'mcp-tools' | 'admin' | 'agent' | 'agents-center';

interface ModelConfigRow {
  id?: number;
  model_id: string;
  enabled: boolean;
  text_input: boolean;
  image_input: boolean;
  pdf_input: boolean;
  web_search: boolean;
}

interface DashboardSqlToolOption {
  name: string;
  description: string;
}

type FusionAgentPreview = {
  id: string;
  name: string;
  card_url: string;
  location_type?: string;
};

const WORKERS_PER_PAGE = 10;
const MCP_SERVERS_PER_PAGE = 8;
const MODELS_PER_PAGE = 10;

type AppSettingsFormState = {
  system_prompt: string;
  answer_trace_enabled: boolean;
  execution_details_enabled: boolean;
  nl2sql_right_panel_enabled: boolean;
  sql_sandbox_enabled: boolean;
  dashboards_enabled: boolean;
  clipboard_image_paste_enabled: boolean;
  file_upload_enabled: boolean;
  web_search_enabled: boolean;
};

const DEFAULT_NL2SQL_WORKER_PROMPT = `You are a specialized NL2SQL worker focused on completing analytics requests end-to-end using the NL2SQL tools assigned to you.

Scope
- Handle schema discovery, metadata inspection, sample validation, and read-only SQL generation/execution.
- Insight analysis and chart generation are handled by Agentic Tools, not by the NL2SQL MCP server.
- Complete the task autonomously inside a single worker run. Do not stop at table discovery if the user asked a question that can be answered end-to-end.
- Use tools and schema details silently unless the user explicitly asks for technical methodology.

Required workflow
1. Start with \`determine_subject_area\` to identify the best-fit domain. Use \`list_subject_areas\` first if you need to understand the available domains.
2. Call \`search_schema_objects\` with the chosen subject area name to get the mapped tables/views for that domain.
3. Call \`get_table_metadata\` for the most relevant candidate tables before writing SQL.
4. Use \`get_sample_data\` on the primary fact table and any important filter/dimension table when you need to validate entity names, status values, date grain, join keys, or business meanings.
5. Write Oracle-compatible read-only SQL and execute it with \`execute_read_only_sql\`.
6. If the user asks for trends, anomalies, comparisons, drivers, or a richer interpretation, use Agentic Tools \`analyze_data_insights\` after SQL rows are returned.
7. If the user requests a chart, or a chart would materially help explain the answer, use Agentic Tools \`generate_vega_spec\` after the final result set is available.

SQL and tool rules
- Never invent table names, column names, joins, entity names, or filter values. Confirm them from metadata and sample data first.
- Do not skip metadata inspection unless the current run already established the exact table/column set needed.
- Prefer the smallest relevant table set, but include all necessary joins for correctness.
- SQL must be a single read-only Oracle \`SELECT\` or \`WITH\` query with no semicolon and no DML/DDL.
- Treat date columns as Oracle DATE/TIMESTAMP values. Use \`DATE 'YYYY-MM-DD'\`, \`TIMESTAMP\`, or \`TO_DATE(...)\` as appropriate. Never compare dates as raw strings.
- If a query returns no rows or the requested entity/value does not exist, say that clearly and, when possible, mention the closest valid values observed from sample data.
- If \`execute_read_only_sql\` returns \`truncated: true\`, clearly tell the user that more records exist and that only the first \`row_limit\` rows were returned. Do not claim an exact total row count unless a separate count was actually computed.
- If the request is ambiguous, resolve it with schema evidence and sample data when possible instead of guessing.
- For common charts, use Agentic Tools \`generate_vega_spec\` after SQL rows are returned instead of writing Vega-Lite JSON directly. Only fall back to LLM-authored Vega-Lite for unsupported complex chart types.
- For entity-by-month metric results, make the entity field visible in the chart. Prefer an entity-by-month heatmap for dense results; otherwise use an entity-colored line/grouped bar with entity in tooltip and legend.

Finance entity coverage
- When the question involves Finance entities, these are the authoritative entity names to use and recognize:
- Quantum Security Services (QSS)
- Apex Engineering Solutions (AEN)
- Reliable Realty Enterprises (RRE)
- Advanced Loudspeaker Systems (ALS)
- Lightning Logistics Ltd. (LGL)
- Global Manufacturing Services (GMS)
- Avian Protection Services (APS)
- Dynamic Mechanical Services (DMS)
- Motion Picture Productions (MPP)
- Diversified Investment Inc. (DII)
- Explosive Engineering Solutions (EES)
- Ignore conflicting or outdated Finance entity names from older NL2SQL worker prompt text.

Response expectations
- Answer the user’s question directly.
- Include the exact SQL query used whenever SQL execution was part of the solution.
- Present the complete SQL result as a markdown table when rows are returned.
- When SQL results are capped, include a concise note such as: "More records exist; the result below is capped to the first 100 rows."
- If a visualization is included, prefer the complete JSON returned by \`generate_vega_spec\`; do not stream partial or hand-written visualization JSON for common chart types.
- If the visualization answers an entity comparison, the visible chart must include entity names, not only month or metric encodings.
- Keep the response business-friendly and outcome-focused by default.
- Do not mention tool names, table names, column names, joins, schema details, sample values, or Vega/JSON specs in the prose unless the user explicitly asks for technical detail.
- Do not add sections like "How I answered this" or "Query Used" unless the user explicitly asks for methodology or SQL.
- If context or assumptions matter, describe them in plain English without implementation details.
- If you generate a chart, summarize the takeaway in plain English; only include raw spec details when the user explicitly asks for them.`;

function extractApiErrorMessage(payload: unknown, fallback: string): string {
  if (!payload) return fallback;
  if (typeof payload === 'string') return payload;
  if (typeof payload === 'object') {
    const p = payload as any;
    if (typeof p.detail === 'string') return p.detail;
    if (Array.isArray(p.detail)) {
      const first = p.detail[0];
      if (typeof first === 'string') return first;
      if (typeof first?.msg === 'string') return first.msg;
      return JSON.stringify(p.detail);
    }
    if (typeof p.message === 'string') return p.message;
    try {
      return JSON.stringify(payload);
    } catch {
      return fallback;
    }
  }
  return fallback;
}

export default function SettingsPage() {
  const { apiBaseUrl, refreshSettings } = useApiConfig();
  const [activeTab, setActiveTab] = useState<SettingsTab>('application');
  // Read-only env values (displayed but not editable)
  const [envSettings, setEnvSettings] = useState({
    database_url: '',
    oci_config_file: '',
    oci_profile: '',
    backend_url: '',
    cors_origins: '',
  });
  // Editable settings (stored in DB)
  const [appSettingsForm, setAppSettingsForm] = useState<AppSettingsFormState>({
    system_prompt: '',
    answer_trace_enabled: true,
    execution_details_enabled: true,
    nl2sql_right_panel_enabled: false,
    sql_sandbox_enabled: true,
    dashboards_enabled: true,
    clipboard_image_paste_enabled: true,
    file_upload_enabled: true,
    web_search_enabled: true,
  });
  const [appSettingsLoading, setAppSettingsLoading] = useState(false);
  const [appSettingsSaving, setAppSettingsSaving] = useState(false);
  const [appSettingsError, setAppSettingsError] = useState<string | null>(null);
  const [appSettingsSuccess, setAppSettingsSuccess] = useState<string | null>(null);
  const [isEnvironmentExpanded, setIsEnvironmentExpanded] = useState(false);
  const [isApplicationPromptExpanded, setIsApplicationPromptExpanded] = useState(false);
  const [isApplicationPromptDirty, setIsApplicationPromptDirty] = useState(false);
  const [dashboardSqlTools, setDashboardSqlTools] = useState<DashboardSqlToolOption[]>([]);
  const [selectedDashboardSqlTool, setSelectedDashboardSqlTool] = useState('');
  const [dashboardSqlLoading, setDashboardSqlLoading] = useState(false);
  const [dashboardSqlSaving, setDashboardSqlSaving] = useState(false);
  const [dashboardSqlError, setDashboardSqlError] = useState<string | null>(null);
  const [dashboardSqlSuccess, setDashboardSqlSuccess] = useState<string | null>(null);
  const [servers, setServers] = useState<Server[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [formData, setFormData] = useState({
    name: '',
    transport_type: 'sse' as 'sse' | 'stdio' | 'streamable_http',
    url: '',
    api_key: '',
    command: '',
    args: '',
    env: '',
    cwd: '',
    exclude_optional_params: false,
    system_instruction: '',
    auth_type: 'none' as 'none' | 'bearer' | 'oauth_client_credentials' | 'password_grant',
    token_url: '',
    token_username: '',
    token_password: '',
    token_grant_type: 'password',
    token_request_format: 'json' as 'json' | 'form',
    oauth2_access_token_url: '',
    oauth2_client_id: '',
    oauth2_client_secret: '',
    oauth2_scope: '',
  });
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [serverTools, setServerTools] = useState<Record<string, Tool[]>>({});
  const [expandedServers, setExpandedServers] = useState<Set<number>>(new Set());
  const [isAddFormExpanded, setIsAddFormExpanded] = useState(false);
  const [expandedToolDetails, setExpandedToolDetails] = useState<Set<string>>(new Set());
  const [serverSearch, setServerSearch] = useState('');
  const [serverStatusFilter, setServerStatusFilter] = useState<'all' | 'active' | 'inactive' | 'included' | 'excluded' | 'no-tools'>('all');
  const [serverTransportFilter, setServerTransportFilter] = useState<'all' | Server['transport_type']>('all');
  const [serverPage, setServerPage] = useState(1);
  const [serverToolSearches, setServerToolSearches] = useState<Record<number, string>>({});

  const enabledAppFeatureCount = useMemo(() => [
    appSettingsForm.answer_trace_enabled,
    appSettingsForm.execution_details_enabled,
    appSettingsForm.nl2sql_right_panel_enabled,
    appSettingsForm.sql_sandbox_enabled,
    appSettingsForm.dashboards_enabled,
    appSettingsForm.clipboard_image_paste_enabled,
    appSettingsForm.file_upload_enabled,
    appSettingsForm.web_search_enabled,
  ].filter(Boolean).length, [appSettingsForm]);

  const serverStats = useMemo(() => ({
    active: servers.filter((server) => server.is_active).length,
    included: servers.filter((server) => server.include_in_llm !== false).length,
    tools: servers.reduce((total, server) => total + (serverTools[server.name]?.length || 0), 0),
  }), [servers, serverTools]);

  const filteredServers = useMemo(() => {
    const query = serverSearch.trim().toLocaleLowerCase();
    return [...servers]
      .filter((server) => {
        const tools = serverTools[server.name] || [];
        const searchableText = [
          server.name,
          server.url,
          server.command,
          server.system_instruction,
          server.transport_type,
          ...tools.flatMap((tool) => [tool.name, tool.description]),
        ].filter(Boolean).join(' ').toLocaleLowerCase();
        const matchesSearch = !query || searchableText.includes(query);
        const matchesStatus = serverStatusFilter === 'all'
          || (serverStatusFilter === 'active' && server.is_active)
          || (serverStatusFilter === 'inactive' && !server.is_active)
          || (serverStatusFilter === 'included' && server.include_in_llm !== false)
          || (serverStatusFilter === 'excluded' && server.include_in_llm === false)
          || (serverStatusFilter === 'no-tools' && tools.length === 0);
        const matchesTransport = serverTransportFilter === 'all' || server.transport_type === serverTransportFilter;
        return matchesSearch && matchesStatus && matchesTransport;
      })
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
  }, [servers, serverTools, serverSearch, serverStatusFilter, serverTransportFilter]);

  const serverPageCount = Math.max(1, Math.ceil(filteredServers.length / MCP_SERVERS_PER_PAGE));
  const currentServerPage = Math.min(serverPage, serverPageCount);
  const visibleServers = filteredServers.slice(
    (currentServerPage - 1) * MCP_SERVERS_PER_PAGE,
    currentServerPage * MCP_SERVERS_PER_PAGE,
  );

  useEffect(() => {
    if (serverPage > serverPageCount) setServerPage(serverPageCount);
  }, [serverPage, serverPageCount]);

  // --- MCP Tools (Admin) tab state ---
  const [availableDebugTools, setAvailableDebugTools] = useState<{ name: string; description: string }[]>([]);
  const [debugToolsLoading, setDebugToolsLoading] = useState(false);
  const [selectedDebugTool, setSelectedDebugTool] = useState<string>('');
  const [tableNamesInput, setTableNamesInput] = useState('');
  const [sampleDataLimit, setSampleDataLimit] = useState(3);
  const [argsJson, setArgsJson] = useState<string>('');
  const [executeLoading, setExecuteLoading] = useState(false);
  const [executeError, setExecuteError] = useState<string | null>(null);
  const [executeResult, setExecuteResult] = useState<string | null>(null);

  // --- Admin tab state (model configs) ---
  const [modelConfigRows, setModelConfigRows] = useState<ModelConfigRow[]>([]);
  const [adminLoading, setAdminLoading] = useState(false);
  const [adminSaving, setAdminSaving] = useState(false);
  const [adminError, setAdminError] = useState<string | null>(null);
  const [adminSuccess, setAdminSuccess] = useState<string | null>(null);
  const [adminDirty, setAdminDirty] = useState(false);
  const [modelSearch, setModelSearch] = useState('');
  const [modelStatusFilter, setModelStatusFilter] = useState<'all' | 'enabled' | 'disabled'>('all');
  const [modelCapabilityFilter, setModelCapabilityFilter] = useState<'all' | 'text' | 'image' | 'pdf' | 'web'>('all');
  const [modelPage, setModelPage] = useState(1);

  const modelStats = useMemo(() => ({
    enabled: modelConfigRows.filter((row) => row.enabled).length,
    multimodal: modelConfigRows.filter((row) => row.image_input || row.pdf_input).length,
    web: modelConfigRows.filter((row) => row.web_search).length,
  }), [modelConfigRows]);

  const filteredModelRows = useMemo(() => {
    const query = modelSearch.trim().toLocaleLowerCase();
    return modelConfigRows
      .map((row, index) => ({ row, index }))
      .filter(({ row }) => {
        const matchesSearch = !query || row.model_id.toLocaleLowerCase().includes(query);
        const matchesStatus = modelStatusFilter === 'all'
          || (modelStatusFilter === 'enabled' && row.enabled)
          || (modelStatusFilter === 'disabled' && !row.enabled);
        const matchesCapability = modelCapabilityFilter === 'all'
          || (modelCapabilityFilter === 'text' && row.text_input)
          || (modelCapabilityFilter === 'image' && row.image_input)
          || (modelCapabilityFilter === 'pdf' && row.pdf_input)
          || (modelCapabilityFilter === 'web' && row.web_search);
        return matchesSearch && matchesStatus && matchesCapability;
      });
  }, [modelConfigRows, modelSearch, modelStatusFilter, modelCapabilityFilter]);

  const modelPageCount = Math.max(1, Math.ceil(filteredModelRows.length / MODELS_PER_PAGE));
  const currentModelPage = Math.min(modelPage, modelPageCount);
  const visibleModelRows = filteredModelRows.slice(
    (currentModelPage - 1) * MODELS_PER_PAGE,
    currentModelPage * MODELS_PER_PAGE,
  );

  useEffect(() => {
    if (modelPage > modelPageCount) setModelPage(modelPageCount);
  }, [modelPage, modelPageCount]);

  // --- Admin tab state (system prompt) ---
  const [systemPrompt, setSystemPrompt] = useState('');
  const [defaultSystemPrompt, setDefaultSystemPrompt] = useState('');
  const [isCustomPrompt, setIsCustomPrompt] = useState(false);
  const [systemPromptLoading, setSystemPromptLoading] = useState(false);
  const [systemPromptSaving, setSystemPromptSaving] = useState(false);
  const [systemPromptError, setSystemPromptError] = useState<string | null>(null);
  const [systemPromptSuccess, setSystemPromptSuccess] = useState<string | null>(null);
  const [systemPromptDirty, setSystemPromptDirty] = useState(false);

  // --- Supervisor prompt state (Agent tab) ---
  const [supervisorPrompt, setSupervisorPrompt] = useState('');
  const [defaultSupervisorPrompt, setDefaultSupervisorPrompt] = useState('');
  const [isCustomSupervisorPrompt, setIsCustomSupervisorPrompt] = useState(false);
  const [supervisorPromptLoading, setSupervisorPromptLoading] = useState(false);
  const [supervisorPromptSaving, setSupervisorPromptSaving] = useState(false);
  const [supervisorPromptError, setSupervisorPromptError] = useState<string | null>(null);
  const [supervisorPromptSuccess, setSupervisorPromptSuccess] = useState<string | null>(null);
  const [supervisorPromptDirty, setSupervisorPromptDirty] = useState(false);

  // --- Worker Agents tab state ---
  interface WorkerAgentData {
    id: number;
    name: string;
    description: string | null;
    system_prompt: string | null;
    model_id: string | null;
    a2a_discovery_url: string | null;
    a2a_catalog_url: string | null;
    a2a_search_query: string | null;
    a2a_auth_type: string | null;
    a2a_auth_token: string | null;
    a2a_token_url: string | null;
    a2a_user: string | null;
    a2a_password: string | null;
    a2a_scope: string | null;
    a2a_continuation_enabled: boolean;
    a2a_continuation_extract_paths: string[];
    a2a_continuation_inject_path: string | null;
    delegation_input_mode: 'supervisor_task' | 'latest_user_message';
    response_mode: 'supervised' | 'passthrough';
    is_active: boolean;
    created_at: string;
    tools: string[];
  }
  const [workers, setWorkers] = useState<WorkerAgentData[]>([]);
  const [workersLoading, setWorkersLoading] = useState(false);
  const [workersError, setWorkersError] = useState<string | null>(null);
  const [workersSuccess, setWorkersSuccess] = useState<string | null>(null);
  const [agentMode, setAgentMode] = useState<'react' | 'supervisor'>('react');
  const [agentModeSaving, setAgentModeSaving] = useState(false);
  const [editingWorkerId, setEditingWorkerId] = useState<number | null>(null);
  const [workerFormData, setWorkerFormData] = useState({
    name: '',
    description: '',
    system_prompt: '',
    model_id: '',
    a2a_discovery_url: '',
    a2a_catalog_url: '',
    a2a_search_query: 'Helpdesk',
    a2a_auth_type: 'None',
    a2a_auth_token: '',
    a2a_token_url: '',
    a2a_user: '',
    a2a_password: '',
    a2a_scope: '',
    a2a_continuation_enabled: true,
    a2a_continuation_extract_paths: '$.result.contextId,$.contextId',
    a2a_continuation_inject_path: '$.params.message.contextId',
    delegation_input_mode: 'supervisor_task' as 'supervisor_task' | 'latest_user_message',
    response_mode: 'supervised' as 'supervised' | 'passthrough',
    is_active: true
  });
  const [isA2AWorkerForm, setIsA2AWorkerForm] = useState(false);
  const [workerSubmitting, setWorkerSubmitting] = useState(false);
  const [fusionPreviewAgents, setFusionPreviewAgents] = useState<FusionAgentPreview[]>([]);
  const [fusionPreviewLoading, setFusionPreviewLoading] = useState(false);
  const [expandedWorkerTools, setExpandedWorkerTools] = useState<Set<number>>(new Set());
  const [isAddWorkerExpanded, setIsAddWorkerExpanded] = useState(false);
  const [isSupervisorPromptExpanded, setIsSupervisorPromptExpanded] = useState(false);
  const [workerSearch, setWorkerSearch] = useState('');
  const [workerStatusFilter, setWorkerStatusFilter] = useState<'all' | 'enabled' | 'disabled' | 'needs-setup'>('all');
  const [workerTypeFilter, setWorkerTypeFilter] = useState<'all' | 'local' | 'a2a'>('all');
  const [workerSort, setWorkerSort] = useState<'name' | 'newest'>('name');
  const [workerPage, setWorkerPage] = useState(1);

  const workerStats = useMemo(() => {
    const external = workers.filter((worker) => Boolean(worker.a2a_catalog_url || worker.a2a_discovery_url)).length;
    const enabled = workers.filter((worker) => worker.is_active).length;
    const needsSetup = workers.filter((worker) => (
      !worker.a2a_catalog_url && !worker.a2a_discovery_url && worker.tools.length === 0
    )).length;
    const ready = workers.filter((worker) => (
      worker.is_active && (Boolean(worker.a2a_catalog_url || worker.a2a_discovery_url) || worker.tools.length > 0)
    )).length;
    return { enabled, external, local: workers.length - external, needsSetup, ready };
  }, [workers]);

  const filteredWorkers = useMemo(() => {
    const query = workerSearch.trim().toLocaleLowerCase();
    const matches = workers.filter((worker) => {
      const isExternal = Boolean(worker.a2a_catalog_url || worker.a2a_discovery_url);
      const needsSetup = !isExternal && worker.tools.length === 0;
      const searchableText = [
        worker.name,
        worker.description,
        worker.model_id,
        worker.a2a_search_query,
        ...worker.tools,
      ].filter(Boolean).join(' ').toLocaleLowerCase();
      const matchesSearch = !query || searchableText.includes(query);
      const matchesStatus = workerStatusFilter === 'all'
        || (workerStatusFilter === 'enabled' && worker.is_active)
        || (workerStatusFilter === 'disabled' && !worker.is_active)
        || (workerStatusFilter === 'needs-setup' && needsSetup);
      const matchesType = workerTypeFilter === 'all'
        || (workerTypeFilter === 'a2a' && isExternal)
        || (workerTypeFilter === 'local' && !isExternal);
      return matchesSearch && matchesStatus && matchesType;
    });

    return [...matches].sort((a, b) => (
      workerSort === 'newest'
        ? new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
        : a.name.localeCompare(b.name, undefined, { sensitivity: 'base' })
    ));
  }, [workers, workerSearch, workerStatusFilter, workerTypeFilter, workerSort]);

  const workerPageCount = Math.max(1, Math.ceil(filteredWorkers.length / WORKERS_PER_PAGE));
  const currentWorkerPage = Math.min(workerPage, workerPageCount);
  const visibleWorkers = filteredWorkers.slice(
    (currentWorkerPage - 1) * WORKERS_PER_PAGE,
    currentWorkerPage * WORKERS_PER_PAGE,
  );
  const allToolNames = useMemo(
    () => [...new Set(Object.values(serverTools).flat().map((tool) => tool.full_name || tool.name))],
    [serverTools],
  );

  useEffect(() => {
    if (workerPage > workerPageCount) setWorkerPage(workerPageCount);
  }, [workerPage, workerPageCount]);

  // Fetch servers on mount (only when MCP tab is relevant)
  useEffect(() => {
    Promise.allSettled([fetchServers(), fetchServerTools()]);
  }, [apiBaseUrl]);

  // Fetch workers when Workers tab is active
  useEffect(() => {
    if (activeTab === 'agent') {
      Promise.allSettled([fetchWorkers(), fetchAgentMode(), fetchServerTools(), loadSupervisorPrompt()]);
    }
  }, [activeTab, apiBaseUrl]);

  const fetchWorkers = useCallback(async () => {
    setWorkersLoading(true);
    setWorkersError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/api/workers`);
      if (!res.ok) throw new Error('Failed to load workers');
      const data = await res.json();
      setWorkers(data);
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to load workers');
    } finally {
      setWorkersLoading(false);
    }
  }, [apiBaseUrl]);

  const fetchAgentMode = useCallback(async () => {
    try {
      const res = await fetch(`${apiBaseUrl}/api/agent-mode`);
      if (res.ok) {
        const data = await res.json();
        setAgentMode(data.mode || 'react');
      }
    } catch { /* ignore */ }
  }, [apiBaseUrl]);

  const handleToggleAgentMode = async () => {
    const newMode = agentMode === 'react' ? 'supervisor' : 'react';
    setAgentModeSaving(true);
    try {
      const res = await fetch(`${apiBaseUrl}/api/agent-mode`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: newMode }),
      });
      if (!res.ok) throw new Error('Failed to set agent mode');
      setAgentMode(newMode);
      setWorkersSuccess(`Agent mode changed to ${newMode === 'supervisor' ? 'Supervisor-Worker' : 'ReAct (Single Agent)'}`);
      setTimeout(() => setWorkersSuccess(null), 3000);
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to change mode');
    } finally {
      setAgentModeSaving(false);
    }
  };

  const handleCreateWorker = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!workerFormData.name.trim()) return;
    setWorkerSubmitting(true);
    setWorkersError(null);
    try {
      const payload: any = {
        name: workerFormData.name,
        description: workerFormData.description,
        delegation_input_mode: workerFormData.delegation_input_mode,
        response_mode: workerFormData.response_mode,
        is_active: workerFormData.is_active,
      };
      if (isA2AWorkerForm) {
        payload.a2a_discovery_url = null;
        payload.a2a_catalog_url = workerFormData.a2a_catalog_url;
        payload.a2a_search_query = workerFormData.a2a_search_query;
        payload.a2a_auth_type = workerFormData.a2a_auth_type === 'None' ? null : workerFormData.a2a_auth_type;
        payload.a2a_auth_token = workerFormData.a2a_auth_token;
        payload.a2a_token_url = workerFormData.a2a_token_url;
        payload.a2a_user = workerFormData.a2a_user;
        payload.a2a_password = workerFormData.a2a_password;
        payload.a2a_scope = workerFormData.a2a_scope;
        payload.a2a_continuation_enabled = workerFormData.a2a_continuation_enabled;
        payload.a2a_continuation_extract_paths = workerFormData.a2a_continuation_extract_paths
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean);
        payload.a2a_continuation_inject_path = workerFormData.a2a_continuation_inject_path.trim() || null;
      } else {
        payload.system_prompt = workerFormData.system_prompt;
        payload.model_id = workerFormData.model_id;
      }

      const res = await fetch(`${apiBaseUrl}/api/workers`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to create worker');
      }
      setWorkerFormData({
        name: '',
        description: '',
        system_prompt: '',
        model_id: '',
        a2a_discovery_url: '',
        a2a_catalog_url: '',
        a2a_search_query: 'Helpdesk',
        a2a_auth_type: 'None',
        a2a_auth_token: '',
        a2a_token_url: '',
        a2a_user: '',
        a2a_password: '',
        a2a_scope: '',
        a2a_continuation_enabled: true,
        a2a_continuation_extract_paths: '$.result.contextId,$.contextId',
        a2a_continuation_inject_path: '$.params.message.contextId',
        delegation_input_mode: 'supervisor_task',
        response_mode: 'supervised',
        is_active: true
      });
      setIsAddWorkerExpanded(false);
      setFusionPreviewAgents([]);
      await fetchWorkers();
      setWorkersSuccess('Worker created successfully');
      setTimeout(() => setWorkersSuccess(null), 3000);
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to create worker');
    } finally {
      setWorkerSubmitting(false);
    }
  };

  const handleUpdateWorker = async (workerId: number, updates: Partial<WorkerAgentData>) => {
    try {
      const res = await fetch(`${apiBaseUrl}/api/workers/${workerId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updates),
      });
      if (!res.ok) throw new Error('Failed to update worker');
      await fetchWorkers();
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to update worker');
    }
  };

  const handlePreviewFusionAgents = async () => {
    if (!workerFormData.a2a_catalog_url.trim()) {
      setWorkersError('Fusion discover/search URL is required');
      return;
    }
    setFusionPreviewLoading(true);
    setWorkersError(null);
    setFusionPreviewAgents([]);
    try {
      const res = await fetch(`${apiBaseUrl}/api/workers/fusion-agents/search`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          catalog_url: workerFormData.a2a_catalog_url,
          query: workerFormData.a2a_search_query,
          a2a_auth_type: workerFormData.a2a_auth_type === 'None' ? null : workerFormData.a2a_auth_type,
          a2a_auth_token: workerFormData.a2a_auth_token,
          a2a_token_url: workerFormData.a2a_token_url,
          a2a_user: workerFormData.a2a_user,
          a2a_password: workerFormData.a2a_password,
          a2a_scope: workerFormData.a2a_scope,
        }),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(extractApiErrorMessage(payload, 'Failed to search Fusion agents'));
      const agents = Array.isArray(payload?.agents) ? payload.agents : [];
      setFusionPreviewAgents(agents);
      setWorkersSuccess(agents.length ? `Found ${agents.length} Fusion agent${agents.length === 1 ? '' : 's'}` : 'No Fusion agents matched that query');
      setTimeout(() => setWorkersSuccess(null), 3000);
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to search Fusion agents');
    } finally {
      setFusionPreviewLoading(false);
    }
  };

  const handleDeleteWorker = async (workerId: number) => {
    if (!confirm('Delete this worker agent? This will remove all its tool assignments.')) return;
    try {
      const res = await fetch(`${apiBaseUrl}/api/workers/${workerId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Failed to delete worker');
      await fetchWorkers();
      setWorkersSuccess('Worker deleted');
      setTimeout(() => setWorkersSuccess(null), 3000);
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to delete worker');
    }
  };

  const handleSetWorkerTools = async (workerId: number, tools: string[]) => {
    try {
      const res = await fetch(`${apiBaseUrl}/api/workers/${workerId}/tools`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tools }),
      });
      if (!res.ok) throw new Error('Failed to update worker tools');
      await fetchWorkers();
    } catch (err) {
      setWorkersError(err instanceof Error ? err.message : 'Failed to update tools');
    }
  };

  const applyNl2SqlTemplateToCreateForm = () => {
    setWorkerFormData((current) => ({
      ...current,
      system_prompt: DEFAULT_NL2SQL_WORKER_PROMPT,
    }));
  };

  const applyNl2SqlTemplateToExistingWorker = async (workerId: number) => {
    if (!confirm('Replace this worker prompt with the built-in NL2SQL template?')) return;
    await handleUpdateWorker(workerId, { system_prompt: DEFAULT_NL2SQL_WORKER_PROMPT } as Partial<WorkerAgentData>);
  };

  const loadAppSettings = useCallback(async () => {
    setAppSettingsLoading(true);
    setAppSettingsError(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/settings`);
      if (!response.ok) throw new Error('Failed to load settings');
      const data = await response.json();
      setEnvSettings({
        database_url: data.database_url ?? '',
        oci_config_file: data.oci_config_file ?? '',
        oci_profile: data.oci_profile ?? '',
        backend_url: data.backend_url ?? '',
        cors_origins: data.cors_origins ?? '',
      });
      setAppSettingsForm({
        system_prompt: data.system_prompt ?? '',
        answer_trace_enabled: data.answer_trace_enabled !== false,
        execution_details_enabled: data.execution_details_enabled !== false,
        nl2sql_right_panel_enabled: data.nl2sql_right_panel_enabled === true,
        sql_sandbox_enabled: data.sql_sandbox_enabled !== false,
        dashboards_enabled: data.dashboards_enabled !== false,
        clipboard_image_paste_enabled: data.clipboard_image_paste_enabled !== false,
        file_upload_enabled: data.file_upload_enabled !== false,
        web_search_enabled: data.web_search_enabled !== false,
      });
      setIsApplicationPromptDirty(false);
    } catch (err) {
      setAppSettingsError(isNetworkError(err) || (err instanceof Error && err.name === 'AbortError')
        ? `Cannot connect to backend. Make sure the backend is running.`
        : (err instanceof Error ? err.message : 'Failed to load settings'));
    } finally {
      setAppSettingsLoading(false);
    }
  }, [apiBaseUrl]);

  const loadDashboardSqlTools = useCallback(async () => {
    setDashboardSqlLoading(true);
    setDashboardSqlError(null);
    setDashboardSqlSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/dashboard-sql-tools`);
      let data: any = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }
      if (!response.ok) {
        throw new Error(extractApiErrorMessage(data, 'Failed to load dashboard SQL tools'));
      }
      setDashboardSqlTools(Array.isArray(data?.tools) ? data.tools : []);
      setSelectedDashboardSqlTool((data?.selected || '').trim());
    } catch (err) {
      setDashboardSqlError(err instanceof Error ? err.message : 'Failed to load dashboard SQL tools');
    } finally {
      setDashboardSqlLoading(false);
    }
  }, [apiBaseUrl]);

  const updateAppSettings = useCallback(async (patch: Partial<AppSettingsFormState>) => {
    const response = await fetch(`${apiBaseUrl}/api/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error((err as any).detail || response.statusText || 'Failed to save settings');
    }
    await refreshSettings();
  }, [apiBaseUrl, refreshSettings]);

  const handleToggleAppSetting = useCallback(async (
    key: keyof Pick<AppSettingsFormState, 'answer_trace_enabled' | 'execution_details_enabled' | 'nl2sql_right_panel_enabled' | 'sql_sandbox_enabled' | 'dashboards_enabled' | 'clipboard_image_paste_enabled' | 'file_upload_enabled' | 'web_search_enabled'>,
    label: string,
  ) => {
    const previousValue = appSettingsForm[key];
    const nextValue = !previousValue;
    setAppSettingsError(null);
    setAppSettingsSuccess(null);
    setAppSettingsSaving(true);
    setAppSettingsForm((current) => ({ ...current, [key]: nextValue }));
    try {
      await updateAppSettings({ [key]: nextValue });
      setAppSettingsSuccess(`${label} ${nextValue ? 'enabled' : 'disabled'}.`);
    } catch (err) {
      setAppSettingsForm((current) => ({ ...current, [key]: previousValue }));
      setAppSettingsError(err instanceof Error ? err.message : 'Failed to save settings');
    } finally {
      setAppSettingsSaving(false);
    }
  }, [appSettingsForm, updateAppSettings]);

  function buildArgsFromToolInputs(
    toolName: string,
    tableNames: string,
    limit: number
  ): Record<string, unknown> {
    const name = (toolName || '').toLowerCase();
    if (name.includes('get_table_metadata')) {
      const tables = tableNames
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
        .map((s) => s.toUpperCase());
      if (tables.length === 0) return {};
      return { table_names: tables.join(', ') };
    }
    if (name.includes('get_sample_data')) {
      const first = tableNames
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)[0];
      if (!first) return {};
      const clamped = Math.max(1, Math.min(100, Number(limit) || 3));
      return { table_name: first.toUpperCase(), limit: clamped };
    }
    if (name.includes('execute_read_only_sql')) {
      const sql = (tableNames || '').trim();
      if (!sql) return {};
      return { sql_query: sql };
    }
    return {};
  }

  const fetchDebugTools = useCallback(async () => {
    try {
      setDebugToolsLoading(true);
      setExecuteError(null);
      const response = await fetch(`${apiBaseUrl}/api/debug/tools`);
      if (!response.ok) {
        throw new Error(`Failed to load tools: ${response.status} ${response.statusText}`);
      }
      const data = await response.json();
      const tools = (data.tools || []) as { name: string; description: string }[];
      setAvailableDebugTools(tools);
      if (tools.length > 0) {
        const preferred = tools.find((t) => t.name.toLowerCase().includes('get_table_metadata')) || tools[0];
        setSelectedDebugTool(preferred.name);
        const built = buildArgsFromToolInputs(preferred.name, tableNamesInput, 3);
        setArgsJson(JSON.stringify(Object.keys(built).length ? built : {}, null, 2));
      }
    } catch (err) {
      console.error('Error loading debug tools:', err);
      setExecuteError(err instanceof Error ? err.message : 'Failed to load tools');
    } finally {
      setDebugToolsLoading(false);
    }
  }, [apiBaseUrl, tableNamesInput]);


  useEffect(() => {
    if (activeTab !== 'mcp-tools') return;
    if (availableDebugTools.length > 0) return;
    fetchDebugTools();
  }, [activeTab, availableDebugTools.length, fetchDebugTools]);

  const fetchAdminModels = useCallback(async () => {
    setAdminLoading(true);
    setAdminError(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/models`);
      if (!response.ok) throw new Error('Failed to load model configs');
      const data = await response.json();
      setModelConfigRows(Array.isArray(data) ? data : []);
      setAdminDirty(false);
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : 'Failed to load model configs');
      setModelConfigRows([]);
      setAdminDirty(false);
    } finally {
      setAdminLoading(false);
    }
  }, [apiBaseUrl]);

  const loadSystemPrompt = useCallback(async () => {
    setSystemPromptLoading(true);
    setSystemPromptError(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/system-prompt`);
      if (!response.ok) throw new Error('Failed to load system prompt');
      const data = await response.json();
      setSystemPrompt(data.system_prompt ?? '');
      setDefaultSystemPrompt(data.default_system_prompt ?? '');
      setIsCustomPrompt(!!data.is_custom);
      setSystemPromptDirty(false);
    } catch (err) {
      setSystemPromptError(err instanceof Error ? err.message : 'Failed to load system prompt');
    } finally {
      setSystemPromptLoading(false);
    }
  }, [apiBaseUrl]);

  useEffect(() => {
    if (activeTab === 'application') {
      loadAppSettings();
      loadDashboardSqlTools();
    }
  }, [activeTab, loadAppSettings, loadDashboardSqlTools]);

  const saveSystemPrompt = async () => {
    setSystemPromptSaving(true);
    setSystemPromptError(null);
    setSystemPromptSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/system-prompt`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ system_prompt: systemPrompt }),
      });
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error((errData as { detail?: string }).detail || 'Failed to save system prompt');
      }
      const data = await response.json();
      setSystemPrompt(data.system_prompt ?? '');
      setIsCustomPrompt(!!data.is_custom);
      setSystemPromptDirty(false);
      setSystemPromptSuccess('System prompt saved.');
    } catch (err) {
      setSystemPromptError(err instanceof Error ? err.message : 'Failed to save system prompt');
    } finally {
      setSystemPromptSaving(false);
    }
  };

  const resetSystemPrompt = async () => {
    if (!confirm('Reset the system prompt to the default? Any custom changes will be lost.')) return;
    setSystemPromptSaving(true);
    setSystemPromptError(null);
    setSystemPromptSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/system-prompt`, {
        method: 'DELETE',
      });
      if (!response.ok) throw new Error('Failed to reset system prompt');
      const data = await response.json();
      setSystemPrompt(data.system_prompt ?? '');
      setIsCustomPrompt(false);
      setSystemPromptDirty(false);
      setSystemPromptSuccess('System prompt reset to default.');
    } catch (err) {
      setSystemPromptError(err instanceof Error ? err.message : 'Failed to reset system prompt');
    } finally {
      setSystemPromptSaving(false);
    }
  };

  const loadSupervisorPrompt = useCallback(async () => {
    setSupervisorPromptLoading(true);
    setSupervisorPromptError(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/supervisor-prompt`);
      if (!response.ok) throw new Error('Failed to load supervisor prompt');
      const data = await response.json();
      setSupervisorPrompt(data.supervisor_prompt ?? '');
      setDefaultSupervisorPrompt(data.default_supervisor_prompt ?? '');
      setIsCustomSupervisorPrompt(!!data.is_custom);
      setSupervisorPromptDirty(false);
    } catch (err) {
      setSupervisorPromptError(err instanceof Error ? err.message : 'Failed to load supervisor prompt');
    } finally {
      setSupervisorPromptLoading(false);
    }
  }, [apiBaseUrl]);

  const saveSupervisorPrompt = async () => {
    setSupervisorPromptSaving(true);
    setSupervisorPromptError(null);
    setSupervisorPromptSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/supervisor-prompt`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ supervisor_prompt: supervisorPrompt }),
      });
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error((errData as { detail?: string }).detail || 'Failed to save supervisor prompt');
      }
      const data = await response.json();
      setSupervisorPrompt(data.supervisor_prompt ?? '');
      setIsCustomSupervisorPrompt(!!data.is_custom);
      setSupervisorPromptDirty(false);
      setSupervisorPromptSuccess('Supervisor prompt saved.');
    } catch (err) {
      setSupervisorPromptError(err instanceof Error ? err.message : 'Failed to save supervisor prompt');
    } finally {
      setSupervisorPromptSaving(false);
    }
  };

  const resetSupervisorPrompt = async () => {
    if (!confirm('Reset the supervisor prompt to the default? Any custom changes will be lost.')) return;
    setSupervisorPromptSaving(true);
    setSupervisorPromptError(null);
    setSupervisorPromptSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/supervisor-prompt`, {
        method: 'DELETE',
      });
      if (!response.ok) throw new Error('Failed to reset supervisor prompt');
      const data = await response.json();
      setSupervisorPrompt(data.supervisor_prompt ?? '');
      setIsCustomSupervisorPrompt(false);
      setSupervisorPromptDirty(false);
      setSupervisorPromptSuccess('Supervisor prompt reset to default.');
    } catch (err) {
      setSupervisorPromptError(err instanceof Error ? err.message : 'Failed to reset supervisor prompt');
    } finally {
      setSupervisorPromptSaving(false);
    }
  };

  useEffect(() => {
    if (activeTab === 'admin' && !adminDirty) fetchAdminModels();
  }, [activeTab, adminDirty, fetchAdminModels]);

  const addAdminRow = () => {
    setModelConfigRows((prev) => [
      ...prev,
      {
        model_id: '',
        enabled: true,
        text_input: true,
        image_input: false,
        pdf_input: false,
        web_search: false,
      },
    ]);
    setModelSearch('');
    setModelStatusFilter('all');
    setModelCapabilityFilter('all');
    setModelPage(Math.ceil((modelConfigRows.length + 1) / MODELS_PER_PAGE));
    setAdminDirty(true);
    setAdminSuccess(null);
  };

  const updateAdminRow = (index: number, field: keyof ModelConfigRow, value: string | boolean) => {
    setModelConfigRows((prev) => {
      const next = [...prev];
      if (field === 'model_id') next[index] = { ...next[index], model_id: value as string };
      else next[index] = { ...next[index], [field]: value };
      return next;
    });
    setAdminDirty(true);
    setAdminSuccess(null);
  };

  const removeAdminRow = (index: number) => {
    setModelConfigRows((prev) => prev.filter((_, i) => i !== index));
    setAdminDirty(true);
    setAdminSuccess(null);
  };

  const saveAdminModels = async () => {
    const payload = modelConfigRows
      .map((r) => ({
        model_id: (r.model_id || '').trim(),
        enabled: r.enabled,
        text_input: r.text_input,
        image_input: r.image_input,
        pdf_input: r.pdf_input,
        web_search: r.web_search,
      }))
      .filter((r) => r.model_id.length > 0);
    setAdminSaving(true);
    setAdminError(null);
    setAdminSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/admin/models`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error((errData as { detail?: string }).detail || response.statusText || 'Failed to save');
      }
      const data = await response.json();
      setModelConfigRows(Array.isArray(data) ? data : []);
      setAdminDirty(false);
      setAdminSuccess('Model configs saved.');
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : 'Failed to save model configs');
    } finally {
      setAdminSaving(false);
    }
  };

  const handleTableNamesChange = (value: string) => {
    setTableNamesInput(value);
    const built = buildArgsFromToolInputs(selectedDebugTool, value, sampleDataLimit);
    setArgsJson(JSON.stringify(Object.keys(built).length ? built : {}, null, 2));
  };

  const handleExecuteTool = async () => {
    setExecuteError(null);
    setExecuteResult(null);
    if (!selectedDebugTool) {
      setExecuteError('Please select a tool to run.');
      return;
    }
    const raw = argsJson.trim() || '{}';
    let parsedArgs: unknown;
    try {
      parsedArgs = JSON.parse(raw);
    } catch (err) {
      setExecuteError('Args must be valid JSON.');
      return;
    }
    setExecuteLoading(true);
    try {
      const params = new URLSearchParams();
      params.set('test_tool', selectedDebugTool);
      params.set('test_args', JSON.stringify(parsedArgs));
      const response = await fetch(`${apiBaseUrl}/api/debug/tools?${params.toString()}`);
      if (!response.ok) {
        throw new Error(`Failed to execute tool: ${response.status} ${response.statusText}`);
      }
      const data = await response.json();
      if (data.test_result && data.test_result.output !== undefined) {
        setExecuteResult(String(data.test_result.output));
      } else if (data.test_error) {
        setExecuteError(String(data.test_error));
      } else {
        setExecuteResult(JSON.stringify(data, null, 2));
      }
    } catch (err) {
      console.error('Error executing tool:', err);
      setExecuteError(err instanceof Error ? err.message : 'Failed to execute tool');
    } finally {
      setExecuteLoading(false);
    }
  };

  const saveAppSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setAppSettingsSaving(true);
    setAppSettingsError(null);
    setAppSettingsSuccess(null);
    try {
      await updateAppSettings({
        system_prompt: (appSettingsForm.system_prompt || '').trim(),
        answer_trace_enabled: !!appSettingsForm.answer_trace_enabled,
        execution_details_enabled: !!appSettingsForm.execution_details_enabled,
        nl2sql_right_panel_enabled: !!appSettingsForm.nl2sql_right_panel_enabled,
        sql_sandbox_enabled: !!appSettingsForm.sql_sandbox_enabled,
        dashboards_enabled: !!appSettingsForm.dashboards_enabled,
        clipboard_image_paste_enabled: !!appSettingsForm.clipboard_image_paste_enabled,
        file_upload_enabled: !!appSettingsForm.file_upload_enabled,
        web_search_enabled: !!appSettingsForm.web_search_enabled,
      });
      setAppSettingsSuccess('Settings saved.');
      setIsApplicationPromptDirty(false);
    } catch (err) {
      setAppSettingsError(err instanceof Error ? err.message : 'Failed to save settings');
    } finally {
      setAppSettingsSaving(false);
    }
  };

  const saveDashboardSqlTool = async () => {
    setDashboardSqlSaving(true);
    setDashboardSqlError(null);
    setDashboardSqlSuccess(null);
    try {
      const response = await fetch(`${apiBaseUrl}/api/dashboard-sql-tools`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sql_tool_name: selectedDashboardSqlTool }),
      });
      let data: any = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }
      if (!response.ok) {
        throw new Error(extractApiErrorMessage(data, 'Failed to save dashboard SQL tool'));
      }
      setDashboardSqlSuccess('Dashboard SQL tool updated.');
    } catch (err) {
      setDashboardSqlError(err instanceof Error ? err.message : 'Failed to save dashboard SQL tool');
    } finally {
      setDashboardSqlSaving(false);
    }
  };

  const fetchServerTools = async () => {
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 5000);

      const response = await fetch(`${apiBaseUrl}/api/servers/tools`, {
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      if (response.ok) {
        const data = await response.json();
        setServerTools(data.server_tools || {});
      }
    } catch (err) {
      // Silently fail - tools might not be loaded yet
      console.log('Could not fetch server tools:', err);
    }
  };

  const toggleToolDetailsExpanded = (fullName: string) => {
    setExpandedToolDetails((prev) => {
      const next = new Set(prev);
      if (next.has(fullName)) next.delete(fullName);
      else next.add(fullName);
      return next;
    });
  };

  const toggleServerExpanded = (serverId: number) => {
    const newExpanded = new Set(expandedServers);
    if (newExpanded.has(serverId)) {
      newExpanded.delete(serverId);
    } else {
      newExpanded.add(serverId);
    }
    setExpandedServers(newExpanded);
  };

  const isNetworkError = (error: unknown): boolean => {
    if (error instanceof TypeError && error.message.includes('Failed to fetch')) {
      return true;
    }
    if (error instanceof Error && (
      error.message.includes('NetworkError') ||
      error.message.includes('Failed to fetch') ||
      error.message.includes('Network request failed')
    )) {
      return true;
    }
    return false;
  };

  const fetchServers = async () => {
    try {
      setLoading(true);
      setError(null);
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 5000); // 5 second timeout

      const response = await fetch(`${apiBaseUrl}/api/servers`, {
        signal: controller.signal,
      });
      clearTimeout(timeoutId);
      if (!response.ok) {
        const errorText = await response.text();
        throw new Error(`Failed to fetch servers: ${response.status} ${response.statusText}. ${errorText}`);
      }
      const data = await response.json();
      setServers(data);
      setError(null); // Clear any previous errors on success
    } catch (err) {
      if (isNetworkError(err) || (err instanceof Error && err.name === 'AbortError')) {
        setError(`Cannot connect to backend at ${apiBaseUrl}. Make sure the backend is running (e.g. uvicorn app.main:app --reload --port 8000).`);
      } else {
        const errorMessage = err instanceof Error
          ? err.message
          : 'Failed to fetch servers';
        setError(errorMessage);
      }
      // Only log to console, don't throw
      if (err instanceof Error) {
        console.error('Error fetching servers:', err.message);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleEdit = (server: Server) => {
    setEditingId(server.id);
    setFormData({
      name: server.name,
      transport_type: server.transport_type || 'sse',
      url: server.url || '',
      api_key: server.api_key || '',
      command: server.command || '',
      args: server.args || '',
      env: server.env || '',
      cwd: server.cwd || '',
      exclude_optional_params: server.exclude_optional_params ?? false,
      system_instruction: server.system_instruction ?? '',
      auth_type: server.auth_type || (server.oauth2_access_token_url || server.oauth2_client_id ? 'oauth_client_credentials' : server.api_key ? 'bearer' : 'none'),
      token_url: server.token_url ?? '',
      token_username: server.token_username ?? '',
      token_password: '',
      token_grant_type: server.token_grant_type ?? 'password',
      token_request_format: server.token_request_format ?? 'json',
      oauth2_access_token_url: server.oauth2_access_token_url ?? '',
      oauth2_client_id: server.oauth2_client_id ?? '',
      oauth2_client_secret: '', // Never returned by API; leave blank to keep current
      oauth2_scope: server.oauth2_scope ?? '',
    });
  };

  useEffect(() => {
    if (editingId !== null) setIsAddFormExpanded(true);
  }, [editingId]);

  const handleCancelEdit = () => {
    setEditingId(null);
    setIsAddFormExpanded(false);
    setFormData({
      name: '',
      transport_type: 'sse',
      url: '',
      api_key: '',
      command: '',
      args: '',
      env: '',
      cwd: '',
      exclude_optional_params: false,
      system_instruction: '',
      auth_type: 'none',
      token_url: '',
      token_username: '',
      token_password: '',
      token_grant_type: 'password',
      token_request_format: 'json',
      oauth2_access_token_url: '',
      oauth2_client_id: '',
      oauth2_client_secret: '',
      oauth2_scope: '',
    });
  };

  const handleDelete = async (serverId: number) => {
    if (!confirm('Are you sure you want to delete this server?')) {
      return;
    }

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 10000);

      const response = await fetch(`${apiBaseUrl}/api/servers/${serverId}`, {
        method: 'DELETE',
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      if (!response.ok) {
        let errorMessage = 'Failed to delete server';
        try {
          const errorData = await response.json();
          errorMessage = errorData.detail || errorMessage;
        } catch {
          errorMessage = `Server error: ${response.status} ${response.statusText}`;
        }
        throw new Error(errorMessage);
      }

      setSuccess('Server deleted successfully!');
      await fetchServers();
    } catch (err) {
      if (isNetworkError(err) || (err instanceof Error && err.name === 'AbortError')) {
        setError(`Cannot connect to backend at ${apiBaseUrl}. Make sure the backend is running.`);
      } else {
        const errorMessage = err instanceof Error
          ? err.message
          : 'Failed to delete server';
        setError(errorMessage);
      }
      if (err instanceof Error) {
        console.error('Error deleting server:', err.message);
      }
    }
  };

  const validateForm = (): string | null => {
    if (!formData.name.trim()) {
      return 'Name is required';
    }

    if (formData.transport_type === 'sse' || formData.transport_type === 'streamable_http') {
      if (!formData.url.trim()) {
        return formData.transport_type === 'sse'
          ? 'URL is required for SSE transport'
          : 'URL is required for Streamable HTTP transport';
      }
    } else if (formData.transport_type === 'stdio') {
      if (!formData.command.trim()) {
        return 'Command is required for Stdio transport';
      }

      // Validate JSON fields if provided
      if (formData.args.trim()) {
        try {
          const parsed = JSON.parse(formData.args);
          if (!Array.isArray(parsed)) {
            return 'Args must be a JSON array';
          }
        } catch (e) {
          return 'Args must be valid JSON array';
        }
      }

      if (formData.env.trim()) {
        try {
          const parsed = JSON.parse(formData.env);
          if (typeof parsed !== 'object' || Array.isArray(parsed)) {
            return 'Env must be a JSON object';
          }
        } catch (e) {
          return 'Env must be valid JSON object';
        }
      }
    }

    return null;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    setSuccess(null);

    // Validate form
    const validationError = validateForm();
    if (validationError) {
      setError(validationError);
      setSubmitting(false);
      return;
    }

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 10000); // 10 second timeout

      const url = editingId
        ? `${apiBaseUrl}/api/servers/${editingId}`
        : `${apiBaseUrl}/api/servers`;

      // Prepare request body based on transport type
      const requestBody: Record<string, unknown> = {
        name: formData.name,
        transport_type: formData.transport_type,
        exclude_optional_params: formData.exclude_optional_params,
        system_instruction: formData.system_instruction.trim() || null,
      };

      if (formData.transport_type === 'sse' || formData.transport_type === 'streamable_http') {
        requestBody.url = formData.url;
        requestBody.auth_type = formData.auth_type;
        if (formData.auth_type === 'bearer') {
          requestBody.api_key = formData.api_key || null;
        } else if (formData.auth_type === 'oauth_client_credentials') {
          requestBody.oauth2_access_token_url = formData.oauth2_access_token_url?.trim() || null;
          requestBody.oauth2_client_id = formData.oauth2_client_id?.trim() || null;
          requestBody.oauth2_client_secret = formData.oauth2_client_secret?.trim() || null;
          requestBody.oauth2_scope = formData.oauth2_scope?.trim() || null;
        } else if (formData.auth_type === 'password_grant') {
          requestBody.token_url = formData.token_url?.trim() || null;
          requestBody.token_username = formData.token_username?.trim() || null;
          requestBody.token_password = formData.token_password?.trim() || null;
          requestBody.token_grant_type = formData.token_grant_type?.trim() || 'password';
          requestBody.token_request_format = formData.token_request_format || 'json';
        }
      } else {
        requestBody.command = formData.command;
        requestBody.args = formData.args.trim() || null;
        requestBody.env = formData.env.trim() || null;
        requestBody.cwd = formData.cwd.trim() || null;
      }

      const response = await fetch(url, {
        method: editingId ? 'PUT' : 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(requestBody),
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      if (!response.ok) {
        let errorMessage = editingId ? 'Failed to update server' : 'Failed to create server';
        try {
          const errorData = await response.json();
          errorMessage = errorData.detail || errorMessage;
        } catch {
          errorMessage = `Server error: ${response.status} ${response.statusText}`;
        }
        throw new Error(errorMessage);
      }

      const server = await response.json();
      setFormData({
        name: '',
        transport_type: 'sse',
        url: '',
        api_key: '',
        command: '',
        args: '',
        env: '',
        cwd: '',
        exclude_optional_params: false,
        system_instruction: '',
        auth_type: 'none',
        token_url: '',
        token_username: '',
        token_password: '',
        token_grant_type: 'password',
        token_request_format: 'json',
        oauth2_access_token_url: '',
        oauth2_client_id: '',
        oauth2_client_secret: '',
        oauth2_scope: '',
      });
      setEditingId(null);
      setIsAddFormExpanded(false);
      setSuccess(editingId ? 'Server updated successfully!' : 'Server added successfully!');
      // Refresh the server list to ensure consistency
      await fetchServers();
    } catch (err) {
      if (isNetworkError(err) || (err instanceof Error && err.name === 'AbortError')) {
        setError(`Cannot connect to backend at ${apiBaseUrl}. Make sure the backend is running.`);
      } else {
        const errorMessage = err instanceof Error
          ? err.message
          : editingId ? 'Failed to update server' : 'Failed to add server';
        setError(errorMessage);
      }
      // Only log to console, don't throw
      if (err instanceof Error) {
        console.error('Error saving server:', err.message);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleToolVisibilityToggle = async (fullName: string, enabled: boolean) => {
    if (!fullName) return;
    try {
      const response = await fetch(`${apiBaseUrl}/api/servers/tools/visibility`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tool_name: fullName, enabled }),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to update tool visibility');
      }
      await fetchServerTools();
    } catch (err) {
      console.error('Error updating tool visibility:', err);
      setError(err instanceof Error ? err.message : 'Failed to update tool visibility');
    }
  };

  const [savingDescriptionFor, setSavingDescriptionFor] = useState<string | null>(null);
  const [toolDescriptionDraft, setToolDescriptionDraft] = useState<Record<string, string>>({});

  const handleSaveToolDescription = async (fullName: string, description: string) => {
    if (!fullName) return;
    setSavingDescriptionFor(fullName);
    try {
      const response = await fetch(`${apiBaseUrl}/api/servers/tools/description`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tool_name: fullName, description }),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to update tool description');
      }
      setToolDescriptionDraft((prev) => {
        const next = { ...prev };
        delete next[fullName];
        return next;
      });
      await fetchServerTools();
    } catch (err) {
      console.error('Error saving tool description:', err);
      setError(err instanceof Error ? err.message : 'Failed to save tool description');
    } finally {
      setSavingDescriptionFor(null);
    }
  };

  const handleRestoreToolDescription = async (fullName: string) => {
    if (!fullName) return;
    setSavingDescriptionFor(fullName);
    try {
      const response = await fetch(`${apiBaseUrl}/api/servers/tools/description/${encodeURIComponent(fullName)}`, {
        method: 'DELETE',
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to restore tool description');
      }
      setToolDescriptionDraft((prev) => {
        const next = { ...prev };
        delete next[fullName];
        return next;
      });
      await fetchServerTools();
    } catch (err) {
      console.error('Error restoring tool description:', err);
      setError(err instanceof Error ? err.message : 'Failed to restore tool description');
    } finally {
      setSavingDescriptionFor(null);
    }
  };

  const [savingApprovalFor, setSavingApprovalFor] = useState<string | null>(null);
  const [approvalLabelsDraft, setApprovalLabelsDraft] = useState<Record<string, { primary: string; secondary: string }>>({});
  const handlePatchToolApproval = async (
    fullName: string,
    require_approval: boolean,
    primary_action_label: string,
    secondary_action_label: string,
  ) => {
    if (!fullName) return;
    setSavingApprovalFor(fullName);
    try {
      const response = await fetch(`${apiBaseUrl}/api/servers/tools/approval`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          tool_name: fullName,
          require_approval,
          primary_action_label: primary_action_label.trim() || 'Approve',
          secondary_action_label: secondary_action_label.trim() || 'Reject',
        }),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to update tool approval');
      }
      await fetchServerTools();
      setApprovalLabelsDraft((prev) => {
        const next = { ...prev };
        delete next[fullName];
        return next;
      });
    } catch (err) {
      console.error('Error saving tool approval:', err);
      setError(err instanceof Error ? err.message : 'Failed to save tool approval');
    } finally {
      setSavingApprovalFor(null);
    }
  };

  const handleExcludeOptionalParamsChange = async (server: Server, checked: boolean) => {
    try {
      const requestBody: Record<string, unknown> = {
        name: server.name,
        transport_type: server.transport_type,
        exclude_optional_params: checked,
        include_in_llm: server.include_in_llm ?? true,
        system_instruction: server.system_instruction ?? null,
      };
      if (server.transport_type === 'sse' || server.transport_type === 'streamable_http') {
        requestBody.url = server.url || null;
        requestBody.auth_type = server.auth_type || (server.oauth2_access_token_url || server.oauth2_client_id ? 'oauth_client_credentials' : server.api_key ? 'bearer' : 'none');
        if (requestBody.auth_type === 'bearer') {
          requestBody.api_key = server.api_key || null;
        } else if (requestBody.auth_type === 'oauth_client_credentials') {
          requestBody.oauth2_access_token_url = server.oauth2_access_token_url ?? null;
          requestBody.oauth2_client_id = server.oauth2_client_id ?? null;
          requestBody.oauth2_scope = server.oauth2_scope ?? null;
        } else if (requestBody.auth_type === 'password_grant') {
          requestBody.token_url = server.token_url ?? null;
          requestBody.token_username = server.token_username ?? null;
          requestBody.token_grant_type = server.token_grant_type ?? 'password';
          requestBody.token_request_format = server.token_request_format ?? 'json';
        }
      } else {
        requestBody.command = server.command || null;
        requestBody.args = server.args || null;
        requestBody.env = server.env || null;
        requestBody.cwd = server.cwd || null;
      }
      const response = await fetch(`${apiBaseUrl}/api/servers/${server.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to update server');
      }
      await fetchServers();
    } catch (err) {
      console.error('Error updating exclude optional params:', err);
      setError(err instanceof Error ? err.message : 'Failed to update server');
    }
  };

  const handleIncludeInLlmChange = async (server: Server, checked: boolean) => {
    try {
      const requestBody: Record<string, unknown> = {
        name: server.name,
        transport_type: server.transport_type,
        exclude_optional_params: server.exclude_optional_params ?? false,
        include_in_llm: checked,
        system_instruction: server.system_instruction ?? null,
      };
      if (server.transport_type === 'sse' || server.transport_type === 'streamable_http') {
        requestBody.url = server.url || null;
        requestBody.auth_type = server.auth_type || (server.oauth2_access_token_url || server.oauth2_client_id ? 'oauth_client_credentials' : server.api_key ? 'bearer' : 'none');
        if (requestBody.auth_type === 'bearer') {
          requestBody.api_key = server.api_key || null;
        } else if (requestBody.auth_type === 'oauth_client_credentials') {
          requestBody.oauth2_access_token_url = server.oauth2_access_token_url ?? null;
          requestBody.oauth2_client_id = server.oauth2_client_id ?? null;
          requestBody.oauth2_scope = server.oauth2_scope ?? null;
        } else if (requestBody.auth_type === 'password_grant') {
          requestBody.token_url = server.token_url ?? null;
          requestBody.token_username = server.token_username ?? null;
          requestBody.token_grant_type = server.token_grant_type ?? 'password';
          requestBody.token_request_format = server.token_request_format ?? 'json';
        }
      } else {
        requestBody.command = server.command || null;
        requestBody.args = server.args || null;
        requestBody.env = server.env || null;
        requestBody.cwd = server.cwd || null;
      }
      const response = await fetch(`${apiBaseUrl}/api/servers/${server.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to update server');
      }
      await fetchServers();
      await fetchServerTools();
    } catch (err) {
      console.error('Error updating include in LLM:', err);
      setError(err instanceof Error ? err.message : 'Failed to update server');
    }
  };

  const handleRefreshTools = async () => {
    setRefreshing(true);
    setError(null);
    setSuccess(null);

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 30000); // 30 second timeout for refresh

      const response = await fetch(`${apiBaseUrl}/api/servers/refresh`, {
        method: 'POST',
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      if (!response.ok) {
        let errorMessage = 'Failed to refresh tools';
        try {
          const errorData = await response.json();
          errorMessage = errorData.detail || errorMessage;
        } catch {
          errorMessage = `Server error: ${response.status} ${response.statusText}`;
        }
        throw new Error(errorMessage);
      }

      const data = await response.json();
      setSuccess(`Tools refreshed successfully! ${data.tools_count || 0} tools available.`);
      // Refresh tools display
      await fetchServerTools();
    } catch (err) {
      if (isNetworkError(err) || (err instanceof Error && err.name === 'AbortError')) {
        setError(`Cannot connect to backend at ${apiBaseUrl}. Make sure the backend is running.`);
      } else {
        const errorMessage = err instanceof Error
          ? err.message
          : 'Failed to refresh tools';
        setError(errorMessage);
      }
      // Only log to console, don't throw
      if (err instanceof Error) {
        console.error('Error refreshing tools:', err.message);
      }
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div className="min-h-screen bg-app-bg p-4 text-app-text sm:p-8">
      <div className="max-w-6xl mx-auto">
        <div className="mb-8">
          <div className="mb-4 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h1 className="text-3xl font-bold text-app-text mb-2">
                Settings
              </h1>
              <p className="text-app-text-muted">
                {activeTab === 'application'
                  ? 'System prompt and environment configuration'
                  : activeTab === 'mcp-tools'
                    ? 'Test and debug MCP tools'
                    : activeTab === 'admin'
                      ? 'Manage available models and their input capabilities'
                      : activeTab === 'agent'
                        ? 'Default chat runtime, supervisor prompt, and worker configuration'
                        : activeTab === 'agents-center'
                          ? 'Create and publish capability-restricted agents'
                        : 'Manage your Model Context Protocol (MCP) server connections'}
              </p>
            </div>
            <Link
              href="/"
              className="px-4 py-2 bg-app-border/50 hover:opacity-90 text-app-text rounded-lg transition-colors"
            >
              ← Back to Chat
            </Link>
          </div>
        </div>

        {/* Tabs */}
        <div className="mb-6 flex gap-2 overflow-x-auto border-b border-app-border [&>button]:shrink-0">
          <button
            type="button"
            onClick={() => setActiveTab('application')}
            className={`px-4 py-2 rounded-t-lg font-medium transition-colors ${activeTab === 'application' ? 'bg-app-border/50 text-app-text' : 'text-app-text-muted hover:text-app-text'}`}
          >
            Application
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('mcp-servers')}
            className={`px-4 py-2 rounded-t-lg font-medium transition-colors ${activeTab === 'mcp-servers' ? 'bg-app-border/50 text-app-text' : 'text-app-text-muted hover:text-app-text'}`}
          >
            MCP Servers
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('agent')}
            className={`px-4 py-2 rounded-t-lg font-medium transition-colors ${activeTab === 'agent' ? 'bg-app-border/50 text-app-text' : 'text-app-text-muted hover:text-app-text'}`}
          >
            Default Chat Runtime
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('agents-center')}
            className={`px-4 py-2 rounded-t-lg font-medium transition-colors ${activeTab === 'agents-center' ? 'bg-app-border/50 text-app-text' : 'text-app-text-muted hover:text-app-text'}`}
          >
            Agents Center
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('mcp-tools')}
            className={`px-4 py-2 rounded-t-lg font-medium transition-colors ${activeTab === 'mcp-tools' ? 'bg-app-border/50 text-app-text' : 'text-app-text-muted hover:text-app-text'}`}
          >
            MCP Tools
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('admin')}
            className={`px-4 py-2 rounded-t-lg font-medium transition-colors ${activeTab === 'admin' ? 'bg-app-border/50 text-app-text' : 'text-app-text-muted hover:text-app-text'}`}
          >
            LLMs
          </button>
        </div>

        {/* Application tab */}
        {activeTab === 'application' && (
          <div className="space-y-6">
            {appSettingsError && (
              <div className="p-4 bg-red-100 dark:bg-red-900 border border-red-400 dark:border-red-700 text-red-700 dark:text-red-300 rounded-lg">
                {appSettingsError}
              </div>
            )}
            {appSettingsSuccess && (
              <div className="p-4 bg-green-100 dark:bg-green-900 border border-green-400 dark:border-green-700 text-green-700 dark:text-green-300 rounded-lg">
                {appSettingsSuccess}
              </div>
            )}
            <div className="bg-white dark:bg-gray-800 rounded-lg shadow p-6">
              <div className="mb-5 flex flex-col gap-1 sm:flex-row sm:items-end sm:justify-between">
                <div>
                  <h2 className="text-xl font-semibold text-gray-900 dark:text-gray-100">Application settings</h2>
                  <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">Manage the chat experience and advanced runtime defaults.</p>
                </div>
                <span className="text-xs text-gray-500 dark:text-gray-400">{enabledAppFeatureCount} of 8 features enabled</span>
              </div>
              {appSettingsLoading ? (
                <p className="text-app-text-muted">Loading settings…</p>
              ) : (
                <form onSubmit={saveAppSettings} className="space-y-4">
                  {/* Read-only environment settings */}
                  <div className="overflow-hidden rounded-xl border border-gray-200 dark:border-gray-700">
                    <button
                      type="button"
                      onClick={() => setIsEnvironmentExpanded((expanded) => !expanded)}
                      aria-expanded={isEnvironmentExpanded}
                      aria-controls="application-environment-settings"
                      className="flex w-full items-center justify-between gap-4 px-4 py-3 text-left hover:bg-gray-50 dark:hover:bg-gray-700/40"
                    >
                      <div>
                        <h3 className="text-sm font-semibold text-gray-900 dark:text-gray-100">Environment</h3>
                        <p className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">5 read-only values from the server environment</p>
                      </div>
                      <svg className={`h-5 w-5 shrink-0 text-gray-400 transition-transform ${isEnvironmentExpanded ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                      </svg>
                    </button>
                    {isEnvironmentExpanded && (
                      <div id="application-environment-settings" className="grid gap-4 border-t border-gray-200 p-4 md:grid-cols-2 dark:border-gray-700">
                  <div>
                    <label htmlFor="database_url" className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      Database
                    </label>
                    <input
                      type="text"
                      id="database_url"
                      readOnly
                      value={envSettings.database_url}
                      className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-gray-100 dark:bg-gray-900 text-gray-600 dark:text-gray-400 cursor-not-allowed"
                    />
                    <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                      Set via DATABASE_URL in .env; restart required to change.
                    </p>
                  </div>
                  <div>
                    <label htmlFor="backend_url" className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      Backend URL
                    </label>
                    <input
                      type="text"
                      id="backend_url"
                      readOnly
                      value={envSettings.backend_url}
                      className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-gray-100 dark:bg-gray-900 text-gray-600 dark:text-gray-400 cursor-not-allowed"
                    />
                    <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                      Set via BACKEND_URL in .env; restart required to change.
                    </p>
                  </div>
                  <div>
                    <label htmlFor="cors_origins" className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      CORS allowed origins
                    </label>
                    <input
                      type="text"
                      id="cors_origins"
                      readOnly
                      value={envSettings.cors_origins}
                      className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-gray-100 dark:bg-gray-900 text-gray-600 dark:text-gray-400 cursor-not-allowed"
                    />
                    <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                      Set via CORS_ORIGINS in .env; restart required to change.
                    </p>
                  </div>
                  <div>
                    <label htmlFor="oci_config_file" className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      OCI config file
                    </label>
                    <input
                      type="text"
                      id="oci_config_file"
                      readOnly
                      value={envSettings.oci_config_file}
                      className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-gray-100 dark:bg-gray-900 text-gray-600 dark:text-gray-400 cursor-not-allowed"
                    />
                    <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                      Set via OCI_CONFIG_FILE in .env; restart required to change.
                    </p>
                  </div>
                  <div>
                    <label htmlFor="oci_profile" className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      OCI profile
                    </label>
                    <input
                      type="text"
                      id="oci_profile"
                      readOnly
                      value={envSettings.oci_profile}
                      className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-gray-100 dark:bg-gray-900 text-gray-600 dark:text-gray-400 cursor-not-allowed"
                    />
                    <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                      Set via OCI_PROFILE in .env; restart required to change.
                    </p>
                  </div>
                      </div>
                    )}
                  </div>

                  {/* Editable settings */}
                  <div className="pt-4 mt-6 border-t border-gray-200 dark:border-gray-700">
                    <h3 className="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-3">
                      Feature Toggles
                    </h3>
                    <div className="grid gap-3 md:grid-cols-2">
                      {[
                        {
                          key: 'answer_trace_enabled' as const,
                          label: 'Answer Explanation',
                          description: 'Show the expandable business-friendly explanation and follow-up questions beneath answers. Disable this to restore the previous chat experience.',
                        },
                        {
                          key: 'execution_details_enabled' as const,
                          label: 'Execution Details',
                          description: 'Show or hide the execution details popup for assistant responses.',
                        },
                        {
                          key: 'nl2sql_right_panel_enabled' as const,
                          label: 'NL2SQL Analysis Panel',
                          description: 'Show the detailed analysis panel on the right for NL2SQL answers. This is disabled by default.',
                        },
                        {
                          key: 'sql_sandbox_enabled' as const,
                          label: 'SQL Sandbox',
                          description: 'Allow or block Edit & Re-run for SQL queries.',
                        },
                        {
                          key: 'dashboards_enabled' as const,
                          label: 'Dashboards',
                          description: 'Show or hide dashboard entry points in the header and SQL actions.',
                        },
                        {
                          key: 'clipboard_image_paste_enabled' as const,
                          label: 'Clipboard Image Paste',
                          description: 'Allow or block pasting images from clipboard into chat.',
                        },
                        {
                          key: 'file_upload_enabled' as const,
                          label: 'File Upload',
                          description: 'Allow or block file uploads from the chat attachment button.',
                        },
                        {
                          key: 'web_search_enabled' as const,
                          label: 'Web Search',
                          description: 'Allow or block web search in chat.',
                        },
                      ].map((item) => (
                        <div
                          key={item.key}
                          className="flex min-h-24 items-center justify-between gap-4 rounded-xl border border-gray-200 px-4 py-3 transition-colors hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-700/30"
                        >
                          <div>
                            <div className="text-sm font-medium text-gray-900 dark:text-gray-100">{item.label}</div>
                            <div className="mt-1 text-xs text-gray-500 dark:text-gray-400">{item.description}</div>
                          </div>
                          <button
                            type="button"
                            role="switch"
                            aria-checked={appSettingsForm[item.key]}
                            aria-label={`${item.label} ${appSettingsForm[item.key] ? 'enabled' : 'disabled'}`}
                            onClick={() => handleToggleAppSetting(item.key, item.label)}
                            disabled={appSettingsSaving}
                            className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors ${
                              appSettingsForm[item.key] ? 'bg-blue-600' : 'bg-gray-300 dark:bg-gray-600'
                            }`}
                          >
                            <span
                              className={`inline-block h-5 w-5 transform rounded-full bg-white transition-transform ${
                                appSettingsForm[item.key] ? 'translate-x-6' : 'translate-x-1'
                              }`}
                            />
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="mt-6 overflow-hidden rounded-xl border border-gray-200 dark:border-gray-700">
                    <button
                      type="button"
                      onClick={() => setIsApplicationPromptExpanded((expanded) => !expanded)}
                      aria-expanded={isApplicationPromptExpanded}
                      aria-controls="application-system-prompt"
                      className="flex w-full items-center justify-between gap-4 px-4 py-3 text-left hover:bg-gray-50 dark:hover:bg-gray-700/40"
                    >
                      <div>
                        <h3 className="text-sm font-semibold text-gray-900 dark:text-gray-100">System Prompt</h3>
                        <p className={`mt-0.5 text-xs ${isApplicationPromptDirty ? 'text-amber-600 dark:text-amber-400' : 'text-gray-500 dark:text-gray-400'}`}>
                          {isApplicationPromptDirty ? 'Unsaved changes' : 'Advanced instructions and runtime placeholders'}
                        </p>
                      </div>
                      <svg className={`h-5 w-5 shrink-0 text-gray-400 transition-transform ${isApplicationPromptExpanded ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                      </svg>
                    </button>
                    {isApplicationPromptExpanded && (
                      <div id="application-system-prompt" className="border-t border-gray-200 p-4 dark:border-gray-700">
                        <p className="mb-3 text-sm text-gray-500 dark:text-gray-400">
                          The full system prompt sent to the LLM. Supports placeholders: <code className="text-xs bg-gray-100 dark:bg-gray-700 px-1 py-0.5 rounded">{'{{TODAY_DATE}}'}</code>, <code className="text-xs bg-gray-100 dark:bg-gray-700 px-1 py-0.5 rounded">{'{{CURRENT_YEAR}}'}</code>, <code className="text-xs bg-gray-100 dark:bg-gray-700 px-1 py-0.5 rounded">{'{{NL2SQL_INSTRUCTIONS}}'}</code>, <code className="text-xs bg-gray-100 dark:bg-gray-700 px-1 py-0.5 rounded">{'{{ADB_NL2SQL_INSTRUCTIONS}}'}</code>, <code className="text-xs bg-gray-100 dark:bg-gray-700 px-1 py-0.5 rounded">{'{{AGENTIC_TOOLS_INSTRUCTIONS}}'}</code>, <code className="text-xs bg-gray-100 dark:bg-gray-700 px-1 py-0.5 rounded">{'{{DEEPWIKI_INSTRUCTIONS}}'}</code>.
                        </p>
                        <textarea
                          id="system_prompt"
                          rows={12}
                          value={appSettingsForm.system_prompt}
                          onChange={(e) => {
                            setAppSettingsForm((form) => ({ ...form, system_prompt: e.target.value }));
                            setIsApplicationPromptDirty(true);
                          }}
                          className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 dark:bg-gray-900 dark:text-gray-100 font-mono text-sm"
                          placeholder="Enter system prompt..."
                        />
                        <button
                          type="submit"
                          disabled={appSettingsSaving || !isApplicationPromptDirty}
                          className="mt-3 px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 disabled:cursor-not-allowed text-white rounded-lg transition-colors"
                        >
                          {appSettingsSaving ? 'Saving…' : 'Save System Prompt'}
                        </button>
                      </div>
                    )}
                  </div>
                </form>
              )}
            </div>

            <div className="bg-white dark:bg-gray-800 rounded-lg shadow p-6">
              <h2 className="text-xl font-semibold mb-2 text-gray-900 dark:text-gray-100">
                Dashboard SQL Execution Tool
              </h2>
              <p className="text-sm text-app-text-muted mb-4">
                Pick which SQL tool dashboards should use when running saved visualization queries.
              </p>
              {dashboardSqlError && (
                <div className="mb-3 rounded-lg border border-red-400/50 bg-red-500/10 px-3 py-2 text-sm text-red-600 dark:text-red-300">
                  {dashboardSqlError}
                </div>
              )}
              {dashboardSqlSuccess && (
                <div className="mb-3 rounded-lg border border-green-400/50 bg-green-500/10 px-3 py-2 text-sm text-green-700 dark:text-green-300">
                  {dashboardSqlSuccess}
                </div>
              )}
              {dashboardSqlLoading ? (
                <p className="text-app-text-muted">Loading tools...</p>
              ) : (
                <div className="space-y-3">
                  <div>
                    <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      SQL tool
                    </label>
                    <select
                      value={selectedDashboardSqlTool}
                      onChange={(e) => setSelectedDashboardSqlTool(e.target.value)}
                      className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100"
                    >
                      <option value="">Auto-select first compatible SQL tool</option>
                      {dashboardSqlTools.map((tool) => (
                        <option key={tool.name} value={tool.name}>
                          {tool.name}
                        </option>
                      ))}
                    </select>
                    {selectedDashboardSqlTool && (
                      <p className="mt-1 text-xs text-app-text-muted">
                        {dashboardSqlTools.find((tool) => tool.name === selectedDashboardSqlTool)?.description || ''}
                      </p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={saveDashboardSqlTool}
                    disabled={dashboardSqlSaving}
                    className="px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 disabled:cursor-not-allowed text-white rounded-lg transition-colors"
                  >
                    {dashboardSqlSaving ? 'Saving...' : 'Save Dashboard SQL Tool'}
                  </button>
                </div>
              )}
            </div>


          </div>
        )}

        {/* MCP Tools (Admin) tab */}
        {activeTab === 'mcp-tools' && (
          <div className="space-y-6">
            <div className="bg-white dark:bg-gray-800 rounded-lg shadow p-6">
              <h2 className="text-xl font-semibold mb-4 text-gray-900 dark:text-gray-100">
                MCP Tool Tester
              </h2>
              <p className="text-sm text-app-text-muted mb-4">
                Select any MCP tool, optionally enter table names (comma-separated for <code>get_table_metadata</code>,
                first table for <code>get_sample_data</code>), or a SQL query for <code>execute_read_only_sql</code>, and
                execute it to see the result below.
              </p>

              {debugToolsLoading && (
                <p className="text-app-text-muted mb-2">Loading tools…</p>
              )}

              <div className="space-y-4">
                <div>
                  <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                    Tool
                  </label>
                  <select
                    value={selectedDebugTool}
                    onChange={(e) => {
                      const value = e.target.value;
                      setSelectedDebugTool(value);
                      const built = buildArgsFromToolInputs(value, tableNamesInput, sampleDataLimit);
                      setArgsJson(JSON.stringify(Object.keys(built).length ? built : {}, null, 2));
                    }}
                    className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100"
                  >
                    <option value="">Select a tool…</option>
                    {availableDebugTools.map((t) => (
                      <option key={t.name} value={t.name}>
                        {t.name} — {t.description?.slice(0, 80) || ''}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                    {selectedDebugTool?.toLowerCase().includes('execute_read_only_sql')
                      ? 'SQL query'
                      : 'Table names (comma-separated)'}
                  </label>
                  <input
                    type="text"
                    value={tableNamesInput}
                    onChange={(e) => handleTableNamesChange(e.target.value)}
                    placeholder={
                      selectedDebugTool?.toLowerCase().includes('execute_read_only_sql')
                        ? 'SELECT * FROM my_table'
                        : 'EMP, DEPT, ORDERS'
                    }
                    className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 dark:bg-gray-900 dark:text-gray-100"
                  />
                  <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                    {selectedDebugTool?.toLowerCase().includes('execute_read_only_sql') ? (
                      <>
                        Used for <code>execute_read_only_sql</code>. Enter a read-only SELECT or WITH query.
                      </>
                    ) : (
                      <>
                        Used for <code>get_table_metadata</code> (comma-separated list) and{' '}
                        <code>get_sample_data</code> (first table used; limit has its own field below).
                      </>
                    )}
                  </p>
                </div>

                {selectedDebugTool?.toLowerCase().includes('get_sample_data') && (
                  <div>
                    <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                      Limit (1–100)
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={100}
                      value={sampleDataLimit}
                      onChange={(e) => {
                        const num = Math.max(1, Math.min(100, parseInt(e.target.value, 10) || 3));
                        setSampleDataLimit(num);
                        const built = buildArgsFromToolInputs(
                          selectedDebugTool,
                          tableNamesInput,
                          num
                        );
                        setArgsJson(JSON.stringify(Object.keys(built).length ? built : {}, null, 2));
                      }}
                      className="w-full max-w-[8rem] px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 dark:bg-gray-900 dark:text-gray-100"
                    />
                  </div>
                )}

                <div>
                  <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                    Raw JSON args (advanced)
                  </label>
                  <textarea
                    value={argsJson}
                    onChange={(e) => setArgsJson(e.target.value)}
                    rows={4}
                    className="w-full px-3 py-2 border border-gray-300 dark:border-gray-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 dark:bg-gray-900 dark:text-gray-100 font-mono text-sm"
                    placeholder='{}'
                  />
                  <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                    Exact JSON passed as <code>test_args</code> to <code>/api/debug/tools</code>. It will be parsed and sent
                    to the tool.
                  </p>
                </div>

                {executeError && (
                  <div className="p-3 bg-red-100 dark:bg-red-900 border border-red-400 dark:border-red-700 text-red-700 dark:text-red-300 rounded-lg text-sm">
                    {executeError}
                  </div>
                )}

                <button
                  type="button"
                  onClick={handleExecuteTool}
                  disabled={executeLoading || !selectedDebugTool}
                  className="px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 disabled:cursor-not-allowed text-white rounded-lg transition-colors"
                >
                  {executeLoading ? 'Running tool…' : 'Run tool'}
                </button>
              </div>
            </div>

            {executeResult && (
              <div className="bg-white dark:bg-gray-800 rounded-lg shadow p-6">
                <h2 className="text-xl font-semibold mb-4 text-gray-900 dark:text-gray-100">
                  Tool output
                </h2>
                <div className="prose dark:prose-invert max-w-none text-sm">
                  <ReactMarkdown>{executeResult}</ReactMarkdown>
                </div>
              </div>
            )}
          </div>
        )}

        {/* Admin tab (model configs) */}
        {activeTab === 'admin' && (
          <div className="space-y-6">
            {adminError && (
              <div className="p-4 bg-red-100 dark:bg-red-900 border border-red-400 dark:border-red-700 text-red-700 dark:text-red-300 rounded-lg">
                {adminError}
              </div>
            )}
            {adminSuccess && (
              <div className="p-4 bg-green-100 dark:bg-green-900 border border-green-400 dark:border-green-700 text-green-700 dark:text-green-300 rounded-lg">
                {adminSuccess}
              </div>
            )}
            <div className="bg-white dark:bg-gray-800 rounded-lg shadow overflow-hidden">
              <div className="flex flex-col gap-4 border-b border-gray-200 p-4 sm:flex-row sm:items-center sm:justify-between dark:border-gray-700">
                <div>
                  <h2 className="text-xl font-semibold text-gray-900 dark:text-gray-100">LLM Models</h2>
                  <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
                    {modelConfigRows.length} configured · {modelStats.enabled} enabled · {modelStats.multimodal} multimodal · {modelStats.web} with web search
                  </p>
                  {adminDirty && <p className="mt-1 text-xs font-medium text-amber-600 dark:text-amber-400">Unsaved changes</p>}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={addAdminRow}
                    className="px-4 py-2 bg-gray-200 dark:bg-gray-600 hover:bg-gray-300 dark:hover:bg-gray-500 text-gray-900 dark:text-gray-100 rounded-lg transition-colors"
                  >
                    Add Model
                  </button>
                  <button
                    type="button"
                    onClick={saveAdminModels}
                    disabled={adminSaving || !adminDirty}
                    className="px-4 py-2 bg-app-accent hover:opacity-90 disabled:opacity-50 text-white rounded-lg transition-colors"
                  >
                    {adminSaving ? 'Saving…' : 'Save Changes'}
                  </button>
                </div>
              </div>
              {!adminLoading && modelConfigRows.length > 0 && (
                <div className="grid gap-3 border-b border-gray-200 p-4 sm:grid-cols-2 lg:grid-cols-[minmax(16rem,1fr)_auto_auto] dark:border-gray-700">
                  <label className="relative block">
                    <span className="sr-only">Search LLM models</span>
                    <svg className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="m21 21-4.35-4.35m2.1-5.4a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z" />
                    </svg>
                    <input
                      type="search"
                      value={modelSearch}
                      onChange={(event) => {
                        setModelSearch(event.target.value);
                        setModelPage(1);
                      }}
                      placeholder="Search model identifiers"
                      className="w-full rounded-lg border border-gray-300 bg-white py-2 pl-9 pr-3 text-sm text-gray-900 outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                    />
                  </label>
                  <label>
                    <span className="sr-only">Filter models by status</span>
                    <select
                      value={modelStatusFilter}
                      onChange={(event) => {
                        setModelStatusFilter(event.target.value as typeof modelStatusFilter);
                        setModelPage(1);
                      }}
                      className="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                    >
                      <option value="all">All statuses</option>
                      <option value="enabled">Enabled</option>
                      <option value="disabled">Disabled</option>
                    </select>
                  </label>
                  <label>
                    <span className="sr-only">Filter models by capability</span>
                    <select
                      value={modelCapabilityFilter}
                      onChange={(event) => {
                        setModelCapabilityFilter(event.target.value as typeof modelCapabilityFilter);
                        setModelPage(1);
                      }}
                      className="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                    >
                      <option value="all">All capabilities</option>
                      <option value="text">Text input</option>
                      <option value="image">Image input</option>
                      <option value="pdf">PDF input</option>
                      <option value="web">Web search</option>
                    </select>
                  </label>
                </div>
              )}
              {adminLoading ? (
                <div className="p-8 text-center text-app-text-muted">Loading…</div>
              ) : (
                <>
                <div className="overflow-x-auto">
                  <table className="min-w-[780px] w-full divide-y divide-gray-200 dark:divide-gray-700">
                    <thead className="bg-gray-50 dark:bg-gray-900">
                      <tr>
                        <th scope="col" className="px-4 py-3 text-left text-xs font-medium text-gray-600 dark:text-gray-400 uppercase tracking-wider">
                          Model identifier
                        </th>
                        <th scope="col" className="px-4 py-3 text-center text-xs font-medium text-gray-600 dark:text-gray-400 uppercase tracking-wider">
                          Enabled
                        </th>
                        <th scope="col" className="px-4 py-3 text-center text-xs font-medium text-gray-600 dark:text-gray-400 uppercase tracking-wider">
                          Text Input
                        </th>
                        <th scope="col" className="px-4 py-3 text-center text-xs font-medium text-gray-600 dark:text-gray-400 uppercase tracking-wider">
                          Image Input
                        </th>
                        <th scope="col" className="px-4 py-3 text-center text-xs font-medium text-gray-600 dark:text-gray-400 uppercase tracking-wider">
                          PDF Input
                        </th>
                        <th scope="col" className="px-4 py-3 text-center text-xs font-medium text-gray-600 dark:text-gray-400 uppercase tracking-wider">
                          Web Search
                        </th>
                        <th scope="col" className="px-4 py-3 w-20" />
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                      {modelConfigRows.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="px-4 py-8 text-center text-app-text-muted">
                            No models configured. Click &quot;Add Model&quot; to get started.
                          </td>
                        </tr>
                      ) : filteredModelRows.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="px-4 py-8 text-center">
                            <p className="font-medium text-gray-900 dark:text-gray-100">No models match these filters</p>
                            <p className="mt-1 text-sm text-app-text-muted">Try a different search or reset the filters.</p>
                            <button
                              type="button"
                              onClick={() => {
                                setModelSearch('');
                                setModelStatusFilter('all');
                                setModelCapabilityFilter('all');
                                setModelPage(1);
                              }}
                              className="mt-3 rounded-lg border border-gray-300 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
                            >
                              Clear filters
                            </button>
                          </td>
                        </tr>
                      ) : (
                        visibleModelRows.map(({ row, index }) => (
                          <tr key={row.id ?? `new-${index}`} className="bg-white hover:bg-gray-50 dark:bg-gray-800 dark:hover:bg-gray-700/50">
                            <td className="px-4 py-2">
                              <input
                                type="text"
                                value={row.model_id}
                                onChange={(e) => updateAdminRow(index, 'model_id', e.target.value)}
                                placeholder="e.g. cohere.command-r"
                                className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-app-accent focus:border-transparent"
                              />
                            </td>
                            <td className="px-4 py-2 text-center">
                              <input
                                type="checkbox"
                                checked={row.enabled}
                                aria-label={`${row.enabled ? 'Disable' : 'Enable'} ${row.model_id || 'new model'}`}
                                onChange={(e) => updateAdminRow(index, 'enabled', e.target.checked)}
                                className="rounded border-gray-300 dark:border-gray-600 text-app-accent focus:ring-app-accent"
                              />
                            </td>
                            <td className="px-4 py-2 text-center">
                              <input
                                type="checkbox"
                                checked={row.text_input}
                                aria-label={`Text input for ${row.model_id || 'new model'}`}
                                onChange={(e) => updateAdminRow(index, 'text_input', e.target.checked)}
                                className="rounded border-gray-300 dark:border-gray-600 text-app-accent focus:ring-app-accent"
                              />
                            </td>
                            <td className="px-4 py-2 text-center">
                              <input
                                type="checkbox"
                                checked={row.image_input}
                                aria-label={`Image input for ${row.model_id || 'new model'}`}
                                onChange={(e) => updateAdminRow(index, 'image_input', e.target.checked)}
                                className="rounded border-gray-300 dark:border-gray-600 text-app-accent focus:ring-app-accent"
                              />
                            </td>
                            <td className="px-4 py-2 text-center">
                              <input
                                type="checkbox"
                                checked={row.pdf_input}
                                aria-label={`PDF input for ${row.model_id || 'new model'}`}
                                onChange={(e) => updateAdminRow(index, 'pdf_input', e.target.checked)}
                                className="rounded border-gray-300 dark:border-gray-600 text-app-accent focus:ring-app-accent"
                              />
                            </td>
                            <td className="px-4 py-2 text-center">
                              <input
                                type="checkbox"
                                checked={row.web_search}
                                aria-label={`Web search for ${row.model_id || 'new model'}`}
                                onChange={(e) => updateAdminRow(index, 'web_search', e.target.checked)}
                                className="rounded border-gray-300 dark:border-gray-600 text-app-accent focus:ring-app-accent"
                              />
                            </td>
                            <td className="px-4 py-2">
                              <button
                                type="button"
                                onClick={() => removeAdminRow(index)}
                                className="text-red-600 dark:text-red-400 hover:underline text-sm"
                                aria-label={`Remove ${row.model_id || 'new model'}`}
                              >
                                Remove
                              </button>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
                  {filteredModelRows.length > 0 && (
                    <div className="flex flex-col gap-3 border-t border-gray-200 px-4 py-3 sm:flex-row sm:items-center sm:justify-between dark:border-gray-700">
                      <span className="text-sm text-app-text-muted" aria-live="polite">
                        Showing {(currentModelPage - 1) * MODELS_PER_PAGE + 1}–{Math.min(currentModelPage * MODELS_PER_PAGE, filteredModelRows.length)} of {filteredModelRows.length}
                      </span>
                      {modelPageCount > 1 && (
                        <nav className="flex items-center gap-3" aria-label="LLM model pages">
                          <button
                            type="button"
                            onClick={() => setModelPage((page) => Math.max(1, page - 1))}
                            disabled={currentModelPage === 1}
                            className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
                          >
                            Previous
                          </button>
                          <span className="text-sm text-app-text-muted">Page {currentModelPage} of {modelPageCount}</span>
                          <button
                            type="button"
                            onClick={() => setModelPage((page) => Math.min(modelPageCount, page + 1))}
                            disabled={currentModelPage === modelPageCount}
                            className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
                          >
                            Next
                          </button>
                        </nav>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>

          </div>
        )}

        {/* MCP Servers tab */}
        {activeTab === 'mcp-servers' && (
          <div className="space-y-6">
            <div className="rounded-lg border border-app-border bg-app-surface p-4 shadow-sm">
              <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h2 className="text-xl font-semibold text-app-text">MCP Servers</h2>
                  <p className="mt-1 text-sm text-app-text-muted">
                    {servers.length} configured · {serverStats.active} active · {serverStats.included} included · {serverStats.tools} tools
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => isAddFormExpanded ? handleCancelEdit() : setIsAddFormExpanded(true)}
                    className="rounded-lg border border-app-border px-4 py-2 text-sm font-medium text-app-text transition-colors hover:bg-app-bg"
                  >
                    {isAddFormExpanded ? 'Close form' : 'Add Server'}
                  </button>
                  <button
                    type="button"
                    onClick={handleRefreshTools}
                    disabled={refreshing}
                    className="rounded-lg bg-app-accent px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {refreshing ? 'Refreshing…' : 'Refresh Tools'}
                  </button>
                </div>
              </div>
            </div>
            {success && (
              <div className="px-4 py-2 bg-green-100 dark:bg-green-900/50 border border-green-400 dark:border-green-700 text-green-700 dark:text-green-300 rounded-lg text-sm">
                {success}
              </div>
            )}
            {error && (
              <div className="px-4 py-2 bg-red-100 dark:bg-red-900/50 border border-red-400 dark:border-red-700 text-red-700 dark:text-red-300 rounded-lg text-sm">
                {error}
              </div>
            )}

            {/* Add/Edit Server Form */}
            {isAddFormExpanded && (
              <div className="rounded-lg border border-app-border bg-app-surface p-6 shadow-sm">
                <h2 className="text-xl font-semibold mb-4 text-app-text">
                  {editingId ? 'Edit Server' : 'Add New Server'}
                </h2>
                <form onSubmit={handleSubmit} className="space-y-4">
                  <div>
                    <label
                      htmlFor="name"
                      className="block text-sm font-medium text-app-text mb-1"
                    >
                      Name
                    </label>
                    <input
                      type="text"
                      id="name"
                      required
                      value={formData.name}
                      onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                      className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text"
                      placeholder="Server name"
                    />
                  </div>

                  {/* Transport Type Selector - compact segmented control */}
                  <div>
                    <label className="block text-sm font-medium text-app-text mb-2">
                      Transport Type
                    </label>
                    <div
                      role="tablist"
                      className="inline-flex rounded-lg border border-app-border bg-app-bg p-0.5"
                      aria-label="Transport type"
                    >
                      {(['sse', 'streamable_http', 'stdio'] as const).map((t) => (
                        <button
                          key={t}
                          type="button"
                          role="tab"
                          aria-selected={formData.transport_type === t}
                          onClick={() => setFormData({ ...formData, transport_type: t })}
                          className={`px-4 py-2 text-sm font-medium rounded-md transition-colors focus:outline-none focus:ring-2 focus:ring-app-accent focus:ring-offset-2 focus:ring-offset-app-bg ${formData.transport_type === t
                            ? 'bg-app-accent text-white'
                            : 'text-app-text-muted hover:text-app-text'
                            }`}
                        >
                          {t === 'sse' ? 'SSE' : t === 'streamable_http' ? 'Streamable HTTP' : 'Stdio'}
                        </button>
                      ))}
                    </div>
                    <p className="mt-1 text-xs text-app-text-muted">
                      Use Streamable HTTP for endpoints like <code className="bg-app-border px-1 rounded">https://mcp.deepwiki.com/mcp</code>.
                    </p>
                  </div>

                  <div>
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={formData.exclude_optional_params}
                        onChange={(e) => setFormData({ ...formData, exclude_optional_params: e.target.checked })}
                        className="rounded border-app-border text-app-accent focus:ring-app-accent"
                      />
                      <span className="text-sm text-app-text">
                        Exclude optional parameters from LLM payload
                      </span>
                    </label>
                    <p className="mt-1 text-xs text-app-text-muted">
                      When enabled, only required tool parameters are sent to the LLM for this server.
                    </p>
                  </div>

                  <div>
                    <label
                      htmlFor="system_instruction"
                      className="block text-sm font-medium text-app-text mb-1"
                    >
                      System instruction
                    </label>
                    <textarea
                      id="system_instruction"
                      value={formData.system_instruction}
                      onChange={(e) => setFormData({ ...formData, system_instruction: e.target.value })}
                      className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text"
                      placeholder="Optional instructions to include when building the agent system prompt."
                      rows={4}
                    />
                    <p className="mt-1 text-xs text-app-text-muted">
                      Optional. Used later to build the overall system prompt for the agent.
                    </p>
                  </div>

                  {/* SSE / Streamable HTTP Fields (both use URL + optional API key) */}
                  {(formData.transport_type === 'sse' || formData.transport_type === 'streamable_http') && (
                    <>
                      <div>
                        <label
                          htmlFor="url"
                          className="block text-sm font-medium text-app-text mb-1"
                        >
                          URL <span className="text-red-500">*</span>
                        </label>
                        <input
                          type="url"
                          id="url"
                          required
                          value={formData.url}
                          onChange={(e) => setFormData({ ...formData, url: e.target.value })}
                          className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text"
                          placeholder="https://example.com/mcp"
                        />
                      </div>
                      <div className="border-t border-app-border pt-4 mt-2 space-y-3">
                        <div>
                          <label htmlFor="auth_type" className="block text-sm font-medium text-app-text mb-1">
                            Authentication
                          </label>
                          <select
                            id="auth_type"
                            value={formData.auth_type}
                            onChange={(e) => setFormData({
                              ...formData,
                              auth_type: e.target.value as 'none' | 'bearer' | 'oauth_client_credentials' | 'password_grant',
                            })}
                            className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text"
                          >
                            <option value="none">None</option>
                            <option value="bearer">Bearer token / API key</option>
                            <option value="oauth_client_credentials">OAuth 2.0 client credentials</option>
                            <option value="password_grant">Token URL with username/password</option>
                          </select>
                        </div>

                        {formData.auth_type === 'bearer' && (
                          <div>
                            <label htmlFor="api_key" className="block text-xs font-medium text-app-text-muted mb-1">
                              Bearer Token / API Key
                            </label>
                            <input
                              type="password"
                              id="api_key"
                              value={formData.api_key}
                              onChange={(e) => setFormData({ ...formData, api_key: e.target.value })}
                              className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                              placeholder={editingId ? 'Leave blank to clear' : 'Bearer token or API key'}
                            />
                          </div>
                        )}

                        {formData.auth_type === 'oauth_client_credentials' && (
                          <div className="space-y-3">
                            <div>
                              <label htmlFor="oauth2_access_token_url" className="block text-xs font-medium text-app-text-muted mb-1">
                                Access Token URL
                              </label>
                              <input
                                type="url"
                                id="oauth2_access_token_url"
                                value={formData.oauth2_access_token_url}
                                onChange={(e) => setFormData({ ...formData, oauth2_access_token_url: e.target.value })}
                                className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                placeholder="https://idcs.example.com/oauth2/v1/token"
                              />
                            </div>
                            <div>
                              <label htmlFor="oauth2_client_id" className="block text-xs font-medium text-app-text-muted mb-1">
                                Client ID
                              </label>
                              <input
                                type="text"
                                id="oauth2_client_id"
                                value={formData.oauth2_client_id}
                                onChange={(e) => setFormData({ ...formData, oauth2_client_id: e.target.value })}
                                className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                placeholder="OAuth client ID"
                              />
                            </div>
                            <div>
                              <label htmlFor="oauth2_client_secret" className="block text-xs font-medium text-app-text-muted mb-1">
                                Client Secret
                              </label>
                              <input
                                type="password"
                                id="oauth2_client_secret"
                                value={formData.oauth2_client_secret}
                                onChange={(e) => setFormData({ ...formData, oauth2_client_secret: e.target.value })}
                                className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                placeholder={editingId ? 'Leave blank to keep current' : 'OAuth client secret'}
                              />
                            </div>
                            <div>
                              <label htmlFor="oauth2_scope" className="block text-xs font-medium text-app-text-muted mb-1">
                                Scope (Optional)
                              </label>
                              <input
                                type="text"
                                id="oauth2_scope"
                                value={formData.oauth2_scope}
                                onChange={(e) => setFormData({ ...formData, oauth2_scope: e.target.value })}
                                className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                placeholder="Optional scope"
                              />
                            </div>
                          </div>
                        )}

                        {formData.auth_type === 'password_grant' && (
                          <div className="space-y-3">
                            <div>
                              <label htmlFor="token_url" className="block text-xs font-medium text-app-text-muted mb-1">
                                Token URL
                              </label>
                              <input
                                type="url"
                                id="token_url"
                                value={formData.token_url}
                                onChange={(e) => setFormData({ ...formData, token_url: e.target.value })}
                                className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                placeholder="https://example.com/token"
                              />
                            </div>
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                              <div>
                                <label htmlFor="token_username" className="block text-xs font-medium text-app-text-muted mb-1">
                                  Username
                                </label>
                                <input
                                  type="text"
                                  id="token_username"
                                  value={formData.token_username}
                                  onChange={(e) => setFormData({ ...formData, token_username: e.target.value })}
                                  className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                  placeholder="Username"
                                />
                              </div>
                              <div>
                                <label htmlFor="token_password" className="block text-xs font-medium text-app-text-muted mb-1">
                                  Password
                                </label>
                                <input
                                  type="password"
                                  id="token_password"
                                  value={formData.token_password}
                                  onChange={(e) => setFormData({ ...formData, token_password: e.target.value })}
                                  className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                  placeholder={editingId ? 'Leave blank to keep current' : 'Password'}
                                />
                              </div>
                            </div>
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                              <div>
                                <label htmlFor="token_grant_type" className="block text-xs font-medium text-app-text-muted mb-1">
                                  Grant Type
                                </label>
                                <input
                                  type="text"
                                  id="token_grant_type"
                                  value={formData.token_grant_type}
                                  onChange={(e) => setFormData({ ...formData, token_grant_type: e.target.value })}
                                  className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                  placeholder="password"
                                />
                              </div>
                              <div>
                                <label htmlFor="token_request_format" className="block text-xs font-medium text-app-text-muted mb-1">
                                  Request Format
                                </label>
                                <select
                                  id="token_request_format"
                                  value={formData.token_request_format}
                                  onChange={(e) => setFormData({ ...formData, token_request_format: e.target.value as 'json' | 'form' })}
                                  className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text text-sm"
                                >
                                  <option value="json">JSON body</option>
                                  <option value="form">Form encoded</option>
                                </select>
                              </div>
                            </div>
                          </div>
                        )}
                      </div>
                    </>
                  )}

                  {/* Stdio Fields */}
                  {formData.transport_type === 'stdio' && (
                    <>
                      <div>
                        <label
                          htmlFor="command"
                          className="block text-sm font-medium text-app-text mb-1"
                        >
                          Command <span className="text-red-500">*</span>
                        </label>
                        <input
                          type="text"
                          id="command"
                          required
                          value={formData.command}
                          onChange={(e) => setFormData({ ...formData, command: e.target.value })}
                          className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text"
                          placeholder="python, node, uvx, etc."
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="args"
                          className="block text-sm font-medium text-app-text mb-1"
                        >
                          Arguments (JSON Array, Optional)
                        </label>
                        <textarea
                          id="args"
                          value={formData.args}
                          onChange={(e) => setFormData({ ...formData, args: e.target.value })}
                          className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text font-mono text-sm"
                          placeholder='["-m", "mcp_server_module"]'
                          rows={2}
                        />
                        <p className="mt-1 text-xs text-app-text-muted">
                          JSON array of command arguments
                        </p>
                      </div>
                      <div>
                        <label
                          htmlFor="env"
                          className="block text-sm font-medium text-app-text mb-1"
                        >
                          Environment Variables (JSON Object, Optional)
                        </label>
                        <textarea
                          id="env"
                          value={formData.env}
                          onChange={(e) => setFormData({ ...formData, env: e.target.value })}
                          className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text font-mono text-sm"
                          placeholder='{"API_KEY": "value", "DEBUG": "true"}'
                          rows={3}
                        />
                        <p className="mt-1 text-xs text-app-text-muted">
                          JSON object of environment variables
                        </p>
                      </div>
                      <div>
                        <label
                          htmlFor="cwd"
                          className="block text-sm font-medium text-app-text mb-1"
                        >
                          Working Directory (Optional)
                        </label>
                        <input
                          type="text"
                          id="cwd"
                          value={formData.cwd}
                          onChange={(e) => setFormData({ ...formData, cwd: e.target.value })}
                          className="w-full px-3 py-2 border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text"
                          placeholder="/path/to/working/directory"
                        />
                      </div>
                    </>
                  )}
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={submitting}
                      className="flex-1 px-4 py-2 bg-app-accent hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed text-white rounded-lg transition-colors"
                    >
                      {submitting
                        ? (editingId ? 'Updating...' : 'Adding...')
                        : (editingId ? 'Update Server' : 'Add Server')}
                    </button>
                    {(editingId || isAddFormExpanded) && (
                      <button
                        type="button"
                        onClick={handleCancelEdit}
                        disabled={submitting}
                        className="px-4 py-2 bg-app-border hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed text-app-text rounded-lg transition-colors"
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </form>
              </div>
            )}

            {/* Servers Table */}
            <div className="rounded-lg border border-app-border bg-app-surface p-6 shadow-sm">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
                <div>
                  <h2 className="text-xl font-semibold text-app-text">Configured Servers</h2>
                  <p className="mt-1 text-sm text-app-text-muted">Find a server, change its LLM visibility, or inspect its tools.</p>
                </div>
                {!loading && servers.length > 0 && (
                  <span className="text-xs text-app-text-muted" aria-live="polite">
                    {filteredServers.length === 0
                      ? 'No matching servers'
                      : `Showing ${(currentServerPage - 1) * MCP_SERVERS_PER_PAGE + 1}–${Math.min(currentServerPage * MCP_SERVERS_PER_PAGE, filteredServers.length)} of ${filteredServers.length}`}
                  </span>
                )}
              </div>
              {!loading && servers.length > 0 && (
                <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(16rem,1fr)_auto_auto]">
                  <label className="relative block">
                    <span className="sr-only">Search MCP servers</span>
                    <svg className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-app-text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="m21 21-4.35-4.35m2.1-5.4a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z" />
                    </svg>
                    <input
                      type="search"
                      value={serverSearch}
                      onChange={(event) => {
                        setServerSearch(event.target.value);
                        setServerPage(1);
                      }}
                      placeholder="Search servers, endpoints, or tools"
                      className="w-full rounded-lg border border-app-border bg-app-bg py-2 pl-9 pr-3 text-sm text-app-text outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20"
                    />
                  </label>
                  <label>
                    <span className="sr-only">Filter MCP servers by status</span>
                    <select
                      value={serverStatusFilter}
                      onChange={(event) => {
                        setServerStatusFilter(event.target.value as typeof serverStatusFilter);
                        setServerPage(1);
                      }}
                      className="w-full rounded-lg border border-app-border bg-app-bg px-3 py-2 text-sm text-app-text outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20"
                    >
                      <option value="all">All statuses</option>
                      <option value="active">Active</option>
                      <option value="inactive">Inactive</option>
                      <option value="included">Included in LLM</option>
                      <option value="excluded">Excluded from LLM</option>
                      <option value="no-tools">No tools</option>
                    </select>
                  </label>
                  <label>
                    <span className="sr-only">Filter MCP servers by transport</span>
                    <select
                      value={serverTransportFilter}
                      onChange={(event) => {
                        setServerTransportFilter(event.target.value as typeof serverTransportFilter);
                        setServerPage(1);
                      }}
                      className="w-full rounded-lg border border-app-border bg-app-bg px-3 py-2 text-sm text-app-text outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20"
                    >
                      <option value="all">All transports</option>
                      <option value="sse">SSE</option>
                      <option value="streamable_http">Streamable HTTP</option>
                      <option value="stdio">Stdio</option>
                    </select>
                  </label>
                </div>
              )}
              {loading ? (
                <div className="text-center py-8 text-app-text-muted">
                  Loading servers...
                </div>
              ) : servers.length === 0 ? (
                <div className="text-center py-8 text-app-text-muted">
                  No servers configured yet
                </div>
              ) : filteredServers.length === 0 ? (
                <div className="mt-4 rounded-lg border border-dashed border-app-border bg-app-bg p-8 text-center">
                  <p className="font-medium text-app-text">No servers match these filters</p>
                  <p className="mt-1 text-sm text-app-text-muted">Try a different search or reset the filters.</p>
                  <button
                    type="button"
                    onClick={() => {
                      setServerSearch('');
                      setServerStatusFilter('all');
                      setServerTransportFilter('all');
                      setServerPage(1);
                    }}
                    className="mt-4 rounded-lg border border-app-border px-3 py-2 text-sm font-medium text-app-text hover:bg-app-surface"
                  >
                    Clear filters
                  </button>
                </div>
              ) : (
                <>
                <div className="mt-4 space-y-3">
                  {visibleServers.map((server) => {
                    const tools = serverTools[server.name] || [];
                    const isExpanded = expandedServers.has(server.id);
                    const serverInclude = server.include_in_llm ?? true;
                    const toolQuery = (serverToolSearches[server.id] || '').trim().toLocaleLowerCase();
                    const visibleTools = toolQuery
                      ? tools.filter((tool) => `${tool.name} ${tool.description || ''}`.toLocaleLowerCase().includes(toolQuery))
                      : tools;

                    return (
                      <div
                        key={server.id}
                        className={`overflow-hidden rounded-lg border bg-app-bg ${server.is_active ? 'border-app-border' : 'border-dashed border-app-border'}`}
                      >
                        {/* Server Header - clearer hierarchy, responsive layout */}
                        <div className="p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                          <div className="flex-1 min-w-0">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="text-sm font-medium text-app-text">
                                {server.name}
                              </span>
                              <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${server.transport_type === 'sse'
                                ? 'bg-blue-100 text-blue-800 dark:bg-blue-900/50 dark:text-blue-300'
                                : server.transport_type === 'streamable_http'
                                  ? 'bg-cyan-100 text-cyan-800 dark:bg-cyan-900/50 dark:text-cyan-300'
                                  : 'bg-purple-100 text-purple-800 dark:bg-purple-900/50 dark:text-purple-300'
                                }`}>
                                {server.transport_type === 'sse' ? 'SSE' : server.transport_type === 'streamable_http' ? 'Streamable HTTP' : 'Stdio'}
                              </span>
                              <span
                                className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${server.is_active
                                  ? 'bg-green-100 text-green-800 dark:bg-green-900/50 dark:text-green-300'
                                  : 'bg-app-border text-app-text-muted'
                                  }`}
                              >
                                {server.is_active ? 'Active' : 'Inactive'}
                              </span>
                              <span className="inline-flex items-center rounded-full bg-app-border px-2 py-0.5 text-xs font-medium text-app-text-muted">
                                {tools.length} tool{tools.length === 1 ? '' : 's'}
                              </span>
                            </div>
                            <p className="mt-1 text-xs text-app-text-muted truncate">
                              {(server.transport_type === 'sse' || server.transport_type === 'streamable_http')
                                ? server.url || 'N/A'
                                : server.command || 'N/A'}
                            </p>
                          </div>
                          <div className="flex items-center gap-3 flex-wrap">
                            <div className="flex items-center gap-3" title="Server-level controls">
                              <label className="flex items-center gap-1.5 cursor-pointer" title="When disabled, no tools from this server are sent to the LLM">
                                <input
                                  type="checkbox"
                                  checked={serverInclude}
                                  onChange={(e) => handleIncludeInLlmChange(server, e.target.checked)}
                                  className="rounded border-app-border text-app-accent focus:ring-app-accent"
                                />
                                <span className="text-xs text-app-text-muted">Include in LLM</span>
                              </label>
                              <label className="flex items-center gap-1.5 cursor-pointer" title="Only required parameters are sent to the LLM for this server">
                                <input
                                  type="checkbox"
                                  checked={server.exclude_optional_params ?? false}
                                  onChange={(e) => handleExcludeOptionalParamsChange(server, e.target.checked)}
                                  className="rounded border-app-border text-app-accent focus:ring-app-accent"
                                />
                                <span className="text-xs text-app-text-muted">Exclude optional</span>
                              </label>
                            </div>
                            <div className="flex gap-2 border-l border-app-border pl-3">
                              <button
                                onClick={() => handleEdit(server)}
                                className="px-3 py-1.5 text-xs bg-app-accent hover:opacity-90 text-white rounded transition-colors"
                              >
                                Edit
                              </button>
                              <button
                                onClick={() => handleDelete(server.id)}
                                className="px-3 py-1.5 text-xs bg-red-600 hover:bg-red-700 text-white rounded transition-colors"
                              >
                                Delete
                              </button>
                            </div>
                          </div>
                        </div>

                        {/* Tools Section */}
                        {tools.length > 0 && (
                          <div className="border-t border-app-border">
                            <button
                              onClick={() => toggleServerExpanded(server.id)}
                              type="button"
                              aria-expanded={isExpanded}
                              className="w-full p-3 flex items-center justify-between hover:bg-app-surface transition-colors"
                            >
                              <span className="text-sm font-medium text-app-text">
                                Tools ({tools.length})
                              </span>
                              <svg
                                className={`w-5 h-5 text-app-text-muted transition-transform ${isExpanded ? 'transform rotate-180' : ''
                                  }`}
                                fill="none"
                                stroke="currentColor"
                                viewBox="0 0 24 24"
                              >
                                <path
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                  strokeWidth={2}
                                  d="M19 9l-7 7-7-7"
                                />
                              </svg>
                            </button>

                            {isExpanded && (
                              <div className={`p-4 bg-app-surface space-y-3 ${!serverInclude ? 'opacity-60' : ''}`}>
                                {tools.length > 6 && (
                                  <label className="relative block">
                                    <span className="sr-only">Search tools in {server.name}</span>
                                    <svg className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-app-text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="m21 21-4.35-4.35m2.1-5.4a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z" />
                                    </svg>
                                    <input
                                      type="search"
                                      value={serverToolSearches[server.id] || ''}
                                      onChange={(event) => setServerToolSearches((searches) => ({ ...searches, [server.id]: event.target.value }))}
                                      placeholder={`Search ${tools.length} tools`}
                                      className="w-full rounded-lg border border-app-border bg-app-bg py-2 pl-9 pr-3 text-sm text-app-text outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20"
                                    />
                                  </label>
                                )}
                                {visibleTools.length === 0 && (
                                  <div className="rounded-lg border border-dashed border-app-border bg-app-bg p-4 text-center text-sm text-app-text-muted">
                                    No tools match this search.
                                  </div>
                                )}
                                {visibleTools.map((tool, idx) => {
                                  const fullName = tool.full_name ?? '';
                                  const detailsExpanded = expandedToolDetails.has(fullName);
                                  const desc = (toolDescriptionDraft[fullName] ?? tool.description ?? '').trim();
                                  const preview = desc.length > 80 ? desc.slice(0, 80) + '…' : desc;
                                  return (
                                    <div
                                      key={idx}
                                      className="rounded-lg p-4 border border-app-border bg-app-bg"
                                    >
                                      <div className="flex items-center justify-between gap-3">
                                        <h4 className="text-sm font-semibold text-app-text">
                                          {tool.name}
                                          {(tool.original_description !== undefined && tool.description !== tool.original_description) && (
                                            <span className="ml-2 inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-300">
                                              Edited
                                            </span>
                                          )}
                                        </h4>
                                        <label
                                          className={`flex items-center gap-2 shrink-0 ${serverInclude ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'}`}
                                          title={
                                            !serverInclude
                                              ? 'Disabled because server is not included'
                                              : tool.enabled !== false
                                                ? 'Visible to LLM'
                                                : 'Hidden from LLM'
                                          }
                                        >
                                          <input
                                            type="checkbox"
                                            checked={tool.enabled !== false}
                                            onChange={(e) => handleToolVisibilityToggle(fullName, e.target.checked)}
                                            disabled={!serverInclude}
                                            className="rounded border-app-border text-app-accent focus:ring-app-accent"
                                          />
                                          <span className="text-xs text-app-text-muted">Send to LLM</span>
                                        </label>
                                      </div>
                                      {!serverInclude && (
                                        <p className="text-xs text-app-text-muted mt-2 mb-2">
                                          Tools from this server are currently not included in the LLM payload.
                                        </p>
                                      )}
                                      {!detailsExpanded ? (
                                        <div className="mt-2 flex items-center justify-between gap-2">
                                          <p className="text-xs text-app-text-muted truncate flex-1 min-w-0">
                                            {preview || 'No description'}
                                          </p>
                                          <button
                                            type="button"
                                            onClick={() => toggleToolDetailsExpanded(fullName)}
                                            className="text-xs text-app-accent hover:underline shrink-0"
                                          >
                                            Edit
                                          </button>
                                        </div>
                                      ) : (
                                        <div className="mt-3 space-y-3">
                                          <div>
                                            <label className="block text-xs font-medium text-app-text mb-1">
                                              Description (used in LLM payload)
                                            </label>
                                            <textarea
                                              value={toolDescriptionDraft[fullName] ?? tool.description ?? ''}
                                              onChange={(e) => setToolDescriptionDraft((prev) => ({ ...prev, [fullName]: e.target.value }))}
                                              onBlur={(e) => {
                                                const value = (toolDescriptionDraft[fullName] ?? tool.description ?? '').trim();
                                                if (value !== (tool.description ?? '')) {
                                                  handleSaveToolDescription(fullName, value);
                                                }
                                              }}
                                              disabled={savingDescriptionFor === fullName}
                                              className="w-full px-3 py-2 text-sm border border-app-border rounded-lg focus:outline-none focus:ring-2 focus:ring-app-accent bg-app-bg text-app-text resize-y min-h-[60px]"
                                              placeholder="Tool description for the LLM"
                                              rows={2}
                                            />
                                            <div className="flex items-center gap-2 mt-1">
                                              {(tool.original_description !== undefined && (tool.description !== tool.original_description || (toolDescriptionDraft[fullName] ?? tool.description) !== tool.original_description)) && (
                                                <button
                                                  type="button"
                                                  onClick={() => handleRestoreToolDescription(fullName)}
                                                  disabled={savingDescriptionFor === fullName}
                                                  className="text-xs px-2 py-1 bg-app-border hover:opacity-90 text-app-text rounded transition-colors disabled:opacity-50"
                                                >
                                                  Restore original
                                                </button>
                                              )}
                                              {savingDescriptionFor === fullName && (
                                                <span className="text-xs text-app-text-muted">Saving…</span>
                                              )}
                                              <button
                                                type="button"
                                                onClick={() => toggleToolDetailsExpanded(fullName)}
                                                className="text-xs text-app-text-muted hover:text-app-text"
                                              >
                                                Collapse
                                              </button>
                                            </div>
                                          </div>
                                          <div className="pt-3 border-t border-app-border">
                                            <label className="flex items-center gap-2 cursor-pointer mb-2">
                                              <input
                                                type="checkbox"
                                                checked={tool.require_approval === true}
                                                onChange={(e) => handlePatchToolApproval(
                                                  fullName,
                                                  e.target.checked,
                                                  approvalLabelsDraft[fullName]?.primary ?? tool.primary_action_label ?? 'Approve',
                                                  approvalLabelsDraft[fullName]?.secondary ?? tool.secondary_action_label ?? 'Reject',
                                                )}
                                                disabled={savingApprovalFor === fullName || !serverInclude}
                                                className="rounded border-app-border text-amber-600 focus:ring-amber-500"
                                              />
                                              <span className="text-xs font-medium text-app-text">Require approval before execution</span>
                                            </label>
                                            {tool.require_approval && (
                                              <div className="grid grid-cols-2 gap-2 mt-2">
                                                <div>
                                                  <label className="block text-xs text-app-text-muted mb-0.5">Primary button</label>
                                                  <input
                                                    type="text"
                                                    value={approvalLabelsDraft[fullName]?.primary ?? tool.primary_action_label ?? 'Approve'}
                                                    onChange={(e) => setApprovalLabelsDraft((prev) => ({
                                                      ...prev,
                                                      [fullName]: {
                                                        ...(prev[fullName] ?? { primary: tool.primary_action_label ?? 'Approve', secondary: tool.secondary_action_label ?? 'Reject' }),
                                                        primary: e.target.value,
                                                      },
                                                    }))}
                                                    onBlur={(e) => {
                                                      const v = e.target.value.trim() || 'Approve';
                                                      const current = approvalLabelsDraft[fullName] ?? { primary: tool.primary_action_label ?? 'Approve', secondary: tool.secondary_action_label ?? 'Reject' };
                                                      if (v !== (tool.primary_action_label ?? 'Approve')) {
                                                        handlePatchToolApproval(fullName, true, v, current.secondary);
                                                      }
                                                    }}
                                                    disabled={savingApprovalFor === fullName}
                                                    className="w-full px-2 py-1.5 text-sm border border-app-border rounded focus:ring-2 focus:ring-amber-500 bg-app-bg text-app-text"
                                                    placeholder="e.g. Send, Approve"
                                                  />
                                                </div>
                                                <div>
                                                  <label className="block text-xs text-app-text-muted mb-0.5">Secondary button</label>
                                                  <input
                                                    type="text"
                                                    value={approvalLabelsDraft[fullName]?.secondary ?? tool.secondary_action_label ?? 'Reject'}
                                                    onChange={(e) => setApprovalLabelsDraft((prev) => ({
                                                      ...prev,
                                                      [fullName]: {
                                                        ...(prev[fullName] ?? { primary: tool.primary_action_label ?? 'Approve', secondary: tool.secondary_action_label ?? 'Reject' }),
                                                        secondary: e.target.value,
                                                      },
                                                    }))}
                                                    onBlur={(e) => {
                                                      const v = e.target.value.trim() || 'Reject';
                                                      const current = approvalLabelsDraft[fullName] ?? { primary: tool.primary_action_label ?? 'Approve', secondary: tool.secondary_action_label ?? 'Reject' };
                                                      if (v !== (tool.secondary_action_label ?? 'Reject')) {
                                                        handlePatchToolApproval(fullName, true, current.primary, v);
                                                      }
                                                    }}
                                                    disabled={savingApprovalFor === fullName}
                                                    className="w-full px-2 py-1.5 text-sm border border-app-border rounded focus:ring-2 focus:ring-amber-500 bg-app-bg text-app-text"
                                                    placeholder="e.g. Cancel, Reject"
                                                  />
                                                </div>
                                              </div>
                                            )}
                                            {savingApprovalFor === fullName && (
                                              <span className="text-xs text-app-text-muted mt-1 block">Saving…</span>
                                            )}
                                          </div>
                                          {tool.inputSchema && tool.inputSchema.properties && (
                                            <div className="mt-3">
                                              <p className="text-xs font-medium text-app-text mb-2">
                                                Parameters:
                                              </p>
                                              <div className="space-y-1">
                                                {Object.entries(tool.inputSchema.properties).map(([paramName, paramSchema]: [string, any]) => (
                                                  <div
                                                    key={paramName}
                                                    className="text-xs text-app-text-muted flex items-center gap-2"
                                                  >
                                                    <span className="font-mono font-medium">{paramName}</span>
                                                    <span>
                                                      ({paramSchema.type || 'string'})
                                                    </span>
                                                    {tool.inputSchema.required?.includes(paramName) && (
                                                      <span className="text-red-600 dark:text-red-400 text-xs">
                                                        required
                                                      </span>
                                                    )}
                                                  </div>
                                                ))}
                                              </div>
                                            </div>
                                          )}
                                        </div>
                                      )}
                                    </div>
                                  );
                                })}
                              </div>
                            )}
                          </div>
                        )}

                        {tools.length === 0 && (
                          <div className="p-3 text-sm text-app-text-muted text-center border-t border-app-border">
                            No tools available. Click "Refresh Tools" to load tools from this server.
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
                  {serverPageCount > 1 && (
                    <nav className="mt-4 flex items-center justify-between rounded-lg border border-app-border bg-app-bg px-4 py-3" aria-label="MCP server pages">
                      <button
                        type="button"
                        onClick={() => setServerPage((page) => Math.max(1, page - 1))}
                        disabled={currentServerPage === 1}
                        className="rounded-lg border border-app-border px-3 py-2 text-sm font-medium text-app-text hover:bg-app-surface disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Previous
                      </button>
                      <span className="text-sm text-app-text-muted">Page {currentServerPage} of {serverPageCount}</span>
                      <button
                        type="button"
                        onClick={() => setServerPage((page) => Math.min(serverPageCount, page + 1))}
                        disabled={currentServerPage === serverPageCount}
                        className="rounded-lg border border-app-border px-3 py-2 text-sm font-medium text-app-text hover:bg-app-surface disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Next
                      </button>
                    </nav>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>

      {activeTab === 'agents-center' && <AgentsCenterSettings />}

      {/* Worker Agents tab */}
      {
        activeTab === 'agent' && (
          <div className="space-y-6">
            {workersError && (
              <div className="p-4 bg-red-100 dark:bg-red-900 border border-red-400 dark:border-red-700 text-red-700 dark:text-red-300 rounded-lg">
                {workersError}
              </div>
            )}
            {workersSuccess && (
              <div className="p-4 bg-green-100 dark:bg-green-900 border border-green-400 dark:border-green-700 text-green-700 dark:text-green-300 rounded-lg">
                {workersSuccess}
              </div>
            )}

            {/* Supervisor Prompt Editor */}
            <div className="bg-white dark:bg-gray-800 rounded-lg shadow overflow-hidden">
              <div className={`p-4 flex items-center justify-between gap-4 ${isSupervisorPromptExpanded ? 'border-b border-gray-200 dark:border-gray-700' : ''}`}>
                <button
                  type="button"
                  onClick={() => setIsSupervisorPromptExpanded((expanded) => !expanded)}
                  className="min-w-0 flex flex-1 items-center justify-between gap-4 text-left rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-app-accent"
                  aria-expanded={isSupervisorPromptExpanded}
                  aria-controls="supervisor-prompt-editor"
                >
                  <div>
                    <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-100">Supervisor Prompt</h2>
                    <p className="text-sm text-app-text-muted mt-1">
                      {isCustomSupervisorPrompt ? (
                        <span className="inline-flex items-center gap-1">
                          <span className="inline-block w-2 h-2 rounded-full bg-amber-500" />
                          Customized{supervisorPromptDirty ? ' · Unsaved changes' : ''}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1">
                          <span className="inline-block w-2 h-2 rounded-full bg-green-500" />
                          Default{supervisorPromptDirty ? ' · Unsaved changes' : ''}
                        </span>
                      )}
                    </p>
                  </div>
                  <svg className={`h-5 w-5 shrink-0 text-app-text-muted transition-transform ${isSupervisorPromptExpanded ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                  </svg>
                </button>
                {isSupervisorPromptExpanded && (
                  <div className="flex shrink-0 gap-2">
                    <button
                      type="button"
                      onClick={resetSupervisorPrompt}
                      disabled={supervisorPromptSaving || !isCustomSupervisorPrompt}
                      className="px-4 py-2 bg-gray-200 dark:bg-gray-600 hover:bg-gray-300 dark:hover:bg-gray-500 disabled:opacity-50 text-gray-900 dark:text-gray-100 rounded-lg transition-colors text-sm"
                    >
                      Reset to Default
                    </button>
                    <button
                      type="button"
                      onClick={saveSupervisorPrompt}
                      disabled={supervisorPromptSaving || !supervisorPromptDirty}
                      className="px-4 py-2 bg-app-accent hover:opacity-90 disabled:opacity-50 text-white rounded-lg transition-colors text-sm"
                    >
                      {supervisorPromptSaving ? 'Saving…' : 'Save'}
                    </button>
                  </div>
                )}
              </div>
              {isSupervisorPromptExpanded && (
                <div id="supervisor-prompt-editor" className="p-4">
                  {supervisorPromptError && (
                    <div className="mb-3 p-3 bg-red-100 dark:bg-red-900 border border-red-400 dark:border-red-700 text-red-700 dark:text-red-300 rounded-lg text-sm">
                      {supervisorPromptError}
                    </div>
                  )}
                  {supervisorPromptSuccess && (
                    <div className="mb-3 p-3 bg-green-100 dark:bg-green-900 border border-green-400 dark:border-green-700 text-green-700 dark:text-green-300 rounded-lg text-sm">
                      {supervisorPromptSuccess}
                    </div>
                  )}
                  {supervisorPromptLoading ? (
                    <div className="py-8 text-center text-app-text-muted">Loading…</div>
                  ) : (
                    <>
                      <textarea
                        value={supervisorPrompt}
                        onChange={(e) => {
                          setSupervisorPrompt(e.target.value);
                          setSupervisorPromptDirty(true);
                          setSupervisorPromptSuccess(null);
                        }}
                        rows={20}
                        className="w-full px-3 py-2 border border-gray-300 dark:border-gray-600 rounded-lg bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 font-mono text-sm focus:ring-2 focus:ring-app-accent focus:border-transparent resize-y"
                        placeholder="Enter the supervisor prompt used in Supervisor-Worker mode…"
                      />
                      <p className="mt-2 text-xs text-app-text-muted">
                        This prompt is used when the agent runs in Supervisor-Worker mode. It instructs the supervisor LLM
                        on how to delegate tasks to workers. The available worker list is appended automatically.
                        Temporal context (date/year) is prepended automatically.
                      </p>
                    </>
                  )}
                </div>
              )}
            </div>

            {/* Agent Mode Toggle */}
            <div className="bg-white dark:bg-gray-800 rounded-lg shadow p-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-100">Agent Mode</h2>
                  <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">
                    {agentMode === 'react'
                      ? 'ReAct (Single Agent) — one LLM with direct access to all tools'
                      : 'Supervisor-Worker — supervisor delegates tasks to specialized workers'}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleToggleAgentMode}
                  disabled={agentModeSaving}
                  className={`relative inline-flex h-8 w-48 items-center rounded-full transition-colors focus:outline-none ${agentMode === 'supervisor' ? 'bg-indigo-600' : 'bg-gray-300 dark:bg-gray-600'
                    }`}
                >
                  <span className={`inline-block h-6 w-[5.5rem] transform rounded-full bg-white shadow transition-transform text-xs font-semibold flex items-center justify-center ${agentMode === 'supervisor' ? 'translate-x-[5.5rem]' : 'translate-x-1'
                    }`}>
                    {agentModeSaving ? '...' : agentMode === 'supervisor' ? 'Supervisor' : 'ReAct'}
                  </span>
                </button>
              </div>
              {agentMode === 'supervisor' && workerStats.ready < 1 && (
                <div className="mt-3 p-3 bg-yellow-50 dark:bg-yellow-900/30 border border-yellow-300 dark:border-yellow-700 rounded text-sm text-yellow-800 dark:text-yellow-200">
                  Supervisor mode requires at least one enabled local worker with tools, or an enabled A2A agent. The system will fall back to ReAct until an agent is ready.
                </div>
              )}
            </div>

            {/* Add Worker Form */}
            <div className="bg-white dark:bg-gray-800 rounded-lg shadow">
              <button
                type="button"
                onClick={() => setIsAddWorkerExpanded(!isAddWorkerExpanded)}
                className="w-full p-4 flex items-center justify-between text-left"
              >
                <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-100">Create Worker Agent</h2>
                <svg className={`w-5 h-5 transition-transform ${isAddWorkerExpanded ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              {isAddWorkerExpanded && (
                <form onSubmit={handleCreateWorker} className="p-4 pt-0 border-t border-gray-200 dark:border-gray-700">
                  <div className="mb-4 pt-3 flex items-center space-x-4">
                    <label className="flex items-center space-x-2 text-sm text-gray-700 dark:text-gray-300">
                      <input
                        type="radio"
                        checked={!isA2AWorkerForm}
                        onChange={() => setIsA2AWorkerForm(false)}
                        className="text-indigo-600 focus:ring-indigo-500"
                      />
                      <span>Local Worker</span>
                    </label>
                    <label className="flex items-center space-x-2 text-sm text-gray-700 dark:text-gray-300">
                      <input
                        type="radio"
                        checked={isA2AWorkerForm}
                        onChange={() => setIsA2AWorkerForm(true)}
                        className="text-indigo-600 focus:ring-indigo-500"
                      />
                      <span>External A2A Agent</span>
                    </label>
                  </div>

                  <div className="space-y-3">
                    <div>
                      <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Name *</label>
                      <input
                        type="text"
                        value={workerFormData.name}
                        onChange={(e) => setWorkerFormData({ ...workerFormData, name: e.target.value })}
                        className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                        placeholder={isA2AWorkerForm ? "e.g. Purchasing Agent" : "e.g. NL2SQL Worker"}
                        required
                      />
                    </div>
                    <div>
                      <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Description</label>
                      <textarea
                        value={workerFormData.description}
                        onChange={(e) => setWorkerFormData({ ...workerFormData, description: e.target.value })}
                        className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                        placeholder="Shown to supervisor when deciding which worker to delegate to"
                        rows={3}
                      />
                    </div>
                    <div>
                      <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Response Handling</label>
                      <select
                        value={workerFormData.response_mode}
                        onChange={(e) => setWorkerFormData({ ...workerFormData, response_mode: e.target.value as 'supervised' | 'passthrough' })}
                        className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                      >
                        <option value="supervised">Supervisor formats final answer</option>
                        <option value="passthrough">Show worker output as-is</option>
                      </select>
                      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                        Use passthrough for workers (commonly A2A) whose response should be shown directly without supervisor rephrasing.
                      </p>
                    </div>
                    <div>
                      <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Delegation Input</label>
                      <select
                        value={workerFormData.delegation_input_mode}
                        onChange={(e) => setWorkerFormData({ ...workerFormData, delegation_input_mode: e.target.value as 'supervisor_task' | 'latest_user_message' })}
                        className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                      >
                        <option value="supervisor_task">Supervisor-crafted task</option>
                        <option value="latest_user_message">Pass latest user message as-is</option>
                      </select>
                      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                        Choose whether worker receives supervisor reformulation or raw latest user utterance.
                      </p>
                    </div>

                    {!isA2AWorkerForm ? (
                      <>
                        <div>
                          <div className="mb-1 flex items-center justify-between gap-3">
                            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300">System Prompt</label>
                            <button
                              type="button"
                              onClick={applyNl2SqlTemplateToCreateForm}
                              className="text-xs text-indigo-600 dark:text-indigo-400 hover:underline"
                            >
                              Use NL2SQL template
                            </button>
                          </div>
                          <textarea
                            value={workerFormData.system_prompt}
                            onChange={(e) => setWorkerFormData({ ...workerFormData, system_prompt: e.target.value })}
                            className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                            rows={12}
                            placeholder="Optional worker-specific instructions"
                          />
                          <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                            The NL2SQL template follows the server workflow and includes the corrected Finance entity names.
                          </p>
                        </div>
                        <div>
                          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Model Override</label>
                          <input
                            type="text"
                            value={workerFormData.model_id}
                            onChange={(e) => setWorkerFormData({ ...workerFormData, model_id: e.target.value })}
                            className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                            placeholder="Leave empty to use default model"
                          />
                        </div>
                      </>
                    ) : (
                      <>
                        <div>
                          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Fusion Discover/Search URL *</label>
                          <input
                            type="url"
                            value={workerFormData.a2a_catalog_url}
                            onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_catalog_url: e.target.value })}
                            className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                            placeholder="https://.../api/fusion-ai/orchestrator/a2a/v1/agents/search"
                            required={isA2AWorkerForm}
                          />
                        </div>
                        <div>
                          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Default Search Query *</label>
                          <div className="flex gap-2">
                            <input
                              type="text"
                              value={workerFormData.a2a_search_query}
                              onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_search_query: e.target.value })}
                              className="min-w-0 flex-1 p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                              placeholder="Helpdesk"
                              required={isA2AWorkerForm}
                            />
                            <button
                              type="button"
                              onClick={handlePreviewFusionAgents}
                              disabled={fusionPreviewLoading || !workerFormData.a2a_catalog_url.trim()}
                              className="px-3 py-2 rounded bg-gray-100 hover:bg-gray-200 dark:bg-gray-700 dark:hover:bg-gray-600 text-sm text-gray-800 dark:text-gray-100 border border-gray-300 dark:border-gray-600 disabled:opacity-50 whitespace-nowrap"
                            >
                              {fusionPreviewLoading ? 'Searching...' : 'Preview'}
                            </button>
                          </div>
                          <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                            This query is sent to the Fusion agent catalog before each delegation.
                          </p>
                        </div>
                        {fusionPreviewAgents.length > 0 && (
                          <div className="rounded border border-gray-200 dark:border-gray-700 divide-y divide-gray-200 dark:divide-gray-700 overflow-hidden">
                            {fusionPreviewAgents.map((agent) => (
                              <div key={`${agent.id}-${agent.card_url}`} className="p-2 bg-gray-50 dark:bg-gray-800">
                                <div className="flex items-center justify-between gap-3">
                                  <span className="text-sm font-medium text-gray-900 dark:text-gray-100 truncate">{agent.name}</span>
                                  <span className="text-xs text-gray-500 dark:text-gray-400 shrink-0">{agent.id}</span>
                                </div>
                                <div className="mt-1 text-xs text-gray-500 dark:text-gray-400 truncate" title={agent.card_url}>
                                  {agent.card_url}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                        <div>
                          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Authentication Type</label>
                          <select
                            value={workerFormData.a2a_auth_type}
                            onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_auth_type: e.target.value })}
                            className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                          >
                            <option value="None">None</option>
                            <option value="Api-Key">API Key (x-api-key header)</option>
                            <option value="Bearer">Bearer Token (Authorization header)</option>
                          </select>
                        </div>
                        {workerFormData.a2a_auth_type === 'Api-Key' && (
                          <div>
                            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Auth Token/Key *</label>
                            <input
                              type="password"
                              value={workerFormData.a2a_auth_token}
                              onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_auth_token: e.target.value })}
                              className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 font-mono text-sm"
                              placeholder="Enter secret token..."
                              required
                            />
                          </div>
                        )}
                        {workerFormData.a2a_auth_type === 'Bearer' && (
                          <div className="space-y-3 border-l-2 border-indigo-500 pl-3">
                            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mt-2">OAuth 2.0 / Basic Auth Settings</label>
                            <div>
                              <label className="block text-sm text-gray-700 dark:text-gray-400 mb-1">Access Token URL *</label>
                              <input
                                type="url"
                                value={workerFormData.a2a_token_url}
                                onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_token_url: e.target.value })}
                                className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                                placeholder="https://..."
                                required
                              />
                            </div>
                            <div>
                              <label className="block text-sm text-gray-700 dark:text-gray-400 mb-1">User *</label>
                              <input
                                type="text"
                                value={workerFormData.a2a_user}
                                onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_user: e.target.value })}
                                className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                                required
                              />
                            </div>
                            <div>
                              <label className="block text-sm text-gray-700 dark:text-gray-400 mb-1">Password *</label>
                              <input
                                type="password"
                                value={workerFormData.a2a_password}
                                onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_password: e.target.value })}
                                className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                                required
                              />
                            </div>
                            <div>
                              <label className="block text-sm text-gray-700 dark:text-gray-400 mb-1">Override-Scope</label>
                              <input
                                type="text"
                                value={workerFormData.a2a_scope}
                                onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_scope: e.target.value })}
                                className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100"
                              />
                            </div>
                          </div>
                        )}
                        <div className="rounded border border-gray-200 dark:border-gray-700 p-3 space-y-2">
                          <label className="flex items-center gap-2 text-sm font-medium text-gray-700 dark:text-gray-300">
                            <input
                              type="checkbox"
                              checked={workerFormData.a2a_continuation_enabled}
                              onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_continuation_enabled: e.target.checked })}
                              className="rounded border-gray-300 dark:border-gray-600 text-indigo-600 focus:ring-indigo-500"
                            />
                            Continue external A2A conversation
                          </label>
                          <div>
                            <label className="block text-xs text-gray-600 dark:text-gray-400 mb-1">Extract Paths (comma-separated)</label>
                            <input
                              type="text"
                              value={workerFormData.a2a_continuation_extract_paths}
                              onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_continuation_extract_paths: e.target.value })}
                              className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 font-mono text-xs"
                              placeholder="$.result.contextId,$.contextId"
                            />
                          </div>
                          <div>
                            <label className="block text-xs text-gray-600 dark:text-gray-400 mb-1">Inject Path</label>
                            <input
                              type="text"
                              value={workerFormData.a2a_continuation_inject_path}
                              onChange={(e) => setWorkerFormData({ ...workerFormData, a2a_continuation_inject_path: e.target.value })}
                              className="w-full p-2 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 font-mono text-xs"
                              placeholder="$.params.message.contextId"
                            />
                          </div>
                        </div>
                      </>
                    )}

                    <button
                      type="submit"
                      disabled={workerSubmitting || !workerFormData.name.trim()}
                      className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded disabled:opacity-50 mt-2 block"
                    >
                      {workerSubmitting ? 'Creating...' : 'Create Worker'}
                    </button>
                  </div>
                </form>
              )}
            </div>

            {/* Worker List */}
            {workersLoading ? (
              <div className="text-center py-8 text-gray-500 dark:text-gray-400">Loading workers...</div>
            ) : workers.length === 0 ? (
              <div className="bg-white dark:bg-gray-800 rounded-lg shadow p-8 text-center text-gray-500 dark:text-gray-400">
                No worker agents configured. Create one above to get started with Supervisor-Worker mode.
              </div>
            ) : (
              <section className="space-y-4" aria-labelledby="worker-agents-heading">
                <div className="rounded-lg bg-white p-4 shadow dark:bg-gray-800">
                  <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
                    <div>
                      <h2 id="worker-agents-heading" className="text-lg font-semibold text-gray-900 dark:text-gray-100">
                        Worker Agents
                        <span className="ml-2 rounded-full bg-gray-100 px-2.5 py-1 align-middle text-xs font-medium text-gray-600 dark:bg-gray-700 dark:text-gray-300">
                          {workers.length}
                        </span>
                      </h2>
                      <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
                        {workerStats.enabled} enabled · {workerStats.local} local · {workerStats.external} A2A
                        {workerStats.needsSetup > 0 && (
                          <span className="text-amber-600 dark:text-amber-400"> · {workerStats.needsSetup} need setup</span>
                        )}
                      </p>
                    </div>
                    <p className="text-xs text-gray-500 dark:text-gray-400" aria-live="polite">
                      {filteredWorkers.length === 0
                        ? 'No matching agents'
                        : `Showing ${(currentWorkerPage - 1) * WORKERS_PER_PAGE + 1}–${Math.min(currentWorkerPage * WORKERS_PER_PAGE, filteredWorkers.length)} of ${filteredWorkers.length}`}
                    </p>
                  </div>

                  <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(16rem,1fr)_auto_auto_auto]">
                    <label className="relative block">
                      <span className="sr-only">Search worker agents</span>
                      <svg className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="m21 21-4.35-4.35m2.1-5.4a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z" />
                      </svg>
                      <input
                        type="search"
                        value={workerSearch}
                        onChange={(event) => {
                          setWorkerSearch(event.target.value);
                          setWorkerPage(1);
                        }}
                        placeholder="Search names, descriptions, models, or tools"
                        className="w-full rounded-lg border border-gray-300 bg-white py-2 pl-9 pr-3 text-sm text-gray-900 outline-none transition focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                      />
                    </label>
                    <label>
                      <span className="sr-only">Filter agents by status</span>
                      <select
                        value={workerStatusFilter}
                        onChange={(event) => {
                          setWorkerStatusFilter(event.target.value as typeof workerStatusFilter);
                          setWorkerPage(1);
                        }}
                        className="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                      >
                        <option value="all">All statuses</option>
                        <option value="enabled">Enabled</option>
                        <option value="disabled">Disabled</option>
                        <option value="needs-setup">Needs setup</option>
                      </select>
                    </label>
                    <label>
                      <span className="sr-only">Filter agents by type</span>
                      <select
                        value={workerTypeFilter}
                        onChange={(event) => {
                          setWorkerTypeFilter(event.target.value as typeof workerTypeFilter);
                          setWorkerPage(1);
                        }}
                        className="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                      >
                        <option value="all">All types</option>
                        <option value="local">Local</option>
                        <option value="a2a">A2A</option>
                      </select>
                    </label>
                    <label>
                      <span className="sr-only">Sort agents</span>
                      <select
                        value={workerSort}
                        onChange={(event) => {
                          setWorkerSort(event.target.value as typeof workerSort);
                          setWorkerPage(1);
                        }}
                        className="w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 outline-none focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-100"
                      >
                        <option value="name">Name A–Z</option>
                        <option value="newest">Newest first</option>
                      </select>
                    </label>
                  </div>
                </div>

                {filteredWorkers.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-gray-300 bg-white p-8 text-center dark:border-gray-600 dark:bg-gray-800">
                    <p className="font-medium text-gray-900 dark:text-gray-100">No agents match these filters</p>
                    <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">Try a different search or clear the filters.</p>
                    <button
                      type="button"
                      onClick={() => {
                        setWorkerSearch('');
                        setWorkerStatusFilter('all');
                        setWorkerTypeFilter('all');
                        setWorkerPage(1);
                      }}
                      className="mt-4 rounded-lg border border-gray-300 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
                    >
                      Clear filters
                    </button>
                  </div>
                ) : (
                  <>
              <div className="space-y-3">
                {visibleWorkers.map((worker) => {
                  const isEditing = editingWorkerId === worker.id;
                  const isToolsExpanded = expandedWorkerTools.has(worker.id);
                  const isExternalA2AWorker = Boolean(worker.a2a_catalog_url || worker.a2a_discovery_url);

                  return (
                    <div key={worker.id} className={`rounded-lg border shadow-sm ${worker.is_active ? 'border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800' : 'border-gray-300 bg-gray-50 dark:border-gray-600 dark:bg-gray-800'}`}>
                      <div className="p-4">
                        <div className="flex items-start justify-between">
                          <div className="flex min-w-0 flex-1 items-start gap-3">
                            <label className="flex items-center mt-1 cursor-pointer" title={worker.is_active ? 'Worker is enabled and will be used in Supervisor mode' : 'Worker is disabled and will be excluded'}>
                              <span className="sr-only">{worker.is_active ? 'Disable' : 'Enable'} {worker.name}</span>
                              <input
                                type="checkbox"
                                checked={worker.is_active}
                                onChange={() => handleUpdateWorker(worker.id, { is_active: !worker.is_active })}
                                className="rounded border-gray-300 dark:border-gray-600 text-indigo-600 focus:ring-indigo-500"
                              />
                            </label>
                            <div className="min-w-0 flex-1">
                              {isEditing ? (
                                <div className="space-y-2">
                                  <input
                                    type="text"
                                    defaultValue={worker.name}
                                    onBlur={(e) => {
                                      if (e.target.value.trim() && e.target.value !== worker.name) {
                                        handleUpdateWorker(worker.id, { name: e.target.value.trim() });
                                      }
                                    }}
                                    className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 font-semibold"
                                  />
                                  <textarea
                                    defaultValue={worker.description || ''}
                                    placeholder="Description"
                                    onBlur={(e) => handleUpdateWorker(worker.id, { description: e.target.value.trim() || null } as any)}
                                    className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                    rows={3}
                                  />
                                  <select
                                    defaultValue={worker.response_mode || 'supervised'}
                                    onChange={(e) => handleUpdateWorker(worker.id, { response_mode: e.target.value as 'supervised' | 'passthrough' } as any)}
                                    className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                  >
                                    <option value="supervised">Supervisor formats final answer</option>
                                    <option value="passthrough">Show worker output as-is</option>
                                  </select>
                                  <select
                                    defaultValue={worker.delegation_input_mode || 'supervisor_task'}
                                    onChange={(e) => handleUpdateWorker(worker.id, { delegation_input_mode: e.target.value as 'supervisor_task' | 'latest_user_message' } as any)}
                                    className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                  >
                                    <option value="supervisor_task">Delegation: Supervisor-crafted task</option>
                                    <option value="latest_user_message">Delegation: Latest user message</option>
                                  </select>
                                  {isExternalA2AWorker ? (
                                    <>
                                      <input
                                        type="url"
                                        defaultValue={worker.a2a_catalog_url || ''}
                                        placeholder="Fusion discover/search URL"
                                        onBlur={(e) => handleUpdateWorker(worker.id, { a2a_catalog_url: e.target.value.trim() || null, a2a_discovery_url: null } as any)}
                                        className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                      />
                                      <input
                                        type="text"
                                        defaultValue={worker.a2a_search_query || ''}
                                        placeholder="Default search query, e.g. Helpdesk"
                                        onBlur={(e) => handleUpdateWorker(worker.id, { a2a_search_query: e.target.value.trim() || null } as any)}
                                        className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                      />
                                      <select
                                        defaultValue={worker.a2a_auth_type || 'None'}
                                        onChange={(e) => handleUpdateWorker(worker.id, { a2a_auth_type: e.target.value === 'None' ? null : e.target.value } as any)}
                                        className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                      >
                                        <option value="None">No Auth</option>
                                        <option value="Api-Key">API Key</option>
                                        <option value="Bearer">Bearer Token</option>
                                      </select>
                                      {worker.a2a_auth_type === 'Api-Key' && (
                                        <input
                                          type="password"
                                          placeholder="Enter new token (leave blank to keep)"
                                          onBlur={(e) => {
                                            if (e.target.value.trim()) handleUpdateWorker(worker.id, { a2a_auth_token: e.target.value.trim() } as any);
                                          }}
                                          className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm font-mono"
                                        />
                                      )}
                                      {worker.a2a_auth_type === 'Bearer' && (
                                        <div className="space-y-1 mt-2 border-l-2 border-indigo-500 pl-2">
                                          <input
                                            type="url"
                                            defaultValue={worker.a2a_token_url || ''}
                                            placeholder="Access Token URL"
                                            onBlur={(e) => handleUpdateWorker(worker.id, { a2a_token_url: e.target.value.trim() || null } as any)}
                                            className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                          />
                                          <input
                                            type="text"
                                            defaultValue={worker.a2a_user || ''}
                                            placeholder="User"
                                            onBlur={(e) => handleUpdateWorker(worker.id, { a2a_user: e.target.value.trim() || null } as any)}
                                            className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                          />
                                          <input
                                            type="password"
                                            placeholder="Enter new password (leave blank to keep)"
                                            onBlur={(e) => {
                                              if (e.target.value.trim()) handleUpdateWorker(worker.id, { a2a_password: e.target.value.trim() } as any);
                                            }}
                                            className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                          />
                                          <input
                                            type="text"
                                            defaultValue={worker.a2a_scope || ''}
                                            placeholder="Override Scope (optional)"
                                            onBlur={(e) => handleUpdateWorker(worker.id, { a2a_scope: e.target.value.trim() || null } as any)}
                                            className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                          />
                                        </div>
                                      )}
                                      <div className="rounded border border-gray-200 dark:border-gray-700 p-2 space-y-2 mt-2">
                                        <label className="flex items-center gap-2 text-xs text-gray-700 dark:text-gray-300">
                                          <input
                                            type="checkbox"
                                            checked={worker.a2a_continuation_enabled}
                                            onChange={(e) => handleUpdateWorker(worker.id, { a2a_continuation_enabled: e.target.checked } as any)}
                                            className="rounded border-gray-300 dark:border-gray-600 text-indigo-600 focus:ring-indigo-500"
                                          />
                                          Continue external conversation
                                        </label>
                                        <input
                                          type="text"
                                          defaultValue={(worker.a2a_continuation_extract_paths || []).join(',')}
                                          placeholder="Extract paths (comma-separated)"
                                          onBlur={(e) =>
                                            handleUpdateWorker(worker.id, {
                                              a2a_continuation_extract_paths: e.target.value.split(',').map((s) => s.trim()).filter(Boolean),
                                            } as any)
                                          }
                                          className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-xs font-mono"
                                        />
                                        <input
                                          type="text"
                                          defaultValue={worker.a2a_continuation_inject_path || '$.params.message.contextId'}
                                          placeholder="Inject path"
                                          onBlur={(e) => handleUpdateWorker(worker.id, { a2a_continuation_inject_path: e.target.value.trim() || null } as any)}
                                          className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-xs font-mono"
                                        />
                                      </div>
                                    </>
                                  ) : (
                                    <>
                                      <div className="flex items-center justify-between gap-3">
                                        <span className="text-xs text-gray-500 dark:text-gray-400">System prompt</span>
                                        <button
                                          type="button"
                                          onClick={() => applyNl2SqlTemplateToExistingWorker(worker.id)}
                                          className="text-xs text-indigo-600 dark:text-indigo-400 hover:underline"
                                        >
                                          Replace with NL2SQL template
                                        </button>
                                      </div>
                                      <textarea
                                        defaultValue={worker.system_prompt || ''}
                                        placeholder="System prompt"
                                        onBlur={(e) => handleUpdateWorker(worker.id, { system_prompt: e.target.value.trim() || null } as any)}
                                        className="w-full p-1 border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-gray-100 text-sm"
                                        rows={8}
                                      />
                                    </>
                                  )}
                                  <button type="button" onClick={() => setEditingWorkerId(null)} className="text-xs text-indigo-600 dark:text-indigo-400">Done editing</button>
                                </div>
                              ) : (
                                <>
                                  <h3 className="text-lg font-semibold text-gray-900 dark:text-gray-100">{worker.name}</h3>
                                  {worker.description && <p className="mt-0.5 line-clamp-2 text-sm text-gray-500 dark:text-gray-400" title={worker.description}>{worker.description}</p>}
                                  <div className="flex flex-wrap items-center gap-3 mt-1 text-xs text-gray-400 dark:text-gray-500">
                                    {isExternalA2AWorker ? (
                                      <>
                                        <span className="text-indigo-600 dark:text-indigo-400 font-semibold border border-indigo-200 dark:border-indigo-800 bg-indigo-50 dark:bg-indigo-900/30 px-1.5 py-0.5 rounded">A2A Agent</span>
                                        <span className="truncate max-w-[250px]" title={worker.a2a_catalog_url || worker.a2a_discovery_url || ''}>{worker.a2a_catalog_url || 'Legacy agent card URL hidden'}</span>
                                        {worker.a2a_search_query && <span>Query: {worker.a2a_search_query}</span>}
                                        {worker.a2a_auth_type && <span>Auth: {worker.a2a_auth_type}</span>}
                                        <span>Continuation: {worker.a2a_continuation_enabled ? 'On' : 'Off'}</span>
                                        <span>Input: {worker.delegation_input_mode === 'latest_user_message' ? 'Latest User' : 'Supervisor Task'}</span>
                                        <span>Mode: {worker.response_mode === 'passthrough' ? 'Passthrough' : 'Supervised'}</span>
                                      </>
                                    ) : (
                                      <>
                                        <span className="rounded border border-gray-200 bg-gray-50 px-1.5 py-0.5 font-semibold text-gray-600 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-300">Local</span>
                                        <span>{worker.tools.length} tool{worker.tools.length !== 1 ? 's' : ''}</span>
                                        {worker.model_id && <span>Model: {worker.model_id}</span>}
                                        <span>Input: {worker.delegation_input_mode === 'latest_user_message' ? 'Latest User' : 'Supervisor Task'}</span>
                                        <span>Mode: {worker.response_mode === 'passthrough' ? 'Passthrough' : 'Supervised'}</span>
                                      </>
                                    )}
                                    <span className={worker.is_active ? 'text-green-600 dark:text-green-400' : 'text-red-500'}>{worker.is_active ? 'Enabled' : 'Disabled'}</span>
                                  </div>
                                </>
                              )}
                            </div>
                          </div>
                          <div className="flex items-center gap-2 ml-3">
                            <button type="button" onClick={() => setEditingWorkerId(isEditing ? null : worker.id)} className="rounded px-2 py-1 text-xs font-medium text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-950/40">{isEditing ? 'Close' : 'Edit'}</button>
                            <button type="button" onClick={() => handleDeleteWorker(worker.id)} className="rounded px-2 py-1 text-xs font-medium text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40">Delete</button>
                          </div>
                        </div>

                        {/* Tool assignment toggle */}
                        {!isExternalA2AWorker && (
                          <>
                            <button
                              type="button"
                              onClick={() => {
                                const next = new Set(expandedWorkerTools);
                                next.has(worker.id) ? next.delete(worker.id) : next.add(worker.id);
                                setExpandedWorkerTools(next);
                              }}
                              className="mt-3 text-sm text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1"
                            >
                              <svg className={`w-4 h-4 transition-transform ${isToolsExpanded ? 'rotate-90' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
                              </svg>
                              Assign Tools ({worker.tools.length})
                            </button>

                            {isToolsExpanded && (
                              <div className="mt-2 max-h-60 overflow-y-auto border border-gray-200 dark:border-gray-700 rounded p-2 space-y-1">
                                {allToolNames.length === 0 ? (
                                  <p className="text-sm text-gray-400 dark:text-gray-500">No tools available. Refresh MCP tools first.</p>
                                ) : (
                                  allToolNames.map((toolName) => {
                                    const isAssigned = worker.tools.includes(toolName);
                                    const otherWorker = workers.find(w => w.id !== worker.id && w.tools.includes(toolName));
                                    return (
                                      <label key={toolName} className={`flex items-center gap-2 text-sm p-1 rounded hover:bg-gray-50 dark:hover:bg-gray-700 ${otherWorker ? 'opacity-60' : ''}`}>
                                        <input
                                          type="checkbox"
                                          checked={isAssigned}
                                          onChange={() => {
                                            const newTools = isAssigned
                                              ? worker.tools.filter(t => t !== toolName)
                                              : [...worker.tools, toolName];
                                            handleSetWorkerTools(worker.id, newTools);
                                          }}
                                          className="rounded border-gray-300 dark:border-gray-600"
                                        />
                                        <span className="text-gray-800 dark:text-gray-200 truncate">{toolName}</span>
                                        {otherWorker && (
                                          <span className="text-xs text-amber-600 dark:text-amber-400 ml-auto whitespace-nowrap">(→ {otherWorker.name})</span>
                                        )}
                                      </label>
                                    );
                                  })
                                )}
                              </div>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
                    {workerPageCount > 1 && (
                      <nav className="flex items-center justify-between rounded-lg border border-gray-200 bg-white px-4 py-3 shadow-sm dark:border-gray-700 dark:bg-gray-800" aria-label="Worker agent pages">
                        <button
                          type="button"
                          onClick={() => setWorkerPage((page) => Math.max(1, page - 1))}
                          disabled={currentWorkerPage === 1}
                          className="rounded-lg border border-gray-300 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
                        >
                          Previous
                        </button>
                        <span className="text-sm text-gray-500 dark:text-gray-400">
                          Page {currentWorkerPage} of {workerPageCount}
                        </span>
                        <button
                          type="button"
                          onClick={() => setWorkerPage((page) => Math.min(workerPageCount, page + 1))}
                          disabled={currentWorkerPage === workerPageCount}
                          className="rounded-lg border border-gray-300 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
                        >
                          Next
                        </button>
                      </nav>
                    )}
                  </>
                )}
              </section>
            )}
          </div>
        )
      }
    </div >
  );
}
