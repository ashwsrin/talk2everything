'use client';

import React, { useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import ArtifactRenderer from './ArtifactRenderer';
import VegaLiteEmbed from './VegaLiteEmbed';
import SqlSandboxPanel from './SqlSandboxPanel';
import SqlExportActions from './SqlExportActions';
import PaginatedTable from './PaginatedTable';
import ExpandableTable from './ExpandableTable';
import AnswerTraceDisclosure, { FollowUpQuestions, LiveAnswerTrace, type AnswerTrace } from './AnswerTraceDisclosure';
import CompactNL2SQLPanel from './nl2sql/CompactNL2SQLPanel';
import SchemaPanel from './nl2sql/SchemaPanel';
import { useApiConfig } from '../contexts/ApiConfigContext';
import { createEmptyNL2SQLState, ensureSelectedTableCandidate, mergeNL2SQLSnapshot, mergeWorkingTables, type NL2SQLState, type SchemaOptions, type IntentToken } from '../../lib/agui-state';
import { parseVegaLiteSpec } from '../../lib/vega-lite';

interface ChatInterfaceProps {
  conversationId: number | null;
  onConversationCreated: (conversationId: number) => void;
  refreshConversations?: () => void;
}

type PublishedAgentOption = {
  id: number;
  name: string;
  description: string;
  category: string;
};

type ClarificationOption = {
  value: string;
  label: string;
};

type MessageClarification = {
  thread_id?: string;
  clarification_id?: string;
  clarification_type?: string;
  question?: string;
  options?: ClarificationOption[];
  allow_free_text?: boolean;
  status?: 'pending' | 'resolved' | string;
  selected_value?: string;
  selected_label?: string;
  free_text?: string;
  resolved_subject_area?: string;
  resolved_timeframe?: string;
  metric_label?: string;
};

const MARKDOWN_REMARK_PLUGINS = [remarkGfm];
const PENDING_ASSISTANT_PLACEHOLDER = 'Generating response...';
const DEFAULT_SCHEMA_PANEL_WIDTH = 288;
const MIN_SCHEMA_PANEL_WIDTH = 240;
const MAX_SCHEMA_PANEL_WIDTH = 420;

const clampNumber = (value: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, value));

function buildNL2SQLStateFromArtifacts(
  artifacts: Record<string, unknown>,
  originalQuery: string,
  prevState: NL2SQLState,
): NL2SQLState {
  const nextTableName = typeof artifacts.table_name === 'string' && artifacts.table_name
    ? artifacts.table_name
    : 'AI_FCCS_RATIOS_V';
  const nextTableCandidates = Array.isArray(artifacts.table_candidates)
    ? artifacts.table_candidates as NL2SQLState['tableCandidates']
    : [];

  return {
    ...createEmptyNL2SQLState(),
    isVisible: true,
    originalQuery: originalQuery || prevState.originalQuery,
    detectedToolName: typeof artifacts.detected_tool_name === 'string' ? artifacts.detected_tool_name : null,
    runStatus: artifacts.run_status === 'error' ? 'error' : 'finished',
    sql: typeof artifacts.sql === 'string' ? artifacts.sql : '',
    tableName: nextTableName,
    subjectArea: artifacts.subject_area && typeof artifacts.subject_area === 'object'
      ? artifacts.subject_area as NL2SQLState['subjectArea']
      : null,
    tableCandidates: ensureSelectedTableCandidate(
      nextTableName,
      nextTableCandidates,
    ),
    workingTables: mergeWorkingTables(
      [],
      Array.isArray(artifacts.working_tables)
        ? artifacts.working_tables as NL2SQLState['workingTables']
        : [],
      nextTableCandidates,
      nextTableName,
    ),
    metrics: Array.isArray(artifacts.metrics) ? artifacts.metrics as NL2SQLState['metrics'] : [],
    chartData: Array.isArray(artifacts.chart_data) ? artifacts.chart_data as NL2SQLState['chartData'] : [],
    anomalies: Array.isArray(artifacts.anomalies) ? artifacts.anomalies as NL2SQLState['anomalies'] : [],
    metadataColumns: Array.isArray(artifacts.metadata_columns) ? artifacts.metadata_columns as NL2SQLState['metadataColumns'] : [],
    sampleColumns: Array.isArray(artifacts.sample_columns) ? artifacts.sample_columns as string[] : [],
    samplePreviews: Array.isArray(artifacts.sample_previews) ? artifacts.sample_previews as NL2SQLState['samplePreviews'] : [],
    analysisInsights: artifacts.analysis_insights && typeof artifacts.analysis_insights === 'object'
      ? artifacts.analysis_insights as NL2SQLState['analysisInsights']
      : null,
    suggestions: Array.isArray(artifacts.suggestions) ? artifacts.suggestions as string[] : [],
    lineage: Array.isArray(artifacts.lineage) ? artifacts.lineage as NL2SQLState['lineage'] : [],
    rowCount: typeof artifacts.row_count === 'number' ? artifacts.row_count : null,
    rowLimit: typeof artifacts.row_limit === 'number' ? artifacts.row_limit : null,
    resultTruncated: artifacts.result_truncated === true,
    message: typeof artifacts.message === 'string' ? artifacts.message : null,
    activeTab: prevState.activeTab,
    schemaOptions: prevState.tableName === nextTableName ? prevState.schemaOptions : null,
    intentTokens: prevState.originalQuery === originalQuery ? prevState.intentTokens : [],
  };
}

const normalizeAssistantMarkdown = (raw: unknown): string => {
  const s = typeof raw === 'string' ? raw : raw == null ? '' : String(raw);
  if (!s) return '';
  let out = s;
  out = out.replace(/<a\s+[^>]*href=["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi, (_, href: string, text: string) => {
    const label = String(text || '').replace(/<[^>]+>/g, '').trim() || href;
    return `[${label}](${href})`;
  });
  return out.replace(/\n{3,}/g, '\n\n');
};

const codeBlockCopyKey = (codeString: string) =>
  `code-${codeString.slice(0, 40)}`;

const hideIncompleteVegaLiteBlock = (raw: string): string => {
  const content = raw || '';
  const fenceMatches = content.match(/```/g) || [];
  if (fenceMatches.length % 2 === 0) return content;
  const fenceIndex = content.lastIndexOf('```');
  if (fenceIndex < 0) return content;
  const tail = content.slice(fenceIndex).toLowerCase();
  if (!tail.includes('vega-lite') && !tail.includes('"$schema"')) return content;
  const beforeFence = content.slice(0, fenceIndex);
  const headingMatch = [...beforeFence.matchAll(/^#{1,3}\s+the visualization\s*$/gim)].pop();
  const cutIndex = headingMatch?.index ?? fenceIndex;
  return `${content.slice(0, cutIndex).trimEnd()}\n\n_Generating visualization..._`;
};

const hasRenderableVegaLiteBlock = (raw: string): boolean => {
  const content = raw || '';
  const blockPattern = /```([A-Za-z0-9_-]+)?\s*\n([\s\S]*?)```/g;
  for (const match of content.matchAll(blockPattern)) {
    try {
      const parsed = JSON.parse(String(match[2] || '').trim());
      const schema = typeof parsed?.$schema === 'string' ? parsed.$schema : '';
      if (schema.includes('vega-lite')) return true;
    } catch {
      // Ignore non-JSON or incomplete blocks.
    }
  }
  return false;
};

const artifactRows = (artifacts: Record<string, unknown> | null): Record<string, unknown>[] | null => {
  const rows = artifacts?.result_rows;
  return Array.isArray(rows) && rows.length > 0 && typeof rows[0] === 'object' && rows[0] !== null
    ? rows as Record<string, unknown>[]
    : null;
};

const extractSqlFromMarkdown = (raw: string): string => {
  const sqlBlock = (raw || '').match(/```sql\s*\n([\s\S]*?)```/i);
  return String(sqlBlock?.[1] || '').trim();
};

const inferResultRowLimit = (raw: string): number | null => {
  const match = (raw || '').match(/(?:first|limit(?:ed)?\s+to)\s+(\d+)\s+rows?/i);
  if (!match) return null;
  const value = Number(match[1]);
  return Number.isFinite(value) && value > 0 ? value : null;
};

type MarkdownAstNode = {
  tagName?: string;
  value?: unknown;
  children?: MarkdownAstNode[];
};

const markdownNodeText = (node: MarkdownAstNode): string => {
  if (typeof node.value === 'string') return node.value;
  return Array.isArray(node.children)
    ? node.children.map(markdownNodeText).join('').trim()
    : '';
};

const markdownDescendants = (node: MarkdownAstNode, tagName: string): MarkdownAstNode[] => {
  const matches: MarkdownAstNode[] = [];
  for (const child of node.children || []) {
    if (child.tagName === tagName) matches.push(child);
    matches.push(...markdownDescendants(child, tagName));
  }
  return matches;
};

const markdownTableData = (node: unknown): { columns: string[]; data: Record<string, unknown>[] } | null => {
  if (!node || typeof node !== 'object') return null;
  const rows = markdownDescendants(node as MarkdownAstNode, 'tr');
  if (rows.length === 0) return null;
  const headerCells = markdownDescendants(rows[0], 'th');
  if (headerCells.length === 0) return null;
  const columns = headerCells.map(markdownNodeText);
  const data = rows.slice(1).map((row) => {
    const cells = markdownDescendants(row, 'td');
    return Object.fromEntries(columns.map((column, index) => [column, markdownNodeText(cells[index] || {})]));
  });
  return { columns, data };
};

const findRowField = (
  rows: Record<string, unknown>[],
  preferred?: unknown,
  fallbackTokens: string[] = [],
): string | null => {
  const keys = Object.keys(rows[0] || {});
  const byUpper = new Map(keys.map((key) => [key.toUpperCase(), key]));
  if (typeof preferred === 'string' && preferred.trim()) {
    const match = byUpper.get(preferred.trim().toUpperCase());
    if (match) return match;
  }
  for (const token of fallbackTokens) {
    const upperToken = token.toUpperCase();
    const exact = byUpper.get(upperToken);
    if (exact) return exact;
    const partial = keys.find((key) => key.toUpperCase().includes(upperToken));
    if (partial) return partial;
  }
  return null;
};

const specReferencesField = (value: unknown, field: string | null): boolean => {
  if (!field) return false;
  if (Array.isArray(value)) {
    return value.some((item) => specReferencesField(item, field));
  }
  if (value && typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>).some(([key, child]) => (
      (key.toLowerCase() === 'field' && String(child).toLowerCase() === field.toLowerCase())
      || specReferencesField(child, field)
    ));
  }
  return false;
};

const isQuantitativeField = (rows: Record<string, unknown>[], field: string | null): boolean => {
  if (!field) return false;
  return rows.some((row) => {
    const value = row[field];
    return typeof value === 'number' || (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)));
  });
};

const pickMetricField = (rows: Record<string, unknown>[], preferred?: unknown): string | null => {
  const preferredField = findRowField(rows, preferred);
  if (isQuantitativeField(rows, preferredField)) return preferredField;
  const numericFields = Object.keys(rows[0] || {}).filter((field) => isQuantitativeField(rows, field));
  return numericFields.find((field) => !['YEAR', 'MONTH', 'QUARTER', 'PERIOD'].includes(field.toUpperCase()))
    || numericFields[0]
    || null;
};

const buildEntityAwareVegaSpec = (
  artifacts: Record<string, unknown> | null,
  title = 'Entity by Month',
): Record<string, unknown> | null => {
  const rows = artifactRows(artifacts);
  if (!rows) return null;
  const entityField = findRowField(rows, artifacts?.entity_field, ['ENTITY_NAME', 'ENTITY']);
  const metricField = pickMetricField(rows, artifacts?.value_field);
  if (!entityField || !metricField) return null;
  const yearField = findRowField(rows, undefined, ['YEAR']);
  const monthField = findRowField(rows, undefined, ['MONTH']);
  const metricTitle = metricField.replace(/_/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase());

  if (yearField && monthField) {
    return {
      $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
      title,
      data: { values: rows },
      transform: [{
        calculate: `datum['${yearField}'] + '-' + (datum['${monthField}'] < 10 ? '0' : '') + datum['${monthField}']`,
        as: 'YEAR_MONTH',
      }],
      mark: { type: 'rect', tooltip: true },
      width: 'container',
      height: { step: 22 },
      encoding: {
        x: { field: 'YEAR_MONTH', type: 'ordinal', title: 'Month', sort: null },
        y: {
          field: entityField,
          type: 'nominal',
          title: 'Entity',
          sort: { field: metricField, op: 'sum', order: 'descending' },
        },
        color: {
          field: metricField,
          type: 'quantitative',
          aggregate: 'sum',
          title: metricTitle,
          scale: { scheme: 'blues' },
        },
        tooltip: [
          { field: entityField, type: 'nominal', title: 'Entity' },
          { field: yearField, type: 'ordinal', title: 'Year' },
          { field: monthField, type: 'ordinal', title: 'Month' },
          { field: metricField, type: 'quantitative', aggregate: 'sum', title: metricTitle, format: ',.2f' },
        ],
      },
    };
  }

  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    title,
    data: { values: rows },
    mark: { type: 'bar', tooltip: true },
    width: 'container',
    height: { step: 22 },
    encoding: {
      y: {
        field: entityField,
        type: 'nominal',
        title: 'Entity',
        sort: { field: metricField, op: 'sum', order: 'descending' },
      },
      x: { field: metricField, type: 'quantitative', aggregate: 'sum', title: metricTitle },
      tooltip: [
        { field: entityField, type: 'nominal', title: 'Entity' },
        { field: metricField, type: 'quantitative', aggregate: 'sum', title: metricTitle, format: ',.2f' },
      ],
    },
  };
};

const repairEntityAwareVegaSpec = (
  artifacts: Record<string, unknown> | null,
  spec: Record<string, unknown> | null,
): Record<string, unknown> | null => {
  if (!spec || typeof spec.$schema !== 'string' || !spec.$schema.includes('vega-lite')) return spec;
  const rows = artifactRows(artifacts);
  if (!rows) return spec;
  const entityField = findRowField(rows, artifacts?.entity_field, ['ENTITY_NAME', 'ENTITY']);
  const metricField = pickMetricField(rows, artifacts?.value_field);
  const yearField = findRowField(rows, undefined, ['YEAR']);
  const monthField = findRowField(rows, undefined, ['MONTH']);
  if (!entityField || !metricField || !yearField || !monthField) return spec;
  return specReferencesField(spec, entityField)
    ? spec
    : (buildEntityAwareVegaSpec(artifacts, typeof spec.title === 'string' ? spec.title : 'Entity by Month') || spec);
};

const hasPendingInterruptFrame = (chunk: string) =>
  chunk.includes('"type":"pending_approval"') ||
  chunk.includes('"type": "pending_approval"') ||
  chunk.includes('"type":"pending_clarification"') ||
  chunk.includes('"type": "pending_clarification"') ||
  chunk.includes('"type":"pending_agent_selection"') ||
  chunk.includes('"type": "pending_agent_selection"');

type AssistantMessageContentProps = {
  apiBaseUrl: string;
  content: string;
  copiedCodeBlockKey: string | null;
  currentConversationId: number | null;
  dashboardsEnabled: boolean;
  disableSandboxEdit?: boolean;
  messageId: string;
  onCopyCodeBlock: (codeString: string) => void;
  onSandboxRun: (editedSql: string) => void;
  nl2sqlArtifacts?: Record<string, unknown> | null;
  sqlSandboxEnabled: boolean;
  userQuestion?: string;
};

const AssistantMessageContent = React.memo(function AssistantMessageContent({
  apiBaseUrl,
  content,
  copiedCodeBlockKey,
  currentConversationId,
  dashboardsEnabled,
  disableSandboxEdit = false,
  messageId,
  onCopyCodeBlock,
  onSandboxRun,
  nl2sqlArtifacts = null,
  sqlSandboxEnabled,
  userQuestion,
}: AssistantMessageContentProps) {
  const fallbackRows = useMemo(() => artifactRows(nl2sqlArtifacts), [nl2sqlArtifacts]);
  const fallbackSql = useMemo(() => {
    const artifactSql = typeof nl2sqlArtifacts?.sql === 'string' ? nl2sqlArtifacts.sql.trim() : '';
    return extractSqlFromMarkdown(content) || artifactSql;
  }, [content, nl2sqlArtifacts]);
  const fallbackSourceType = useMemo<'nl2sql' | 'sandbox' | null>(() => {
    if (nl2sqlArtifacts) return 'nl2sql';
    return /SQL Sandbox/i.test(content) ? 'sandbox' : null;
  }, [content, nl2sqlArtifacts]);
  const fallbackRowLimit = useMemo(() => {
    const artifactLimit = nl2sqlArtifacts?.row_limit;
    return typeof artifactLimit === 'number' && artifactLimit > 0
      ? artifactLimit
      : inferResultRowLimit(content);
  }, [content, nl2sqlArtifacts]);
  const fallbackTruncated = nl2sqlArtifacts?.result_truncated === true
    || /more records exist|rows, capped|result limit:/i.test(content);

  const renderExportAction = useCallback((options: {
    columns: string[];
    data: Record<string, unknown>[];
    rowLimit?: number | null;
    sourceType?: 'nl2sql' | 'sandbox' | null;
    sqlQuery?: string | null;
    truncated?: boolean;
  }) => {
    const sqlQuery = String(options.sqlQuery || '').trim();
    if (!sqlQuery || !options.sourceType || options.data.length === 0) return null;
    return (
      <SqlExportActions
        apiBaseUrl={apiBaseUrl}
        sqlQuery={sqlQuery}
        userQuestion={userQuestion}
        sourceType={options.sourceType}
        conversationId={currentConversationId}
        messageId={messageId}
        columns={options.columns}
        data={options.data}
        rowLimit={options.rowLimit}
        truncated={options.truncated === true}
      />
    );
  }, [apiBaseUrl, currentConversationId, messageId, userQuestion]);

  const markdownComponents = useMemo(() => ({
    a: ({ href, children, ...props }: any) => {
      if (!href) {
        return <span {...props}>{children}</span>;
      }
      return (
        <a
          href={href}
          {...props}
          target="_blank"
          rel="noopener noreferrer"
          className="underline underline-offset-2 hover:opacity-90"
        >
          {children}
        </a>
      );
    },
    code: ({ inline, className, children, ...props }: any) => {
      const match = /language-(\w+)/.exec(className || '');
      const language = match ? match[1] : '';
      const codeString = String(children).replace(/\n$/, '');

      const clipboardSvg = (
        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
        </svg>
      );

      if (language === 'html' && !inline) {
        const key = codeBlockCopyKey(codeString);
        return (
          <div className="relative my-2">
            <div className="absolute top-2 right-2 z-10">
              <button
                type="button"
                onClick={() => onCopyCodeBlock(codeString)}
                className="p-1.5 rounded bg-gray-600 hover:bg-gray-500 text-gray-200 hover:text-white transition-colors"
                title="Copy to clipboard"
                aria-label="Copy code"
              >
                {copiedCodeBlockKey === key ? <span className="text-xs">Copied!</span> : clipboardSvg}
              </button>
            </div>
            <ArtifactRenderer html={codeString} />
          </div>
        );
      }

      if (!inline) {
        try {
          const parsed = JSON.parse(codeString) as Record<string, unknown>;
          if (parsed?._sandboxTable === true) {
            const tableData = Array.isArray(parsed.data)
              ? parsed.data.filter((row): row is Record<string, unknown> => Boolean(row && typeof row === 'object'))
              : [];
            const tableColumns = Array.isArray(parsed.columns)
              ? parsed.columns.map((column) => String(column))
              : Object.keys(tableData[0] || {});
            const parsedSourceType = parsed.source_type === 'nl2sql' || parsed.source_type === 'sandbox'
              ? parsed.source_type
              : fallbackSourceType;
            const parsedRowLimit = typeof parsed.row_limit === 'number'
              ? parsed.row_limit
              : fallbackRowLimit;
            const parsedSql = typeof parsed.sql_query === 'string' && parsed.sql_query.trim()
              ? parsed.sql_query.trim()
              : fallbackSql;
            return (
              <PaginatedTable
                columns={tableColumns}
                data={tableData}
                pageSize={20}
                headerActions={renderExportAction({
                  columns: tableColumns,
                  data: tableData,
                  rowLimit: parsedRowLimit,
                  sourceType: parsedSourceType,
                  sqlQuery: parsedSql,
                  truncated: parsed.truncated === true || fallbackTruncated,
                })}
              />
            );
          }

          const schema = typeof parsed?.$schema === 'string' ? parsed.$schema : '';
          if (schema.includes('vega-lite')) {
            const key = codeBlockCopyKey(codeString);
            const repairedSpec = repairEntityAwareVegaSpec(nl2sqlArtifacts, parsed) || parsed;
            return (
              <div className="relative my-2">
                <div className="absolute top-2 right-2 z-10">
                  <button
                    type="button"
                    onClick={() => onCopyCodeBlock(codeString)}
                    className="p-1.5 rounded bg-gray-600 hover:bg-gray-500 text-gray-200 hover:text-white transition-colors"
                    title="Copy to clipboard"
                    aria-label="Copy code"
                  >
                    {copiedCodeBlockKey === key ? <span className="text-xs">Copied!</span> : clipboardSvg}
                  </button>
                </div>
                <VegaLiteEmbed spec={repairedSpec} />
              </div>
            );
          }
        } catch {
          // Fall through to normal code rendering.
        }
      }

      if (inline) {
        return (
          <code className="px-1.5 py-0.5 bg-gray-200 dark:bg-gray-700 rounded text-sm" {...props}>
            {children}
          </code>
        );
      }

      const isSqlBlock = language === 'sql' || (!language && /^\s*(SELECT|WITH)\s/i.test(codeString.trim()));
      if (isSqlBlock) {
        return (
          <SqlSandboxPanel
            originalSql={codeString}
            apiBaseUrl={apiBaseUrl}
            conversationId={currentConversationId}
            messageId={messageId}
            messages={[]}
            userQuestion={userQuestion}
            onSandboxRun={onSandboxRun}
            disableEdit={disableSandboxEdit || !sqlSandboxEnabled}
            dashboardsEnabled={dashboardsEnabled}
          />
        );
      }

      const key = codeBlockCopyKey(codeString);
      return (
        <div className="relative my-2">
          <div className="absolute top-2 right-2 z-10">
            <button
              type="button"
              onClick={() => onCopyCodeBlock(codeString)}
              className="p-1.5 rounded bg-gray-600 hover:bg-gray-500 text-gray-200 hover:text-white transition-colors"
              title="Copy to clipboard"
              aria-label="Copy code"
            >
              {copiedCodeBlockKey === key ? <span className="text-xs">Copied!</span> : clipboardSvg}
            </button>
          </div>
          <pre className="my-2 rounded-lg bg-gray-700 p-4 pr-12 dark:bg-gray-800 whitespace-pre-wrap break-words [overflow-wrap:anywhere] overflow-x-hidden">
            <code className="text-sm text-gray-100 whitespace-pre-wrap break-words [overflow-wrap:anywhere]" {...props}>
              {children}
            </code>
          </pre>
        </div>
      );
    },
    p: ({ node, children, ...props }: any) => {
      const hasBlockCodeInAst = node?.children?.some((child: any) =>
        child.type === 'code' || child.tagName === 'code' || child.tagName === 'pre'
      );

      const hasPreInRenderedChildren = (elements: React.ReactNode): boolean => {
        return React.Children.toArray(elements).some((child: any) => {
          if (!React.isValidElement(child)) return false;
          if (child.type === 'pre') return true;
          if (child.type === React.Fragment) return hasPreInRenderedChildren((child.props as { children?: React.ReactNode })?.children);
          const childProps = child.props as { className?: string; children?: React.ReactNode };
          if (typeof childProps?.className === 'string' && (childProps.className.includes('bg-gray-700') || childProps.className.includes('bg-gray-800'))) return true;
          return hasPreInRenderedChildren(childProps?.children ?? []);
        });
      };

      if (hasBlockCodeInAst || hasPreInRenderedChildren(children)) {
        return <div className="mb-2 last:mb-0">{children}</div>;
      }
      return <p className="mb-2 last:mb-0" {...props}>{children}</p>;
    },
    ul: ({ children }: any) => <ul className="list-disc list-inside mb-2 space-y-1">{children}</ul>,
    ol: ({ children }: any) => <ol className="list-decimal list-inside mb-2 space-y-1">{children}</ol>,
    li: ({ children }: any) => <li className="ml-4">{children}</li>,
    h1: ({ children }: any) => <h1 className="text-2xl font-bold mb-2 mt-4 first:mt-0">{children}</h1>,
    h2: ({ children }: any) => <h2 className="text-xl font-bold mb-2 mt-4 first:mt-0">{children}</h2>,
    h3: ({ children }: any) => <h3 className="text-lg font-bold mb-2 mt-4 first:mt-0">{children}</h3>,
    blockquote: ({ children }: any) => (
      <blockquote className="border-l-4 border-gray-300 dark:border-gray-600 pl-4 italic my-2">
        {children}
      </blockquote>
    ),
    table: ({ node, children }: any) => {
      const parsedTable = markdownTableData(node);
      const exportRows = parsedTable?.data.length ? parsedTable.data : fallbackRows;
      const exportColumns = parsedTable?.columns.length
        ? parsedTable.columns
        : Object.keys(exportRows?.[0] || {});
      return (
        <ExpandableTable
          headerActions={exportRows ? renderExportAction({
            columns: exportColumns,
            data: exportRows,
            rowLimit: fallbackRowLimit,
            sourceType: fallbackSourceType,
            sqlQuery: fallbackSql,
            truncated: fallbackTruncated,
          }) : null}
        >
          <table className="w-full table-fixed border border-gray-300 dark:border-gray-600 border-collapse text-sm">
            {children}
          </table>
        </ExpandableTable>
      );
    },
    thead: ({ children }: any) => <thead className="bg-gray-100 dark:bg-gray-800">{children}</thead>,
    tbody: ({ children }: any) => <tbody>{children}</tbody>,
    tr: ({ children }: any) => <tr className="border-b border-gray-200 dark:border-gray-700">{children}</tr>,
    th: ({ children }: any) => (
      <th className="border border-gray-300 dark:border-gray-600 px-3 py-2 text-left font-semibold text-gray-900 dark:text-gray-100 whitespace-normal break-words [overflow-wrap:anywhere]">
        {children}
      </th>
    ),
    td: ({ children }: any) => (
      <td className="border border-gray-300 dark:border-gray-600 px-3 py-2 text-gray-800 dark:text-gray-200 whitespace-normal break-words [overflow-wrap:anywhere] align-top">
        {children}
      </td>
    ),
  }), [
    apiBaseUrl,
    copiedCodeBlockKey,
    currentConversationId,
    dashboardsEnabled,
    disableSandboxEdit,
    fallbackRowLimit,
    fallbackRows,
    fallbackSourceType,
    fallbackSql,
    fallbackTruncated,
    messageId,
    nl2sqlArtifacts,
    onCopyCodeBlock,
    onSandboxRun,
    renderExportAction,
    sqlSandboxEnabled,
    userQuestion,
  ]);

  const normalizedContent = useMemo(() => normalizeAssistantMarkdown(content), [content]);

  return (
    <div className="assistant-content text-sm">
      <ReactMarkdown remarkPlugins={MARKDOWN_REMARK_PLUGINS} components={markdownComponents}>
        {normalizedContent}
      </ReactMarkdown>
    </div>
  );
}, (prevProps, nextProps) => (
  prevProps.apiBaseUrl === nextProps.apiBaseUrl &&
  prevProps.content === nextProps.content &&
  prevProps.copiedCodeBlockKey === nextProps.copiedCodeBlockKey &&
  prevProps.currentConversationId === nextProps.currentConversationId &&
  prevProps.dashboardsEnabled === nextProps.dashboardsEnabled &&
  prevProps.disableSandboxEdit === nextProps.disableSandboxEdit &&
  prevProps.messageId === nextProps.messageId &&
  prevProps.nl2sqlArtifacts === nextProps.nl2sqlArtifacts &&
  prevProps.onCopyCodeBlock === nextProps.onCopyCodeBlock &&
  prevProps.onSandboxRun === nextProps.onSandboxRun &&
  prevProps.sqlSandboxEnabled === nextProps.sqlSandboxEnabled &&
  prevProps.userQuestion === nextProps.userQuestion
));

