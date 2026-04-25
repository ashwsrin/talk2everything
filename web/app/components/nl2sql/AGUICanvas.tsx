'use client';

import type { NL2SQLState } from '../../../lib/agui-state';

type StreamToolRun = {
  key: string;
  name: string;
  phase: string;
  mode?: string;
  status: 'running' | 'completed' | 'error';
  startedAtMs: number;
  durationMs?: number;
}

type PendingApproval = {
  toolName: string;
  args: Record<string, unknown>;
  primaryLabel: string;
  secondaryLabel: string;
} | null;

export default function AGUICanvas({
  state,
  streamPhase,
  streamTools,
  pendingApproval,
}: {
  state: NL2SQLState;
  streamPhase: string | null;
  streamTools: StreamToolRun[];
  pendingApproval: PendingApproval;
}) {
  const getRoleLabel = (role?: string | null) => {
    const normalized = String(role || '').trim().toLowerCase()
    if (normalized === 'primary') return 'Base table'
    if (normalized === 'joined') return 'Joined'
    return 'Context'
  }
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
    { label: getRoleLabel(table.role), tone: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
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
  const runSummaryText = pendingApproval
    ? 'Waiting for approval to continue'
    : streamPhase
      ? `Phase: ${streamPhase}`
      : state.runStatus === 'finished'
        ? state.lineage.length > 0
          ? `Completed with ${state.lineage.length} structured step${state.lineage.length === 1 ? '' : 's'}`
          : 'Completed'
        : state.runStatus === 'error'
          ? 'Run ended with an error'
          : 'Waiting for structured run events';

  return (
    <aside className="h-full overflow-y-auto border-l border-app-border bg-app-surface/65 backdrop-blur-sm">
      <div className="p-4 space-y-4">
        <div>
          <div className="text-[11px] uppercase tracking-[0.2em] text-app-text-muted">Agent Canvas</div>
          <h2 className="mt-1 text-base font-semibold text-app-text">NL2SQL run</h2>
          <p className="mt-1 text-xs text-app-text-muted">
            {runSummaryText}
          </p>
        </div>

        {state.metrics.length > 0 && (
          <section className="grid grid-cols-1 gap-2">
            {state.metrics.map((metric) => (
              <div key={`${metric.label}-${metric.value}`} className="min-w-0 rounded-2xl border border-app-border bg-app-bg/70 px-3 py-2">
                <div className="text-[11px] uppercase tracking-wide text-app-text-muted">{metric.label}</div>
                <div className="mt-1 break-words text-lg font-semibold text-app-text">{metric.value}</div>
                <div className="break-words text-xs text-app-text-muted">{metric.sub}</div>
              </div>
            ))}
          </section>
        )}

        <section className="rounded-2xl border border-app-border bg-app-bg/60 p-3">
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
                <div key={table.table_name} className="min-w-0 rounded-xl border border-app-border bg-app-surface px-3 py-3">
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

              {alternativeCandidates.length > 0 && (
                <div>
                  <div className="flex items-center justify-between">
                    <div className="text-[11px] uppercase tracking-wide text-app-text-muted">Alternatives</div>
                    <div className="text-[11px] text-app-text-muted">{alternativeCandidates.length}</div>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {alternativeCandidates.slice(0, 3).map((candidate) => (
                      <span
                        key={candidate.table_name}
                        className="rounded-full border border-app-border bg-app-bg/70 px-2 py-1 text-[11px] text-app-text"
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

        <section className="rounded-2xl border border-app-border bg-app-bg/60 p-3">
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
                    <div className="text-sm text-app-text">{index + 1}. {tool.name}</div>
                    <div className="text-[11px] text-app-text-muted">{tool.detail}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="rounded-2xl border border-app-border bg-app-bg/60 p-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-app-text">Result chart</h3>
            <span className="text-[11px] text-app-text-muted">{state.chartData.length} bars</span>
          </div>
          {state.chartData.length === 0 ? (
            <p className="mt-2 text-xs text-app-text-muted">Chart data will appear after SQL results are normalized.</p>
          ) : hasChartSeries ? (
            <div className="mt-3 space-y-3">
              {chartGroups.map((group) => (
                <div key={group.groupName} className="rounded-xl border border-app-border bg-app-surface/80 px-3 py-3">
                  <div className="text-sm font-medium text-app-text">{group.groupName}</div>
                  <div className="mt-2 space-y-2">
                    {group.items.map((item) => {
                      const pct = chartMax > 0 ? Math.max(6, Math.round((Math.abs(item.value) / chartMax) * 100)) : 0;
                      return (
                        <div key={`${item.displayName || item.name}-${item.value}`} className="space-y-1">
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <div className="flex min-w-0 items-center gap-2">
                              <span className="rounded-full border border-app-border bg-app-bg px-2 py-0.5 text-[11px] text-app-text-muted">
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
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate text-app-text">{item.name}</span>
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

        <section className="rounded-2xl border border-app-border bg-app-bg/60 p-3">
          <h3 className="text-sm font-semibold text-app-text">Anomalies</h3>
          {state.anomalies.length === 0 ? (
            <p className="mt-2 text-xs text-app-text-muted">No anomalies flagged yet.</p>
          ) : (
            <div className="mt-3 space-y-2">
              {state.anomalies.map((anomaly, index) => (
                <div key={`${anomaly.entityName}-${index}`} className="min-w-0 rounded-xl border border-app-border bg-app-surface px-3 py-2">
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
      </div>
    </aside>
  );
}
