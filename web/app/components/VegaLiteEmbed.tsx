'use client';

import { useEffect, useRef, useState } from 'react';

interface VegaLiteEmbedProps {
  spec: string | Record<string, unknown>;
  minHeightClassName?: string;
}

const DEFAULT_NUMBER_FORMAT = ',.2~f';

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

function looksNumeric(value: unknown): boolean {
  if (typeof value === 'number') return Number.isFinite(value);
  if (typeof value !== 'string') return false;
  const normalized = value.replace(/,/g, '').trim();
  if (!normalized) return false;
  return Number.isFinite(Number(normalized));
}

function inferFieldTypeFromRows(rows: Record<string, unknown>[], field: string | undefined): string | null {
  if (!field || rows.length === 0) return null;
  const values = rows
    .map((row) => row[field])
    .filter((value) => value !== null && value !== undefined);
  if (values.length === 0) return null;
  const numericCount = values.filter(looksNumeric).length;
  if (numericCount >= Math.max(1, Math.floor(values.length / 2))) {
    return 'quantitative';
  }
  return 'nominal';
}

function applyNumericFormat(channel: Record<string, unknown>, channelName: string) {
  if ((channel.type || '').toString().toLowerCase() !== 'quantitative') return;

  if (channel.format == null) {
    channel.format = DEFAULT_NUMBER_FORMAT;
  }

  if ((channelName === 'x' || channelName === 'y') && channel.axis !== null) {
    if (!isRecord(channel.axis)) {
      channel.axis = {};
    }
    if ((channel.axis as Record<string, unknown>).format == null) {
      (channel.axis as Record<string, unknown>).format = DEFAULT_NUMBER_FORMAT;
    }
  }

  if ((channelName === 'color' || channelName === 'size') && channel.legend !== null) {
    if (!isRecord(channel.legend)) {
      channel.legend = {};
    }
    if ((channel.legend as Record<string, unknown>).format == null) {
      (channel.legend as Record<string, unknown>).format = DEFAULT_NUMBER_FORMAT;
    }
  }
}

function normalizeTooltipArray(
  tooltipValue: unknown[],
  rows: Record<string, unknown>[],
) {
  tooltipValue.forEach((item) => {
    if (!isRecord(item)) return;
    const field = typeof item.field === 'string' ? item.field : undefined;
    const inferredType = inferFieldTypeFromRows(rows, field);
    if (item.type == null && inferredType) {
      item.type = inferredType;
    }
    applyNumericFormat(item, 'tooltip');
  });
}

function normalizeEncodingFormats(specNode: Record<string, unknown>, rows: Record<string, unknown>[]) {
  const encoding = specNode.encoding;
  if (!isRecord(encoding)) return;

  for (const [channelName, channelValue] of Object.entries(encoding)) {
    if (Array.isArray(channelValue)) {
      if (channelName === 'tooltip') {
        normalizeTooltipArray(channelValue, rows);
      } else {
        channelValue.forEach((item) => {
          if (isRecord(item)) {
            applyNumericFormat(item, channelName);
          }
        });
      }
      continue;
    }
    if (isRecord(channelValue)) {
      if (channelName === 'tooltip') {
        const field = typeof channelValue.field === 'string' ? channelValue.field : undefined;
        const inferredType = inferFieldTypeFromRows(rows, field);
        if (channelValue.type == null && inferredType) {
          channelValue.type = inferredType;
        }
      }
      applyNumericFormat(channelValue, channelName);
    }
  }
}

function normalizeSpecFormats(node: unknown, rows: Record<string, unknown>[]) {
  if (Array.isArray(node)) {
    node.forEach((item) => normalizeSpecFormats(item, rows));
    return;
  }
  if (!isRecord(node)) return;

  normalizeEncodingFormats(node, rows);

  for (const value of Object.values(node)) {
    normalizeSpecFormats(value, rows);
  }
}

export default function VegaLiteEmbed({ spec, minHeightClassName = 'min-h-[420px]' }: VegaLiteEmbedProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    setError(null);
    let parsed: Record<string, unknown>;
    try {
      parsed = typeof spec === 'string'
        ? (JSON.parse(spec) as Record<string, unknown>)
        : (JSON.parse(JSON.stringify(spec)) as Record<string, unknown>);
    } catch (e) {
      setError('Invalid Vega-Lite JSON');
      return;
    }
    if (!parsed || typeof parsed !== 'object') {
      setError('Invalid spec');
      return;
    }
    const specRows = Array.isArray((parsed.data as { values?: unknown } | undefined)?.values)
      ? ((parsed.data as { values?: unknown[] }).values ?? []).filter((row): row is Record<string, unknown> => isRecord(row))
      : [];
    normalizeSpecFormats(parsed, specRows);
    // Patch spec with default width/height when missing so chart is not shrunk
    if (!('width' in parsed) || parsed.width == null) {
      parsed.width = 700;
    }
    if (!('height' in parsed) || parsed.height == null) {
      parsed.height = 450;
    }
    const container = containerRef.current;
    const run = async () => {
      if (!container) return;
      try {
        container.innerHTML = '';
        const vegaEmbed = (await import('vega-embed')).default;
        await vegaEmbed(container, parsed as object, {
          actions: true,
          renderer: 'canvas',
        });
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to render chart');
      }
    };
    run();
    return () => {
      if (container) container.innerHTML = '';
    };
  }, [spec]);

  if (error) {
    return (
      <div className="my-3 rounded border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 px-3 py-2 text-sm text-amber-800 dark:text-amber-200">
        Vega-Lite: {error}
      </div>
    );
  }
  return <div ref={containerRef} className={`vega-lite-embed my-3 w-full ${minHeightClassName}`} />;
}
