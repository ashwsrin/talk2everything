'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';

// ---------------------------------------------------------------------------
// Validation (Layer 1 — client-side)
// ---------------------------------------------------------------------------
const _FORBIDDEN_SQL = /\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|EXECUTE|MERGE|CREATE)\b/i;

function validateReadOnlySql(sql: string): string | null {
    const s = (sql || '').trim();
    if (!s) return 'Query is empty';
    if (s.includes(';')) return 'Semicolons not allowed';
    if (!/^\s*(SELECT|WITH)\s/i.test(s)) return 'Must start with SELECT or WITH';
    if (_FORBIDDEN_SQL.test(s)) return 'Forbidden keyword detected (only SELECT allowed)';
    return null;
}

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------
interface SqlSandboxPanelProps {
    originalSql: string;
    apiBaseUrl: string;
    conversationId: number | null;
    messageId: string;
    messages: any[];
    disableEdit?: boolean;
    onSandboxRun: (editedSql: string) => void;
}

// ---------------------------------------------------------------------------
// Component — an editable SQL code viewer.
// Execution + analysis + new message creation is handled by the parent.
// ---------------------------------------------------------------------------
export default function SqlSandboxPanel({
    originalSql,
    disableEdit = false,
    onSandboxRun,
}: SqlSandboxPanelProps) {
    const [isEditing, setIsEditing] = useState(false);
    const [editedSql, setEditedSql] = useState(originalSql);
    const [error, setError] = useState<string | null>(null);
    const [copied, setCopied] = useState(false);
    const textareaRef = useRef<HTMLTextAreaElement>(null);

    // Focus textarea when entering edit mode
    useEffect(() => {
        if (isEditing && textareaRef.current) {
            textareaRef.current.focus();
        }
    }, [isEditing]);

    const copyToClipboard = useCallback(() => {
        navigator.clipboard.writeText(isEditing ? editedSql : originalSql).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
        });
    }, [isEditing, editedSql, originalSql]);

    const startEditing = useCallback(() => {
        setEditedSql(originalSql);
        setIsEditing(true);
        setError(null);
    }, [originalSql]);

    const cancelEditing = useCallback(() => {
        setIsEditing(false);
        setError(null);
    }, []);

    const handleRun = useCallback(() => {
        const rejection = validateReadOnlySql(editedSql);
        if (rejection) { setError(rejection); return; }
        setError(null);
        setIsEditing(false);
        onSandboxRun(editedSql);
    }, [editedSql, onSandboxRun]);

    return (
        <div className="relative my-2 border border-gray-600/50 rounded-lg overflow-hidden">
            {/* Header */}
            <div className="flex items-center justify-between bg-gray-800 dark:bg-gray-900 px-3 py-1.5 border-b border-gray-600">
                <span className="text-xs font-mono text-gray-400 uppercase tracking-wide">SQL</span>
                <div className="flex items-center gap-1">
                    <button type="button" onClick={copyToClipboard}
                        className="p-1 rounded text-gray-400 hover:text-white hover:bg-gray-600 transition-colors" title="Copy">
                        {copied ? <span className="text-xs text-green-400">Copied!</span> : (
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h2m8 0h2a2 2 0 012 2v2m2 4a2 2 0 01-2 2h-8a2 2 0 01-2-2v-8a2 2 0 012-2h2" />
                            </svg>
                        )}
                    </button>
                    {!isEditing && !disableEdit && (
                        <button type="button" onClick={startEditing}
                            className="px-2 py-0.5 rounded text-xs font-medium bg-blue-600 hover:bg-blue-500 text-white transition-colors flex items-center gap-1" title="Edit & Re-run this SQL">
                            <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                            </svg>
                            Edit &amp; Re-run
                        </button>
                    )}
                </div>
            </div>

            {/* SQL display or editor */}
            {isEditing ? (
                <div>
                    <textarea
                        ref={textareaRef}
                        value={editedSql}
                        onChange={(e) => setEditedSql(e.target.value)}
                        className="w-full bg-gray-700 dark:bg-gray-800 text-gray-100 text-sm font-mono p-4 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-y"
                        rows={Math.max(4, editedSql.split('\n').length + 1)}
                        spellCheck={false}
                    />
                    <div className="flex items-center gap-2 px-3 py-2 bg-gray-800 dark:bg-gray-900 border-t border-gray-600">
                        <button type="button" onClick={handleRun}
                            className="px-3 py-1 rounded text-xs font-medium bg-green-600 hover:bg-green-500 text-white transition-colors flex items-center gap-1">
                            <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" /><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
                            Run Query
                        </button>
                        <button type="button" onClick={cancelEditing}
                            className="px-3 py-1 rounded text-xs font-medium bg-gray-600 hover:bg-gray-500 text-gray-200 transition-colors">Cancel</button>
                        <span className="text-xs text-gray-500 ml-auto">SELECT queries only</span>
                    </div>
                </div>
            ) : (
                <pre className="bg-gray-700 dark:bg-gray-800 p-4 overflow-x-auto">
                    <code className="text-sm text-gray-100">{originalSql}</code>
                </pre>
            )}

            {/* Validation error */}
            {error && (
                <div className="px-3 py-2 bg-red-900/50 border-t border-red-700 text-red-300 text-xs">
                    ⚠️ {error}
                </div>
            )}
        </div>
    );
}
