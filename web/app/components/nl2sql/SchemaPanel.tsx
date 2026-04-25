'use client';

import { useId, useMemo, useState, type ReactNode } from 'react';
import type { IntentToken, NL2SQLState } from '../../../lib/agui-state';

const SAMPLE_VALUE_PREVIEW_LIMIT = 4;

const TABS = [
  { key: 'overview', label: 'Overview' },
  { key: 'schema', label: 'Schema' },
  { key: 'lineage', label: 'Lineage' },
  { key: 'suggest', label: 'Suggest' },
] as const;

type StreamToolRun = {
  key: string;
  name: string;
  phase: string;
  mode?: string;
  status: 'running' | 'completed' | 'error';
  startedAtMs: number;
  durationMs?: number;
};

type PendingApproval = {
  toolName: string;
  args: Record<string, unknown>;
  primaryLabel: string;
  secondaryLabel: string;
} | null;

type LineageStage = {
  key: string;
  primary: string;
  secondary: string;
};

type IntentSectionKey = 'metric' | 'dimension' | 'period' | 'filter' | 'action';

type IntentEditorState = {
  section: IntentSectionKey;
  index: number | null;
  value: string;
} | null;

type IntentSuggestion = {
  label: string;
  value: string;
};

type SuggestionGroup = {
  title: string;
  description?: string;
  items: string[];
};

const INTENT_SECTION_ORDER: IntentSectionKey[] = ['metric', 'dimension', 'period', 'filter', 'action'];
const ACTION_SUGGESTIONS: IntentSuggestion[] = [
  { value: 'summarize', label: 'summarize' },
  { value: 'compare', label: 'compare' },
  { value: 'trend', label: 'trend' },
  { value: 'chart', label: 'chart' },
  { value: 'export', label: 'export' },
  { value: 'email', label: 'email finance@oracle.com' },
];

const INTENT_SECTION_META: Record<IntentSectionKey, {
  label: string;
  addLabel: string;
  placeholder: string;
  chipTone: string;
}> = {
  metric: {
    label: 'Metric',
    addLabel: '+ add metric',
    placeholder: 'Choose or type a metric',
    chipTone: 'border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-500/50 dark:bg-sky-500/10 dark:text-sky-200',
  },
  dimension: {
    label: 'Dimension / Group By',
    addLabel: '+ add dimension',
    placeholder: 'Choose or type a grouping',
    chipTone: 'border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-500/50 dark:bg-sky-500/10 dark:text-sky-200',
  },
  period: {
    label: 'Time Period',
    addLabel: '+ add period',
    placeholder: 'FY25, Q1, 2025, January',
    chipTone: 'border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-500/50 dark:bg-sky-500/10 dark:text-sky-200',
  },
  filter: {
    label: 'Filters',
    addLabel: '+ add filter',
    placeholder: 'Add a filter like top 10 or positive values',
    chipTone: 'border-stone-300 bg-stone-50 text-stone-700 dark:border-stone-500/50 dark:bg-stone-500/10 dark:text-stone-200',
  },
  action: {
    label: 'Actions',
    addLabel: '+ add action',
    placeholder: 'summarize, compare, email finance@oracle.com',
    chipTone: 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-200',
  },
};

