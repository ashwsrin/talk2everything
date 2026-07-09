'use client';

export type AnswerTraceStep = {
  id?: string;
  kind?: string;
  title: string;
  detail?: string | null;
  status?: 'running' | 'completed' | 'error' | string;
  visibility?: 'business' | 'technical' | 'internal' | string;
};

export type AnswerTrace = {
  version?: number;
  answer_kind?: 'query' | 'tool_assisted' | 'supervised' | 'delegated' | 'model_only' | string;
  run_id?: string | null;
  mode?: string | null;
  status?: 'running' | 'completed' | 'error' | string;
  summary?: string | null;
  steps?: AnswerTraceStep[];
  assumptions?: string[];
  caveats?: string[];
  sources?: Array<{ label: string; as_of?: string | null }>;
  suggestions?: string[];
  query_semantics?: {
    version?: number;
    kind?: string;
    measure?: { label?: string; definition?: string; aggregation?: string; formula?: string };
    dimensions?: Array<{ label?: string; definition?: string; role?: string }>;
    filters?: Array<{ label?: string; operator?: string; value?: string }>;
    grain?: string;
    joins?: Array<{ count?: number; purpose?: string }>;
    safeguards?: string[];
    validation?: { metadata_used?: boolean; source_count?: number; result_row_count?: number };
  };
};

type LiveTool = {
  key: string;
  name: string;
  status: 'running' | 'completed' | 'error';
};

function friendlyLiveStep(name: string): string {
  const value = String(name || '').toLowerCase();
  if (value.includes('determine_subject_area') || value.includes('list_subject_areas')) return 'Understanding the business question';
  if (value.includes('search_schema')) return 'Locating the relevant business data';
  if (value.includes('table_metadata')) return 'Checking the available data fields';
  if (value.includes('sample_data')) return 'Validating available values';
  if (value.includes('execute_read_only_sql') || value.includes('execute_sql')) return 'Calculating the result';
  if (value.includes('analy')) return 'Reviewing the result for insights';
  if (value.includes('vega') || value.includes('visual') || value.includes('chart')) return 'Preparing the visualization';
  if (value.includes('search') || value.includes('web')) return 'Checking connected sources';
  if (value.startsWith('delegate_to_')) return 'Coordinating a specialist capability';
  if (value.includes('email') || value.includes('message') || value.includes('notify')) return 'Completing the requested action';
  return 'Using a connected capability';
}

function phaseLabel(phase?: string | null): string {
  if (phase === 'delegating') return 'Coordinating the right capability';
  if (phase === 'running') return 'Working with connected business data';
  if (phase === 'finalizing') return 'Preparing the answer';
  return 'Understanding the request';
}

function StepIcon({ status }: { status?: string }) {
  if (status === 'error') {
    return (
      <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-red-500/12 text-[10px] font-bold text-red-600 dark:text-red-300">!</span>
    );
  }
  if (status === 'running') {
    return <span className="mt-0.5 h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-app-accent/25 border-t-app-accent" />;
  }
  return (
    <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-emerald-500/12 text-emerald-700 dark:text-emerald-300">
      <svg className="h-2.5 w-2.5" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2.5">
        <path d="m4 10 4 4 8-9" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </span>
  );
}