export default function ChatInterface({ conversationId, onConversationCreated, refreshConversations }: ChatInterfaceProps) {
  const { apiBaseUrl, appSettings } = useApiConfig();
  const answerTraceEnabled = appSettings?.answer_trace_enabled !== false;
  const executionDetailsEnabled = appSettings?.execution_details_enabled !== false;
  const nl2sqlRightPanelEnabled = appSettings?.nl2sql_right_panel_enabled === true;
  const sqlSandboxEnabled = appSettings?.sql_sandbox_enabled !== false;
  const dashboardsEnabled = appSettings?.dashboards_enabled !== false;
  const clipboardImagePasteEnabled = appSettings?.clipboard_image_paste_enabled !== false;
  const fileUploadEnabled = appSettings?.file_upload_enabled !== false;
  const globalWebSearchEnabled = appSettings?.web_search_enabled !== false;
  // Local state for messages
  const [messages, setMessages] = useState<any[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [messagesLoading, setMessagesLoading] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [inputValue, setInputValue] = useState('');
  const composerInputRef = useRef<HTMLTextAreaElement>(null);
  const [currentConversationId, setCurrentConversationId] = useState<number | null>(conversationId);
  const [publishedAgents, setPublishedAgents] = useState<PublishedAgentOption[]>([]);
  const [publishedAgentsLoading, setPublishedAgentsLoading] = useState(true);
  const [publishedAgentsError, setPublishedAgentsError] = useState<string | null>(null);
  const [selectedStartAgentId, setSelectedStartAgentId] = useState<number | null>(null);
  type AgentConversationContext = {
    kind: 'standard' | 'agent';
    read_only: boolean;
    read_only_reason?: 'outdated' | 'archived' | null;
    agent?: { id: number; name: string; slug: string; revision_number: number; runtime_type: 'mcp' | 'a2a' };
    capabilities: { model_selection: boolean; attachments: boolean; web_search: boolean };
  };
  const [agentContext, setAgentContext] = useState<AgentConversationContext | null>(null);
  const isAgentConversation = agentContext?.kind === 'agent';
  const isAgentReadOnly = Boolean(isAgentConversation && agentContext?.read_only);
  const isNewConversation = conversationId === null && currentConversationId === null;
  const selectedStartAgent = publishedAgents.find((agent) => agent.id === selectedStartAgentId) ?? null;
  const isStartingWithAgent = isNewConversation && selectedStartAgent !== null;
  const usesAgentComposerPolicy = isAgentConversation || isStartingWithAgent;
  // Attached files (images + PDFs) for the current message; max 6 total
  type AttachmentItem = { id: string; type: 'image' | 'file'; dataUrl: string; mimeType?: string; fileName?: string };
  type SubmitChatMessageOptions = {
    attachmentItems?: AttachmentItem[];
    clearComposer?: boolean;
  };
  const [attachments, setAttachments] = useState<AttachmentItem[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const MAX_ATTACHMENTS = 6;
  const ALLOWED_IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/gif', 'image/webp'];
  const PDF_MIME = 'application/pdf';

  useEffect(() => {
    const controller = new AbortController();
    setPublishedAgentsLoading(true);
    setPublishedAgentsError(null);
    fetch(`${apiBaseUrl}/api/agents`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error('Unable to load agents');
        return response.json();
      })
      .then((payload) => setPublishedAgents(Array.isArray(payload) ? payload : []))
      .catch((err) => {
        if (err?.name !== 'AbortError') {
          setPublishedAgents([]);
          setPublishedAgentsError(err instanceof Error ? err.message : 'Unable to load agents');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setPublishedAgentsLoading(false);
      });
    return () => controller.abort();
  }, [apiBaseUrl]);

  useEffect(() => {
    setSelectedStartAgentId(null);
  }, [conversationId]);

  useEffect(() => {
    setAgentContext(null);
    setAttachments([]);
    if (conversationId == null) {
      setAgentContext({
        kind: 'standard', read_only: false,
        capabilities: { model_selection: true, attachments: true, web_search: true },
      });
      return;
    }
    const controller = new AbortController();
    fetch(`${apiBaseUrl}/api/conversations/${conversationId}/agent-context`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error('Unable to load conversation configuration');
        return response.json();
      })
      .then((payload) => setAgentContext(payload))
      .catch((err) => {
        if (err?.name !== 'AbortError') setError(err instanceof Error ? err : new Error(String(err)));
      });
    return () => controller.abort();
  }, [conversationId, apiBaseUrl]);

  // Ref to track if we're currently sending a message (to prevent reload overwriting local state)
  const isSendingMessage = useRef(false);
  // Ref to track the conversation we just created (to prevent immediate reload)
  const justCreatedConversationId = useRef<number | null>(null);
  // Ref for latest apiBaseUrl (avoids effect re-runs when apiBaseUrl changes from refreshSettings)
  const apiBaseUrlRef = useRef(apiBaseUrl);
  apiBaseUrlRef.current = apiBaseUrl;
  // Execution details modal: which message to show, fetched data
  const [executionDetailsMessageId, setExecutionDetailsMessageId] = useState<number | null>(null);
  const [executionDetailsData, setExecutionDetailsData] = useState<{
    prompt_messages: Array<{ role: string; content: string; tool_calls?: Array<{ name: string; id: string }> }>;
    tool_calls: Array<{
      sequence: number;
      name: string;
      args: Record<string, unknown>;
      output: string;
      invoked_at?: string;
      duration_ms?: number;
    }>;
    full_prompt?: unknown;
    raw_response?: unknown;
    graph_mermaid?: string;
  } | null>(null);
  const [executionDetailsLoading, setExecutionDetailsLoading] = useState(false);
  const [executionDetailsError, setExecutionDetailsError] = useState<string | null>(null);
  const [copiedSection, setCopiedSection] = useState<string | null>(null);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [copiedCodeBlockKey, setCopiedCodeBlockKey] = useState<string | null>(null);
  const [expandedWorkerPathStepKey, setExpandedWorkerPathStepKey] = useState<string | null>(null);
  const graphMermaidRef = useRef<HTMLDivElement>(null);
  // Image viewer modal (for persisted thumbnails in message history)
  const [activeImage, setActiveImage] = useState<{ src: string; alt?: string } | null>(null);
  // PDF viewer modal (filename in title, iframe for content)
  const [activePdf, setActivePdf] = useState<{ url: string; fileName: string } | null>(null);
  // Human-in-the-loop: pending tool approval (draft & confirm)
  type PendingApproval = {
    threadId: string;
    conversationId: number;
    toolName: string;
    args: Record<string, unknown>;
    primaryLabel: string;
    secondaryLabel: string;
  };
  const [pendingApproval, setPendingApproval] = useState<PendingApproval | null>(null);
  type PendingAgentSelection = {
    threadId: string;
    conversationId: number;
    workerName: string;
    query: string;
    agents: Array<{
      id: string;
      name: string;
      card_url: string;
      location_type?: string;
    }>;
  };
  const [pendingAgentSelection, setPendingAgentSelection] = useState<PendingAgentSelection | null>(null);
  const [resumeLoading, setResumeLoading] = useState(false);
  const [isResuming, setIsResuming] = useState(false);
  // Ref: conversation that has pending approval (so we don't clear it when parent switches to that conv)
  const pendingApprovalConversationIdRef = useRef<number | null>(null);
  const pendingAgentSelectionConversationIdRef = useRef<number | null>(null);
  const STREAM_EVENT_PREFIX = '__T2E_EVENT__';

  type StreamPhase = 'planning' | 'delegating' | 'running' | 'finalizing';
  type StreamToolRun = {
    key: string;
    name: string;
    phase: StreamPhase | string;
    mode?: 'react' | 'supervisor' | string;
    status: 'running' | 'completed' | 'error';
    startedAtMs: number;
    durationMs?: number;
  };
  const [streamPhase, setStreamPhase] = useState<StreamPhase | null>(null);
  const [streamTools, setStreamTools] = useState<StreamToolRun[]>([]);
  const [nl2sqlState, setNL2SQLState] = useState<NL2SQLState>(() => createEmptyNL2SQLState());
  const [selectedNL2SQLMessageId, setSelectedNL2SQLMessageId] = useState<string | null>(null);
  const [isSchemaPanelOpen, setIsSchemaPanelOpen] = useState(true);
  const [customClarificationDrafts, setCustomClarificationDrafts] = useState<Record<string, string>>({});
  const [customClarificationOpen, setCustomClarificationOpen] = useState<Record<string, boolean>>({});
  const [schemaPanelWidth, setSchemaPanelWidth] = useState<number>(DEFAULT_SCHEMA_PANEL_WIDTH);
  const [activePanelResize, setActivePanelResize] = useState<null | {
    startX: number;
    startWidth: number;
  }>(null);
  const [isExporting, setIsExporting] = useState(false);
  const messagesRef = useRef<any[]>(messages);
  const loadMessagesRef = useRef<null | ((convId: number, options?: {
    keepStreamedAssistantIfMissing?: boolean;
    signal?: AbortSignal;
    suppressError?: boolean;
  }) => Promise<void>)>(null);
  const lastAutoOpenedNL2SQLMessageIdRef = useRef<string | null>(null);
  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  useEffect(() => {
    setSelectedNL2SQLMessageId(null);
  }, [currentConversationId]);

  useEffect(() => {
    setCustomClarificationDrafts({});
    setCustomClarificationOpen({});
  }, [currentConversationId]);

  // Friendly title for draft card (business-readable instead of raw tool name)
  const getFriendlyDraftTitle = (toolName: string): string => {
    if (!toolName) return 'Confirm action';
    const lower = toolName.toLowerCase();
    if (lower.includes('email')) return 'Send email';
    if (lower.includes('message') || lower.includes('sms')) return 'Send message';
    if (lower.includes('notification')) return 'Send notification';
    if (lower.includes('table_metadata') || lower.includes('get_table_metadata')) return 'Get table metadata';
    if (lower.includes('search_schema') || lower.includes('schema_objects')) return 'Search schema';
    if (lower.includes('execute_read_only_sql') || lower.includes('execute_sql')) return 'Run read-only SQL';
    if (lower.includes('get_sample_data')) return 'Get sample data';
    if (lower.includes('analyze_data')) return 'Analyze data';
    if (lower.includes('generate_vega')) return 'Generate chart';
    // Optional: use last meaningful part of name (e.g. HELLO_WORLD -> Hello World)
    const parts = toolName.split(/[_\s]+/).filter(Boolean);
    const last = parts[parts.length - 1];
    if (last && last === last.toUpperCase() && last.length > 1) {
      return last.split('_').map((w) => w.charAt(0) + w.slice(1).toLowerCase()).join(' ');
    }
    return 'Confirm action';
  };

  // Check if args look like an email (to + subject/body) for email-style layout
  const isEmailLikeArgs = (args: Record<string, unknown>): boolean => {
    if (!args || typeof args !== 'object') return false;
    const hasTo = 'to' in args;
    const hasSubjectOrBody = 'subject' in args || 'body' in args;
    return hasTo && hasSubjectOrBody;
  };

  const resetNL2SQLRun = useCallback((query: string) => {
    setIsSchemaPanelOpen(true);
    setNL2SQLState({
      ...createEmptyNL2SQLState(),
      originalQuery: query,
      runStatus: 'running',
    });
  }, []);

  const clearAGUIState = useCallback(() => {
    setStreamPhase(null);
    setStreamTools([]);
    setNL2SQLState(createEmptyNL2SQLState());
  }, []);

  const applySuggestedQuery = useCallback((query: string) => {
    setInputValue(query);
  }, []);

  useEffect(() => {
    try {
      const storedSchemaWidth = Number(localStorage.getItem('aguiSchemaPanelWidth') || '');
      if (Number.isFinite(storedSchemaWidth) && storedSchemaWidth > 0) {
        setSchemaPanelWidth(clampNumber(storedSchemaWidth, MIN_SCHEMA_PANEL_WIDTH, MAX_SCHEMA_PANEL_WIDTH));
      }
    } catch { }
  }, []);

  useEffect(() => {
    try {
      const storedSchemaOpen = localStorage.getItem('aguiSchemaPanelOpen');
      if (storedSchemaOpen === 'true') setIsSchemaPanelOpen(true);
      if (storedSchemaOpen === 'false') setIsSchemaPanelOpen(false);
    } catch { }
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem('aguiSchemaPanelWidth', String(schemaPanelWidth));
    } catch { }
  }, [schemaPanelWidth]);

  useEffect(() => {
    try {
      localStorage.setItem('aguiSchemaPanelOpen', String(isSchemaPanelOpen));
    } catch { }
  }, [isSchemaPanelOpen]);

  const startPanelResize = useCallback((clientX: number) => {
    setActivePanelResize({
      startX: clientX,
      startWidth: schemaPanelWidth,
    });
  }, [schemaPanelWidth]);

  useEffect(() => {
    if (!activePanelResize) return;

    const handlePointerMove = (event: MouseEvent) => {
      const nextWidth = activePanelResize.startWidth + (activePanelResize.startX - event.clientX);
      setSchemaPanelWidth(clampNumber(nextWidth, MIN_SCHEMA_PANEL_WIDTH, MAX_SCHEMA_PANEL_WIDTH));
    };

    const handlePointerUp = () => {
      setActivePanelResize(null);
    };

    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    window.addEventListener('mousemove', handlePointerMove);
    window.addEventListener('mouseup', handlePointerUp);

    return () => {
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      window.removeEventListener('mousemove', handlePointerMove);
      window.removeEventListener('mouseup', handlePointerUp);
    };
  }, [activePanelResize]);

  useEffect(() => {
    if (!isSchemaPanelOpen && activePanelResize) {
      setActivePanelResize(null);
    }
  }, [activePanelResize, isSchemaPanelOpen]);

  // Web Search (Beta): manually enabled by user; persisted in localStorage
  // Initialize to false so SSR and first client render match (avoids hydration error)
  const [webSearchEnabled, setWebSearchEnabled] = useState<boolean>(false);
  useEffect(() => {
    try {
      const stored = JSON.parse(localStorage.getItem('webSearchEnabled') ?? 'false');
      setWebSearchEnabled(!!stored);
    } catch { }
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem('webSearchEnabled', JSON.stringify(webSearchEnabled));
    } catch { }
  }, [webSearchEnabled]);

  // Model selection: list from LLM Models (enabled only), default openai.gpt-4o; persisted in localStorage
  type ModelConfigItem = {
    id: number;
    model_id: string;
    enabled: boolean;
    text_input: boolean;
    image_input: boolean;
    pdf_input: boolean;
    web_search: boolean;
  };
  const fallbackModelConfig: ModelConfigItem = {
    id: 0,
    model_id: 'openai.gpt-4o',
    enabled: true,
    text_input: true,
    image_input: true,
    pdf_input: true,
    web_search: true,
  };
  const [availableModels, setAvailableModels] = useState<ModelConfigItem[]>([]);
  const [selectedModelId, setSelectedModelId] = useState<string>('openai.gpt-4o');
  useEffect(() => {
    fetch(`${apiBaseUrl}/api/admin/models`)
      .then((res) => (res.ok ? res.json() : []))
      .then((data: ModelConfigItem[]) => {
        setAvailableModels(Array.isArray(data) ? data : []);
      })
      .catch(() => setAvailableModels([]));
  }, [apiBaseUrl]);
  useEffect(() => {
    try {
      const stored = localStorage.getItem('selectedModelId');
      if (stored && typeof stored === 'string' && stored.trim()) setSelectedModelId(stored.trim());
    } catch { }
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem('selectedModelId', selectedModelId);
    } catch { }
  }, [selectedModelId]);
  const selectedModelConfig = useMemo(() => {
    const found = availableModels.find((m) => m.model_id === selectedModelId);
    return found ?? fallbackModelConfig;
  }, [availableModels, selectedModelId]);
  const fileAccept = useMemo(() => {
    if (!fileUploadEnabled || !selectedModelConfig.pdf_input) return '';
    return 'application/pdf';
  }, [fileUploadEnabled, selectedModelConfig.pdf_input]);
  const uploadDisabledByPolicy = !fileUploadEnabled || !selectedModelConfig.pdf_input;
  const imagePasteAllowed = clipboardImagePasteEnabled && selectedModelConfig.image_input;
  const webSearchAllowed = globalWebSearchEnabled && selectedModelConfig.web_search;
  useEffect(() => {
    if (!webSearchAllowed && webSearchEnabled) setWebSearchEnabled(false);
  }, [webSearchAllowed, webSearchEnabled]);

  useEffect(() => {
    if (!nl2sqlState.isVisible || !nl2sqlState.originalQuery.trim()) return;
    const controller = new AbortController();
    fetch(`${apiBaseUrl}/api/intent/parse`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        query: nl2sqlState.originalQuery,
        table_name: nl2sqlState.tableName || 'AI_FCCS_RATIOS_V',
      }),
      signal: controller.signal,
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { tokens?: IntentToken[] } | null) => {
        if (!data || !Array.isArray(data.tokens)) return;
        setNL2SQLState((prev) => ({ ...prev, intentTokens: data.tokens || prev.intentTokens }));
      })
      .catch(() => { });
    return () => controller.abort();
  }, [apiBaseUrl, nl2sqlState.isVisible, nl2sqlState.originalQuery, nl2sqlState.tableName]);

  useEffect(() => {
    if (!nl2sqlState.isVisible || !nl2sqlState.tableName) return;
    const controller = new AbortController();
    fetch(`${apiBaseUrl}/api/intent/schema-options/${encodeURIComponent(nl2sqlState.tableName)}`, {
      signal: controller.signal,
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: SchemaOptions | null) => {
        if (!data) return;
        setNL2SQLState((prev) => ({ ...prev, schemaOptions: data }));
      })
      .catch(() => { });
    return () => controller.abort();
  }, [apiBaseUrl, nl2sqlState.isVisible, nl2sqlState.tableName]);

  // Defensive: never render image data URLs (base64) inside execution-details prompt view.
  const sanitizeExecutionPromptContent = (raw: unknown): string => {
    const s = typeof raw === 'string' ? raw : raw == null ? '' : String(raw);
    if (!s.includes('data:image/')) return s;
    let out = '';
    let idx = 0;
    let imgN = 0;
    while (true) {
      const start = s.indexOf('data:image/', idx);
      if (start === -1) {
        out += s.slice(idx);
        break;
      }
      out += s.slice(idx, start);
      // Find end at first whitespace or quote (data URL itself won't contain quotes/spaces)
      let end = start;
      while (end < s.length) {
        const ch = s[end];
        if (ch === ' ' || ch === '\n' || ch === '\t' || ch === '\'' || ch === '"') break;
        end++;
      }
      const dataUrl = s.slice(start, end);
      const header = dataUrl.split(',', 1)[0];
      const mime = header.startsWith('data:') ? header.slice(5).split(';', 1)[0] : '';
      const ext =
        mime === 'image/jpeg'
          ? 'jpg'
          : mime === 'image/png'
            ? 'png'
            : mime === 'image/webp'
              ? 'webp'
              : mime === 'image/gif'
                ? 'gif'
                : 'bin';
      imgN += 1;
      out += `[Image: image-${imgN}.${ext}]`;
      idx = end;
    }
    return out;
  };

  const copyExecutionSection = useCallback((text: string, sectionKey: string) => {
    navigator.clipboard.writeText(text).then(
      () => {
        setCopiedSection(sectionKey);
        setTimeout(() => setCopiedSection(null), 2000);
      },
      () => { }
    );
  }, []);

  const copyMessageContent = useCallback((content: string, messageKey: string) => {
    const text = typeof content === 'string' ? content : '';
    navigator.clipboard.writeText(text).then(
      () => {
        setCopiedMessageId(messageKey);
        setTimeout(() => setCopiedMessageId(null), 2000);
      },
      () => { }
    );
  }, []);

  const workerPathStepKey = (messageId: string | number | undefined, stepIndex: number) =>
    `${String(messageId ?? 'msg')}-worker-step-${stepIndex}`;

  const copyCodeBlock = useCallback((codeString: string) => {
    navigator.clipboard.writeText(codeString).then(() => {
      setCopiedCodeBlockKey(codeBlockCopyKey(codeString));
      setTimeout(() => setCopiedCodeBlockKey(null), 2000);
    });
  }, []);

  const getLatestAnalyticalUserQuestion = useCallback((messageList: any[]): string => {
    for (let i = messageList.length - 1; i >= 0; i -= 1) {
      const message = messageList[i];
      if (message?.role !== 'user') continue;
      if (String(message?.message_kind || '').trim() === 'clarification_response') continue;
      if (String(message?.message_kind || '').trim() === 'agent_selection_response') continue;
      const content = typeof message?.content === 'string' ? message.content.trim() : '';
      if (content) return content;
    }
    return '';
  }, []);

  const handleStreamEvent = useCallback((event: any) => {
    if (!event || typeof event !== 'object') return;

    if (event.type === 'phase') {
      const p = (event.phase || '').toString().trim().toLowerCase();
      if (p === 'planning' || p === 'delegating' || p === 'running' || p === 'finalizing') {
        setStreamPhase(p as StreamPhase);
      }
      return;
    }

    if (event.type === 'nl2sql_detected') {
      setIsSchemaPanelOpen(true);
      setNL2SQLState((prev) => ({
        ...prev,
        isVisible: true,
        detectedToolName: event.tool_name ? String(event.tool_name) : prev.detectedToolName,
        runStatus: 'running',
        tableName: event.table_name ? String(event.table_name) : prev.tableName || 'AI_FCCS_RATIOS_V',
      }));
      return;
    }

    if (event.type === 'nl2sql_state_snapshot') {
      setIsSchemaPanelOpen(true);
      setNL2SQLState((prev) => mergeNL2SQLSnapshot({
        ...prev,
        isVisible: true,
        runStatus: 'running',
      }, event.snapshot || {}));
      return;
    }

    if (event.type === 'tool_started') {
      const key = String(event.tool_call_id || `${event.name || 'tool'}-${Date.now()}`);
      const phase = (event.phase || 'running').toString().toLowerCase();
      const mode = event.mode ? String(event.mode) : undefined;
      const name = String(event.name || 'tool');
      setStreamTools((prev) => {
        const idx = prev.findIndex((t) => t.key === key);
        const nextItem: StreamToolRun = {
          key,
          name,
          phase,
          mode,
          status: 'running',
          startedAtMs: Date.now(),
        };
        if (idx >= 0) {
          const updated = [...prev];
          updated[idx] = { ...updated[idx], ...nextItem };
          return updated;
        }
        return [...prev, nextItem];
      });
      return;
    }

    if (event.type === 'tool_completed') {
      const key = String(event.tool_call_id || event.name || `tool-${Date.now()}`);
      const phase = (event.phase || 'running').toString().toLowerCase();
      const mode = event.mode ? String(event.mode) : undefined;
      const name = String(event.name || 'tool');
      const status = String(event.status || 'completed').toLowerCase() === 'error' ? 'error' : 'completed';
      const durationMs = Number(event.duration_ms || 0);
      setStreamTools((prev) => {
        const idx = prev.findIndex((t) => t.key === key);
        if (idx >= 0) {
          const updated = [...prev];
          updated[idx] = {
            ...updated[idx],
            phase,
            mode,
            name,
            status,
            durationMs,
          };
          return updated;
        }
        return [
          ...prev,
          {
            key,
            name,
            phase,
            mode,
            status,
            startedAtMs: Date.now(),
            durationMs,
          },
        ];
      });
    }
  }, []);

  const setAssistantMessageContent = useCallback((messageId: string, content: string, extra: Record<string, unknown> = {}) => {
    const displayContent = hideIncompleteVegaLiteBlock(content);
    setMessages((prev: any[]) => {
      const assistantIndex = prev.findIndex((msg: any) => msg.id === messageId);
      if (assistantIndex < 0) return prev;
      const updated = [...prev];
      updated[assistantIndex] = {
        ...updated[assistantIndex],
        content: displayContent,
        ...extra,
      };
      return updated;
    });
  }, []);

  const applyPendingApprovalFromControl = useCallback((payload: any, threadId: string, conversationIdValue: number) => {
    pendingApprovalConversationIdRef.current = conversationIdValue;
    setPendingApproval({
      threadId,
      conversationId: conversationIdValue,
      toolName: payload?.tool_name ?? '',
      args: payload?.args ?? {},
      primaryLabel: payload?.primary_action_label ?? 'Approve',
      secondaryLabel: payload?.secondary_action_label ?? 'Reject',
    });
  }, []);

  const applyPendingAgentSelectionFromControl = useCallback((payload: any, threadId: string, conversationIdValue: number) => {
    const agents = Array.isArray(payload?.agents)
      ? payload.agents
        .map((agent: any) => ({
          id: String(agent?.id || '').trim(),
          name: String(agent?.name || agent?.id || 'Fusion Agent').trim(),
          card_url: String(agent?.card_url || '').trim(),
          location_type: typeof agent?.location_type === 'string' ? agent.location_type : undefined,
        }))
        .filter((agent: any) => agent.card_url)
      : [];
    pendingAgentSelectionConversationIdRef.current = conversationIdValue;
    setPendingAgentSelection({
      threadId,
      conversationId: conversationIdValue,
      workerName: String(payload?.worker_name || 'Fusion Agents'),
      query: String(payload?.query || '').trim(),
      agents,
    });
  }, []);

  const applyPendingClarificationToMessage = useCallback((
    messageId: string,
    payload: any,
    threadId: string,
  ) => {
    const clarification: MessageClarification = {
      thread_id: threadId,
      clarification_id: typeof payload?.clarification_id === 'string' ? payload.clarification_id : undefined,
      clarification_type: typeof payload?.clarification_type === 'string' ? payload.clarification_type : undefined,
      question: typeof payload?.question === 'string' ? payload.question : undefined,
      options: Array.isArray(payload?.options) ? payload.options : [],
      allow_free_text: payload?.allow_free_text === true,
      status: 'pending',
      resolved_subject_area: typeof payload?.resolved_subject_area === 'string' ? payload.resolved_subject_area : undefined,
      metric_label: typeof payload?.metric_label === 'string' ? payload.metric_label : undefined,
    };
    setAssistantMessageContent(
      messageId,
      clarification.question || 'I need one quick detail before I can answer that.',
      {
        message_kind: 'clarification_request',
        clarification,
        is_pending: false,
      },
    );
  }, [setAssistantMessageContent]);

  const handlePendingControlLine = useCallback((
    line: string,
    options?: {
      assistantMessageId?: string;
      conversationId?: number;
    },
  ): boolean => {
    if (!line.includes('"type":"pending_approval"') &&
      !line.includes('"type": "pending_approval"') &&
      !line.includes('"type":"pending_clarification"') &&
      !line.includes('"type": "pending_clarification"') &&
      !line.includes('"type":"pending_agent_selection"') &&
      !line.includes('"type": "pending_agent_selection"')) {
      return false;
    }
    try {
      const o = JSON.parse(line) as {
        type?: string;
        thread_id?: string;
        conversation_id?: number;
        payload?: any;
      };
      const pendingConvId = Number(o?.conversation_id ?? options?.conversationId ?? 0);
      const threadId = String(o?.thread_id ?? '');
      if (!pendingConvId || !threadId) return false;
      if (o?.type === 'pending_approval') {
        applyPendingApprovalFromControl(o.payload ?? {}, threadId, pendingConvId);
        return true;
      }
      if (o?.type === 'pending_agent_selection') {
        applyPendingAgentSelectionFromControl(o.payload ?? {}, threadId, pendingConvId);
        return true;
      }
      if (o?.type === 'pending_clarification' && options?.assistantMessageId) {
        applyPendingClarificationToMessage(options.assistantMessageId, o.payload ?? {}, threadId);
        return true;
      }
    } catch {
      return false;
    }
    return false;
  }, [applyPendingAgentSelectionFromControl, applyPendingApprovalFromControl, applyPendingClarificationToMessage]);

  const resumeConversation = useCallback(async ({
    conversationId: resumeConversationId,
    threadId,
    resumePayload,
    optimisticUserMessage,
  }: {
    conversationId: number;
    threadId: string;
    resumePayload: Record<string, unknown>;
    optimisticUserMessage?: {
      id: string;
      role: 'user';
      content: string;
      createdAt: Date;
      message_kind?: string;
    };
  }) => {
    setResumeLoading(true);
    setIsResuming(true);
    setError(null);
    setStreamPhase('running');
    setStreamTools([]);

    const hasClarificationResponse = (
      typeof resumePayload === 'object'
      && resumePayload !== null
      && typeof (resumePayload as { clarification_response?: unknown }).clarification_response === 'object'
      && (resumePayload as { clarification_response?: unknown }).clarification_response !== null
    );
    if (hasClarificationResponse || nl2sqlState.isVisible) {
      const originalQuery = getLatestAnalyticalUserQuestion(messagesRef.current || []);
      setSelectedNL2SQLMessageId(null);
      setIsSchemaPanelOpen(true);
      setNL2SQLState((prev) => ({
        ...createEmptyNL2SQLState(),
        isVisible: true,
        originalQuery: originalQuery || prev.originalQuery,
        runStatus: 'running',
        activeTab: prev.activeTab,
      }));
    }

    const resumedAssistantMessageId = `assistant-resume-${Date.now()}`;
    setMessages((prev: any[]) => {
      const next = [...prev];
      if (optimisticUserMessage) {
        next.push(optimisticUserMessage);
      }
      next.push({
        id: resumedAssistantMessageId,
        role: 'assistant' as const,
        content: PENDING_ASSISTANT_PLACEHOLDER,
        createdAt: new Date(),
        model_id: selectedModelId,
        is_pending: true,
      });
      return next;
    });

    try {
      const res = await fetch(`${apiBaseUrl}${isAgentConversation ? '/api/agent-chat/resume' : '/api/chat/resume'}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          conversation_id: resumeConversationId,
          thread_id: threadId,
          resume: resumePayload,
          model_id: selectedModelId,
        }),
      });
      if (!res.ok) throw new Error(res.statusText || 'Resume failed');

      const reader = res.body?.getReader();
      const decoder = new TextDecoder();
      let assistantMessage = '';
      let streamBuffer = '';
      let sawNestedPendingApproval = false;
      let sawNestedPendingAgentSelection = false;

      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;
        const chunk = decoder.decode(value);
        const hasControlFrame =
          chunk.includes(STREAM_EVENT_PREFIX) ||
          hasPendingInterruptFrame(chunk) ||
          streamBuffer.length > 0;

        if (!hasControlFrame) {
          assistantMessage += chunk;
          setAssistantMessageContent(resumedAssistantMessageId, assistantMessage, { is_pending: false });
          continue;
        }

        streamBuffer += chunk;
        const lines = streamBuffer.split('\n');
        streamBuffer = lines.pop() ?? '';

        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line) {
            assistantMessage += '\n';
            continue;
          }
          if (line.startsWith(STREAM_EVENT_PREFIX)) {
            try {
              handleStreamEvent(JSON.parse(line.slice(STREAM_EVENT_PREFIX.length)));
            } catch { }
            continue;
          }
          const handledPending = handlePendingControlLine(line, {
            assistantMessageId: resumedAssistantMessageId,
            conversationId: resumeConversationId,
          });
            if (handledPending) {
              if (line.includes('pending_approval')) {
                sawNestedPendingApproval = true;
                if (!assistantMessage.trim()) {
                  assistantMessage = 'Awaiting your approval for the suggested action below.';
                }
              } else if (line.includes('pending_agent_selection')) {
                sawNestedPendingAgentSelection = true;
                assistantMessage = 'I found more than one Fusion agent that can handle this. Choose one to continue.';
              } else if (line.includes('pending_clarification')) {
              try {
                const pendingEvent = JSON.parse(line);
                const pendingQuestion = String(pendingEvent?.payload?.question || '').trim();
                if (pendingQuestion) assistantMessage = pendingQuestion;
              } catch { }
            }
            continue;
          }
          assistantMessage += rawLine + '\n';
        }
        setAssistantMessageContent(resumedAssistantMessageId, assistantMessage.trimEnd(), { is_pending: false });
      }

      if (streamBuffer.trim().startsWith(STREAM_EVENT_PREFIX)) {
        try {
          handleStreamEvent(JSON.parse(streamBuffer.trim().slice(STREAM_EVENT_PREFIX.length)));
        } catch { }
      } else if (streamBuffer.trim()) {
        const handledPending = handlePendingControlLine(streamBuffer.trim(), {
          assistantMessageId: resumedAssistantMessageId,
          conversationId: resumeConversationId,
        });
        if (handledPending && streamBuffer.includes('pending_agent_selection')) {
          sawNestedPendingAgentSelection = true;
          assistantMessage = 'I found more than one Fusion agent that can handle this. Choose one to continue.';
          setAssistantMessageContent(resumedAssistantMessageId, assistantMessage, { is_pending: false });
        } else if (handledPending && streamBuffer.includes('pending_clarification')) {
          try {
            const pendingEvent = JSON.parse(streamBuffer.trim());
            const pendingQuestion = String(pendingEvent?.payload?.question || '').trim();
            if (pendingQuestion) {
              assistantMessage = pendingQuestion;
              setAssistantMessageContent(resumedAssistantMessageId, assistantMessage, { is_pending: false });
            }
          } catch { }
        } else if (!handledPending) {
          assistantMessage += streamBuffer;
          setAssistantMessageContent(resumedAssistantMessageId, assistantMessage.trimEnd(), { is_pending: false });
        }
      }

      if (!sawNestedPendingApproval) {
        setPendingApproval(null);
        pendingApprovalConversationIdRef.current = null;
      }
      if (!sawNestedPendingAgentSelection) {
        setPendingAgentSelection(null);
        pendingAgentSelectionConversationIdRef.current = null;
      }
      await loadMessagesRef.current?.(resumeConversationId, { suppressError: true });
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setIsResuming(false);
      setResumeLoading(false);
      setStreamPhase(null);
      setStreamTools([]);
    }
  }, [apiBaseUrl, getLatestAnalyticalUserQuestion, handlePendingControlLine, handleStreamEvent, isAgentConversation, nl2sqlState.isVisible, selectedModelId, setAssistantMessageContent]);

  const handleClarificationSelection = useCallback(async (
    messageId: string,
    clarification: MessageClarification,
    response: { value?: string; label?: string; free_text?: string },
    optimisticContent: string,
  ) => {
    const threadId = String(clarification.thread_id || '').trim();
    const resolvedLabel = String(response.free_text || response.label || response.value || '').trim();
    if (!threadId || !currentConversationId || !resolvedLabel) return;

    setCustomClarificationOpen((prev) => ({ ...prev, [messageId]: false }));
    setCustomClarificationDrafts((prev) => ({ ...prev, [messageId]: '' }));
    setMessages((prev: any[]) => prev.map((msg: any) => (
      msg.id === messageId
        ? {
          ...msg,
          clarification: {
            ...(msg.clarification || {}),
            status: 'resolved',
            selected_value: response.value ?? resolvedLabel,
            selected_label: resolvedLabel,
            free_text: response.free_text,
          },
        }
        : msg
    )));

    await resumeConversation({
      conversationId: currentConversationId,
      threadId,
      resumePayload: {
        clarification_response: {
          value: response.value ?? resolvedLabel,
          label: response.label ?? resolvedLabel,
          ...(response.free_text ? { free_text: response.free_text } : {}),
        },
      },
      optimisticUserMessage: {
        id: `clarification-user-${Date.now()}`,
        role: 'user',
        content: optimisticContent,
        createdAt: new Date(),
        message_kind: 'clarification_response',
      },
    });
  }, [currentConversationId, resumeConversation]);

  const handleClarificationOptionSelection = useCallback(async (
    messageId: string,
    clarification: MessageClarification,
    option: ClarificationOption,
  ) => {
    await handleClarificationSelection(
      messageId,
      clarification,
      { value: option.value, label: option.label },
      option.label,
    );
  }, [handleClarificationSelection]);

  const handleClarificationFreeTextSubmit = useCallback(async (
    messageId: string,
    clarification: MessageClarification,
  ) => {
    const draft = String(customClarificationDrafts[messageId] || '').trim();
    if (!draft) return;
    await handleClarificationSelection(
      messageId,
      clarification,
      { value: draft, label: draft, free_text: draft },
      draft,
    );
  }, [customClarificationDrafts, handleClarificationSelection]);

  type ExportMessage = {
    id: number;
    role: string;
    content: string;
    created_at: string;
    attachments?: Array<{ id: number; mime_type: string; full_url: string; thumbnail_url?: string; file_name?: string }>;
    model_id?: string;
    execution_details?: any;
    sql_queries?: string[];
    chart_svgs?: string[];
  };

  const extractCodeBlocks = (content: string): Array<{ language: string; code: string }> => {
    const blocks: Array<{ language: string; code: string }> = [];
    const re = /```(\w+)?\n([\s\S]*?)```/g;
    let m: RegExpExecArray | null;
    while ((m = re.exec(content)) !== null) {
      blocks.push({
        language: (m[1] || '').trim().toLowerCase(),
        code: (m[2] || '').trim(),
      });
    }
    return blocks;
  };

  const renderVegaSpecToSvg = async (spec: any): Promise<string | null> => {
    const vegaEmbed = (await import('vega-embed')).default;
    const container = document.createElement('div');
    container.style.position = 'fixed';
    container.style.left = '-99999px';
    container.style.top = '0';
    container.style.width = '900px';
    container.style.height = '500px';
    container.style.opacity = '0';
    document.body.appendChild(container);
    try {
      await vegaEmbed(container, spec, {
        actions: false,
        renderer: 'svg',
        defaultStyle: false,
      });
      const svg = container.querySelector('svg');
      return svg ? svg.outerHTML : null;
    } catch {
      return null;
    } finally {
      container.remove();
    }
  };

  const fetchConversationForExport = async (convId: number): Promise<{ conversationTitle: string; messages: ExportMessage[] }> => {
    const [convRes, msgRes] = await Promise.all([
      fetch(`${apiBaseUrl}/api/conversations`),
      fetch(`${apiBaseUrl}/api/conversations/${convId}/messages`),
    ]);
    if (!msgRes.ok) throw new Error(`Failed to load conversation messages (${msgRes.status})`);
    const msgs = await msgRes.json();
    let title = `conversation-${convId}`;
    if (convRes.ok) {
      const conversations = await convRes.json();
      const found = (Array.isArray(conversations) ? conversations : []).find((c: any) => c.id === convId);
      if (found?.title) title = String(found.title);
    }

    const out: ExportMessage[] = (msgs as any[]).map((m) => ({
        id: Number(m.id),
        role: String(m.role),
        content: String(m.content || ''),
        created_at: String(m.created_at || ''),
        attachments: Array.isArray(m.attachments) ? m.attachments : [],
        model_id: m.model_id,
      }));
    await Promise.all(
      out.map(async (item) => {
        if (item.role !== 'assistant') return;
        try {
          const detailsRes = await fetch(`${apiBaseUrl}/api/conversations/${convId}/messages/${item.id}/execution-details`);
          if (detailsRes.ok) {
            item.execution_details = await detailsRes.json();
          }
        } catch {
          // Optional details; ignore individual failures.
        }
      })
    );
    return { conversationTitle: title, messages: out };
  };

  const collectVegaLikeSpecs = (value: unknown, sink: any[] = []): any[] => {
    if (!value) return sink;
    if (Array.isArray(value)) {
      for (const item of value) collectVegaLikeSpecs(item, sink);
      return sink;
    }
    if (typeof value === 'string') {
      const raw = value.trim();
      if (!raw) return sink;
      try {
        collectVegaLikeSpecs(JSON.parse(raw), sink);
      } catch {
        // Not JSON content.
      }
      return sink;
    }
    if (typeof value === 'object') {
      const obj = value as Record<string, unknown>;
      const schema = typeof obj.$schema === 'string' ? obj.$schema : '';
      if (schema.includes('vega-lite')) sink.push(obj);
      for (const v of Object.values(obj)) {
        collectVegaLikeSpecs(v, sink);
      }
    }
    return sink;
  };

  const enrichMessagesWithSqlAndCharts = async (messagesToExport: ExportMessage[]): Promise<ExportMessage[]> => {
    const enriched: ExportMessage[] = [];
    for (const msg of messagesToExport) {
      const blocks = extractCodeBlocks(msg.content || '');
      const sqlQueries = blocks
        .filter((b) => b.language === 'sql' || /^\s*(select|with)\s/i.test(b.code))
        .map((b) => b.code);
      const tc = Array.isArray(msg.execution_details?.tool_calls) ? msg.execution_details.tool_calls : [];
      for (const call of tc) {
        const toolName = String(call?.name || '').toLowerCase();
        const args = call?.args && typeof call.args === 'object' ? call.args : {};
        const sqlFromArgs = (args as any).sql_query || (args as any).sql || (args as any).query;
        if (
          toolName.includes('sql') &&
          typeof sqlFromArgs === 'string' &&
          sqlFromArgs.trim()
        ) {
          sqlQueries.push(sqlFromArgs.trim());
        }
      }
      const dedupSql = Array.from(new Set(sqlQueries));
      const chartSvgs: string[] = [];
      const vegaSpecs: any[] = [];
      for (const b of blocks) {
        if (!b.code) continue;
        try {
          const parsed = JSON.parse(b.code);
          collectVegaLikeSpecs(parsed, vegaSpecs);
        } catch {
          // Not JSON/vega-lite.
        }
      }
      collectVegaLikeSpecs(msg.execution_details?.raw_response, vegaSpecs);
      collectVegaLikeSpecs(msg.execution_details?.tool_calls, vegaSpecs);
      const dedupSpecs = Array.from(new Set(vegaSpecs.map((s) => JSON.stringify(s)))).map((s) => JSON.parse(s));
      for (const spec of dedupSpecs) {
        const svg = await renderVegaSpecToSvg(spec);
        if (svg) chartSvgs.push(svg);
      }
      enriched.push({
        ...msg,
        sql_queries: dedupSql,
        chart_svgs: chartSvgs,
      });
    }
    return enriched;
  };

  const buildHtmlForPdf = (title: string, conversationIdValue: number, exportMessages: ExportMessage[]): string => {
    const stripVegaCodeBlocks = (content: string): string => {
      const withoutVega = (content || '').replace(/```(\w+)?\n([\s\S]*?)```/g, (full, language, code) => {
        const lang = String(language || '').trim().toLowerCase();
        if (lang === 'vega' || lang === 'vega-lite') return '';
        try {
          const parsed = JSON.parse(String(code || '').trim());
          const schema = typeof parsed?.$schema === 'string' ? parsed.$schema : '';
          if (schema.includes('vega-lite')) return '';
        } catch {
          // Not JSON or not a Vega-Lite spec.
        }
        return full;
      });
      return withoutVega.replace(/\n{3,}/g, '\n\n').trim();
    };
    const esc = (s: string) =>
      String(s || '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;');
    const sections = exportMessages.map((msg) => {
      const contentForPdf = stripVegaCodeBlocks(msg.content || '');
      const charts = (msg.chart_svgs || []).map((svg, i) => `<div class="chart-wrap"><div class="label">Chart ${i + 1}</div>${svg}</div>`).join('');
      const sqlBlocks = (msg.sql_queries || []).map((q) => `<pre class="code"><code>${esc(q)}</code></pre>`).join('');
      const traceRows = Array.isArray(msg.execution_details?.prompt_messages)
        ? msg.execution_details.prompt_messages.map((p: any, i: number) => {
          const preview = String(p?.content || '').replace(/\s+/g, ' ').trim().slice(0, 200);
          return `<tr><td>${i + 1}</td><td>${esc(String(p?.role ?? ''))}</td><td>${esc(preview)}</td></tr>`;
        }).join('')
        : '';
      const traceTable = traceRows
        ? `<h4>Execution Trace</h4><table><thead><tr><th>#</th><th>Role</th><th>Content Preview</th></tr></thead><tbody>${traceRows}</tbody></table>`
        : '';
      const tcRows = Array.isArray(msg.execution_details?.tool_calls)
        ? msg.execution_details.tool_calls.map((r: any) => `<tr><td>${esc(String(r.sequence ?? ''))}</td><td>${esc(String(r.name ?? ''))}</td><td>${esc(String(r.invoked_at ?? ''))}</td><td>${esc(String(r.duration_ms ?? ''))}</td></tr>`).join('')
        : '';
      const tcTable = tcRows
        ? `<h4>Tool-Call Audit</h4><table><thead><tr><th>#</th><th>Tool</th><th>Invoked At</th><th>Duration (ms)</th></tr></thead><tbody>${tcRows}</tbody></table>`
        : '';
      return `
        <section>
          <h3>${esc(msg.role.toUpperCase())} <span class="muted">${esc(msg.created_at || '')}</span></h3>
          <pre class="content">${esc(contentForPdf)}</pre>
          ${sqlBlocks ? `<h4>SQL Queries</h4>${sqlBlocks}` : ''}
          ${charts ? `<h4>Visualizations</h4>${charts}` : ''}
          ${traceTable}
          ${tcTable}
        </section>
      `;
    }).join('');
    return `<!doctype html><html><head><meta charset="utf-8"/><title>${esc(title)}</title>
      <style>
        body{font-family:Arial,sans-serif;padding:24px;color:#111;line-height:1.45}
        h1,h2,h3,h4{margin:0 0 8px 0} section{border:1px solid #ddd;border-radius:8px;padding:12px;margin:0 0 14px 0;break-inside:avoid}
        .muted{color:#666;font-size:12px;font-weight:normal;margin-left:8px}
        .content{white-space:pre-wrap;background:#fafafa;border:1px solid #eee;padding:8px;border-radius:6px}
        .code{background:#f6f8fa;border:1px solid #e5e7eb;padding:8px;border-radius:6px;overflow:auto}
        table{width:100%;border-collapse:collapse;font-size:12px}
        th,td{border:1px solid #ddd;padding:6px;text-align:left;vertical-align:top}
        .chart-wrap{border:1px solid #eee;padding:8px;border-radius:6px;margin:8px 0;overflow:auto}
        .label{font-size:12px;color:#666;margin-bottom:6px}
      </style>
    </head><body>
      <h1>Conversation Export</h1>
      <p><strong>Title:</strong> ${esc(title)}<br/><strong>Conversation ID:</strong> ${conversationIdValue}<br/><strong>Exported At:</strong> ${new Date().toISOString()}</p>
      ${sections}
    </body></html>`;
  };

  const handleExportConversation = async () => {
    if (!currentConversationId || isExporting) return;
    setIsExporting(true);
    setError(null);
    try {
      const { conversationTitle, messages: rawMessages } = await fetchConversationForExport(currentConversationId);
      const exportMessages = await enrichMessagesWithSqlAndCharts(rawMessages);
      const html = buildHtmlForPdf(conversationTitle, currentConversationId, exportMessages);
      const win = window.open('', '_blank');
      if (!win) throw new Error('Popup blocked. Allow popups to export PDF.');
      win.document.open();
      win.document.write(html);
      win.document.close();
      win.focus();
      setTimeout(() => {
        win.print();
      }, 350);
    } catch (e: any) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setIsExporting(false);
    }
  };



  // --- SQL Sandbox: edit → execute → stream analysis as new message ---
  const handleSandboxRun = useCallback(async (editedSql: string) => {
    if (!currentConversationId) return;

    // Step 1: Execute the edited SQL
    let results: {
      columns: string[];
      data: Record<string, unknown>[];
      row_count: number;
      row_limit: number | null;
      truncated: boolean;
      message: string | null;
    };
    try {
      const execResp = await fetch(`${apiBaseUrl}/api/sql/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sql: editedSql, conversation_id: currentConversationId }),
      });
      if (!execResp.ok) {
        const err = await execResp.json().catch(() => ({ detail: execResp.statusText }));
        // Show error as ephemeral assistant message
        setMessages(prev => [...prev, {
          id: `sandbox-err-${Date.now()}`,
          role: 'assistant' as const,
          content: `⚠️ **SQL Sandbox Error:** ${err.detail || 'Execution failed'}`,
          createdAt: new Date(),
        }]);
        return;
      }
      const result = await execResp.json();
      if (result.status === 'error') {
        setMessages(prev => [...prev, {
          id: `sandbox-err-${Date.now()}`,
          role: 'assistant' as const,
          content: `⚠️ **SQL Sandbox Error:** ${result.message || 'SQL execution error'}`,
          createdAt: new Date(),
        }]);
        return;
      }
      results = {
        columns: result.columns || [],
        data: result.data || [],
        row_count: typeof result.row_count === 'number' ? result.row_count : (Array.isArray(result.data) ? result.data.length : 0),
        row_limit: typeof result.row_limit === 'number' ? result.row_limit : null,
        truncated: result.truncated === true,
        message: typeof result.message === 'string' ? result.message : null,
      };
    } catch (e: any) {
      setMessages(prev => [...prev, {
        id: `sandbox-err-${Date.now()}`,
        role: 'assistant' as const,
        content: `⚠️ **SQL Sandbox Error:** ${e.message || 'Network error'}`,
        createdAt: new Date(),
      }]);
      return;
    }

    // Step 2: Build the message content with a JSON marker for the paginated table
    const tableJson = JSON.stringify({
      _sandboxTable: true,
      columns: results.columns,
      data: results.data,
      sql_query: editedSql,
      source_type: 'sandbox',
      row_limit: results.row_limit,
      truncated: results.truncated,
    });

    const cappedNote = results.truncated
      ? `\n\n${results.message || `More records exist; the result below is capped to the first ${results.row_limit || 100} rows.`}`
      : '';
    const resultHeading = results.truncated
      ? `### Results (${results.data.length} rows, capped)`
      : `### Results (${results.data.length} rows)`;

    const preamble = `## 📝 SQL Sandbox — Edited Query\n\n\`\`\`sql\n${editedSql}\n\`\`\`\n\n${resultHeading}${cappedNote}\n\n\`\`\`json\n${tableJson}\n\`\`\`\n\n### Analysis\n\n`;

    // Step 3: Create the new assistant message
    const sandboxMsgId = `sandbox-${Date.now()}`;
    setMessages(prev => [...prev, {
      id: sandboxMsgId,
      role: 'assistant' as const,
      content: preamble,
      createdAt: new Date(),
    }]);

    // Step 4: Stream LLM analysis into the message
    const userMsgs = (messagesRef.current || []).filter((m: any) => m.role === 'user');
    const originalQuestion = userMsgs.length > 0 ? userMsgs[userMsgs.length - 1].content : '';

    try {
      const resp = await fetch(`${apiBaseUrl}/api/sql/reanalyze`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sql: editedSql,
          results,
          conversation_id: currentConversationId,
          original_question: originalQuestion,
        }),
      });
      if (resp.ok && resp.body) {
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let analysis = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          analysis += decoder.decode(value);
          const fullContent = preamble + analysis;
          setMessages(prev => {
            const idx = prev.findIndex(m => m.id === sandboxMsgId);
            if (idx >= 0) {
              const updated = [...prev];
              updated[idx] = { ...updated[idx], content: fullContent };
              return updated;
            }
            return prev;
          });
        }
      }
    } catch { /* non-fatal: results are already shown */ }

    // Step 5: Refresh messages to pick up the persisted DB copy
    await loadMessagesRef.current?.(currentConversationId, {
      keepStreamedAssistantIfMissing: true,
      suppressError: true,
    });
  }, [apiBaseUrl, currentConversationId, PDF_MIME]);

  // Input change handler
  const onInputChange = (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    setInputValue(e.target.value);
  };

  useLayoutEffect(() => {
    const textarea = composerInputRef.current;
    if (!textarea) return;
    textarea.style.height = 'auto';
    if (inputValue) {
      textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`;
    }
  }, [inputValue]);

  const addAttachmentsFromFiles = (files: File[]) => {
    const toAdd = files.filter(
      (f) => ALLOWED_IMAGE_TYPES.includes(f.type) || f.type === PDF_MIME
    );
    if (toAdd.length === 0) return;
    const readers = toAdd.map((file) =>
      new Promise<AttachmentItem>((resolve) => {
        const r = new FileReader();
        r.onload = () => {
          const dataUrl = r.result as string;
          const isPdf = file.type === PDF_MIME;
          resolve({
            id: `${isPdf ? 'file' : 'img'}-${Date.now()}-${Math.random().toString(36).slice(2)}`,
            type: isPdf ? 'file' : 'image',
            dataUrl,
            mimeType: file.type,
            fileName: isPdf ? (file.name || 'document.pdf') : undefined,
          });
        };
        r.readAsDataURL(file);
      })
    );
    Promise.all(readers).then((results) => {
      setAttachments((prev) => {
        const seenUrls = new Set(prev.map((a) => a.dataUrl));
        let next = [...prev];
        for (const item of results) {
          if (next.length >= MAX_ATTACHMENTS) break;
          if (seenUrls.has(item.dataUrl)) continue;
          seenUrls.add(item.dataUrl);
          next.push(item);
        }
        return next;
      });
    });
  };

  const handlePaste = (e: React.ClipboardEvent) => {
    if (!imagePasteAllowed) return;
    const items = e.clipboardData?.items;
    if (!items) return;
    const files: File[] = [];
    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      if (item.kind === 'file' && item.type.startsWith('image/')) {
        const file = item.getAsFile();
        if (file && ALLOWED_IMAGE_TYPES.includes(file.type)) files.push(file);
      }
    }
    if (files.length > 0) {
      e.preventDefault();
      addAttachmentsFromFiles(files);
    }
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;
    if (uploadDisabledByPolicy) {
      e.target.value = '';
      return;
    }
    const toAdd = Array.from(files).filter(
      (f) => f.type === PDF_MIME
    );
    addAttachmentsFromFiles(toAdd);
    e.target.value = '';
  };

  const removeAttachment = (id: string) => {
    setAttachments((prev) => prev.filter((a) => a.id !== id));
  };

  // Dedicated clear when switching to New Chat - ensures messages reset even if load effect has edge cases.
  useEffect(() => {
    if (conversationId === null) {
      setMessages([]);
      setCurrentConversationId(null);
      setError(null);
      setAttachments([]);
      setPendingApproval(null);
      pendingApprovalConversationIdRef.current = null;
      setPendingAgentSelection(null);
      pendingAgentSelectionConversationIdRef.current = null;
      setExecutionDetailsMessageId(null);
      clearAGUIState();
    }
  }, [clearAGUIState, conversationId]);

  // Load messages when conversationId changes (but only if not currently sending a message).
  // Note: We intentionally omit apiBaseUrl from deps and use apiBaseUrlRef instead.
  // When ApiConfigProvider's refreshSettings() updates apiBaseUrl, that would otherwise
  // re-run this effect and race with an in-flight loadMessages, causing "reload" flicker.
  useEffect(() => {
    const abortController = new AbortController();
    const signal = abortController.signal;

    // Skip reload if this is a conversation we just created
    if (conversationId === justCreatedConversationId.current) {
      justCreatedConversationId.current = null; // Clear the flag
      setCurrentConversationId(conversationId);
      return;
    }

    // New Chat: conversationId is null — reset right panel to empty state so user can start fresh
    if (conversationId === null) {
      setCurrentConversationId(null);
      setMessages([]);
      setError(null);
      setAttachments([]);
      setPendingApproval(null);
      pendingApprovalConversationIdRef.current = null;
      setPendingAgentSelection(null);
      pendingAgentSelectionConversationIdRef.current = null;
      setExecutionDetailsMessageId(null); // Close execution details modal
      clearAGUIState();
      return;
    }

    // Only reload if conversationId actually changed from outside (user selected different conversation)
    // and we're not in the middle of sending a message. Do not clear pending approval if we're
    // switching TO the conversation that has the pending approval (avoids race with onConversationCreated).
    if (conversationId !== currentConversationId && !isSendingMessage.current) {
      setCurrentConversationId(conversationId);
      clearAGUIState();
      const switchingToConvWithPending = pendingApprovalConversationIdRef.current != null && pendingApprovalConversationIdRef.current === conversationId;
      const switchingToConvWithPendingAgentSelection = pendingAgentSelectionConversationIdRef.current != null && pendingAgentSelectionConversationIdRef.current === conversationId;
      if (!switchingToConvWithPending) {
        setPendingApproval(null);
        pendingApprovalConversationIdRef.current = null;
      }
      if (!switchingToConvWithPendingAgentSelection) {
        setPendingAgentSelection(null);
        pendingAgentSelectionConversationIdRef.current = null;
      }
      loadMessages(conversationId, { signal });
    } else if (conversationId === currentConversationId && conversationId !== null && messages.length === 0 && !isSendingMessage.current) {
      // If conversationId matches but we have no messages, load them (initial load)
      loadMessages(conversationId, { signal });
    }

    return () => abortController.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- apiBaseUrl omitted intentionally; loadMessages uses apiBaseUrlRef
  }, [clearAGUIState, conversationId]);

  // Close execution details modal on Escape
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && executionDetailsMessageId != null) {
        setExecutionDetailsMessageId(null);
      }
      if (e.key === 'Escape' && activeImage != null) {
        setActiveImage(null);
      }
      if (e.key === 'Escape' && activePdf != null) {
        setActivePdf(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [executionDetailsMessageId, activeImage, activePdf]);

  // Fetch execution details when user opens modal (clicks icon on assistant message).
  // Use conversationId (prop from URL) rather than currentConversationId so we fetch even when
  // internal state hasn't synced yet (e.g. after remount).
  useEffect(() => {
    if (executionDetailsMessageId == null || conversationId == null) {
      setExecutionDetailsData(null);
      setExecutionDetailsError(null);
      setExecutionDetailsLoading(false);
      return;
    }
    if (!executionDetailsEnabled) {
      setExecutionDetailsData(null);
      setExecutionDetailsError(null);
      setExecutionDetailsLoading(false);
      return;
    }
    let cancelled = false;
    setExecutionDetailsLoading(true);
    setExecutionDetailsError(null);
    fetch(
      `${apiBaseUrl}/api/conversations/${conversationId}/messages/${executionDetailsMessageId}/execution-details`
    )
      .then((res) => {
        if (cancelled) return;
        if (!res.ok) {
          if (res.status === 404) return { _noDetails: true };
          throw new Error(res.statusText || 'Failed to load execution details');
        }
        return res.json();
      })
      .then((data) => {
        if (cancelled) return;
        setExecutionDetailsLoading(false);
        if (data && (data as any)._noDetails) {
          setExecutionDetailsData(null);
          setExecutionDetailsError('Execution details were not recorded for this message. This can happen for older messages or when metadata was not saved.');
          return;
        }
        setExecutionDetailsData(data as any);
        setExecutionDetailsError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setExecutionDetailsLoading(false);
          setExecutionDetailsError(err instanceof Error ? err.message : 'Failed to load execution details');
          setExecutionDetailsData(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [executionDetailsMessageId, conversationId, apiBaseUrl, executionDetailsEnabled]);

  // Render Mermaid graph when execution details include graph_mermaid
  useEffect(() => {
    if (!executionDetailsEnabled && executionDetailsMessageId != null) {
      setExecutionDetailsMessageId(null);
    }
  }, [executionDetailsEnabled, executionDetailsMessageId]);

  useEffect(() => {
    const mermaidSrc = executionDetailsData?.graph_mermaid;
    const container = graphMermaidRef.current;
    if (!mermaidSrc || !container) return;
    try {
      container.textContent = mermaidSrc;
      container.classList.add('mermaid');
      const run = async () => {
        try {
          const mermaid = (await import('mermaid')).default;
          mermaid.initialize({ startOnLoad: false });
          // @ts-ignore - suppressErrors is a valid runtime option
          await mermaid.run({ nodes: [container], suppressErrors: true });
        } catch {
          container.classList.remove('mermaid');
          container.innerHTML = '';
          const pre = document.createElement('pre');
          pre.className = 'text-xs text-gray-500 dark:text-gray-400 p-2';
          pre.textContent = 'Could not render graph.';
          container.appendChild(pre);
        }
      };
      run();
    } catch {
      container.textContent = 'Could not render graph.';
    }
    return () => {
      container.textContent = '';
      container.classList.remove('mermaid');
      container.innerHTML = '';
    };
  }, [executionDetailsData?.graph_mermaid, executionDetailsMessageId]);

  const loadMessages = useCallback(async (
    convId: number | null,
    options?: {
      keepStreamedAssistantIfMissing?: boolean;
      signal?: AbortSignal;
      suppressError?: boolean;
    }
  ) => {
    if (!convId) {
      setMessages([]);
      if (!options?.suppressError) {
        setError(null);
      }
      return;
    }

    setMessagesLoading(true);
    try {
      const base = apiBaseUrlRef.current;
      const response = await fetch(`${base}/api/conversations/${convId}/messages`, {
        signal: options?.signal,
      });
      if (options?.signal?.aborted) return;
      if (response.ok) {
        const dbMessages = await response.json();
        if (options?.signal?.aborted) return;
        setError(null);
        const sortedDbMessages = [...dbMessages].sort((a: any, b: any) => {
          const normalizeTimestamp = (value: unknown) => {
            if (typeof value !== 'string' || !value.trim()) return Number.NaN;
            const raw = value.includes('Z') ? value : `${value}Z`;
            return Date.parse(raw);
          };
          const createdAtDelta = normalizeTimestamp(a?.created_at) - normalizeTimestamp(b?.created_at);
          if (Number.isFinite(createdAtDelta) && createdAtDelta !== 0) return createdAtDelta;
          return Number(a?.id || 0) - Number(b?.id || 0);
        });
        const formattedMessages = sortedDbMessages.map((msg: any) => ({
          id: `db-${msg.id}`,
          role: msg.role,
          content: msg.content,
          createdAt: msg.created_at ? new Date(msg.created_at) : new Date(),
          attachments: Array.isArray(msg.attachments) ? msg.attachments : [],
          model_id: msg.model_id ?? undefined,
          is_pending: msg.is_pending === true,
          worker_sequence: Array.isArray(msg.worker_sequence) ? msg.worker_sequence : [],
          nl2sql_artifacts: msg.nl2sql_artifacts ?? null,
          answer_trace: msg.answer_trace ?? null,
          message_kind: typeof msg.message_kind === 'string' ? msg.message_kind : undefined,
          clarification: msg.clarification && typeof msg.clarification === 'object' ? msg.clarification : null,
          clarification_context_used: Array.isArray(msg.clarification_context_used) ? msg.clarification_context_used : [],
        }));
        if (options?.keepStreamedAssistantIfMissing) {
          setMessages((prev) => {
            if (formattedMessages.length >= prev.length) return formattedMessages;
            const last = prev[prev.length - 1];
            if (
              last?.role === 'assistant' &&
              last?.content != null &&
              String(last.content).trim() !== '' &&
              prev.length === formattedMessages.length + 1
            ) {
              return [...formattedMessages, last];
            }
            return formattedMessages;
          });
        } else {
          setMessages(formattedMessages);
        }
      } else {
        const loadError = new Error(`Failed to load messages (${response.status})`);
        if (options?.suppressError) {
          console.warn("Background message reload failed:", loadError);
        } else {
          setError(loadError);
        }
      }
    } catch (err) {
      if (err instanceof Error && err.name === 'AbortError') return;
      const loadError = err instanceof Error ? err : new Error("Failed to load messages");
      if (options?.suppressError) {
        console.warn("Background message reload failed:", loadError);
      } else {
        console.error("Error loading messages:", err);
        setError(loadError);
      }
    } finally {
      setMessagesLoading(false);
    }
  }, []);

  useEffect(() => {
    loadMessagesRef.current = loadMessages as (convId: number, options?: {
      keepStreamedAssistantIfMissing?: boolean;
      signal?: AbortSignal;
      suppressError?: boolean;
    }) => Promise<void>;
  }, [loadMessages]);

  const hasPendingAssistantMessage = useMemo(
    () => messages.some((msg: any) => msg?.role === 'assistant' && msg?.is_pending === true),
    [messages]
  );

  useEffect(() => {
    if (!currentConversationId || !hasPendingAssistantMessage || isSendingMessage.current) {
      return;
    }
    const intervalId = window.setInterval(() => {
      void loadMessages(currentConversationId, { suppressError: true });
    }, 2000);
    return () => window.clearInterval(intervalId);
  }, [currentConversationId, hasPendingAssistantMessage, loadMessages]);

  const submitChatMessage = async (messageText: string, options: SubmitChatMessageOptions = {}) => {
    const message = messageText.trim();
    const attachmentItems = isStartingWithAgent ? [] : (options.attachmentItems ?? []);
    const hasAttachments = attachmentItems.length > 0;

    if ((!message && !hasAttachments) || isLoading || isResuming || isAgentReadOnly || agentContext === null) {
      return;
    }

    console.log("Form submitted with message:", message, "attachments:", attachmentItems.length);
    console.log("Current messages count:", messages.length);

    if (options.clearComposer) {
      setInputValue('');
      setAttachments([]);
    }
    const attachmentsToSend = [...attachmentItems];

    // Always use manual API call to ensure it goes to the correct backend
    console.log("Using manual chat API call", { apiBaseUrl, selectedStartAgentId });
    setIsLoading(true);
    setError(null);
    setSelectedNL2SQLMessageId(null);
    resetNL2SQLRun(message);
    isSendingMessage.current = true; // Mark that we're sending a message

    let activeConversationId: number | null = currentConversationId;
    let sendAsAgentConversation = isAgentConversation;
    const startedWithoutConversation = !activeConversationId;

    try {
      // If no conversation exists, create one first
      if (!activeConversationId) {
        const startAgentId = selectedStartAgentId;
        const convResponse = startAgentId !== null
          ? await fetch(`${apiBaseUrl}/api/agents/${startAgentId}/conversations`, { method: 'POST' })
          : await fetch(`${apiBaseUrl}/api/conversations`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
            },
            body: JSON.stringify({
              title: 'New Conversation',
              user_name: 'User',
            }),
          });

        if (convResponse.ok) {
          const newConv = await convResponse.json();
          activeConversationId = newConv.id as number;
          setCurrentConversationId(activeConversationId);
          // Mark this as a conversation we just created to prevent immediate reload
          justCreatedConversationId.current = activeConversationId;

          if (startAgentId !== null) {
            const contextResponse = await fetch(`${apiBaseUrl}/api/conversations/${activeConversationId}/agent-context`);
            if (!contextResponse.ok) throw new Error('Unable to load the selected agent configuration');
            const context = await contextResponse.json() as AgentConversationContext;
            if (context.kind !== 'agent') throw new Error('The selected agent conversation was not configured correctly');
            setAgentContext(context);
            sendAsAgentConversation = true;
          }
        } else {
          const payload = await convResponse.json().catch(() => ({}));
          throw new Error(payload.detail || 'Failed to create conversation');
        }
      }

      // At this point, activeConversationId should be set
      if (!activeConversationId) {
        throw new Error('No conversation ID available');
      }

      // TypeScript guard: activeConversationId is now definitely a number
      const convId: number = activeConversationId;
      const shouldRefreshConversationsSoon =
        startedWithoutConversation || justCreatedConversationId.current === convId;

      // Deduplicate by dataUrl so we never send or show the same file twice
      const seenDataUrls = new Set<string>();
      const imagesToSend = attachmentsToSend
        .filter((a) => a.type === 'image' && !seenDataUrls.has(a.dataUrl) && (seenDataUrls.add(a.dataUrl), true));
      seenDataUrls.clear();
      const filesToSend = attachmentsToSend
        .filter((a) => a.type === 'file' && !seenDataUrls.has(a.dataUrl) && (seenDataUrls.add(a.dataUrl), true));
      const uniqueAttachments = [...imagesToSend, ...filesToSend];
      // Add user message to UI immediately using functional update
      const userMessage = {
        id: `user-${Date.now()}`,
        role: 'user' as const,
        content: message || (uniqueAttachments.length > 0 ? '[Attachment(s)]' : ''),
        createdAt: new Date(),
        // optimistic attachments, will be replaced on loadMessages()
        attachments: uniqueAttachments.map((a) =>
          a.type === 'image'
            ? { id: a.id, mime_type: a.mimeType, thumbnail_url: a.dataUrl, full_url: a.dataUrl, _optimistic: true }
            : { id: a.id, mime_type: PDF_MIME, full_url: a.dataUrl, file_name: a.fileName || 'document.pdf', _optimistic: true }
        ),
      };

      // Get current messages for API request
      const currentMessages = messages || [];

      // Add user message to UI immediately
      setMessages((prev) => [...prev, userMessage]);

      // Build last user message: text + optional images + optional files
      const lastUserMessage: {
        role: string;
        content: string;
        images?: Array<{ data_url: string }>;
        files?: Array<{ data_url: string; file_name: string }>;
      } = { role: 'user', content: message || '' };
      if (imagesToSend.length > 0) {
        lastUserMessage.images = imagesToSend.map((img) => ({ data_url: img.dataUrl }));
      }
      if (filesToSend.length > 0) {
        lastUserMessage.files = filesToSend.map((f) => ({
          data_url: f.dataUrl,
          file_name: f.fileName || 'document.pdf',
        }));
      }
      // lastUserMessage.files/images are already deduplicated by dataUrl via imagesToSend/filesToSend

      // Send message with conversation ID
      const response = await fetch(`${apiBaseUrl}${sendAsAgentConversation ? '/api/agent-chat' : '/api/chat'}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          conversation_id: convId,
          messages: [
            ...currentMessages.map((m: any) => ({
              role: m.role,
              content: m.content,
            })),
            lastUserMessage,
          ],
          web_search_enabled: webSearchAllowed && webSearchEnabled,
          model_id: selectedModelId,
        }),
      });

      if (!response.ok) {
        const errorText = await response.text();
        console.error("API Error:", response.status, errorText);
        throw new Error(`HTTP error! status: ${response.status}, message: ${errorText.substring(0, 200)}`);
      }

      // Handle streaming response
      const reader = response.body?.getReader();
      const decoder = new TextDecoder();

      if (reader) {
        let assistantMessage = "";
        const assistantMessageId = `assistant-${Date.now()}`;
        let streamBuffer = '';
        setStreamPhase('planning');
        setStreamTools([]);
        // Create initial assistant message (include model_id so UI can show it before loadMessages)
        const initialAssistantMessage = {
          id: assistantMessageId,
          role: 'assistant' as const,
          content: "",
          createdAt: new Date(),
          model_id: selectedModelId,
        };

        // Add empty assistant message using functional update to ensure we have the user message
        setMessages((prev) => [...prev, initialAssistantMessage]);

        let didSetPendingInterrupt = false;
        const applyAssistantText = (text: string) => {
          const displayText = hideIncompleteVegaLiteBlock(text);
          setMessages((prev: any[]) => {
            const assistantIndex = prev.findIndex((msg: any) => msg.id === assistantMessageId);
            if (assistantIndex >= 0) {
              const updated = [...prev];
              updated[assistantIndex] = {
                ...updated[assistantIndex],
                content: displayText,
              };
              return updated;
            }
            return [...prev, {
              id: assistantMessageId,
              role: 'assistant' as const,
              content: displayText,
              createdAt: new Date(),
              model_id: selectedModelId,
            }];
          });
        };

        while (true) {
          const { done, value } = await reader.read();
          if (done) {
            break;
          }

          const chunk = decoder.decode(value);
          const hasControlFrame =
            chunk.includes(STREAM_EVENT_PREFIX) ||
            hasPendingInterruptFrame(chunk) ||
            streamBuffer.length > 0;

          if (!hasControlFrame) {
            assistantMessage += chunk;
            applyAssistantText(assistantMessage);
            console.log("Received chunk:", chunk);
            continue;
          }

          streamBuffer += chunk;
          const lines = streamBuffer.split('\n');
          streamBuffer = lines.pop() ?? '';

          for (const rawLine of lines) {
            const line = rawLine.trim();
            if (!line) {
              assistantMessage += '\n';
              continue;
            }

            if (line.startsWith(STREAM_EVENT_PREFIX)) {
              const eventJson = line.slice(STREAM_EVENT_PREFIX.length);
              try {
                const evt = JSON.parse(eventJson);
                handleStreamEvent(evt);
              } catch {
                // Ignore malformed progress frames.
              }
              continue;
            }

            if (handlePendingControlLine(line, { assistantMessageId, conversationId: convId })) {
              didSetPendingInterrupt = true;
              if (line.includes('pending_approval') && !assistantMessage.trim()) {
                assistantMessage = 'Awaiting your approval for the suggested action below.';
              } else if (line.includes('pending_agent_selection')) {
                assistantMessage = 'I found more than one Fusion agent that can handle this. Choose one to continue.';
              } else if (line.includes('pending_clarification')) {
                try {
                  const pendingEvent = JSON.parse(line);
                  const pendingQuestion = String(pendingEvent?.payload?.question || '').trim();
                  if (pendingQuestion) assistantMessage = pendingQuestion;
                } catch { }
              }
              continue;
            }

            assistantMessage += rawLine + '\n';
          }
          applyAssistantText(assistantMessage.trimEnd());

          console.log("Received chunk:", chunk);
        }
        // Handle any trailing buffer content (plain text or final event frame)
        if (streamBuffer.trim().startsWith(STREAM_EVENT_PREFIX)) {
          const eventJson = streamBuffer.trim().slice(STREAM_EVENT_PREFIX.length);
          try {
            const evt = JSON.parse(eventJson);
            handleStreamEvent(evt);
          } catch { }
        } else if (handlePendingControlLine(streamBuffer.trim(), { assistantMessageId, conversationId: convId })) {
          didSetPendingInterrupt = true;
          if (streamBuffer.includes('pending_agent_selection')) {
            assistantMessage = 'I found more than one Fusion agent that can handle this. Choose one to continue.';
            applyAssistantText(assistantMessage);
          } else if (streamBuffer.includes('pending_clarification')) {
            try {
              const pendingEvent = JSON.parse(streamBuffer.trim());
              const pendingQuestion = String(pendingEvent?.payload?.question || '').trim();
              if (pendingQuestion) {
                assistantMessage = pendingQuestion;
                applyAssistantText(assistantMessage);
              }
            } catch { }
          }
        } else if (streamBuffer.trim()) {
          assistantMessage += streamBuffer;
          applyAssistantText(assistantMessage.trimEnd());
        }
        console.log("Full response:", assistantMessage);
        setIsLoading(false);
        isSendingMessage.current = false; // Mark that we're done sending
        setStreamPhase(null);
        setStreamTools([]);
        setNL2SQLState((prev) => prev.isVisible ? { ...prev, runStatus: didSetPendingInterrupt ? prev.runStatus : 'finished' } : prev);

        if (!didSetPendingInterrupt) {
          // Refetch messages so the new assistant message gets its DB id (for execution-details icon)
          await loadMessages(convId, { suppressError: true });
        }

        if (shouldRefreshConversationsSoon) {
          setTimeout(() => {
            try {
              refreshConversations?.();
            } catch { }
          }, 2500);
        }

        if (activeConversationId && activeConversationId !== conversationId) {
          onConversationCreated(activeConversationId);
        }
      } else {
        console.error("Reader not available");
        setIsLoading(false);
        isSendingMessage.current = false;
        setStreamPhase(null);
        setStreamTools([]);
        setNL2SQLState((prev) => prev.isVisible ? { ...prev, runStatus: 'error' } : prev);
      }
    } catch (err) {
      console.error("Error with manual API call:", err);
      setIsLoading(false);
      isSendingMessage.current = false;
      setStreamPhase(null);
      setStreamTools([]);
      setNL2SQLState((prev) => prev.isVisible ? { ...prev, runStatus: 'error' } : prev);
      setError(err instanceof Error ? err : new Error(String(err)));

      // Show error in UI
      const errorMessage = {
        id: `error-${Date.now()}`,
        role: 'assistant' as const,
        content: `Error: ${err instanceof Error ? err.message : String(err)}`,
        createdAt: new Date(),
      };
      setMessages((prev: any[]) => [...prev, errorMessage]);
    }
  };

  // Form submission handler
  const onSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    await submitChatMessage(inputValue, {
      attachmentItems: attachments,
      clearComposer: true,
    });
  };

  const runIntentQuery = (query: string) => {
    void submitChatMessage(query, {
      attachmentItems: [],
      clearComposer: false,
    });
  };

  // Debug: Log messages and loading state
  console.log("Current messages:", messages);
  console.log("Is loading:", isLoading);
  console.log("Error:", error);
  console.log("Input value:", inputValue);

  // Custom components for react-markdown
  const getMarkdownComponents = (currentMessage: any, disableSandboxEdit: boolean = false) => ({
    a: ({ href, children, ...props }: any) => {
      if (!href) {
        return <span {...props}>{children}</span>;
      }
      return (
        <a
          href={href}
          {...props}
          target="_blank"
          rel="noopener noreferrer"
          className="underline underline-offset-2 hover:opacity-90"
        >
          {children}
        </a>
      );
    },
    code: ({ node, inline, className, children, ...props }: any) => {
      const match = /language-(\w+)/.exec(className || '');
      const language = match ? match[1] : '';
      const codeString = String(children).replace(/\n$/, '');

      const clipboardSvg = (
        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
        </svg>
      );

      // If it's an HTML code block, render in iframe instead of showing code
      if (language === 'html' && !inline) {
        const key = codeBlockCopyKey(codeString);
        return (
          <div className="relative my-2">
            <div className="absolute top-2 right-2 z-10">
              <button
                type="button"
                onClick={() => copyCodeBlock(codeString)}
                className="p-1.5 rounded bg-gray-600 hover:bg-gray-500 text-gray-200 hover:text-white transition-colors"
                title="Copy to clipboard"
                aria-label="Copy code"
              >
                {copiedCodeBlockKey === key ? <span className="text-xs">Copied!</span> : clipboardSvg}
              </button>
            </div>
            <ArtifactRenderer html={codeString} />
          </div>
        );
      }

      // If it's a Vega-Lite spec: try parsing any non-inline code block as JSON; render if $schema contains vega-lite
      // Also intercept sandbox-table JSON markers for PaginatedTable
      if (!inline) {
        try {
          const parsed = JSON.parse(codeString) as Record<string, unknown>;

          // Sandbox paginated table
          if (parsed?._sandboxTable === true) {
            return (
              <PaginatedTable
                columns={parsed.columns as string[]}
                data={parsed.data as Record<string, unknown>[]}
                pageSize={20}
              />
            );
          }

        } catch {
          // Not valid JSON or not Vega-Lite; fall through to default code block
        }

        const parsedVega = parseVegaLiteSpec(codeString);
        if (parsedVega.spec) {
          const key = codeBlockCopyKey(codeString);
          return (
            <div className="relative my-2">
              <div className="absolute top-2 right-2 z-10">
                <button
                  type="button"
                  onClick={() => copyCodeBlock(codeString)}
                  className="p-1.5 rounded bg-gray-600 hover:bg-gray-500 text-gray-200 hover:text-white transition-colors"
                  title="Copy to clipboard"
                  aria-label="Copy code"
                >
                  {copiedCodeBlockKey === key ? <span className="text-xs">Copied!</span> : clipboardSvg}
                </button>
              </div>
              <VegaLiteEmbed spec={parsedVega.spec} />
            </div>
          );
        }

      }

      // Default code block rendering for inline code
      if (inline) {
        return (
          <code className="px-1.5 py-0.5 bg-gray-200 dark:bg-gray-700 rounded text-sm" {...props}>
            {children}
          </code>
        );
      }

      // SQL Sandbox: enhanced rendering for SQL code blocks
      // Detect SQL by language tag OR by content heuristic (LLM often omits the tag)
      const isSqlBlock = !inline && (
        language === 'sql' ||
        (!language && /^\s*(SELECT|WITH)\s/i.test(codeString.trim()))
      );
      if (isSqlBlock) {
        let userQuestion: string | undefined;
        const currentId = String(currentMessage?.id ?? '');
        const idx = messages.findIndex((m: any) => String(m?.id ?? '') === currentId);
        if (idx > 0) {
          for (let i = idx - 1; i >= 0; i -= 1) {
            if (messages[i]?.role === 'user' && typeof messages[i]?.content === 'string' && messages[i].content.trim()) {
              userQuestion = messages[i].content.trim();
              break;
            }
          }
        }
        if (!userQuestion) {
          const lastUser = [...messages].reverse().find((m: any) => m?.role === 'user' && typeof m?.content === 'string' && m.content.trim());
          userQuestion = lastUser?.content?.trim();
        }
        return (
          <SqlSandboxPanel
            originalSql={codeString}
            apiBaseUrl={apiBaseUrl}
            conversationId={currentConversationId}
            messageId={String(currentMessage?.id ?? '')}
            messages={messages}
            userQuestion={userQuestion}
            onSandboxRun={handleSandboxRun}
            disableEdit={disableSandboxEdit || !sqlSandboxEnabled}
            dashboardsEnabled={dashboardsEnabled}
          />
        );
      }

      // Code block rendering (lighter dark gray for SQL/code blocks) with copy button
      const key = codeBlockCopyKey(codeString);
      return (
        <div className="relative my-2">
          <div className="absolute top-2 right-2 z-10">
            <button
              type="button"
              onClick={() => copyCodeBlock(codeString)}
              className="p-1.5 rounded bg-gray-600 hover:bg-gray-500 text-gray-200 hover:text-white transition-colors"
              title="Copy to clipboard"
              aria-label="Copy code"
            >
              {copiedCodeBlockKey === key ? <span className="text-xs">Copied!</span> : clipboardSvg}
            </button>
          </div>
          <pre className="my-2 rounded-lg bg-gray-700 p-4 pr-12 dark:bg-gray-800 whitespace-pre-wrap break-words [overflow-wrap:anywhere] overflow-x-hidden">
            <code className="text-sm text-gray-100 whitespace-pre-wrap break-words [overflow-wrap:anywhere]" {...props}>
              {children}
            </code>
          </pre>
        </div>
      );
    },
    p: ({ node, children, ...props }: any) => {
      // Code blocks (<pre>) cannot be nested inside <p> tags per HTML spec — use div when any descendant is block-level code
      const hasBlockCodeInAst = node?.children?.some((child: any) =>
        child.type === 'code' || child.tagName === 'code' || child.tagName === 'pre'
      );

      const hasPreInRenderedChildren = (elements: React.ReactNode): boolean => {
        return React.Children.toArray(elements).some((child: any) => {
          if (!React.isValidElement(child)) return false;
          if (child.type === 'pre') return true;
          if (child.type === React.Fragment) return hasPreInRenderedChildren((child.props as { children?: React.ReactNode })?.children);
          const props = child.props as { className?: string; children?: React.ReactNode };
          if (typeof props?.className === 'string' && (props.className.includes('bg-gray-700') || props.className.includes('bg-gray-800'))) return true;
          return hasPreInRenderedChildren(props?.children ?? []);
        });
      };

      if (hasBlockCodeInAst || hasPreInRenderedChildren(children)) {
        return <div className="mb-2 last:mb-0">{children}</div>;
      }
      return <p className="mb-2 last:mb-0" {...props}>{children}</p>;
    },
    ul: ({ children }: any) => <ul className="list-disc list-inside mb-2 space-y-1">{children}</ul>,
    ol: ({ children }: any) => <ol className="list-decimal list-inside mb-2 space-y-1">{children}</ol>,
    li: ({ children }: any) => <li className="ml-4">{children}</li>,
    h1: ({ children }: any) => <h1 className="text-2xl font-bold mb-2 mt-4 first:mt-0">{children}</h1>,
    h2: ({ children }: any) => <h2 className="text-xl font-bold mb-2 mt-4 first:mt-0">{children}</h2>,
    h3: ({ children }: any) => <h3 className="text-lg font-bold mb-2 mt-4 first:mt-0">{children}</h3>,
    blockquote: ({ children }: any) => (
      <blockquote className="border-l-4 border-gray-300 dark:border-gray-600 pl-4 italic my-2">
        {children}
      </blockquote>
    ),
    table: ({ children }: any) => (
      <ExpandableTable>
        <table className="w-full table-fixed border border-gray-300 dark:border-gray-600 border-collapse text-sm">
          {children}
        </table>
      </ExpandableTable>
    ),
    thead: ({ children }: any) => <thead className="bg-gray-100 dark:bg-gray-800">{children}</thead>,
    tbody: ({ children }: any) => <tbody>{children}</tbody>,
    tr: ({ children }: any) => (
      <tr className="border-b border-gray-200 dark:border-gray-700">{children}</tr>
    ),
    th: ({ children }: any) => (
      <th className="border border-gray-300 dark:border-gray-600 px-3 py-2 text-left font-semibold text-gray-900 dark:text-gray-100 whitespace-normal break-words [overflow-wrap:anywhere]">
        {children}
      </th>
    ),
    td: ({ children }: any) => (
      <td className="border border-gray-300 dark:border-gray-600 px-3 py-2 text-gray-800 dark:text-gray-200 whitespace-normal break-words [overflow-wrap:anywhere] align-top">
        {children}
      </td>
    ),
  });

  const userQuestionByMessageId = useMemo(() => {
    const map = new Map<string, string>();
    let lastUserQuestion = '';
    for (const message of messages) {
      const isClarificationResponse = String((message as any)?.message_kind || '').trim() === 'clarification_response';
      const isAgentSelectionResponse = String((message as any)?.message_kind || '').trim() === 'agent_selection_response';
      if (message?.role === 'user' && !isClarificationResponse && !isAgentSelectionResponse && typeof message?.content === 'string' && message.content.trim()) {
        lastUserQuestion = message.content.trim();
      }
      map.set(String(message?.id ?? ''), lastUserQuestion);
    }
    return map;
  }, [messages]);

  const nl2sqlArtifactMessages = useMemo(() => {
    let lastUserQuestion = '';
    const items: Array<{
      id: string;
      artifacts: Record<string, unknown>;
      originalQuery: string;
    }> = [];

    for (const message of messages) {
      const isClarificationResponse = String((message as any)?.message_kind || '').trim() === 'clarification_response';
      const isAgentSelectionResponse = String((message as any)?.message_kind || '').trim() === 'agent_selection_response';
      if (message?.role === 'user' && !isClarificationResponse && !isAgentSelectionResponse && typeof message?.content === 'string' && message.content.trim()) {
        lastUserQuestion = message.content.trim();
      }
      if (
        message?.role === 'assistant' &&
        message?.nl2sql_artifacts &&
        typeof message.nl2sql_artifacts === 'object'
      ) {
        items.push({
          id: String(message?.id ?? ''),
          artifacts: message.nl2sql_artifacts as Record<string, unknown>,
          originalQuery: lastUserQuestion,
        });
      }
    }

    return items;
  }, [messages]);

  useEffect(() => {
    if (isLoading || isResuming) return;
    if (nl2sqlArtifactMessages.length === 0) {
      lastAutoOpenedNL2SQLMessageIdRef.current = null;
      setSelectedNL2SQLMessageId(null);
      setNL2SQLState((prev) => (prev.isVisible ? createEmptyNL2SQLState() : prev));
      return;
    }

    const selectedEntry = nl2sqlArtifactMessages.find((item) => item.id === selectedNL2SQLMessageId)
      ?? nl2sqlArtifactMessages[nl2sqlArtifactMessages.length - 1];
    const nextSelectedMessageId = selectedEntry?.id ?? null;

    if (
      nextSelectedMessageId
      && nextSelectedMessageId !== lastAutoOpenedNL2SQLMessageIdRef.current
    ) {
      setIsSchemaPanelOpen(true);
      lastAutoOpenedNL2SQLMessageIdRef.current = nextSelectedMessageId;
    }

    if (nextSelectedMessageId && nextSelectedMessageId !== selectedNL2SQLMessageId) {
      setSelectedNL2SQLMessageId(nextSelectedMessageId);
    }

    if (!selectedEntry) return;

    setNL2SQLState((prev) => buildNL2SQLStateFromArtifacts(
      selectedEntry.artifacts,
      selectedEntry.originalQuery,
      prev,
    ));
  }, [isLoading, isResuming, nl2sqlArtifactMessages, selectedNL2SQLMessageId]);

  return (
    <div className="relative h-full w-full min-w-0 bg-app-bg xl:flex">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {isAgentConversation && agentContext?.agent && (
          <div className="app-agent-banner border-b border-app-border bg-app-surface/80 px-6 py-3 backdrop-blur">
            <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-app-accent">Agents Center</p>
                <h2 className="truncate text-lg font-semibold text-app-text">{agentContext.agent.name}</h2>
              </div>
              <span className="app-runtime-pill rounded-full border border-app-border px-3 py-1 text-[10px] font-bold uppercase tracking-[0.12em] text-app-text-muted">{agentContext.agent.runtime_type}</span>
            </div>
          </div>
        )}
        {/* Messages area */}
        <div className="chat-message-stream flex-1 space-y-5 overflow-y-auto px-6 pb-8 pt-4">
        {messages.length === 0 && messagesLoading && (
          <div className="space-y-4 animate-pulse">
            {/* Skeleton: 3 alternating user/assistant message bubbles */}
            <div className="flex justify-end"><div className="rounded-lg bg-app-accent/20 h-10 w-2/5"></div></div>
            <div className="flex items-start gap-3">
              <div className="w-8 h-8 rounded-full bg-app-border/50 flex-shrink-0"></div>
              <div className="rounded-lg bg-app-border/30 h-16 w-3/5"></div>
            </div>
            <div className="flex justify-end"><div className="rounded-lg bg-app-accent/20 h-10 w-1/3"></div></div>
          </div>
        )}
        {messages.length === 0 && !messagesLoading && (
          <div className="flex h-full items-center justify-center">
            <div className="empty-chat-state w-full max-w-lg text-center">
              <span className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-app-selected-bg text-app-accent">
                <svg className="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M8 10h8M8 14h5m8-2a9 9 0 11-4.2-7.6L21 3v5h-5l1.8-1.8" />
                </svg>
              </span>
              <h2 className="text-lg font-semibold text-app-text">What would you like to explore?</h2>
              <p className="mt-1 text-sm text-app-text-muted">Ask a question, analyze data, or work with your connected tools.</p>
              {isNewConversation && (
                <div className="mt-6 rounded-2xl border border-app-border bg-app-surface/70 p-4 text-left shadow-sm">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <label htmlFor="start-agent-select" className="text-sm font-semibold text-app-text">
                        Start with an agent <span className="font-normal text-app-text-muted">(optional)</span>
                      </label>
                      <p className="mt-1 text-xs leading-5 text-app-text-muted">
                        Choose a published Agent Center agent, or keep automatic orchestration.
                      </p>
                    </div>
                    <a href="/agents" className="shrink-0 text-xs font-semibold text-app-accent hover:underline">
                      Agent Center
                    </a>
                  </div>
                  <div className="relative mt-3">
                    <select
                      id="start-agent-select"
                      value={selectedStartAgentId ?? ''}
                      onChange={(event) => {
                        const value = event.target.value;
                        setSelectedStartAgentId(value ? Number(value) : null);
                        if (value) setAttachments([]);
                      }}
                      disabled={publishedAgentsLoading || isLoading || isResuming}
                      className="w-full appearance-none rounded-xl border border-app-border bg-app-bg px-3 py-2.5 pr-9 text-sm text-app-text outline-none transition-colors focus:border-app-accent focus:ring-2 focus:ring-app-accent/20 disabled:cursor-wait disabled:opacity-60"
                    >
                      <option value="">
                        {publishedAgentsLoading ? 'Loading agents…' : 'Automatic'}
                      </option>
                      {publishedAgents.map((agent) => (
                        <option key={agent.id} value={agent.id}>
                          {agent.name}{agent.category ? ` · ${agent.category}` : ''}
                        </option>
                      ))}
                    </select>
                    <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-app-text-muted" aria-hidden="true">
                      <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                      </svg>
                    </span>
                  </div>
                  <p className="mt-2 text-xs leading-5 text-app-text-muted">
                    {selectedStartAgent
                      ? selectedStartAgent.description || `Messages will use the capabilities configured for ${selectedStartAgent.name}.`
                      : publishedAgentsError
                        ? 'Agents are unavailable right now. You can continue with automatic orchestration.'
                        : 'No agent selected. Automatic orchestration will be used.'}
                  </p>
                </div>
              )}
            </div>
          </div>
        )}
        {messages.map((message, index) => {
          // Format timestamp in user's local timezone (DB stores UTC; we parse as UTC then display local)
          const formatMessageTimestamp = (date: Date | string) => {
            const d = typeof date === 'string' ? new Date(date + (date.includes('Z') ? '' : 'Z')) : date;
            const now = new Date();
            const diffMs = now.getTime() - d.getTime();
            const oneDayMs = 24 * 60 * 60 * 1000;
            const hours = d.getHours().toString().padStart(2, '0');
            const minutes = d.getMinutes().toString().padStart(2, '0');
            const timeStr = `${hours}:${minutes}`;
            if (diffMs >= oneDayMs) {
              const monthNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
              const day = d.getDate();
              const month = monthNames[d.getMonth()];
              const year = d.getFullYear();
              const yearStr = year !== now.getFullYear() ? `, ${year}` : '';
              return `${month} ${day}${yearStr}, ${timeStr}`;
            }
            return timeStr;
          };

          const timestamp = (message as any).createdAt
            ? formatMessageTimestamp((message as any).createdAt)
            : formatMessageTimestamp(new Date());
          const hasNL2SQLArtifacts = (
            message.role === 'assistant'
            && (message as any).nl2sql_artifacts
            && typeof (message as any).nl2sql_artifacts === 'object'
          );
          const nl2sqlArtifacts = hasNL2SQLArtifacts ? (message as any).nl2sql_artifacts as Record<string, unknown> : null;
          const nl2sqlCapMessage = (() => {
            if (!nl2sqlArtifacts || nl2sqlArtifacts.result_truncated !== true) return null;
            const existingContent = String(message.content || '').toLowerCase();
            if (existingContent.includes('more records exist') && existingContent.includes('capped')) return null;
            const rawMessage = typeof nl2sqlArtifacts.message === 'string' ? nl2sqlArtifacts.message.trim() : '';
            if (rawMessage) return rawMessage;
            const rowLimit = typeof nl2sqlArtifacts.row_limit === 'number' ? nl2sqlArtifacts.row_limit : 100;
            return `More records exist. Results were capped to the first ${rowLimit} rows.`;
          })();
          const nl2sqlVegaSpec = (() => {
            if (!nl2sqlArtifacts || typeof nl2sqlArtifacts.vega_spec !== 'object' || nl2sqlArtifacts.vega_spec === null) return null;
            if (hasRenderableVegaLiteBlock(String(message.content || ''))) return null;
            const spec = nl2sqlArtifacts.vega_spec as Record<string, unknown>;
            if (typeof spec.$schema !== 'string' || !spec.$schema.includes('vega-lite')) return null;
            return repairEntityAwareVegaSpec(nl2sqlArtifacts, spec);
          })();
          const messageId = String(message.id ?? `msg-${index}`);
          const clarification = (
            (message as any).clarification
            && typeof (message as any).clarification === 'object'
          ) ? (message as any).clarification as MessageClarification : null;
          const isClarificationRequest = message.role === 'assistant' && (message as any).message_kind === 'clarification_request' && clarification != null;
          const clarificationOptions = Array.isArray(clarification?.options) ? clarification.options : [];
          const clarificationStatus = String(clarification?.status || '').trim().toLowerCase();
          const isSelectedNL2SQLMessage = nl2sqlRightPanelEnabled && hasNL2SQLArtifacts && selectedNL2SQLMessageId === messageId;
          const answerTrace = (
            message.role === 'assistant'
            && (message as any).answer_trace
            && typeof (message as any).answer_trace === 'object'
          ) ? (message as any).answer_trace as AnswerTrace : null;
          const traceSuggestions = [
            ...(Array.isArray(answerTrace?.suggestions) ? answerTrace.suggestions : []),
            ...(Array.isArray(nl2sqlArtifacts?.suggestions) ? nl2sqlArtifacts.suggestions as string[] : []),
          ];
          const isLiveAssistantMessage = (
            message.role === 'assistant'
            && index === messages.length - 1
            && (isLoading || isResuming)
          );
          const canShowTechnicalDetails = (
            executionDetailsEnabled
            && (message as any).is_pending !== true
            && typeof message.id === 'string'
            && message.id.startsWith('db-')
          );
          const isCustomClarificationOpen = customClarificationOpen[messageId] === true;
          const customClarificationDraft = customClarificationDrafts[messageId] || '';
          const customClarificationPlaceholder = clarification?.clarification_type === 'missing_timeframe'
            ? 'Try: Q3 FY25, year 2025, or Jan 2025'
            : 'Type your answer';

          return (
            <div
              key={message.id || `msg-${index}`}
              className={`chat-message-row group mx-auto flex w-full max-w-6xl items-start gap-3 ${message.role === 'user' ? 'justify-end' : 'justify-start'
                }`}
            >
              {message.role === 'assistant' && (
                <div className="assistant-avatar flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full bg-app-accent">
                  <svg
                    className="w-5 h-5 text-white"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={2}
                      d="M9.663 17h4.673M12 3v1m6.364 1.636l-.707.707M21 12h-1M4 12H3m3.343-5.657l-.707-.707m2.828 9.9a5 5 0 117.072 0l-.548.547A3.374 3.374 0 0014 18.469V19a2 2 0 11-4 0v-.531c0-.895-.356-1.754-.988-2.386l-.548-.547z"
                    />
                  </svg>
                </div>
              )}

              <div className={`flex max-w-[78%] flex-col ${message.role === 'user' ? 'items-end' : 'items-start'
                }`}>
                <div className="flex items-center gap-2">
                  <div
                    data-message-role={message.role}
                    className={`chat-bubble rounded-2xl px-4 py-3 transition-all duration-200 ease-in-out hover:-translate-y-[1px] hover:shadow-md ${message.role === 'user'
                      ? 'bg-app-user-bubble-bg text-app-user-bubble-text shadow-[var(--app-user-message-shadow)] border border-[var(--app-user-message-border)]'
                      : `bg-app-message-bg/90 text-app-message-text shadow-[var(--app-message-shadow)] border border-[var(--app-message-border)] border-l-4 border-l-app-accent ${isSelectedNL2SQLMessage ? 'ring-1 ring-app-accent/40 bg-app-selected-bg/35 shadow-[0_14px_34px_-24px_rgba(0,0,0,0.5)]' : ''}`
                      }`}
                  >
                    {message.role === 'user' ? (
                      <p className="text-sm whitespace-pre-wrap">{message.content}</p>
                    ) : (message as any).is_pending === true && (
                      !String(message.content || '').trim() ||
                      String(message.content || '').trim() === PENDING_ASSISTANT_PLACEHOLDER
                    ) ? (
                      <div className="flex items-center gap-2 text-sm text-app-text-muted min-w-[180px]">
                        <div className="h-4 w-4 animate-spin rounded-full border-2 border-app-border border-t-app-accent" />
                        <span>Generating response...</span>
                      </div>
                    ) : (
                      <>
                        {isClarificationRequest && (
                          <div className="mb-3 flex items-center justify-between gap-3 rounded-xl border border-app-border bg-app-selected-bg/35 px-3 py-2.5">
                            <div>
                              <div className="text-[11px] font-semibold uppercase tracking-wide text-app-text-muted">
                                Clarification Needed
                              </div>
                              {clarification?.metric_label && (
                                <div className="mt-1 text-xs text-app-text-muted">
                                  Metric: {clarification.metric_label}
                                </div>
                              )}
                            </div>
                            <span className={`rounded-full px-2 py-1 text-[11px] font-medium ${
                              clarificationStatus === 'resolved'
                                ? 'bg-green-500/10 text-green-700 dark:text-green-300'
                                : 'bg-amber-500/10 text-amber-700 dark:text-amber-300'
                            }`}>
                              {clarificationStatus === 'resolved' ? 'Resolved' : 'Waiting'}
                            </span>
                          </div>
                        )}
                        {nl2sqlCapMessage && (
                          <div className="mb-3 rounded-xl border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-xs font-medium text-amber-800 dark:text-amber-200">
                            <span>{nl2sqlCapMessage}</span>
                          </div>
                        )}
                        <AssistantMessageContent
                          apiBaseUrl={apiBaseUrl}
                          content={hideIncompleteVegaLiteBlock(message.content || '')}
                          copiedCodeBlockKey={copiedCodeBlockKey}
                          currentConversationId={currentConversationId}
                          dashboardsEnabled={dashboardsEnabled}
                          messageId={String(message?.id ?? '')}
                          nl2sqlArtifacts={nl2sqlArtifacts}
                          onCopyCodeBlock={copyCodeBlock}
                          onSandboxRun={handleSandboxRun}
                          sqlSandboxEnabled={sqlSandboxEnabled}
                          userQuestion={userQuestionByMessageId.get(String(message?.id ?? ''))}
                        />
                        {nl2sqlVegaSpec && (
                          <div className="mt-3">
                            <VegaLiteEmbed spec={nl2sqlVegaSpec} />
                          </div>
                        )}
                        {isClarificationRequest && clarificationStatus === 'pending' && clarificationOptions.length > 0 && (
                          <div className="mt-3 flex flex-wrap gap-2">
                            {clarificationOptions.map((option) => (
                              <button
                                key={`${messageId}-${option.value}`}
                                type="button"
                                disabled={resumeLoading}
                                onClick={() => handleClarificationOptionSelection(messageId, clarification, option)}
                                className="rounded-full border border-app-border bg-app-surface px-3 py-1.5 text-sm font-medium text-app-text transition-colors hover:border-app-accent/30 hover:text-app-accent disabled:opacity-50"
                              >
                                {option.label}
                              </button>
                            ))}
                            {clarification?.allow_free_text && (
                              <button
                                type="button"
                                disabled={resumeLoading}
                                onClick={() => setCustomClarificationOpen((prev) => ({ ...prev, [messageId]: true }))}
                                className="rounded-full border border-dashed border-app-accent/40 bg-app-accent/5 px-3 py-1.5 text-sm font-medium text-app-accent transition-colors hover:bg-app-accent/10 disabled:opacity-50"
                              >
                                Custom
                              </button>
                            )}
                          </div>
                        )}
                        {isClarificationRequest && clarificationStatus === 'pending' && clarification?.allow_free_text && isCustomClarificationOpen && (
                          <div className="mt-3 rounded-xl border border-app-border bg-app-surface/70 p-3">
                            <label className="mb-2 block text-xs font-medium text-app-text-muted">
                              Enter a specific timeframe
                            </label>
                            <div className="flex flex-col gap-2 sm:flex-row">
                              <input
                                type="text"
                                value={customClarificationDraft}
                                disabled={resumeLoading}
                                onChange={(event) => {
                                  const nextValue = event.target.value;
                                  setCustomClarificationDrafts((prev) => ({ ...prev, [messageId]: nextValue }));
                                }}
                                onKeyDown={(event) => {
                                  if (event.key === 'Enter') {
                                    event.preventDefault();
                                    void handleClarificationFreeTextSubmit(messageId, clarification);
                                  }
                                }}
                                placeholder={customClarificationPlaceholder}
                                className="min-w-0 flex-1 rounded-xl border border-app-border bg-app-bg px-3 py-2 text-sm text-app-text placeholder-app-text-muted focus:border-app-accent/40 focus:outline-none focus:ring-1 focus:ring-app-accent/20 disabled:opacity-50"
                              />
                              <div className="flex gap-2">
                                <button
                                  type="button"
                                  disabled={resumeLoading || !customClarificationDraft.trim()}
                                  onClick={() => void handleClarificationFreeTextSubmit(messageId, clarification)}
                                  className="rounded-xl bg-app-text px-3 py-2 text-sm font-medium text-app-bg transition-opacity hover:opacity-90 disabled:opacity-40"
                                >
                                  Submit
                                </button>
                                <button
                                  type="button"
                                  disabled={resumeLoading}
                                  onClick={() => {
                                    setCustomClarificationOpen((prev) => ({ ...prev, [messageId]: false }));
                                    setCustomClarificationDrafts((prev) => ({ ...prev, [messageId]: '' }));
                                  }}
                                  className="rounded-xl border border-app-border bg-app-bg px-3 py-2 text-sm font-medium text-app-text transition-colors hover:border-app-accent/30 hover:text-app-accent disabled:opacity-50"
                                >
                                  Cancel
                                </button>
                              </div>
                            </div>
                          </div>
                        )}
                        {isClarificationRequest && clarificationStatus === 'resolved' && clarification?.selected_label && (
                          <div className="mt-3 text-xs text-app-text-muted">
                            Resolved with: <span className="font-medium text-app-text">{clarification.selected_label}</span>
                          </div>
                        )}
                      </>
                    )}
                    {Array.isArray((message as any).attachments) && (message as any).attachments.length > 0 && (
                      <div className={`mt-3 flex flex-wrap gap-2 ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                        {(message as any).attachments.map((att: any) => {
                          const isPdf = att.mime_type === 'application/pdf' || !att.thumbnail_url;
                          const fileName = att.file_name || 'document.pdf';
                          if (isPdf) {
                            return (
                              <button
                                key={String(att.id ?? att.full_url)}
                                type="button"
                                onClick={() => setActivePdf({ url: att.full_url, fileName })}
                                className="flex items-center gap-2 h-16 px-3 rounded-md border border-white/20 bg-app-surface hover:opacity-90 min-w-[120px]"
                                aria-label="Open PDF"
                              >
                                <svg className="w-8 h-8 flex-shrink-0 text-red-600" fill="currentColor" viewBox="0 0 24 24" aria-hidden>
                                  <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8l-6-6zM6 20V4h7v5h5v11H6zm2-6h3v2H8v-2zm0 4h3v2H8v-2zm0-8h1v2H8v-2zm4 8h3v2h-3v-2zm0-4h3v2h-3v-2zm0-4h3v2h-3v-2z" />
                                </svg>
                                <span className="text-xs truncate max-w-[100px] text-app-text" title={fileName}>{fileName}</span>
                              </button>
                            );
                          }
                          const thumbSrc = att.thumbnail_url || att.full_url;
                          const fullSrc = att.full_url || att.thumbnail_url;
                          if (!thumbSrc) return null;
                          return (
                            <button
                              key={String(att.id ?? thumbSrc)}
                              type="button"
                              onClick={() => setActiveImage({ src: fullSrc, alt: 'Attachment' })}
                              className="block"
                              aria-label="Open image"
                            >
                              <img
                                src={thumbSrc}
                                alt="Attachment thumbnail"
                                className="h-16 w-auto rounded-md border border-white/20 object-cover hover:opacity-90"
                              />
                            </button>
                          );
                        })}
                      </div>
                    )}
                    {!answerTraceEnabled && message.role === 'assistant' && Array.isArray((message as any).worker_sequence) && (message as any).worker_sequence.length > 0 && (
                      <div className="mt-3 pt-2 border-t border-app-border/60">
                        <div className="text-[11px] uppercase tracking-wide font-semibold text-app-text-muted mb-1.5">
                          Worker Path
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {((message as any).worker_sequence as any[]).map((step: any, stepIndex: number) => (
                            <React.Fragment key={`${String(message.id)}-worker-${stepIndex}-${String(step.worker_name ?? '')}`}>
                              <button
                                type="button"
                                onClick={() => {
                                  const stepKey = workerPathStepKey(message.id, stepIndex);
                                  setExpandedWorkerPathStepKey((current) => current === stepKey ? null : stepKey);
                                }}
                                className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-full border transition-colors ${
                                  expandedWorkerPathStepKey === workerPathStepKey(message.id, stepIndex)
                                    ? 'border-app-accent bg-app-selected-bg text-app-text shadow-sm'
                                    : 'border-app-border bg-app-selected-bg/40 text-app-text hover:bg-app-selected-bg/70'
                                }`}
                                aria-expanded={expandedWorkerPathStepKey === workerPathStepKey(message.id, stepIndex)}
                                aria-label={`Toggle tools for ${String(step.worker_name || 'Worker')}`}
                              >
                                <span className="inline-flex items-center justify-center w-4 h-4 rounded-full bg-app-accent text-white text-[10px] font-semibold">
                                  {Number(step.step || stepIndex + 1)}
                                </span>
                                <span className="text-xs font-medium text-app-text">
                                  {String(step.worker_name || 'Worker')}
                                </span>
                                {typeof step.duration_ms === 'number' && (
                                  <span className="text-[11px] text-app-text-muted">
                                    {Math.round(Number(step.duration_ms))} ms
                                  </span>
                                )}
                                {typeof step.tool_count === 'number' && (
                                  <span className="text-[11px] text-app-text-muted">
                                    · {Number(step.tool_count)} tools
                                  </span>
                                )}
                                <svg
                                  className={`w-3.5 h-3.5 text-app-text-muted transition-transform ${
                                    expandedWorkerPathStepKey === workerPathStepKey(message.id, stepIndex) ? 'rotate-180' : ''
                                  }`}
                                  fill="none"
                                  stroke="currentColor"
                                  viewBox="0 0 24 24"
                                >
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                                </svg>
                              </button>
                              {stepIndex < ((message as any).worker_sequence as any[]).length - 1 && (
                                <span className="text-app-text-muted text-xs">→</span>
                              )}
                            </React.Fragment>
                          ))}
                        </div>
                        {(() => {
                          const steps = (message as any).worker_sequence as any[];
                          const expandedStep = steps.find((step: any, stepIndex: number) =>
                            expandedWorkerPathStepKey === workerPathStepKey(message.id, stepIndex)
                          );
                          if (!expandedStep) return null;
                          const toolNames = Array.isArray(expandedStep.tool_names) ? expandedStep.tool_names : [];
                          return (
                            <div className="mt-2 rounded-2xl border border-app-border bg-app-selected-bg/25 px-3 py-2.5">
                              <div className="flex items-center justify-between gap-3">
                                <div className="text-xs font-semibold text-app-text">
                                  {String(expandedStep.worker_name || 'Worker')} tools
                                </div>
                                <div className="text-[11px] text-app-text-muted">
                                  {toolNames.length} {toolNames.length === 1 ? 'tool' : 'tools'}
                                </div>
                              </div>
                              {toolNames.length > 0 ? (
                                <div className="mt-2 flex flex-wrap gap-1.5">
                                  {toolNames.map((toolName: string, toolIndex: number) => (
                                    <span
                                      key={`${String(message.id)}-worker-tool-${toolIndex}-${toolName}`}
                                      className="inline-flex max-w-full items-center gap-1 rounded-full border border-app-border bg-app-surface px-2 py-1 font-mono text-[11px] text-app-text"
                                      title={toolName}
                                    >
                                      <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-app-selected-bg px-1 text-[10px] font-semibold text-app-text-muted">
                                        {toolIndex + 1}
                                      </span>
                                      <span className="truncate">{toolName}</span>
                                    </span>
                                  ))}
                                </div>
                              ) : (
                                <div className="mt-2 text-xs text-app-text-muted">
                                  No tool names were captured for this worker.
                                </div>
                              )}
                            </div>
                          );
                        })()}
                      </div>
                    )}
                  </div>
                  {executionDetailsEnabled && message.role === 'assistant' && (message as any).is_pending !== true && typeof message.id === 'string' && message.id.startsWith('db-') && (
                    <button
                      type="button"
                      onClick={() => setExecutionDetailsMessageId(parseInt(message.id.replace('db-', ''), 10))}
                      className="flex-shrink-0 p-1.5 rounded bg-app-selected-bg text-app-text hover:opacity-90 opacity-0 group-hover:opacity-100 transition-opacity duration-200"
                      title="View execution details"
                      aria-label="View execution details"
                    >
                      <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-3 7h3m-3 4h3m-6-4h.01M9 16h.01" />
                      </svg>
                    </button>
                  )}
                </div>
                {answerTraceEnabled && message.role === 'assistant' && (
                  <>
                    {isLiveAssistantMessage ? (
                      <LiveAnswerTrace phase={streamPhase} tools={streamTools} />
                    ) : answerTrace ? (
                      <AnswerTraceDisclosure
                        trace={answerTrace}
                        onShowTechnicalDetails={canShowTechnicalDetails
                          ? () => setExecutionDetailsMessageId(parseInt(message.id.replace('db-', ''), 10))
                          : undefined}
                      />
                    ) : null}
                    {!isLiveAssistantMessage && (
                      <FollowUpQuestions suggestions={traceSuggestions} onUseSuggestion={applySuggestedQuery} />
                    )}
                  </>
                )}
                <div className="flex items-center gap-2 mt-1 px-1">
                  <button
                    type="button"
                    onClick={() => copyMessageContent(message.content ?? '', messageId)}
                    className="p-1.5 rounded text-app-text-muted hover:text-app-text hover:bg-app-surface transition-all duration-200 opacity-0 group-hover:opacity-100"
                    title="Copy to clipboard"
                    aria-label="Copy message"
                  >
                    {copiedMessageId === messageId ? (
                      <span className="text-xs text-green-600 dark:text-green-400">Copied!</span>
                    ) : (
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                      </svg>
                    )}
                  </button>
                  {nl2sqlRightPanelEnabled && hasNL2SQLArtifacts && (
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedNL2SQLMessageId(messageId);
                        setIsSchemaPanelOpen(true);
                      }}
                      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-all duration-200 ${
                        isSelectedNL2SQLMessage
                          ? 'border-app-accent/30 bg-app-accent/10 text-app-accent opacity-100'
                          : 'border-app-border bg-app-surface/50 text-app-text-muted opacity-100 hover:border-app-accent/20 hover:text-app-text'
                      }`}
                      title={isSelectedNL2SQLMessage ? 'Viewing saved analysis for this answer' : 'Show saved analysis for this answer'}
                      aria-label={isSelectedNL2SQLMessage ? 'Viewing saved analysis for this answer' : 'Show saved analysis for this answer'}
                      aria-pressed={isSelectedNL2SQLMessage}
                    >
                      <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7M3 5v14" />
                      </svg>
                      <span>{isSelectedNL2SQLMessage ? 'Viewing analysis' : 'Show analysis'}</span>
                    </button>
                  )}
                  <span className="text-xs text-app-text-muted">
                    {timestamp}
                  </span>
                  {!isAgentConversation && message.role === 'assistant' && (message as any).model_id && (
                    <span className="text-xs text-app-text-muted" title="Model used">
                      Model: {(message as any).model_id}
                    </span>
                  )}
                </div>
              </div>

              {message.role === 'user' && (
                <div className="flex-shrink-0 w-8 h-8 rounded-full bg-app-accent flex items-center justify-center">
                  <svg
                    className="w-5 h-5 text-white"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={2}
                      d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z"
                    />
                  </svg>
                </div>
              )}
            </div>
          );
        })}
        {pendingApproval && (pendingApproval.conversationId === currentConversationId || pendingApproval.conversationId === conversationId) && (
          <div className="flex justify-start mt-2">
            <div className="rounded-xl border border-amber-500/80 dark:border-amber-500/60 bg-gradient-to-b from-amber-50/90 to-white dark:from-amber-900/25 dark:to-gray-900 shadow-sm px-4 py-4 max-w-[85%] w-full">
              <p className="text-sm font-semibold text-amber-900 dark:text-amber-100 mb-3">
                {getFriendlyDraftTitle(pendingApproval.toolName)}
              </p>
              {isEmailLikeArgs(pendingApproval.args) ? (
                <div className="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 overflow-hidden mb-4">
                  <div className="px-3 py-2 border-b border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/80">
                    <div className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-1 text-sm">
                      <span className="text-gray-500 dark:text-gray-400 font-medium">To:</span>
                      <span className="text-gray-900 dark:text-gray-100 truncate">
                        {String(pendingApproval.args.to ?? '—')}
                      </span>
                      {'subject' in pendingApproval.args && (
                        <>
                          <span className="text-gray-500 dark:text-gray-400 font-medium">Subject:</span>
                          <span className="text-gray-900 dark:text-gray-100 truncate">
                            {String(pendingApproval.args.subject ?? '—')}
                          </span>
                        </>
                      )}
                    </div>
                  </div>
                  {'body' in pendingApproval.args && pendingApproval.args.body != null && (
                    <div
                      className="p-3 text-sm text-gray-800 dark:text-gray-200 max-h-48 overflow-y-auto draft-email-body prose prose-sm dark:prose-invert max-w-none"
                      dangerouslySetInnerHTML={{
                        __html: typeof pendingApproval.args.body === 'string'
                          ? pendingApproval.args.body
                          : String(pendingApproval.args.body),
                      }}
                    />
                  )}
                </div>
              ) : (
                <div className="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 mb-4 max-h-40 overflow-y-auto">
                  <dl className="text-sm space-y-1.5">
                    {Object.entries(pendingApproval.args).map(([key, value]) => (
                      <div key={key} className="grid grid-cols-[minmax(0,8rem)_1fr] gap-2">
                        <dt className="text-gray-500 dark:text-gray-400 font-medium truncate capitalize">
                          {key.replace(/_/g, ' ')}:
                        </dt>
                        <dd className="text-gray-900 dark:text-gray-100 break-words">
                          {typeof value === 'string' && value.length > 200
                            ? `${value.slice(0, 200)}…`
                            : typeof value === 'object' && value !== null
                              ? JSON.stringify(value)
                              : String(value ?? '—')}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </div>
              )}
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={resumeLoading}
                  onClick={async () => {
                    if (!pendingApproval) return;
                    await resumeConversation({
                      conversationId: pendingApproval.conversationId,
                      threadId: pendingApproval.threadId,
                      resumePayload: { approved: true },
                    });
                  }}
                  className="px-3 py-1.5 rounded bg-green-600 hover:bg-green-700 disabled:opacity-50 text-white text-sm font-medium"
                >
                  {resumeLoading ? '…' : pendingApproval.primaryLabel}
                </button>
                <button
                  type="button"
                  disabled={resumeLoading}
                  onClick={async () => {
                    if (!pendingApproval) return;
                    await resumeConversation({
                      conversationId: pendingApproval.conversationId,
                      threadId: pendingApproval.threadId,
                      resumePayload: { approved: false },
                    });
                  }}
                  className="px-3 py-1.5 rounded bg-gray-500 hover:bg-gray-600 disabled:opacity-50 text-white text-sm font-medium"
                >
                  {resumeLoading ? '…' : pendingApproval.secondaryLabel}
                </button>
              </div>
            </div>
          </div>
        )}
        {pendingAgentSelection && (pendingAgentSelection.conversationId === currentConversationId || pendingAgentSelection.conversationId === conversationId) && (
          <div className="flex justify-start mt-2">
            <div className="rounded-xl border border-indigo-300 dark:border-indigo-700 bg-white dark:bg-gray-900 shadow-sm px-4 py-4 max-w-[85%] w-full">
              <div className="flex items-start justify-between gap-3 mb-3">
                <div>
                  <p className="text-sm font-semibold text-gray-900 dark:text-gray-100">Choose Fusion agent</p>
                  <p className="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
                    {pendingAgentSelection.query ? `Search: ${pendingAgentSelection.query}` : pendingAgentSelection.workerName}
                  </p>
                </div>
                <span className="text-xs px-2 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-900/40 text-indigo-700 dark:text-indigo-200 border border-indigo-100 dark:border-indigo-800">
                  {pendingAgentSelection.agents.length} matches
                </span>
              </div>
              <div className="space-y-2">
                {pendingAgentSelection.agents.map((agent) => (
                  <button
                    key={`${agent.id}-${agent.card_url}`}
                    type="button"
                    disabled={resumeLoading}
                    onClick={async () => {
                      if (!pendingAgentSelection) return;
                      const optimisticLabel = agent.name || agent.id || 'Fusion Agent';
                      setPendingAgentSelection(null);
                      pendingAgentSelectionConversationIdRef.current = null;
                      await resumeConversation({
                        conversationId: pendingAgentSelection.conversationId,
                        threadId: pendingAgentSelection.threadId,
                        resumePayload: {
                          agent_selection: {
                            id: agent.id,
                            name: agent.name,
                            card_url: agent.card_url,
                          },
                        },
                        optimisticUserMessage: {
                          id: `agent-selection-${Date.now()}`,
                          role: 'user',
                          content: `Selected Fusion agent: ${optimisticLabel}`,
                          createdAt: new Date(),
                          message_kind: 'agent_selection_response',
                        },
                      });
                    }}
                    className="w-full text-left rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 hover:bg-indigo-50 dark:bg-gray-800 dark:hover:bg-indigo-950/40 px-3 py-2 disabled:opacity-50 transition-colors"
                  >
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-sm font-medium text-gray-900 dark:text-gray-100 truncate">{agent.name}</span>
                      <span className="text-xs text-gray-500 dark:text-gray-400 shrink-0">{agent.id}</span>
                    </div>
                    <div className="mt-1 text-xs text-gray-500 dark:text-gray-400 truncate" title={agent.card_url}>
                      {agent.card_url}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
        {error && (
          <div className="flex justify-start">
            <div className="bg-red-100 dark:bg-red-900 rounded-lg px-4 py-2 max-w-[80%]">
              <p className="text-sm text-red-700 dark:text-red-300">
                Error: {error.message || String(error)}
              </p>
            </div>
          </div>
        )}
        </div>

        <div className="app-composer-dock bg-transparent px-4 pb-3 pt-3">
          <div className="max-w-4xl mx-auto">
          {!usesAgentComposerPolicy && attachments.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-2 px-1">
              {attachments.map((a) => (
                <div key={a.id} className="relative inline-block group animate-fade-in-up">
                  {a.type === 'image' ? (
                    <div className="relative overflow-hidden rounded-xl border border-app-border bg-app-surface/90 shadow-md backdrop-blur-sm">
                      <img
                        src={a.dataUrl}
                        alt="Attached"
                        className="h-14 w-auto object-cover"
                      />
                      <div className="absolute inset-0 bg-black/10 group-hover:bg-black/20 transition-colors" />
                    </div>
                  ) : (
                    <div className="flex min-w-[120px] items-center gap-2 rounded-xl border border-app-border bg-app-surface/90 px-3 h-14 shadow-md backdrop-blur-sm">
                      <div className="p-1.5 bg-red-50 dark:bg-red-900/20 rounded-lg">
                        <svg className="w-5 h-5 text-red-500" fill="currentColor" viewBox="0 0 24 24">
                          <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8l-6-6zM6 20V4h7v5h5v11H6zm2-6h3v2H8v-2zm0 4h3v2H8v-2zm0-8h1v2H8v-2zm4 8h3v2h-3v-2zm0-4h3v2h-3v-2zm0-4h3v2h-3v-2z" />
                        </svg>
                      </div>
                      <span className="text-sm truncate max-w-[100px] text-app-text font-medium" title={a.fileName}>{a.fileName || 'document.pdf'}</span>
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => removeAttachment(a.id)}
                    className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-app-text text-app-bg hover:opacity-90 flex items-center justify-center text-xs font-bold shadow-md opacity-0 group-hover:opacity-100 transition-opacity"
                    aria-label="Remove attachment"
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          )}

          {nl2sqlState.isVisible && (
            <div className="mb-3">
              <CompactNL2SQLPanel
                state={nl2sqlState}
                streamPhase={streamPhase}
                onUseSuggestion={applySuggestedQuery}
              />
            </div>
          )}

          {isAgentReadOnly && (
            <div className="mb-3 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100">
              This conversation is read-only because the agent was {agentContext?.read_only_reason === 'archived' ? 'archived' : 'updated'}. Open Agents Center to start a conversation with the current version.
              <a href="/agents" className="ml-2 font-semibold underline">Open Agents Center</a>
            </div>
          )}

          <form
            onSubmit={onSubmit}
            className="app-composer group relative rounded-[1.6rem] border border-app-border/80 bg-app-surface/92 shadow-[0_18px_48px_-24px_rgba(0,0,0,0.35)] backdrop-blur-xl transition-all duration-200 focus-within:-translate-y-[1px] focus-within:border-app-accent/50 focus-within:shadow-[0_22px_56px_-22px_rgba(0,0,0,0.42)] focus-within:ring-1 focus-within:ring-app-accent/20"
          >
            {/* Input Area */}
            <div className="p-2">
              <textarea
                ref={composerInputRef}
                value={inputValue}
                onChange={onInputChange}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    e.currentTarget.form?.requestSubmit();
                  }
                }}
                // Agent conversations have no attachment handler, so native text
                // paste remains available while clipboard images/files are ignored.
                onPaste={usesAgentComposerPolicy ? undefined : handlePaste}
                placeholder="Type your message..."
                disabled={isLoading || isResuming || isAgentReadOnly || agentContext === null}
                rows={1}
                className="w-full max-h-[200px] resize-none border-0 bg-transparent p-1 text-app-text placeholder-app-text-muted focus:ring-0 focus:outline-none text-base leading-relaxed"
                style={{ minHeight: '40px' }}
              />
            </div>

            {/* Toolbar Area */}
            <div className="flex items-center justify-between px-2 pb-2">
              <div className="flex items-center gap-1">
                {!usesAgentComposerPolicy && <>
                {/* Attachment Button */}
                <input
                  type="file"
                  ref={fileInputRef}
                  accept={fileAccept}
                  multiple
                  className="hidden"
                  onChange={handleFileSelect}
                />
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={isLoading || isResuming || attachments.length >= MAX_ATTACHMENTS || uploadDisabledByPolicy}
                  className="p-1.5 rounded-full text-app-text-muted hover:text-app-text hover:bg-app-surface transition-colors disabled:opacity-50"
                  title="Upload PDF"
                >
                  <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13" />
                  </svg>
                </button>

                <div className="h-4 w-[1px] bg-app-border mx-1" />
                </>}

                {/* Model Selector Pill */}
                {!usesAgentComposerPolicy && (
                <div className="relative inline-flex">
                  <select
                    id="model-select"
                    value={selectedModelId}
                    onChange={(e) => setSelectedModelId(e.target.value)}
                    className="appearance-none pl-3 pr-8 py-1.5 rounded-full bg-app-surface border border-app-border text-xs font-medium text-app-text hover:bg-app-sidebar-item-hover transition-colors focus:outline-none focus:ring-1 focus:ring-app-accent cursor-pointer"
                    aria-label="Select model"
                  >
                    {(() => {
                      const enabled = availableModels.filter((m) => m.enabled);
                      if (enabled.length === 0) {
                        return (
                          <>
                            <option value="openai.gpt-4o">openai.gpt-4o</option>
                            {selectedModelId && selectedModelId !== 'openai.gpt-4o' && (
                              <option value={selectedModelId}>{selectedModelId}</option>
                            )}
                          </>
                        );
                      }
                      const ids = new Set(enabled.map((m) => m.model_id));
                      const options = enabled.map((m) => (
                        <option key={m.id} value={m.model_id}>{m.model_id}</option>
                      ));
                      if (selectedModelId && !ids.has(selectedModelId)) {
                        options.unshift(<option key="_current" value={selectedModelId}>{selectedModelId}</option>);
                      }
                      return options;
                    })()}
                  </select>
                  <div className="absolute inset-y-0 right-0 flex items-center pr-2.5 pointer-events-none text-app-text-muted">
                    <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                    </svg>
                  </div>
                </div>
                )}

                {/* Web Search Toggle */}
                {!usesAgentComposerPolicy && (
                <button
                  type="button"
                  onClick={() => setWebSearchEnabled((v) => !v)}
                  disabled={!webSearchAllowed}
                  className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium transition-colors ${webSearchEnabled
                    ? 'bg-app-accent/10 text-app-accent border border-app-accent/20'
                    : 'text-app-text-muted hover:text-app-text hover:bg-app-surface'
                    } disabled:opacity-50 disabled:cursor-not-allowed`}
                  title={!globalWebSearchEnabled
                    ? 'Web search is disabled globally'
                    : !selectedModelConfig.web_search
                      ? 'This model does not support web search'
                      : webSearchEnabled
                        ? 'Web search is on'
                        : 'Turn on web search'}
                >
                  <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 12a9 9 0 01-9 9m9-9a9 9 0 00-9-9m9 9H3m9 9a9 9 0 01-9-9m9 9c1.657 0 3-4.03 3-9s-1.343-9-3-9m0 18c-1.657 0-3-4.03-3-9s1.343-9 3-9m-9 9a9 9 0 019-9" />
                  </svg>
                  <span>Web</span>
                </button>
                )}

                {currentConversationId && (
                  <button
                    type="button"
                    onClick={handleExportConversation}
                    disabled={isExporting}
                    className="group/export inline-flex h-8 items-center overflow-hidden rounded-full border border-app-border bg-app-surface/72 text-app-text-muted transition-all hover:border-app-accent/30 hover:bg-app-surface hover:text-app-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-app-accent/30 disabled:cursor-not-allowed disabled:opacity-50"
                    title="Export conversation"
                    aria-label={isExporting ? 'Exporting conversation' : 'Export conversation'}
                  >
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center">
                      <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 16v-8m0 8l-3-3m3 3l3-3M5 20h14" />
                      </svg>
                    </span>
                    <span className={`overflow-hidden whitespace-nowrap pr-3 text-xs font-medium transition-all duration-200 ${
                      isExporting
                        ? 'max-w-[96px] pl-0.5 opacity-100'
                        : 'max-w-0 pl-0 opacity-0 group-hover/export:max-w-[72px] group-hover/export:pl-0.5 group-hover/export:opacity-100'
                    }`}>
                      {isExporting ? 'Exporting…' : 'Export'}
                    </span>
                  </button>
                )}

                {nl2sqlRightPanelEnabled && nl2sqlState.isVisible && (
                  <button
                    type="button"
                    onClick={() => setIsSchemaPanelOpen((prev) => !prev)}
                    className={`hidden xl:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium transition-colors ${
                      isSchemaPanelOpen
                        ? 'text-app-text-muted hover:text-app-text hover:bg-app-surface'
                        : 'border border-app-accent/20 bg-app-accent/10 text-app-accent hover:bg-app-accent/15'
                    }`}
                    aria-label={isSchemaPanelOpen ? 'Hide analysis panel' : 'Show analysis panel'}
                    title={isSchemaPanelOpen ? 'Hide analysis panel' : 'Show analysis panel'}
                  >
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      {isSchemaPanelOpen ? (
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7M21 5v14" />
                      ) : (
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7M3 5v14" />
                      )}
                    </svg>
                    <span>{isSchemaPanelOpen ? 'Hide panel' : 'Show panel'}</span>
                  </button>
                )}

              </div>

              {/* Send Button */}
              <button
                type="submit"
                disabled={isLoading || isResuming || isAgentReadOnly || agentContext === null || (!inputValue.trim() && attachments.length === 0)}
                className="app-send-button flex h-9 w-9 items-center justify-center rounded-full bg-app-text text-app-bg shadow-sm transition-all hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-30"
                title="Send message"
              >
                {(isLoading || isResuming) ? (
                  <div className="w-4 h-4 border-2 border-app-bg border-t-transparent rounded-full animate-spin" />
                ) : (
                  <svg className="w-4 h-4 ml-0.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M5 12h14M12 5l7 7-7 7" />
                  </svg>
                )}
              </button>
            </div>
          </form>

          <div className="text-center mt-2.5">
            <p className="text-[10px] text-app-text-muted/60">
              AI can make mistakes. Please check important information.
            </p>
          </div>
          </div>
        </div>
      </div>

      {nl2sqlRightPanelEnabled && nl2sqlState.isVisible && !isSchemaPanelOpen && (
        <button
          type="button"
          onClick={() => setIsSchemaPanelOpen(true)}
          className="absolute right-0 top-1/2 z-10 hidden -translate-y-1/2 xl:inline-flex items-center gap-2 rounded-l-2xl border border-r-0 border-app-border bg-app-surface/95 px-3 py-3 text-xs font-medium text-app-text shadow-[0_12px_28px_-18px_rgba(0,0,0,0.55)] transition-colors hover:border-app-accent/30 hover:text-app-accent"
          aria-label="Show analysis panel"
          title="Show analysis panel"
        >
          <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7M3 5v14" />
          </svg>
          <span>Analysis</span>
        </button>
      )}

      {nl2sqlRightPanelEnabled && nl2sqlState.isVisible && isSchemaPanelOpen && (
        <>
          <div className="hidden xl:flex xl:shrink-0">
            <div
              className={`group flex w-3 shrink-0 cursor-col-resize items-center justify-center bg-transparent transition-colors hover:bg-app-border/30 ${
                activePanelResize ? 'bg-app-border/40' : ''
              }`}
              onMouseDown={(event) => {
                event.preventDefault();
                startPanelResize(event.clientX);
              }}
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize analysis panel"
            >
              <div className="h-12 w-1 rounded-full bg-app-border/70 transition-colors group-hover:bg-app-accent/60" />
            </div>
            <div
              className="hidden xl:block xl:shrink-0"
              style={{
                width: `${schemaPanelWidth}px`,
                minWidth: `${MIN_SCHEMA_PANEL_WIDTH}px`,
                maxWidth: `${MAX_SCHEMA_PANEL_WIDTH}px`,
              }}
            >
              <SchemaPanel
                state={nl2sqlState}
                isRunningQuery={isLoading || isResuming}
                streamPhase={streamPhase}
                streamTools={streamTools}
                pendingApproval={pendingApproval ? {
                  toolName: pendingApproval.toolName,
                  args: pendingApproval.args,
                  primaryLabel: pendingApproval.primaryLabel,
                  secondaryLabel: pendingApproval.secondaryLabel,
                } : null}
                onTogglePanel={() => setIsSchemaPanelOpen(false)}
                onSelectTab={(tab) => setNL2SQLState((prev) => ({ ...prev, activeTab: tab }))}
                onRunIntentQuery={runIntentQuery}
                onUseSuggestion={applySuggestedQuery}
              />
            </div>
          </div>
        </>
      )}

      {/* Execution details modal */}
      {executionDetailsEnabled && executionDetailsMessageId != null && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          onClick={() => setExecutionDetailsMessageId(null)}
          onKeyDown={(e) => e.key === 'Escape' && setExecutionDetailsMessageId(null)}
          role="dialog"
          aria-modal="true"
          aria-labelledby="execution-details-title"
        >
          <div
            className="bg-app-surface rounded-lg shadow-xl max-w-2xl w-full max-h-[85vh] overflow-hidden flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-app-border">
              <h2 id="execution-details-title" className="text-lg font-semibold text-app-text">
                Execution details
              </h2>
              <button
                type="button"
                onClick={() => setExecutionDetailsMessageId(null)}
                className="p-1 rounded text-app-text-muted hover:text-app-text hover:bg-app-surface"
                aria-label="Close"
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
            <div className="overflow-y-auto flex-1 p-4 space-y-4">
              {executionDetailsLoading && (
                <div className="flex items-center gap-2 text-gray-500 dark:text-gray-400">
                  <div className="animate-spin rounded-full h-5 w-5 border-b-2 border-gray-600 dark:border-gray-400" />
                  <span>Loading execution details...</span>
                </div>
              )}
              {executionDetailsError && (
                <p className="text-sm text-red-600 dark:text-red-400">{executionDetailsError}</p>
              )}
              {!executionDetailsLoading && !executionDetailsError && !executionDetailsData && executionDetailsMessageId != null && (
                <p className="text-sm text-gray-500 dark:text-gray-400">
                  {conversationId == null
                    ? 'Unable to load: no conversation selected.'
                    : 'No execution details available for this message.'}
                </p>
              )}
              {!executionDetailsLoading && !executionDetailsError && executionDetailsData && (
                <>
                  {/* Mode badge */}
                  {(executionDetailsData as any).mode && (
                    <div className="flex items-center gap-2 mb-2">
                      <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${(executionDetailsData as any).mode === 'supervisor'
                        ? 'bg-indigo-100 text-indigo-700 dark:bg-indigo-900 dark:text-indigo-300'
                        : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400'
                        }`}>
                        {(executionDetailsData as any).mode === 'supervisor' ? '🔀 Supervisor-Worker' : '🔄 ReAct'}
                      </span>
                    </div>
                  )}
                  {(executionDetailsData as any).error && (
                    <section>
                      <h3 className="text-sm font-semibold text-red-600 dark:text-red-400 mb-2">
                        Error
                      </h3>
                      <pre className="rounded border border-red-200 dark:border-red-800 p-3 text-xs overflow-x-auto max-h-64 overflow-y-auto bg-red-50 dark:bg-red-950/30 text-red-800 dark:text-red-200 whitespace-pre-wrap break-words">
                        {(executionDetailsData as any).error}
                      </pre>
                      {(executionDetailsData as any).error_type && (
                        <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                          Type: {(executionDetailsData as any).error_type}
                        </p>
                      )}
                    </section>
                  )}
                  <section>
                    <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2">
                      Prompt (context sent to the agent)
                    </h3>
                    <div className="space-y-2 text-sm">
                      {executionDetailsData.prompt_messages?.map((pm: any, i: number) => (
                        <div key={i} className="rounded border border-gray-200 dark:border-gray-700 p-3">
                          <span className="font-medium text-gray-600 dark:text-gray-400">{pm.role}</span>
                          <pre className="mt-1 whitespace-pre-wrap break-words text-gray-900 dark:text-gray-100 font-sans">
                            {sanitizeExecutionPromptContent(pm.content) || '(empty)'}
                          </pre>
                          {pm.tool_calls?.length > 0 && (
                            <div className="mt-2 text-xs text-gray-500 dark:text-gray-400">
                              Tool calls: {pm.tool_calls.map((tc: any) => tc.name).join(', ')}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </section>
                  {executionDetailsData.graph_mermaid && (
                    <section>
                      <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2">
                        Agent graph
                      </h3>
                      <div
                        ref={graphMermaidRef}
                        className="rounded border border-gray-200 dark:border-gray-700 p-3 bg-gray-50 dark:bg-gray-800 overflow-x-auto min-h-[120px]"
                      />
                    </section>
                  )}
                  {executionDetailsData.full_prompt != null && (
                    <section>
                      <div className="flex items-center justify-between gap-2 mb-2">
                        <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300">
                          Full prompt sent to LLM
                        </h3>
                        <button
                          type="button"
                          onClick={() => copyExecutionSection(
                            typeof executionDetailsData.full_prompt === 'object'
                              ? JSON.stringify(executionDetailsData.full_prompt, null, 2)
                              : String(executionDetailsData.full_prompt),
                            'full_prompt'
                          )}
                          className="p-1.5 rounded text-gray-500 hover:text-gray-700 hover:bg-gray-200 dark:hover:bg-gray-700 dark:text-gray-400 dark:hover:text-gray-200"
                          title="Copy to clipboard"
                          aria-label="Copy full prompt to clipboard"
                        >
                          {copiedSection === 'full_prompt' ? (
                            <span className="text-xs text-green-600 dark:text-green-400">Copied!</span>
                          ) : (
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                            </svg>
                          )}
                        </button>
                      </div>
                      <pre className="rounded border border-gray-200 dark:border-gray-700 p-3 text-xs overflow-x-auto max-h-64 overflow-y-auto bg-gray-50 dark:bg-gray-800 text-gray-900 dark:text-gray-100 whitespace-pre-wrap break-words">
                        {typeof executionDetailsData.full_prompt === 'object'
                          ? JSON.stringify(executionDetailsData.full_prompt, null, 2)
                          : String(executionDetailsData.full_prompt)}
                      </pre>
                    </section>
                  )}
                  <section>
                    <div className="flex items-center justify-between gap-2 mb-2">
                      <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300">
                        Tool invocations
                      </h3>
                      <button
                        type="button"
                        onClick={() => copyExecutionSection(
                          executionDetailsData.tool_calls?.length
                            ? JSON.stringify(
                              [...(executionDetailsData.tool_calls || [])].sort((a: any, b: any) => (a.sequence ?? 0) - (b.sequence ?? 0)),
                              null,
                              2
                            )
                            : 'No tools were invoked.',
                          'tool_invocations'
                        )}
                        className="p-1.5 rounded text-gray-500 hover:text-gray-700 hover:bg-gray-200 dark:hover:bg-gray-700 dark:text-gray-400 dark:hover:text-gray-200"
                        title="Copy to clipboard"
                        aria-label="Copy tool invocations to clipboard"
                      >
                        {copiedSection === 'tool_invocations' ? (
                          <span className="text-xs text-green-600 dark:text-green-400">Copied!</span>
                        ) : (
                          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                          </svg>
                        )}
                      </button>
                    </div>
                    {executionDetailsData.tool_calls?.length ? (
                      <div className="space-y-3">
                        {executionDetailsData.tool_calls
                          .sort((a: any, b: any) => (a.sequence ?? 0) - (b.sequence ?? 0))
                          .map((tc: any, i: number) => (
                            <div key={i} className="rounded border border-gray-200 dark:border-gray-700 p-3">
                              <div className="font-medium text-gray-800 dark:text-gray-200">
                                {tc.sequence}. {tc.name}
                              </div>
                              <div className="mt-1 text-xs text-gray-500 dark:text-gray-400 flex flex-wrap gap-x-4 gap-y-0.5">
                                <span>Invoked at: {tc.invoked_at ?? '—'}</span>
                                <span>Duration: {tc.duration_ms != null ? `${tc.duration_ms} ms` : '—'}</span>
                              </div>
                              <div className="mt-1 text-xs text-gray-600 dark:text-gray-400">
                                Arguments:{' '}
                                <pre className="inline whitespace-pre-wrap break-all">
                                  {typeof tc.args === 'object' ? JSON.stringify(tc.args, null, 2) : String(tc.args)}
                                </pre>
                              </div>
                              <div className="mt-2 text-xs">
                                <span className="text-gray-500 dark:text-gray-400">Output:</span>
                                <pre className="mt-0.5 whitespace-pre-wrap break-words text-gray-900 dark:text-gray-100">
                                  {tc.output ?? '(empty)'}
                                </pre>
                              </div>
                            </div>
                          ))}
                      </div>
                    ) : (
                      <p className="text-sm text-gray-500 dark:text-gray-400">No tools were invoked.</p>
                    )}
                  </section>

                  {/* Worker Executions (Supervisor-Worker mode) */}
                  {(executionDetailsData as any).worker_executions?.length > 0 && (
                    <section>
                      <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2">
                        Worker Executions
                      </h3>
                      <div className="space-y-3">
                        {((executionDetailsData as any).worker_executions as any[]).map((we: any, wi: number) => (
                          <details key={wi} className="rounded border border-indigo-200 dark:border-indigo-800 overflow-hidden">
                            <summary className="px-3 py-2 bg-indigo-50 dark:bg-indigo-950/30 cursor-pointer text-sm font-medium text-indigo-800 dark:text-indigo-200 flex items-center justify-between">
                              <span>🤖 {we.worker_name}</span>
                              <span className="text-xs text-indigo-500 dark:text-indigo-400">
                                {we.duration_ms != null ? `${we.duration_ms} ms` : ''} · {we.tool_calls?.length || 0} tools
                              </span>
                            </summary>
                            <div className="p-3 space-y-2 text-sm">
                              <div>
                                <span className="text-xs font-medium text-gray-500 dark:text-gray-400">Task delegated:</span>
                                <p className="text-gray-800 dark:text-gray-200 text-xs mt-0.5">{we.task}</p>
                              </div>
                              {we.tool_calls?.length > 0 && (
                                <div>
                                  <span className="text-xs font-medium text-gray-500 dark:text-gray-400">Tool invocations:</span>
                                  <div className="mt-1 space-y-1">
                                    {we.tool_calls.map((tc: any, ti: number) => (
                                      <div key={ti} className="rounded border border-gray-200 dark:border-gray-700 p-2 text-xs">
                                        <div className="font-medium text-gray-700 dark:text-gray-300">{tc.sequence}. {tc.name}</div>
                                        <div className="text-gray-400 dark:text-gray-500 mt-0.5">
                                          {tc.invoked_at ?? ''} · {tc.duration_ms != null ? `${tc.duration_ms} ms` : ''}
                                        </div>
                                        {tc.args && Object.keys(tc.args).length > 0 && (
                                          <pre className="mt-1 whitespace-pre-wrap break-all text-gray-600 dark:text-gray-400">
                                            {JSON.stringify(tc.args, null, 2)}
                                          </pre>
                                        )}
                                        <pre className="mt-1 whitespace-pre-wrap break-words text-gray-800 dark:text-gray-200 max-h-32 overflow-y-auto">
                                          {tc.output ?? '(no output)'}
                                        </pre>
                                      </div>
                                    ))}
                                  </div>
                                </div>
                              )}
                              {we.result_summary && (
                                <div>
                                  <span className="text-xs font-medium text-gray-500 dark:text-gray-400">Worker result:</span>
                                  <pre className="mt-0.5 text-xs whitespace-pre-wrap break-words text-gray-800 dark:text-gray-200 max-h-48 overflow-y-auto">
                                    {we.result_summary}
                                  </pre>
                                </div>
                              )}
                            </div>
                          </details>
                        ))}
                      </div>
                    </section>
                  )}
                  {executionDetailsData.raw_response != null && (
                    <section>
                      <div className="flex items-center justify-between gap-2 mb-2">
                        <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300">
                          Raw LLM response
                        </h3>
                        <button
                          type="button"
                          onClick={() => copyExecutionSection(
                            typeof executionDetailsData.raw_response === 'object'
                              ? JSON.stringify(executionDetailsData.raw_response, null, 2)
                              : String(executionDetailsData.raw_response),
                            'raw_response'
                          )}
                          className="p-1.5 rounded text-gray-500 hover:text-gray-700 hover:bg-gray-200 dark:hover:bg-gray-700 dark:text-gray-400 dark:hover:text-gray-200"
                          title="Copy to clipboard"
                          aria-label="Copy raw LLM response to clipboard"
                        >
                          {copiedSection === 'raw_response' ? (
                            <span className="text-xs text-green-600 dark:text-green-400">Copied!</span>
                          ) : (
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                            </svg>
                          )}
                        </button>
                      </div>
                      <pre className="rounded border border-gray-200 dark:border-gray-700 p-3 text-xs overflow-x-auto max-h-64 overflow-y-auto bg-gray-50 dark:bg-gray-800 text-gray-900 dark:text-gray-100 whitespace-pre-wrap break-words">
                        {typeof executionDetailsData.raw_response === 'object'
                          ? JSON.stringify(executionDetailsData.raw_response, null, 2)
                          : String(executionDetailsData.raw_response)}
                      </pre>
                    </section>
                  )}
                  <section>
                    <div className="flex items-center justify-between gap-2 mb-2">
                      <h3 className="text-sm font-semibold text-gray-700 dark:text-gray-300">
                        Final response
                      </h3>
                      <button
                        type="button"
                        onClick={() => {
                          const msg = messages.find((m: any) => m.id === `db-${executionDetailsMessageId}`);
                          copyExecutionSection(msg?.content ?? '(same as message above)', 'final_response');
                        }}
                        className="p-1.5 rounded text-gray-500 hover:text-gray-700 hover:bg-gray-200 dark:hover:bg-gray-700 dark:text-gray-400 dark:hover:text-gray-200"
                        title="Copy to clipboard"
                        aria-label="Copy final response to clipboard"
                      >
                        {copiedSection === 'final_response' ? (
                          <span className="text-xs text-green-600 dark:text-green-400">Copied!</span>
                        ) : (
                          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                          </svg>
                        )}
                      </button>
                    </div>
                    <div className="rounded border border-gray-200 dark:border-gray-700 p-3 text-sm text-gray-900 dark:text-gray-100">
                      {(() => {
                        const msg = messages.find((m: any) => m.id === `db-${executionDetailsMessageId}`);
                        return msg?.content ? (
                          <div>
                            <ReactMarkdown remarkPlugins={[remarkGfm]} components={getMarkdownComponents(msg, true)}>{normalizeAssistantMarkdown(msg.content)}</ReactMarkdown>
                          </div>
                        ) : (
                          <span className="text-gray-500 dark:text-gray-400">(same as message above)</span>
                        );
                      })()}
                    </div>
                  </section>
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Image viewer modal */}
      {activeImage != null && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
          onClick={() => setActiveImage(null)}
          role="dialog"
          aria-modal="true"
          aria-label="Image viewer"
        >
          <div
            className="relative max-w-5xl w-full max-h-[90vh] flex items-center justify-center"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              onClick={() => setActiveImage(null)}
              className="absolute top-2 right-2 p-2 rounded-full bg-black/60 hover:bg-black/75 text-white"
              aria-label="Close image viewer"
              title="Close"
            >
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
            <img
              src={activeImage.src}
              alt={activeImage.alt || 'Image'}
              className="max-h-[90vh] max-w-full rounded-lg shadow-2xl object-contain bg-black/20"
            />
          </div>
        </div>
      )}

      {/* PDF viewer modal: filename in title, iframe for content */}
      {activePdf && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          onClick={() => setActivePdf(null)}
          role="dialog"
          aria-modal="true"
          aria-label="PDF viewer"
        >
          <div
            className="bg-app-surface rounded-lg shadow-xl max-w-5xl w-full max-h-[90vh] flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-gray-200 dark:border-gray-700 flex-shrink-0">
              <h2 className="text-lg font-semibold text-app-text truncate pr-4" title={activePdf.fileName}>
                {activePdf.fileName}
              </h2>
              <button
                type="button"
                onClick={() => setActivePdf(null)}
                className="flex-shrink-0 p-2 rounded-full bg-black/60 hover:bg-black/75 text-white"
                aria-label="Close PDF viewer"
                title="Close"
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
            <div className="flex-1 min-h-0 p-2">
              <iframe
                src={activePdf.url}
                title={activePdf.fileName}
                className="w-full h-full min-h-[70vh] rounded border border-app-border"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