function formatPlural(count: number, singular: string, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`;
}

function getFriendlyToolLabel(toolName: string | null | undefined) {
  const name = (toolName || '').toLowerCase();
  if (!name) return null;
  if (name.includes('determine_subject_area')) return 'Subject-area routing';
  if (name.includes('execute_read_only_sql') || name.includes('execute_sql')) return 'Read-only SQL';
  if (name.includes('get_table_metadata')) return 'Metadata lookup';
  if (name.includes('get_sample_data')) return 'Sample check';
  if (name.includes('search_schema_objects') || name.includes('search_schema')) return 'Schema search';
  if (name.includes('analyze_data')) return 'Insight analysis';
  return toolName?.split('.').pop() || toolName || null;
}

function getLineageDurationLabel(state: NL2SQLState) {
  const timestamps = state.lineage
    .map((entry) => Date.parse(entry.timestamp || ''))
    .filter((value) => Number.isFinite(value))
    .sort((a, b) => a - b);
  if (timestamps.length < 2) return null;

  const durationMs = Math.max(0, timestamps[timestamps.length - 1] - timestamps[0]);
  if (durationMs < 1000) return `${Math.round(durationMs)}ms`;

  const durationSeconds = durationMs / 1000;
  return `${durationSeconds >= 10 ? Math.round(durationSeconds) : durationSeconds.toFixed(1)}s`;
}

function buildLineageStages(state: NL2SQLState): LineageStage[] {
  const hasIntentSignals = Boolean(state.originalQuery.trim()) || state.intentTokens.length > 0;
  const hasRouting = Boolean(state.subjectArea?.subject_area_name)
    || state.lineage.some((entry) => entry.kind === 'subject_area');
  const hasSchemaSignals = state.tableCandidates.length > 0
    || state.metadataColumns.length > 0
    || state.sampleColumns.length > 0
    || state.lineage.some((entry) => (
      entry.kind === 'schema_search'
      || entry.kind === 'metadata'
      || entry.kind === 'sample_data'
    ));
  const hasSql = Boolean(state.sql.trim()) || state.lineage.some((entry) => entry.kind === 'sql_execution');
  const hasInsightAnalysis = Boolean(state.analysisInsights)
    || state.lineage.some((entry) => entry.kind === 'insight_analysis');
  const executionEntry = [...state.lineage].reverse().find((entry) => entry.kind === 'sql_execution');
  const rowCountLabel = typeof executionEntry?.row_count === 'number'
    ? formatPlural(executionEntry.row_count, 'row')
    : 'Rows pending';

  const stages: LineageStage[] = [];
  if (hasIntentSignals) {
    stages.push({ key: 'intent', primary: 'User query', secondary: 'Intent parse' });
  }
  if (hasRouting) {
    stages.push({
      key: 'routing',
      primary: 'Domain routing',
      secondary: state.subjectArea?.subject_area_name || 'Subject area',
    });
  }
  if (hasSchemaSignals || hasSql) {
    stages.push({
      key: 'planning',
      primary: 'Schema match',
      secondary: hasSql ? 'SQL gen' : 'Table select',
    });
  }
  if (executionEntry) {
    stages.push({ key: 'execution', primary: 'Oracle DB', secondary: rowCountLabel });
    stages.push({
      key: 'anomalies',
      primary: 'Anomaly scan',
      secondary: formatPlural(state.anomalies.length, 'flag'),
    });
  }
  if (hasInsightAnalysis) {
    stages.push({
      key: 'insights',
      primary: 'Insight analysis',
      secondary: 'Briefing ready',
    });
  }
  return stages;
}

function LineageChip({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center rounded-full border border-app-border bg-app-bg px-2.5 py-1 text-[12px] leading-none text-app-text shadow-[0_1px_0_rgba(255,255,255,0.4)]">
      {children}
    </span>
  );
}

function getRunSummaryText(
  state: NL2SQLState,
  streamPhase: string | null,
  hasPendingApproval: boolean,
) {
  if (hasPendingApproval) return 'Waiting for approval to continue';
  if (streamPhase) return `Phase: ${streamPhase}`;
  if (state.runStatus === 'finished') {
    return state.lineage.length > 0
      ? `Completed with ${state.lineage.length} structured step${state.lineage.length === 1 ? '' : 's'}`
      : 'Completed';
  }
  if (state.runStatus === 'error') return 'Run ended with an error';
  return 'Waiting for structured run events';
}

function getWorkingTableRoleLabel(role?: string | null) {
  const normalized = String(role || '').trim().toLowerCase();
  if (normalized === 'primary') return 'Base table';
  if (normalized === 'joined') return 'Joined';
  return 'Context';
}

function formatConfidence(value: number | null | undefined) {
  if (typeof value !== 'number' || Number.isNaN(value)) return null;
  return `${Math.round(value * 100)}% confidence`;
}

function dedupeSuggestionItems(items: Array<string | null | undefined>) {
  const seen = new Set<string>();
  const deduped: string[] = [];
  items.forEach((item) => {
    const normalized = String(item || '').trim();
    if (!normalized) return;
    const key = normalized.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    deduped.push(normalized);
  });
  return deduped;
}

function buildRefinedSuggestionGroups(state: NL2SQLState): SuggestionGroup[] {
  const followUps = dedupeSuggestionItems(state.suggestions).slice(0, 4);
  if (followUps.length > 0) {
    return [
      {
        title: 'Suggested questions',
        description: 'Follow-up questions generated from the user request, result, and NL2SQL trace.',
        items: followUps,
      },
    ];
  }

  const anomalyDrills = dedupeSuggestionItems(state.anomalies.map((anomaly) => anomaly.drillQuery)).slice(0, 4);
  const routePrompts = state.subjectArea?.subject_area_name
    ? dedupeSuggestionItems([
      `Show the key metrics in ${state.subjectArea.subject_area_name}`,
      `Compare the top entities in ${state.subjectArea.subject_area_name}`,
      ...(state.subjectArea.mapped_tables.slice(0, 2).map((table) => `Inspect ${table} for ${state.subjectArea?.subject_area_name}`)),
    ]).slice(0, 3)
    : [];
  const sampleChecks = dedupeSuggestionItems(
    state.samplePreviews.flatMap((preview) => (
      preview.fields.slice(0, 2).flatMap((field) => (
        field.values.slice(0, 2).map((value) => `Filter ${preview.table_name} where ${field.column_name} = '${value}'`)
      ))
    )),
  ).slice(0, 4);
  const insightPrompts = dedupeSuggestionItems([
    ...(state.analysisInsights?.trends.slice(0, 2).map((item) => `Explain this trend: ${item}`) || []),
    ...(state.analysisInsights?.correlations.slice(0, 2).map((item) => `Validate this relationship: ${item}`) || []),
    ...(state.analysisInsights?.anomalies.slice(0, 2).map((item) => `Investigate this anomaly: ${item}`) || []),
  ]).slice(0, 4);

  return [
    { title: 'Next analysis', description: 'Useful follow-up questions from the current result.', items: followUps },
    { title: 'Investigate findings', description: 'Drill into anomalies and analytical signals.', items: dedupeSuggestionItems([...anomalyDrills, ...insightPrompts]).slice(0, 5) },
    { title: 'Route-aware prompts', description: 'Prompts anchored to the routed subject area.', items: routePrompts },
    { title: 'Sample-value checks', description: 'Prompts derived from validated sample values.', items: sampleChecks },
  ].filter((group) => group.items.length > 0);
}

function normalizeIntentType(type: string): IntentSectionKey {
  switch ((type || '').toLowerCase()) {
    case 'metric':
      return 'metric';
    case 'dimension':
      return 'dimension';
    case 'period':
      return 'period';
    case 'filter':
      return 'filter';
    case 'action':
      return 'action';
    default:
      return 'action';
  }
}

function normalizeTokenValue(label: string) {
  return label
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9@._-]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function dedupeIntentTokens(tokens: IntentToken[]) {
  const seen = new Set<string>();
  const deduped: IntentToken[] = [];

  tokens.forEach((token) => {
    const type = normalizeIntentType(token.type);
    const label = (token.label || '').trim();
    const value = (token.value || '').trim() || normalizeTokenValue(label);
    if (!label || !value) return;

    const key = `${type}:${value.toLowerCase()}`;
    if (seen.has(key)) return;
    seen.add(key);
    deduped.push({ type, label, value });
  });

  return deduped;
}

function joinLabels(labels: string[]) {
  if (labels.length === 0) return '';
  if (labels.length === 1) return labels[0];
  if (labels.length === 2) return `${labels[0]} and ${labels[1]}`;
  return `${labels.slice(0, -1).join(', ')}, and ${labels[labels.length - 1]}`;
}

function describeSupplementalAction(actionLabel: string) {
  const normalized = actionLabel.trim().toLowerCase();
  if (!normalized) return null;
  if (normalized === 'chart') return 'chart the result';
  if (normalized === 'export') return 'export the result';
  if (normalized === 'email') return 'email the result';
  if (normalized.startsWith('email ')) return `email the result to ${actionLabel.slice(6).trim()}`;
  if (normalized.includes('@') && !normalized.startsWith('email')) return `email the result to ${actionLabel.trim()}`;
  return actionLabel.trim();
}

function getIntentSuggestions(section: IntentSectionKey, state: NL2SQLState): IntentSuggestion[] {
  if (section === 'metric') {
    return (state.schemaOptions?.metrics || []).map((metric) => ({ value: metric.value, label: metric.label }));
  }
  if (section === 'dimension') {
    return (state.schemaOptions?.dimensions || []).map((dimension) => ({ value: dimension.value, label: dimension.label }));
  }
  if (section === 'period') {
    return (state.schemaOptions?.periods || []).map((period) => ({ value: normalizeTokenValue(period), label: period }));
  }
  if (section === 'filter') {
    return (state.schemaOptions?.filters || []).map((filter) => ({ value: filter.value, label: filter.label }));
  }
  return ACTION_SUGGESTIONS;
}

function createIntentToken(section: IntentSectionKey, rawLabel: string, suggestions: IntentSuggestion[]): IntentToken | null {
  const label = rawLabel.trim();
  if (!label) return null;

  const matched = suggestions.find((suggestion) => (
    suggestion.label.toLowerCase() === label.toLowerCase()
    || suggestion.value.toLowerCase() === normalizeTokenValue(label)
  ));

  return {
    type: section,
    label: matched?.label || label,
    value: matched?.value || normalizeTokenValue(label),
  };
}

function buildIntentPrompt(tokens: IntentToken[], state: NL2SQLState) {
  if (tokens.length === 0) {
    return state.originalQuery.trim() || `Analyze ${state.tableName || 'the current table'}`;
  }

  const grouped = {
    metric: [] as string[],
    dimension: [] as string[],
    period: [] as string[],
    filter: [] as string[],
    action: [] as string[],
  };

  dedupeIntentTokens(tokens).forEach((token) => {
    grouped[normalizeIntentType(token.type)].push(token.label.trim());
  });

  const normalizedActions = grouped.action.map((action) => action.toLowerCase());
  const leadVerb = normalizedActions.includes('compare')
    ? 'Compare'
    : normalizedActions.includes('trend')
      ? 'Show the trend of'
      : normalizedActions.includes('summarize')
        ? 'Summarize'
        : 'Show';
  const subject = grouped.metric.length > 0
    ? joinLabels(grouped.metric)
    : state.tableName
      ? state.tableName.replace(/_/g, ' ').toLowerCase()
      : 'the result';
  const clauses = [`${leadVerb} ${subject}`];

  if (grouped.dimension.length > 0) clauses[0] += ` by ${joinLabels(grouped.dimension)}`;
  if (grouped.period.length > 0) clauses[0] += ` for ${joinLabels(grouped.period)}`;
  if (grouped.filter.length > 0) clauses.push(`Apply filters: ${joinLabels(grouped.filter)}`);

  const supplementalActions = grouped.action
    .filter((action) => !['compare', 'trend', 'summarize'].includes(action.toLowerCase()))
    .map(describeSupplementalAction)
    .filter((action): action is string => Boolean(action));
  if (supplementalActions.length > 0) clauses.push(`Then ${joinLabels(supplementalActions)}`);

  return `${clauses.join('. ')}.`;
}

function IntentEditorCard({
  state,
  isRunningQuery,
  onRunIntentQuery,
  onUseSuggestion,
}: {
  state: NL2SQLState;
  isRunningQuery: boolean;
  onRunIntentQuery: (query: string) => void;
  onUseSuggestion: (query: string) => void;
}) {
  const [draftTokens, setDraftTokens] = useState<IntentToken[]>(() => dedupeIntentTokens(state.intentTokens));
  const [editor, setEditor] = useState<IntentEditorState>(null);
  const datalistIdBase = useId();

  const serializedSourceTokens = JSON.stringify(dedupeIntentTokens(state.intentTokens));
  const serializedDraftTokens = JSON.stringify(draftTokens);
  const hasEdits = serializedSourceTokens !== serializedDraftTokens;

  const groupedTokens = useMemo(() => {
    const grouped = {
      metric: [] as Array<{ token: IntentToken; index: number }>,
      dimension: [] as Array<{ token: IntentToken; index: number }>,
      period: [] as Array<{ token: IntentToken; index: number }>,
      filter: [] as Array<{ token: IntentToken; index: number }>,
      action: [] as Array<{ token: IntentToken; index: number }>,
    };

    draftTokens.forEach((token, index) => {
      grouped[normalizeIntentType(token.type)].push({ token, index });
    });
    return grouped;
  }, [draftTokens]);

  const draftQuery = useMemo(() => buildIntentPrompt(draftTokens, state), [draftTokens, state]);

  const saveEditorToken = () => {
    if (!editor) return;
    const suggestions = getIntentSuggestions(editor.section, state);
    const nextToken = createIntentToken(editor.section, editor.value, suggestions);
    if (!nextToken) return;

    setDraftTokens((prev) => {
      const next = [...prev];
      if (editor.index == null) next.push(nextToken);
      else next[editor.index] = nextToken;
      return dedupeIntentTokens(next);
    });
    setEditor(null);
  };

  return (
    <div className="rounded-2xl border border-app-border bg-app-surface px-3 py-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-semibold text-app-text">Edit intent</div>
          <p className="mt-1 text-xs text-app-text-muted">
            Changes build the follow-up prompt live. Run it when you are ready.
          </p>
        </div>
        {hasEdits && (
          <button
            type="button"
            onClick={() => {
              setDraftTokens(dedupeIntentTokens(state.intentTokens));
              setEditor(null);
            }}
            className="rounded-full border border-app-border px-2.5 py-1 text-[11px] text-app-text-muted transition-colors hover:text-app-text"
          >
            Reset
          </button>
        )}
      </div>

      <div className="mt-4 space-y-4">
        {INTENT_SECTION_ORDER.map((section) => {
          const meta = INTENT_SECTION_META[section];
          const items = groupedTokens[section];
          const suggestions = getIntentSuggestions(section, state);
          const editorOpen = editor?.section === section;

          return (
            <div key={section}>
              <div className="text-[11px] font-semibold uppercase tracking-wide text-app-text-muted">
                {meta.label}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {items.map(({ token, index }) => (
                  <div
                    key={`${section}-${token.value}-${index}`}
                    className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-sm ${meta.chipTone}`}
                  >
                    <button
                      type="button"
                      onClick={() => setEditor({ section, index, value: token.label })}
                      className="max-w-[180px] truncate text-left"
                      title="Edit intent token"
                    >
                      {token.label}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setDraftTokens((prev) => prev.filter((_, tokenIndex) => tokenIndex !== index));
                        setEditor((prev) => {
                          if (!prev || prev.index == null) return prev;
                          if (prev.index === index) return null;
                          if (prev.index > index) return { ...prev, index: prev.index - 1 };
                          return prev;
                        });
                      }}
                      className="text-current/70 transition-colors hover:text-current"
                      aria-label={`Remove ${token.label}`}
                    >
                      ×
                    </button>
                  </div>
                ))}

                <button
                  type="button"
                  onClick={() => setEditor({ section, index: null, value: '' })}
                  className="rounded-full border border-dashed border-app-border px-3 py-1 text-sm text-app-text-muted transition-colors hover:border-app-accent/40 hover:text-app-text"
                >
                  {meta.addLabel}
                </button>
              </div>

              {editorOpen && (
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <input
                    value={editor.value}
                    onChange={(event) => {
                      const nextValue = event.target.value;
                      setEditor((prev) => (prev ? { ...prev, value: nextValue } : prev));
                    }}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        event.preventDefault();
                        saveEditorToken();
                      }
                      if (event.key === 'Escape') {
                        event.preventDefault();
                        setEditor(null);
                      }
                    }}
                    list={`${datalistIdBase}-${section}`}
                    placeholder={meta.placeholder}
                    className="min-w-[220px] flex-1 rounded-xl border border-app-border bg-app-bg px-3 py-2 text-sm text-app-text outline-none transition-colors focus:border-app-accent/50"
                    autoFocus
                  />
                  <datalist id={`${datalistIdBase}-${section}`}>
                    {suggestions.map((suggestion) => (
                      <option key={`${section}-${suggestion.value}`} value={suggestion.label} />
                    ))}
                  </datalist>
                  <button
                    type="button"
                    onClick={saveEditorToken}
                    className="rounded-xl bg-app-accent px-3 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90"
                  >
                    Save
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditor(null)}
                    className="rounded-xl border border-app-border px-3 py-2 text-sm text-app-text-muted transition-colors hover:text-app-text"
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="mt-4 rounded-2xl border border-app-border bg-app-bg/70 px-3 py-3">
        <div className="text-[11px] font-semibold uppercase tracking-wide text-app-text-muted">Follow-up prompt</div>
        <p className="mt-1 text-sm text-app-text">{draftQuery}</p>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => onRunIntentQuery(draftQuery)}
          disabled={isRunningQuery || !draftQuery.trim()}
          className="rounded-xl bg-app-accent px-3 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {isRunningQuery ? 'Running...' : 'Run follow-up'}
        </button>
        <button
          type="button"
          onClick={() => onUseSuggestion(draftQuery)}
          disabled={!draftQuery.trim()}
          className="rounded-xl border border-app-border px-3 py-2 text-sm text-app-text transition-colors hover:bg-app-bg disabled:cursor-not-allowed disabled:opacity-60"
        >
          Use in composer
        </button>
      </div>
    </div>
  );
}