export function LiveAnswerTrace({ phase, tools }: { phase?: string | null; tools: LiveTool[] }) {
  const visibleTools = tools.slice(-4);
  return (
    <div className="mt-2 w-full rounded-xl border border-app-accent/15 bg-app-accent/[0.035] px-3 py-2.5" role="status" aria-live="polite">
      <div className="flex items-center gap-2 text-xs font-medium text-app-text">
        <span className="h-2 w-2 animate-pulse rounded-full bg-app-accent" />
        Working on your answer…
      </div>
      <div className="mt-2 space-y-1.5">
        {visibleTools.length === 0 ? (
          <div className="flex items-start gap-2 text-xs text-app-text-muted">
            <StepIcon status="running" />
            <span>{phaseLabel(phase)}</span>
          </div>
        ) : visibleTools.map((tool) => (
          <div key={tool.key} className="flex items-start gap-2 text-xs text-app-text-muted">
            <StepIcon status={tool.status} />
            <span>{friendlyLiveStep(tool.name)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function AnswerTraceDisclosure({
  trace,
  onShowTechnicalDetails,
}: {
  trace: AnswerTrace;
  onShowTechnicalDetails?: () => void;
}) {
  const steps = Array.isArray(trace.steps)
    ? trace.steps.filter((step) => step && step.visibility !== 'internal' && step.visibility !== 'technical' && step.title)
    : [];
  const assumptions = Array.isArray(trace.assumptions) ? trace.assumptions.filter(Boolean) : [];
  const caveats = Array.isArray(trace.caveats) ? trace.caveats.filter(Boolean) : [];
  const sources = Array.isArray(trace.sources) ? trace.sources.filter((source) => source?.label) : [];
  const semantics = trace.query_semantics;
  const semanticFacts = semantics ? [
    semantics.measure?.formula
      ? { label: 'Business formula', value: semantics.measure.formula }
      : semantics.measure?.definition
        ? { label: 'Metric definition', value: semantics.measure.definition }
        : null,
    semantics.grain ? { label: 'Result grouping', value: semantics.grain } : null,
    Array.isArray(semantics.filters) && semantics.filters.length > 0
      ? {
          label: 'Filters applied',
          value: semantics.filters
            .filter((item) => item?.label && item?.value)
            .map((item) => `${item.label}: ${item.value}`)
            .join(' · '),
        }
      : null,
    Array.isArray(semantics.joins) && semantics.joins.length > 0
      ? { label: 'Data combination', value: semantics.joins.map((item) => item?.purpose).filter(Boolean).join(' ') }
      : null,
    Array.isArray(semantics.safeguards) && semantics.safeguards.length > 0
      ? { label: 'Calculation checks', value: semantics.safeguards.join(' ') }
      : null,
  ].filter((item): item is { label: string; value: string } => Boolean(item?.value)) : [];

  if (steps.length === 0 && !trace.summary && assumptions.length === 0 && caveats.length === 0) return null;

  return (
    <details className="group/trace mt-2 w-full rounded-xl border border-app-border/80 bg-app-surface/55 open:bg-app-surface/80">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2.5 text-xs font-medium text-app-text-muted transition-colors hover:text-app-text [&::-webkit-details-marker]:hidden">
        <span className="flex h-5 w-5 items-center justify-center rounded-full bg-app-accent/10 text-app-accent">
          <svg className="h-3 w-3" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d="M4 5h12M4 10h8M4 15h5" strokeLinecap="round" />
          </svg>
        </span>
        <span className="text-app-text">How this answer was produced</span>
        {steps.length > 0 && <span>· {steps.length} {steps.length === 1 ? 'step' : 'steps'}</span>}
        <svg className="ml-auto h-3.5 w-3.5 transition-transform group-open/trace:rotate-180" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="m5 7.5 5 5 5-5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </summary>

      <div className="border-t border-app-border/70 px-3 pb-3 pt-3">
        {trace.summary && <p className="text-xs leading-5 text-app-text-muted">{trace.summary}</p>}

        {steps.length > 0 && (
          <ol className="mt-3 space-y-2.5">
            {steps.map((step, index) => (
              <li key={step.id || `${step.title}-${index}`} className="flex items-start gap-2.5">
                <StepIcon status={step.status || 'completed'} />
                <div className="min-w-0">
                  <div className="text-xs font-medium text-app-text">{step.title}</div>
                  {step.detail && <p className="mt-0.5 text-[11px] leading-4 text-app-text-muted">{step.detail}</p>}
                </div>
              </li>
            ))}
          </ol>
        )}

        {semanticFacts.length > 0 && (
          <div className="mt-3 rounded-lg border border-app-border/70 bg-app-bg/45 px-2.5 py-2.5">
            <div className="text-[10px] font-semibold uppercase tracking-wide text-app-text-muted">Business logic used</div>
            <dl className="mt-2 grid gap-x-4 gap-y-2 sm:grid-cols-2">
              {semanticFacts.map((fact) => (
                <div key={fact.label} className="min-w-0">
                  <dt className="text-[10px] font-medium text-app-text-muted">{fact.label}</dt>
                  <dd className="mt-0.5 text-[11px] leading-4 text-app-text">{fact.value}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        {(assumptions.length > 0 || caveats.length > 0) && (
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {assumptions.length > 0 && (
              <div className="rounded-lg bg-app-selected-bg/45 px-2.5 py-2">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-app-text-muted">Assumptions</div>
                {assumptions.map((item) => <p key={item} className="mt-1 text-[11px] leading-4 text-app-text">{item}</p>)}
              </div>
            )}
            {caveats.length > 0 && (
              <div className="rounded-lg bg-amber-500/[0.07] px-2.5 py-2">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">Important notes</div>
                {caveats.map((item) => <p key={item} className="mt-1 text-[11px] leading-4 text-app-text">{item}</p>)}
              </div>
            )}
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {sources.map((source) => (
            <span key={source.label} className="rounded-full border border-app-border bg-app-bg px-2 py-1 text-[10px] text-app-text-muted">
              Source: {source.label}{source.as_of ? ` · ${source.as_of}` : ''}
            </span>
          ))}
          {onShowTechnicalDetails && (
            <button
              type="button"
              onClick={onShowTechnicalDetails}
              className="ml-auto text-[11px] font-medium text-app-text-muted underline decoration-app-border underline-offset-2 transition-colors hover:text-app-accent"
            >
              View technical details
            </button>
          )}
        </div>
      </div>
    </details>
  );
}

export function FollowUpQuestions({
  suggestions,
  onUseSuggestion,
}: {
  suggestions: string[];
  onUseSuggestion: (suggestion: string) => void;
}) {
  const items = [...new Set(suggestions.map((item) => String(item || '').trim()).filter(Boolean))].slice(0, 3);
  if (items.length === 0) return null;

  return (
    <div className="mt-2 w-full" aria-label="Suggested follow-up questions">
      <div className="mb-1.5 px-0.5 text-[10px] font-semibold uppercase tracking-wide text-app-text-muted">Suggested follow-ups</div>
      <div className="flex flex-wrap gap-1.5">
        {items.map((suggestion) => (
          <button
            key={suggestion}
            type="button"
            onClick={() => onUseSuggestion(suggestion)}
            className="rounded-full border border-app-border bg-app-surface/70 px-3 py-1.5 text-left text-xs text-app-text transition-colors hover:border-app-accent/35 hover:bg-app-accent/[0.055] hover:text-app-accent"
          >
            {suggestion}
          </button>
        ))}
      </div>
    </div>
  );
}
