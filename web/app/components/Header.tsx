'use client';

import { useState, useRef, useEffect, useCallback } from 'react';
import { useTheme } from '../contexts/ThemeContext';
import { useNavigation } from '../contexts/NavigationContext';
import { useApiConfig } from '../contexts/ApiConfigContext';
import { usePathname } from 'next/navigation';

const THEME_OPTIONS = [
  { id: 'light' as const, label: 'Basic Light' },
  { id: 'dark' as const, label: 'Basic Dark' },
  { id: 'redwood-light' as const, label: 'Redwood Light (Warm Neutral + Redwood Red)' },
  { id: 'redwood-teal-light' as const, label: 'Redwood Light (Cool Gray + Teal Accent)' },
  { id: 'redwood-dark' as const, label: 'Redwood Dark (Charcoal + Redwood Red)' },
  { id: 'redwood-plum-dark' as const, label: 'Redwood Dark (Deep Plum + Teal)' },
  { id: 'worley' as const, label: 'Worley' },
] as const;

export default function Header() {
  const [isDropdownOpen, setIsDropdownOpen] = useState(false);
  const [isThemeDropdownOpen, setIsThemeDropdownOpen] = useState(false);
  const [isDashDropdownOpen, setIsDashDropdownOpen] = useState(false);
  const [dashboards, setDashboards] = useState<Array<{ id: number; name: string }>>([]);
  const [dashError, setDashError] = useState<string | null>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const dashDropdownRef = useRef<HTMLDivElement>(null);
  const userName = 'John Doe'; // Default user name for now
  const { theme, setTheme } = useTheme();
  const { navigateToSettings, navigateToExports, navigateToChat, navigateToAgents, navigateToDashboard } = useNavigation();
  const { apiBaseUrl, appSettings } = useApiConfig();
  const pathname = usePathname();
  const isDashboardView = pathname?.startsWith('/dashboard/');
  const isExportsView = pathname?.startsWith('/exports');
  const isAgentsView = pathname?.startsWith('/agents');
  const dashboardsEnabled = appSettings?.dashboards_enabled !== false;
  const currentThemeLabel = THEME_OPTIONS.find((o) => o.id === theme)?.label ?? theme;
  const headerIconClass = 'app-header-icon p-2 rounded-full transition-colors text-[var(--app-header-muted,var(--app-text-muted))] hover:bg-[var(--app-header-hover,var(--app-sidebar-item-hover))] hover:text-[var(--app-header-text,var(--app-text))]';

  const fetchDashboards = useCallback(async () => {
    try {
      const res = await fetch(`${apiBaseUrl}/api/dashboards?user_name=${encodeURIComponent(userName)}`);
      if (!res.ok) throw new Error('Failed to load dashboards');
      const data = await res.json();
      const list = Array.isArray(data) ? data : [];
      setDashboards(
        list
          .filter((d: any) => typeof d?.id === 'number' && typeof d?.name === 'string')
          .map((d: any) => ({ id: d.id, name: d.name }))
      );
      setDashError(null);
    } catch (e) {
      setDashError(e instanceof Error ? e.message : 'Failed to load dashboards');
    }
  }, [apiBaseUrl, userName]);

  // Close dropdown when clicking outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsDropdownOpen(false);
        setIsThemeDropdownOpen(false);
      }
      if (dashDropdownRef.current && !dashDropdownRef.current.contains(event.target as Node)) {
        setIsDashDropdownOpen(false);
      }
    }

    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, []);

  useEffect(() => {
    if (!dashboardsEnabled) return;
    fetchDashboards();
  }, [fetchDashboards, dashboardsEnabled]);

  useEffect(() => {
    if (dashboardsEnabled && isDashDropdownOpen) {
      fetchDashboards();
    }
  }, [isDashDropdownOpen, fetchDashboards, dashboardsEnabled]);

  useEffect(() => {
    if (!dashboardsEnabled) {
      setIsDashDropdownOpen(false);
    }
  }, [dashboardsEnabled]);

  return (
    <header
      className="app-header z-50 flex h-16 w-full items-center justify-between border-b px-5 border-[var(--app-header-border,var(--app-border))] bg-[var(--app-header-bg,var(--app-surface))]"
    >
      {/* Logo Section */}
      <button
        type="button"
        onClick={() => navigateToChat()}
        className="app-brand flex items-center gap-3 rounded-xl transition-opacity hover:opacity-90 focus:outline-none focus:ring-2 focus:ring-app-accent focus:ring-offset-2 focus:ring-offset-[var(--app-header-bg,var(--app-surface))]"
        title="Home"
        aria-label="Go to home page"
      >
        <span className="app-brand-mark" aria-hidden="true">
          <svg viewBox="0 0 40 40" className="h-8 w-8" fill="none">
            <circle cx="20" cy="20" r="19" fill="#ffffff" fillOpacity="0.08" />
            <path d="M9 23c5-1 7-9 12-9 4 0 5 5 10 4" stroke="#62DAD4" strokeWidth="4" strokeLinecap="round" />
            <path d="M10 29c5 0 8-8 13-8 4 0 5 4 8 4" stroke="#7EDB00" strokeWidth="4" strokeLinecap="round" />
            <path d="M10 16c4-1 6-6 10-7 4-1 7 3 10 2" stroke="#FF4057" strokeWidth="4" strokeLinecap="round" />
          </svg>
        </span>
        <h1 className="text-xl font-bold tracking-[-0.02em] text-[var(--app-header-text,var(--app-text))]">
          Talk2Everything
        </h1>
      </button>

      {/* Actions Section */}
      <div className="flex items-center gap-1.5">
        {(isDashboardView || isExportsView || isAgentsView) && (
          <button
            onClick={() => navigateToChat()}
            className={headerIconClass}
            title="Home"
            aria-label="Home"
          >
            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 11l9-7 9 7M5 10v10h5v-6h4v6h5V10" />
            </svg>
          </button>
        )}

        <button
          onClick={() => navigateToAgents()}
          className={headerIconClass}
          title="Agents Center"
          aria-label="Agents Center"
        >
          <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 7a3 3 0 116 0 3 3 0 01-6 0zm8 9a3 3 0 116 0 3 3 0 01-6 0zM3 18a4 4 0 018 0M13 9l3 4" />
          </svg>
        </button>

        <button
          onClick={() => navigateToExports()}
          className={headerIconClass}
          title="Export jobs"
          aria-label="Export jobs"
        >
          <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 7h10M7 11h10M7 15h6" />
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 3h14a2 2 0 012 2v14a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2z" />
          </svg>
        </button>

        {/* Dashboards Dropdown */}
        {dashboardsEnabled && (
          <div className="relative" ref={dashDropdownRef}>
            <button
              onClick={() => setIsDashDropdownOpen((v) => !v)}
              className={headerIconClass}
              title="Dashboards"
              aria-label="Dashboards"
            >
              <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 3h8v8H3V3zm10 0h8v5h-8V3zM3 13h8v8H3v-8zm10 7h8v-9h-8v9z" />
              </svg>
            </button>
            {isDashDropdownOpen && (
              <div className="absolute right-0 mt-2 w-72 bg-app-surface rounded-lg shadow-lg border border-app-border py-1 z-50">
                <div className="px-3 py-2 border-b border-app-border text-xs uppercase tracking-wide font-semibold text-app-text-muted">
                  Dashboards
                </div>
                {dashError && (
                  <div className="px-3 py-2 text-xs text-red-600 dark:text-red-400">{dashError}</div>
                )}
                {!dashError && dashboards.length === 0 && (
                  <div className="px-3 py-2 text-sm text-app-text-muted">No dashboards yet</div>
                )}
                {dashboards.map((d) => (
                  <button
                    key={d.id}
                    type="button"
                    onClick={() => {
                      setIsDashDropdownOpen(false);
                      navigateToDashboard(d.id);
                    }}
                    className="w-full text-left px-3 py-2 text-sm text-app-text hover:bg-app-sidebar-item-hover"
                  >
                    {d.name}
                  </button>
                ))}
                <div className="border-t border-app-border" />
                <button
                  type="button"
                  onClick={() => {
                    setIsDashDropdownOpen(false);
                    navigateToExports();
                  }}
                  className="w-full text-left px-3 py-2 text-sm text-app-text hover:bg-app-sidebar-item-hover"
                >
                  Export jobs
                </button>
              </div>
            )}
          </div>
        )}

        {/* Settings Icon */}
        <button
          onClick={() => navigateToSettings()}
          className={headerIconClass}
          title="Settings"
          aria-label="Settings"
        >
          <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
          </svg>
        </button>

        {/* User Section */}
        <div className="relative" ref={dropdownRef}>
          <button
            onClick={() => setIsDropdownOpen(!isDropdownOpen)}
            className="app-user-menu flex items-center space-x-2.5 rounded-xl px-2 py-1.5 transition-colors text-[var(--app-header-text,var(--app-text))] hover:bg-[var(--app-header-hover,transparent)] hover:opacity-90"
            aria-label="User menu"
          >
            {/* User Icon */}
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--app-avatar-bg,var(--app-accent))]">
              <svg
                className="h-5 w-5 text-[var(--app-avatar-icon,#003846)]"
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

            {/* User Name */}
            <span className="text-sm font-medium hidden sm:block text-[var(--app-header-text,var(--app-text))]">
              {userName}
            </span>

            {/* Dropdown Arrow */}
            <svg
              className={`w-4 h-4 text-[var(--app-header-muted,var(--app-text-muted))] transition-transform ${isDropdownOpen ? 'rotate-180' : ''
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

          {/* Dropdown Menu */}
          {isDropdownOpen && (
            <div className="absolute right-0 mt-2 w-[20.7rem] min-w-[20.7rem] bg-app-surface rounded-lg shadow-lg border border-app-border py-1 z-50">
              {/* User Name in Dropdown (for mobile) */}
              <div className="px-4 py-2 border-b border-app-border sm:hidden">
                <p className="text-sm font-medium text-app-text">
                  {userName}
                </p>
              </div>

              {/* Theme dropdown */}
              <div
                className="px-4 py-2 border-b border-app-border"
                onClick={(e) => e.stopPropagation()}
              >
                <p className="text-xs font-semibold text-app-text-muted uppercase tracking-wide mb-1.5">Theme</p>
                <div className="relative">
                  <button
                    type="button"
                    onClick={() => setIsThemeDropdownOpen(!isThemeDropdownOpen)}
                    className="w-full text-left px-3 py-2 rounded-md border border-app-border bg-app-bg text-app-text text-sm flex items-center justify-between gap-2 hover:border-app-accent/50 transition-colors"
                    aria-expanded={isThemeDropdownOpen}
                    aria-haspopup="listbox"
                    aria-label="Theme"
                  >
                    <span className="truncate">{currentThemeLabel}</span>
                    <svg
                      className={`w-4 h-4 shrink-0 text-app-text-muted transition-transform ${isThemeDropdownOpen ? 'rotate-180' : ''}`}
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                    </svg>
                  </button>
                  {isThemeDropdownOpen && (
                    <ul
                      className="absolute left-0 right-0 mt-1 py-1 bg-app-surface border border-app-border rounded-md shadow-lg max-h-56 overflow-auto z-[60]"
                      role="listbox"
                    >
                      {THEME_OPTIONS.map(({ id, label }) => (
                        <li key={id} role="option" aria-selected={theme === id}>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              setTheme(id);
                              setIsThemeDropdownOpen(false);
                            }}
                            className={`w-full text-left px-3 py-2 text-sm flex items-center justify-between gap-2 ${theme === id
                              ? 'bg-app-selected-bg text-app-text font-medium'
                              : 'text-app-text hover:bg-app-sidebar-item-hover'
                              }`}
                            aria-label={`Theme: ${label}`}
                          >
                            <span className="truncate">{label}</span>
                            {theme === id && (
                              <svg className="w-4 h-4 shrink-0 text-app-accent" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                              </svg>
                            )}
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>

              {/* Preferences */}
              <button
                onClick={() => {
                  setIsDropdownOpen(false);
                  // TODO: Navigate to preferences page
                  console.log('Preferences clicked');
                }}
                className="w-full text-left px-4 py-2 text-sm text-app-text hover:opacity-90 transition-colors flex items-center space-x-2"
              >
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"
                  />
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
                  />
                </svg>
                <span>Preferences</span>
              </button>

              {/* Sign Out */}
              <button
                onClick={() => {
                  setIsDropdownOpen(false);
                  // TODO: Implement sign out functionality
                  console.log('Sign out clicked');
                }}
                className="w-full text-left px-4 py-2 text-sm text-app-text hover:opacity-90 transition-colors flex items-center space-x-2"
              >
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"
                  />
                </svg>
                <span>Sign Out</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </header >
  );
}
