'use client';

import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

type ExpandableTableProps = {
  children: React.ReactNode;
  footer?: React.ReactNode;
  headerActions?: React.ReactNode;
  label?: string;
};

const ExpandIcon = ({ collapse = false }: { collapse?: boolean }) => (
  <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
    {collapse ? (
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M9 4v5H4m11-5v5h5M9 20v-5H4m11 5v-5h5" />
    ) : (
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M9 4H4v5m11-5h5v5M9 20H4v-5m11 5h5v-5" />
    )}
  </svg>
);

export default function ExpandableTable({
  children,
  footer,
  headerActions,
  label = 'Table view',
}: ExpandableTableProps) {
  const [isFullscreen, setIsFullscreen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();

  const closeFullscreen = useCallback(() => {
    setIsFullscreen(false);
    window.requestAnimationFrame(() => triggerRef.current?.focus());
  }, []);

  useEffect(() => {
    if (!isFullscreen) return;

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closeRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeFullscreen();
    };
    window.addEventListener('keydown', handleKeyDown);

    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [closeFullscreen, isFullscreen]);

  const content = (
    <div
      className={isFullscreen
        ? 'assistant-content expandable-table expandable-table--fullscreen fixed inset-0 z-[100] flex flex-col bg-app-bg text-app-text'
        : 'expandable-table my-3'}
      {...(isFullscreen
        ? { role: 'dialog', 'aria-modal': true, 'aria-labelledby': titleId }
        : {})}
    >
      <div className={isFullscreen
        ? 'flex shrink-0 items-center justify-between gap-4 border-b border-app-border bg-app-surface px-4 py-3 sm:px-6'
        : 'mb-2 flex items-center justify-end'}
      >
        {isFullscreen && (
          <div className="min-w-0">
            <h2 id={titleId} className="truncate text-base font-semibold text-app-text">{label}</h2>
          </div>
        )}
        <div className="flex flex-wrap items-center justify-end gap-2">
          {headerActions}
          <button
            ref={isFullscreen ? closeRef : triggerRef}
            type="button"
            onClick={isFullscreen ? closeFullscreen : () => setIsFullscreen(true)}
            className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-app-border bg-app-surface px-3 py-1.5 text-xs font-medium text-app-text-muted shadow-sm transition-colors hover:bg-app-sidebar-item-hover hover:text-app-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-app-accent focus-visible:ring-offset-2 focus-visible:ring-offset-app-bg"
            aria-label={isFullscreen ? 'Exit full-screen table view' : 'Expand table to full screen'}
            title={isFullscreen ? 'Exit full screen (Esc)' : 'Expand table'}
          >
            <ExpandIcon collapse={isFullscreen} />
            <span>{isFullscreen ? 'Exit full screen' : 'Expand table'}</span>
          </button>
        </div>
      </div>

      <div className={isFullscreen
        ? 'expandable-table__scroll min-h-0 flex-1 overflow-auto bg-app-bg'
        : 'expandable-table__scroll overflow-x-auto rounded-lg border border-app-border'}
      >
        {children}
      </div>

      {footer && (
        <div className={isFullscreen
          ? 'shrink-0 border-t border-app-border bg-app-surface px-4 py-3 sm:px-6'
          : 'mt-2 px-1'}
        >
          {footer}
        </div>
      )}
    </div>
  );

  return isFullscreen && typeof document !== 'undefined'
    ? createPortal(content, document.body)
    : content;
}
