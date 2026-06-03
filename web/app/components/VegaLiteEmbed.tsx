'use client';

import { useEffect, useRef, useState } from 'react';
import { inferFieldTypeFromRows, isRecord, parseVegaLiteSpec } from '../../lib/vega-lite';

interface VegaLiteEmbedProps {
  spec: string | Record<string, unknown>;
  minHeightClassName?: string;
}

const DEFAULT_NUMBER_FORMAT = ',.2~f';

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

function hasNominalColorEncoding(channel: unknown) {
  return isRecord(channel) && String(channel.type || '').toLowerCase() === 'nominal'
}

function ensureBarColors(node: unknown, rows: Record<string, unknown>[]) {
  if (Array.isArray(node)) {
    node.forEach((item) => ensureBarColors(item, rows))
    return
  }
  if (!isRecord(node)) return

  const mark = node.mark
  const markType = typeof mark === 'string'
    ? mark.toLowerCase()
    : isRecord(mark) && typeof mark.type === 'string'
      ? mark.type.toLowerCase()
      : ''

  if (markType === 'bar' && isRecord(node.encoding)) {
    const encoding = node.encoding as Record<string, unknown>
    const xChannel = isRecord(encoding.x) ? encoding.x : null
    const colorChannel = encoding.color
    const xField = typeof xChannel?.field === 'string' ? xChannel.field : null
    const xType = typeof xChannel?.type === 'string' ? xChannel.type.toLowerCase() : inferFieldTypeFromRows(rows, xField || undefined)

    if (
      xField
      && !colorChannel
      && (xType === 'nominal' || xType === 'ordinal')
    ) {
      encoding.color = {
        field: xField,
        type: 'nominal',
        legend: null,
        scale: { scheme: 'tableau10' },
      }
    } else if (hasNominalColorEncoding(colorChannel) && isRecord(colorChannel) && colorChannel.scale == null) {
      colorChannel.scale = { scheme: 'tableau10' }
    }
  }

  for (const value of Object.values(node)) {
    ensureBarColors(value, rows)
  }
}

function cloneRecordValue(value: Record<string, unknown>) {
  return JSON.parse(JSON.stringify(value)) as Record<string, unknown>
}

function getEncodingField(channel: unknown): string | null {
  return isRecord(channel) && typeof channel.field === 'string' ? channel.field : null
}

function getLayerYField(layer: unknown, sharedEncoding: Record<string, unknown> | null) {
  if (!isRecord(layer)) return null
  const layerEncoding = isRecord(layer.encoding) ? layer.encoding : null
  return getEncodingField(layerEncoding?.y) || getEncodingField(sharedEncoding?.y)
}

function ensureLayeredMultiMeasureScales(node: unknown) {
  if (Array.isArray(node)) {
    node.forEach(ensureLayeredMultiMeasureScales)
    return
  }
  if (!isRecord(node)) return

  const layers = Array.isArray(node.layer) ? node.layer : []
  if (layers.length > 1) {
    const sharedEncoding = isRecord(node.encoding) ? node.encoding : null
    const distinctYFields = Array.from(
      new Set(
        layers
          .map((layer) => getLayerYField(layer, sharedEncoding))
          .filter((field): field is string => !!field)
      )
    )

    if (distinctYFields.length > 1) {
      if (!isRecord(node.resolve)) node.resolve = {}
      const resolve = node.resolve as Record<string, unknown>
      if (!isRecord(resolve.scale)) resolve.scale = {}
      const scale = resolve.scale as Record<string, unknown>
      scale.y = 'independent'

      const sharedX = isRecord(sharedEncoding?.x) ? sharedEncoding.x : null
      layers.forEach((layer, index) => {
        if (!isRecord(layer)) return
        if (!isRecord(layer.encoding)) layer.encoding = {}
        const encoding = layer.encoding as Record<string, unknown>
        if (sharedX && !encoding.x) {
          encoding.x = cloneRecordValue(sharedX)
        }
        if (isRecord(encoding.y)) {
          if (!isRecord(encoding.y.axis)) encoding.y.axis = {}
          const axis = encoding.y.axis as Record<string, unknown>
          if (axis.title == null) axis.title = distinctYFields[index] || getEncodingField(encoding.y) || 'Value'
          if (index === 1 && axis.orient == null) axis.orient = 'right'
        }
      })
    }
  }

  for (const value of Object.values(node)) {
    ensureLayeredMultiMeasureScales(value)
  }
}

export default function VegaLiteEmbed({ spec, minHeightClassName = 'min-h-[420px]' }: VegaLiteEmbedProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [recoveryNote, setRecoveryNote] = useState<string | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    setError(null);
    const parsedResult = parseVegaLiteSpec(spec);
    if (!parsedResult.spec) {
      setRecoveryNote(null);
      setError('Invalid Vega-Lite JSON');
      return;
    }
    const parsed = parsedResult.spec;
    setRecoveryNote(parsedResult.recovered ? parsedResult.recoveryNote || 'Recovered partial Vega-Lite JSON.' : null);
    if (!parsed || typeof parsed !== 'object') {
      setRecoveryNote(null);
      setError('Invalid spec');
      return;
    }
    const specRows = Array.isArray((parsed.data as { values?: unknown } | undefined)?.values)
      ? ((parsed.data as { values?: unknown[] }).values ?? []).filter((row): row is Record<string, unknown> => isRecord(row))
      : [];
    ensureLayeredMultiMeasureScales(parsed);
    normalizeSpecFormats(parsed, specRows);
    ensureBarColors(parsed, specRows);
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
  return (
    <div className="my-3">
      {recoveryNote && (
        <div className="mb-2 rounded border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-800 dark:border-sky-800 dark:bg-sky-950/30 dark:text-sky-200">
          {recoveryNote}
        </div>
      )}
      <div ref={containerRef} className={`vega-lite-embed w-full ${minHeightClassName}`} />
    </div>
  );
}