export default function SchemaPanel({
  state,
  isRunningQuery,
  streamPhase,
  streamTools,
  pendingApproval,
  onTogglePanel,
  onSelectTab,
  onRunIntentQuery,
  onUseSuggestion,
}: {
  state: NL2SQLState;
  isRunningQuery: boolean;
  streamPhase: string | null;
  streamTools: StreamToolRun[];
  pendingApproval: PendingApproval;
  onTogglePanel?: () => void;
  onSelectTab: (tab: NL2SQLState['activeTab']) => void;
  onRunIntentQuery: (query: string) => void;
  onUseSuggestion: (query: string) => void;
}) {
  const lineageStages = buildLineageStages(state);
  const lineageDurationLabel = getLineageDurationLabel(state);
  const lineageToolLabel = getFriendlyToolLabel(
    [...state.lineage].reverse().find((entry) => entry.kind === 'sql_execution')?.tool_name || state.detectedToolName,
  );
  const lineageFooter = [lineageToolLabel, lineageDurationLabel ? `${lineageDurationLabel} end-to-end` : null]
    .filter(Boolean)
    .join(' · ');
  const refinedSuggestionGroups = useMemo(
    () => buildRefinedSuggestionGroups(state),
    [state],
  );
  const intentEditorKey = `${state.originalQuery}::${dedupeIntentTokens(state.intentTokens)
    .map((token) => `${token.type}:${token.value}:${token.label}`)
    .join('|')}`;
  const chartMax = state.chartData.reduce((max, item) => Math.max(max, Math.abs(item.value)), 0);
  const hasChartSeries = state.chartData.some((item) => Boolean(item.seriesName));
  const chartGroups = hasChartSeries
    ? state.chartData.reduce<Array<{ groupName: string; items: NL2SQLState['chartData'] }>>((groups, item) => {
      const groupName = item.groupName || item.name;
      const existing = groups.find((group) => group.groupName === groupName);
      if (existing) {
        existing.items.push(item);
        return groups;
      }
      groups.push({ groupName, items: [item] });
      return groups;
    }, [])
    : [];
  const selectedCandidate = state.tableCandidates.find((candidate) => candidate.table_name === state.tableName)
    ?? (state.tableName
      ? {
        table_name: state.tableName,
        similarity_score: null,
        reasoning: null,
        object_type: null,
      }
      : null)
    ?? state.tableCandidates[0];
  const workingTables = state.workingTables.length > 0
    ? state.workingTables
    : selectedCandidate
      ? [{
        ...selectedCandidate,
        role: 'primary',
        metadata_loaded: state.metadataColumns.length > 0,
        sample_checked: state.sampleColumns.length > 0,
        sql_used: Boolean(state.sql.trim()),
      }]
      : [];
  const workingTableKeys = new Set(workingTables.map((table) => table.table_name.toUpperCase()));
  const alternativeCandidates = state.tableCandidates.filter((candidate) => !workingTableKeys.has(candidate.table_name.toUpperCase()));
  const getSelectionSignals = (table: typeof workingTables[number]) => ([
    { label: getWorkingTableRoleLabel(table.role), tone: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
    ...(table.metadata_loaded
      ? [{ label: 'Metadata loaded', tone: 'border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300' }]
      : []),
    ...(table.sample_checked
      ? [{ label: 'Sample checked', tone: 'border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300' }]
      : []),
    ...(table.sql_used
      ? [{ label: 'Used in SQL', tone: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300' }]
      : []),
  ]);
  const timelineSteps = streamTools.length > 0
    ? streamTools.map((tool) => ({
      key: tool.key,
      name: tool.name,
      status: tool.status,
      detail: `${tool.mode || tool.phase}${typeof tool.durationMs === 'number' ? ` · ${Math.round(tool.durationMs)} ms` : ''}`,
    }))
    : state.lineage.map((entry, index) => ({
      key: `${entry.kind}-${entry.tool_name}-${index}`,
      name: entry.label || entry.tool_name,
      status: 'completed' as const,
      detail: entry.tool_name,
    }));
  const statusTone =
    state.runStatus === 'error'
      ? 'border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300'
      : state.runStatus === 'running'
        ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
        : 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300';
  const runSummaryText = getRunSummaryText(state, streamPhase, Boolean(pendingApproval));

  return (
    <aside className="h-full overflow-y-auto border-l border-app-border bg-app-bg/70">
      <div className="border-b border-app-border bg-app-surface/50 px-4">
        <div className="flex items-center justify-between gap-3">
          <div className="flex gap-5 overflow-x-auto">
            {TABS.map((tab) => (
              <button
                key={tab.key}
                type="button"
                onClick={() => onSelectTab(tab.key)}
                className={`border-b-2 px-0 py-3 text-sm transition-colors ${
                  state.activeTab === tab.key
                    ? 'border-app-accent text-app-text'
                    : 'border-transparent text-app-text-muted hover:text-app-text'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
          {onTogglePanel && (
            <button
              type="button"
              onClick={onTogglePanel}
              className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border border-app-border bg-app-bg px-3 text-xs font-medium text-app-text-muted transition-colors hover:border-app-accent/30 hover:text-app-text"
              aria-label="Hide analysis panel"
              title="Hide analysis panel"
            >
              <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
              </svg>
              <span>Hide</span>
            </button>
          )}
        </div>
      </div>

      <div className="p-4 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-app-text">
            {state.originalQuery || state.tableName || 'NL2SQL context'}
          </h2>
          {state.schemaOptions?.source && (
            <div className="mt-2 inline-flex rounded-full border border-app-border bg-app-surface px-2 py-1 text-[11px] text-app-text-muted">
              {state.schemaOptions.source === 'live_mcp' ? 'Live MCP metadata' : 'Fallback schema'}
            </div>
          )}
        </div>

        {state.activeTab === 'overview' && (
          <section className="space-y-4">
            <div className="flex items-center justify-between gap-3 rounded-2xl border border-app-border bg-app-surface px-3 py-3">
              <div>
                <div className="text-[11px] uppercase tracking-[0.2em] text-app-text-muted">NL2SQL run</div>
                <p className="mt-1 text-xs text-app-text-muted">
                  {runSummaryText}
                </p>
              </div>
              <span className={`rounded-full border px-2.5 py-1 text-[11px] font-medium capitalize ${statusTone}`}>
                {state.runStatus}
              </span>
            </div>

            {state.subjectArea?.subject_area_name && (
              <section className="rounded-2xl border border-app-border bg-app-surface p-3">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-app-text">Subject-area routing</h3>
                  <div className="flex flex-wrap items-center justify-end gap-1.5">
                    {formatConfidence(state.subjectArea.confidence) && (
                      <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-1 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                        {formatConfidence(state.subjectArea.confidence)}
                      </span>
                    )}
                    {state.subjectArea.ambiguous && (
                      <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                        Ambiguous
                      </span>
                    )}
                  </div>
                </div>
                <div className="mt-3 rounded-xl border border-app-border bg-app-bg px-3 py-3">
                  <div className="text-base font-semibold text-app-text">{state.subjectArea.subject_area_name}</div>
                  {state.subjectArea.reasoning && (
                    <p className="mt-1 text-xs text-app-text-muted whitespace-normal [overflow-wrap:anywhere]">
                      {state.subjectArea.reasoning}
                    </p>
                  )}
                  {state.subjectArea.matched_signals.length > 0 && (
                    <div className="mt-3">
                      <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Matched signals</div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {state.subjectArea.matched_signals.map((signal) => (
                          <span key={signal} className="rounded-full border border-app-border bg-app-surface px-2 py-1 text-[11px] text-app-text">
                            {signal}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {state.subjectArea.candidates.length > 1 && (
                    <div className="mt-3">
                      <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Other candidates</div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {state.subjectArea.candidates.slice(1).map((candidate) => (
                          <span key={candidate.subject_area_name} className="rounded-full border border-app-border bg-app-surface px-2 py-1 text-[11px] text-app-text">
                            {candidate.subject_area_name}
                            {typeof candidate.confidence === 'number' ? ` (${Math.round(candidate.confidence * 100)}%)` : ''}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </section>
            )}

            {state.metrics.length > 0 && (
              <section className="grid grid-cols-1 gap-2">
                {state.metrics.map((metric) => (
                  <div key={`${metric.label}-${metric.value}`} className="min-w-0 rounded-2xl border border-app-border bg-app-surface px-3 py-2">
                    <div className="text-[11px] uppercase tracking-wide text-app-text-muted">{metric.label}</div>
                    <div className="mt-1 break-words text-lg font-semibold text-app-text">{metric.value}</div>
                    <div className="break-words text-xs text-app-text-muted">{metric.sub}</div>
                  </div>
                ))}
              </section>
            )}

            <section className="rounded-2xl border border-app-border bg-app-surface p-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-app-text">Result chart</h3>
                <span className="text-[11px] text-app-text-muted">{state.chartData.length} bars</span>
              </div>
              {state.chartData.length === 0 ? (
                <p className="mt-2 text-xs text-app-text-muted">Chart data will appear after SQL results are normalized.</p>
              ) : hasChartSeries ? (
                <div className="mt-3 space-y-3">
                  {chartGroups.map((group) => (
                    <div key={group.groupName} className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                      <div className="text-sm font-medium text-app-text whitespace-normal [overflow-wrap:anywhere]">
                        {group.groupName}
                      </div>
                      <div className="mt-2 space-y-2">
                        {group.items.map((item) => {
                          const pct = chartMax > 0 ? Math.max(6, Math.round((Math.abs(item.value) / chartMax) * 100)) : 0;
                          return (
                            <div key={`${item.displayName || item.name}-${item.value}`} className="space-y-1">
                              <div className="flex items-center justify-between gap-2 text-xs">
                                <div className="flex min-w-0 items-center gap-2">
                                  <span className="rounded-full border border-app-border bg-app-surface px-2 py-0.5 text-[11px] text-app-text-muted">
                                    {item.seriesName || 'Value'}
                                  </span>
                                </div>
                                <span className={item.isNegative ? 'text-red-600 dark:text-red-400' : 'text-app-text-muted'}>
                                  {item.value.toLocaleString()}
                                </span>
                              </div>
                              <div className="h-2 overflow-hidden rounded-full bg-app-border/60">
                                <div
                                  className={`h-full rounded-full ${item.isNegative ? 'bg-red-500' : 'bg-app-accent'}`}
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="mt-3 space-y-2">
                  {state.chartData.map((item) => {
                    const pct = chartMax > 0 ? Math.max(6, Math.round((Math.abs(item.value) / chartMax) * 100)) : 0;
                    return (
                      <div key={`${item.name}-${item.value}`} className="space-y-1">
                        <div className="flex items-start justify-between gap-2 text-xs">
                          <span className="min-w-0 flex-1 whitespace-normal text-app-text [overflow-wrap:anywhere]">
                            {item.name}
                          </span>
                          <span className={item.isNegative ? 'text-red-600 dark:text-red-400' : 'text-app-text-muted'}>
                            {item.value.toLocaleString()}
                          </span>
                        </div>
                        <div className="h-2 overflow-hidden rounded-full bg-app-border/60">
                          <div
                            className={`h-full rounded-full ${item.isNegative ? 'bg-red-500' : 'bg-app-accent'}`}
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            <section className="rounded-2xl border border-app-border bg-app-surface p-3">
              <h3 className="text-sm font-semibold text-app-text">Anomalies</h3>
              {state.anomalies.length === 0 ? (
                <p className="mt-2 text-xs text-app-text-muted">No anomalies flagged yet.</p>
              ) : (
                <div className="mt-3 space-y-2">
                  {state.anomalies.map((anomaly, index) => (
                    <div key={`${anomaly.entityName}-${index}`} className="min-w-0 rounded-xl border border-app-border bg-app-bg px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0 flex-1 text-sm font-medium text-app-text whitespace-normal [overflow-wrap:anywhere]">
                          {anomaly.entityName}
                        </div>
                        <span className={`shrink-0 text-[11px] uppercase tracking-wide ${
                          anomaly.severity === 'warn'
                            ? 'text-amber-600 dark:text-amber-400'
                            : 'text-sky-600 dark:text-sky-400'
                        }`}>
                          {anomaly.severity}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-app-text-muted whitespace-normal [overflow-wrap:anywhere]">{anomaly.message}</p>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="rounded-2xl border border-app-border bg-app-surface p-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-app-text">Table selection</h3>
                <span className="text-[11px] text-app-text-muted">
                  {workingTables.length > 0 ? `${workingTables.length} in use` : 'Pending'}
                </span>
              </div>
              {workingTables.length === 0 ? (
                <p className="mt-2 text-xs text-app-text-muted">A working table will appear after schema search and metadata inspection.</p>
              ) : (
                <div className="mt-3 space-y-3">
                  <p className="text-xs text-app-text-muted">
                    This run used {workingTables.length === 1 ? '1 working table' : `${workingTables.length} working tables`} across metadata inspection and SQL execution.
                  </p>
                  {workingTables.map((table) => (
                    <div key={table.table_name} className="min-w-0 rounded-xl border border-app-border bg-app-bg px-3 py-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="text-sm font-medium text-app-text whitespace-normal [overflow-wrap:anywhere]">{table.table_name}</div>
                          {table.object_type && (
                            <div className="mt-1 text-[11px] uppercase tracking-wide text-app-text-muted">
                              {table.object_type}
                            </div>
                          )}
                        </div>
                        {typeof table.similarity_score === 'number' && (
                          <div className="shrink-0 text-[11px] text-app-text-muted">
                            {(table.similarity_score * 100).toFixed(0)}%
                          </div>
                        )}
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {getSelectionSignals(table).map((signal) => (
                          <span
                            key={`${table.table_name}-${signal.label}`}
                            className={`rounded-full border px-2 py-1 text-[11px] font-medium ${signal.tone}`}
                          >
                            {signal.label}
                          </span>
                        ))}
                      </div>
                      {table.reasoning && (
                        <p className="mt-2 text-xs text-app-text-muted whitespace-normal [overflow-wrap:anywhere]">{table.reasoning}</p>
                      )}
                    </div>
                  ))}

                  {state.samplePreviews.length > 0 && (
                    <div className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                      <div className="flex items-center justify-between gap-2">
                        <div className="text-sm font-semibold text-app-text">Sample-value preview</div>
                        <span className="text-[11px] text-app-text-muted">
                          {state.samplePreviews.length} table{state.samplePreviews.length === 1 ? '' : 's'}
                        </span>
                      </div>
                      <div className="mt-3 space-y-3">
                        {state.samplePreviews.map((preview) => (
                          <div key={preview.table_name} className="min-w-0 rounded-xl border border-app-border bg-app-surface px-3 py-3">
                            <div className="flex items-center justify-between gap-2">
                              <div className="min-w-0 text-sm font-medium text-app-text whitespace-normal [overflow-wrap:anywhere]">
                                {preview.table_name}
                              </div>
                              {typeof preview.row_count === 'number' && (
                                <span className="shrink-0 text-[11px] text-app-text-muted">{preview.row_count} rows</span>
                              )}
                            </div>
                            <div className="mt-2 space-y-2">
                              {preview.fields.map((field) => (
                                <div key={`${preview.table_name}-${field.column_name}`}>
                                  <div className="text-[11px] uppercase tracking-wide text-app-text-muted">{field.column_name}</div>
                                  <div className="mt-1 flex flex-wrap gap-1.5">
                                    {field.values.map((value) => (
                                      <span key={`${field.column_name}-${value}`} className="rounded-full border border-app-border bg-app-bg px-2 py-1 text-[11px] text-app-text">
                                        {value}
                                      </span>
                                    ))}
                                  </div>
                                  {Number(field.total_distinct_values || 0) > field.values.length && (
                                    <div className="mt-1 text-[11px] text-app-text-muted">
                                      Showing first {Math.min(field.values.length, SAMPLE_VALUE_PREVIEW_LIMIT)} of {field.total_distinct_values} values.
                                    </div>
                                  )}
                                </div>
                              ))}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {alternativeCandidates.length > 0 && (
                    <div>
                      <div className="flex items-center justify-between">
                        <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Alternatives</div>
                        <div className="text-[11px] text-app-text-muted">{alternativeCandidates.length}</div>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {alternativeCandidates.slice(0, 4).map((candidate) => (
                          <span
                            key={candidate.table_name}
                            className="rounded-full border border-app-border bg-app-bg px-2 py-1 text-[11px] text-app-text"
                          >
                            {candidate.table_name}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>

            <IntentEditorCard
              key={intentEditorKey}
              state={state}
              isRunningQuery={isRunningQuery}
              onRunIntentQuery={onRunIntentQuery}
              onUseSuggestion={onUseSuggestion}
            />

            <section className="rounded-2xl border border-app-border bg-app-surface p-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-app-text">Step timeline</h3>
                <span className="text-[11px] text-app-text-muted">{timelineSteps.length} steps</span>
              </div>
              {timelineSteps.length === 0 ? (
                <p className="mt-2 text-xs text-app-text-muted">No NL2SQL-specific steps have been captured yet.</p>
              ) : (
                <div className="mt-3 space-y-2">
                  {timelineSteps.map((tool, index) => (
                    <div key={tool.key} className="flex items-start gap-3">
                      <div className={`mt-0.5 h-2.5 w-2.5 rounded-full ${
                        tool.status === 'error'
                          ? 'bg-red-500'
                          : tool.status === 'running'
                            ? 'bg-amber-500'
                            : 'bg-emerald-500'
                      }`} />
                      <div className="min-w-0 flex-1">
                        <div className="text-sm text-app-text whitespace-normal [overflow-wrap:anywhere]">
                          {index + 1}. {tool.name}
                        </div>
                        <div className="text-[11px] text-app-text-muted whitespace-normal [overflow-wrap:anywhere]">
                          {tool.detail}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {state.analysisInsights && (
              <section className="rounded-2xl border border-app-border bg-app-surface p-3">
                <h3 className="text-sm font-semibold text-app-text">Insight briefing</h3>
                <div className="mt-3 space-y-3">
                  {state.analysisInsights.overview.length > 0 && (
                    <div className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                      <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Overview</div>
                      <ul className="mt-2 space-y-1 text-sm text-app-text">
                        {state.analysisInsights.overview.slice(0, 3).map((item) => (
                          <li key={item} className="whitespace-normal [overflow-wrap:anywhere]">{item}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {(state.analysisInsights.trends.length > 0 || state.analysisInsights.correlations.length > 0) && (
                    <div className="grid grid-cols-1 gap-2">
                      {state.analysisInsights.trends.length > 0 && (
                        <div className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                          <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Trends</div>
                          <ul className="mt-2 space-y-1 text-xs text-app-text-muted">
                            {state.analysisInsights.trends.slice(0, 3).map((item) => (
                              <li key={item} className="whitespace-normal [overflow-wrap:anywhere]">{item}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {state.analysisInsights.correlations.length > 0 && (
                        <div className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                          <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Correlations</div>
                          <ul className="mt-2 space-y-1 text-xs text-app-text-muted">
                            {state.analysisInsights.correlations.slice(0, 3).map((item) => (
                              <li key={item} className="whitespace-normal [overflow-wrap:anywhere]">{item}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                  {(state.analysisInsights.statistics.length > 0 || state.analysisInsights.anomalies.length > 0) && (
                    <div className="grid grid-cols-1 gap-2">
                      {state.analysisInsights.statistics.length > 0 && (
                        <div className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                          <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Statistic highlights</div>
                          <ul className="mt-2 space-y-1 text-xs text-app-text-muted">
                            {state.analysisInsights.statistics.slice(0, 3).map((item) => (
                              <li key={item} className="whitespace-normal [overflow-wrap:anywhere]">{item}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {state.analysisInsights.anomalies.length > 0 && (
                        <div className="rounded-xl border border-app-border bg-app-bg px-3 py-3">
                          <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Analytical anomalies</div>
                          <ul className="mt-2 space-y-1 text-xs text-app-text-muted">
                            {state.analysisInsights.anomalies.slice(0, 3).map((item) => (
                              <li key={item} className="whitespace-normal [overflow-wrap:anywhere]">{item}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </section>
            )}

            {pendingApproval && (
              <section className="rounded-2xl border border-amber-500/60 bg-amber-50/80 px-3 py-3 dark:bg-amber-950/20">
                <div className="text-sm font-semibold text-amber-900 dark:text-amber-100">Action gate</div>
                <p className="mt-1 text-xs text-amber-800 dark:text-amber-200">
                  Pending approval for <span className="font-mono">{pendingApproval.toolName}</span>.
                </p>
                <div className="mt-2 text-[11px] text-amber-700 dark:text-amber-300">
                  Use the approval card in the chat pane to {pendingApproval.primaryLabel.toLowerCase()} or {pendingApproval.secondaryLabel.toLowerCase()}.
                </div>
              </section>
            )}
          </section>
        )}

        {state.activeTab === 'schema' && (
          <section className="space-y-4">
            {state.tableCandidates.length > 0 && (
              <div>
                <div className="flex items-center justify-between">
                  <div className="text-xs font-semibold text-app-text">Candidate tables</div>
                  <div className="text-[11px] text-app-text-muted">{state.tableCandidates.length} found</div>
                </div>
                <div className="mt-2 space-y-2">
                  {state.tableCandidates.slice(0, 4).map((candidate) => (
                    <div key={candidate.table_name} className="rounded-xl border border-app-border bg-app-surface px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <div className="text-xs font-medium text-app-text">{candidate.table_name}</div>
                        {typeof candidate.similarity_score === 'number' && (
                          <div className="text-[11px] text-app-text-muted">
                            {(candidate.similarity_score * 100).toFixed(0)}%
                          </div>
                        )}
                      </div>
                      {candidate.object_type && (
                        <div className="mt-1 text-[11px] uppercase tracking-wide text-app-text-muted">
                          {candidate.object_type}
                        </div>
                      )}
                      {candidate.reasoning && (
                        <p className="mt-1 text-[11px] text-app-text-muted">{candidate.reasoning}</p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {state.schemaOptions && (
              <div className="space-y-3">
                <div>
                  <div className="text-xs font-semibold text-app-text">Metrics</div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {state.schemaOptions.metrics.map((metric) => (
                      <span key={metric.value} className="rounded-full bg-app-surface px-2 py-1 text-[11px] text-app-text">
                        {metric.label}
                      </span>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="text-xs font-semibold text-app-text">Dimensions</div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {state.schemaOptions.dimensions.map((dimension) => (
                      <span key={dimension.value} className="rounded-full bg-app-surface px-2 py-1 text-[11px] text-app-text">
                        {dimension.label}
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            )}

            <div>
              <div className="text-xs font-semibold text-app-text">Columns</div>
              <div className="mt-2 space-y-2">
                {(state.metadataColumns.length > 0
                  ? state.metadataColumns
                  : state.schemaOptions?.columns || []
                ).slice(0, 20).map((column) => (
                  <div key={column.name} className="rounded-xl border border-app-border bg-app-surface px-3 py-2">
                    <div className="text-xs font-medium text-app-text">{column.name}</div>
                    {column.type && <div className="text-[11px] text-app-text-muted">{column.type}</div>}
                  </div>
                ))}
                {state.sampleColumns.length > 0 && (
                  <div className="rounded-xl border border-app-border bg-app-surface px-3 py-2">
                    <div className="text-xs font-medium text-app-text">Sample columns</div>
                    <div className="mt-1 text-[11px] text-app-text-muted">
                      {state.sampleColumns.join(', ')}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </section>
        )}

        {state.activeTab === 'lineage' && (
          <section className="space-y-3">
            {lineageStages.length === 0 ? (
              <p className="text-xs text-app-text-muted">Lineage will populate as NL2SQL tools complete.</p>
            ) : (
              <div>
                <p className="text-sm text-app-text-muted">How this result was derived</p>
                <div className="mt-3 rounded-2xl border border-app-border bg-app-surface px-3 py-3">
                  <div className="space-y-2.5">
                    {lineageStages.map((stage, index) => (
                      <div key={stage.key}>
                        <div className="flex flex-wrap items-center gap-2 text-app-text-muted">
                          <LineageChip>{stage.primary}</LineageChip>
                          <span className="text-sm leading-none" aria-hidden="true">&rarr;</span>
                          <LineageChip>{stage.secondary}</LineageChip>
                        </div>
                        {index < lineageStages.length - 1 && (
                          <div className="ml-5 mt-1 text-sm leading-none text-app-text-muted" aria-hidden="true">&darr;</div>
                        )}
                      </div>
                    ))}
                  </div>

                  {lineageFooter && (
                    <p className="mt-4 text-[11px] text-app-text-muted">{lineageFooter}</p>
                  )}
                </div>
              </div>
            )}
          </section>
        )}

        {state.activeTab === 'suggest' && (
          <section className="space-y-2">
            {refinedSuggestionGroups.length === 0 ? (
              <p className="text-xs text-app-text-muted">Suggested follow-up questions will appear here.</p>
            ) : (
              refinedSuggestionGroups.map((group) => (
                <div key={group.title} className="rounded-2xl border border-app-border bg-app-surface px-3 py-3">
                  <div className="text-sm font-semibold text-app-text">{group.title}</div>
                  {group.description && (
                    <p className="mt-1 text-xs text-app-text-muted">{group.description}</p>
                  )}
                  <div className="mt-3 space-y-2">
                    {group.items.map((suggestion, index) => (
                      <button
                        key={`${group.title}-${suggestion}-${index}`}
                        type="button"
                        onClick={() => onUseSuggestion(suggestion)}
                        className="w-full rounded-xl border border-app-border bg-app-bg px-3 py-2 text-left text-sm text-app-text transition-colors hover:bg-app-selected-bg"
                      >
                        {suggestion}
                      </button>
                    ))}
                  </div>
                </div>
              ))
            )}
          </section>
        )}
      </div>
    </aside>
  );
}
