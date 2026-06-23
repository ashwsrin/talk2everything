'use client';

import { createContext, useContext, useLayoutEffect, useState } from 'react';

export type Theme = 'light' | 'dark' | 'redwood-light' | 'redwood-teal-light' | 'redwood-dark' | 'redwood-plum-dark' | 'worley';

const THEME_IDS: Theme[] = ['light', 'dark', 'redwood-light', 'redwood-teal-light', 'redwood-dark', 'redwood-plum-dark', 'worley'];

const WORLEY_VARIABLES: Record<string, string> = {
  '--background': '#F8F6EC',
  '--foreground': '#003846',
  '--app-bg': '#F8F6EC',
  '--app-surface': '#FFFFFF',
  '--app-sidebar-bg': '#EEF8F7',
  '--app-border': '#C9E2DF',
  '--app-text': '#003846',
  '--app-text-muted': '#547078',
  '--app-accent': '#26C6BE',
  '--app-message-bg': '#FFFFFF',
  '--app-message-text': '#003846',
  '--app-message-icon-bg': '#26C6BE',
  '--app-user-bubble-bg': '#003846',
  '--app-user-bubble-text': '#FFFFFF',
  '--app-sidebar-item-bg': 'transparent',
  '--app-sidebar-item-hover': '#DDF2EF',
  '--app-sidebar-item-text': '#174E59',
  '--app-selected-bg': '#D4F3F0',
  '--app-selected-border': '#26C6BE',
  '--app-message-shadow': '0 10px 30px rgba(0, 56, 70, 0.08)',
  '--app-message-border': '#D9E8E6',
  '--app-user-message-shadow': '0 8px 22px rgba(0, 56, 70, 0.16)',
  '--app-user-message-border': 'transparent',
  '--app-header-bg': '#003846',
  '--app-header-border': '#0A5560',
  '--app-header-text': '#FFFFFF',
  '--app-header-muted': 'rgba(255, 255, 255, 0.82)',
  '--app-header-hover': 'rgba(38, 198, 190, 0.16)',
  '--app-avatar-bg': '#78D900',
};

interface ThemeContextType {
  theme: Theme;
  setTheme: (theme: Theme) => void;
}

const ThemeContext = createContext<ThemeContextType | undefined>(undefined);

function applyTheme(theme: Theme) {
  if (typeof document === 'undefined') return;
  const html = document.documentElement;
  html.setAttribute('data-theme', theme);
  if (theme === 'worley') {
    Object.entries(WORLEY_VARIABLES).forEach(([key, value]) => {
      html.style.setProperty(key, value);
    });
  } else {
    Object.keys(WORLEY_VARIABLES).forEach((key) => {
      html.style.removeProperty(key);
    });
  }
  if (theme === 'dark' || theme === 'redwood-dark' || theme === 'redwood-plum-dark') {
    html.classList.add('dark');
  } else {
    html.classList.remove('dark');
  }
}

function normalizeSavedTheme(saved: string | null): Theme {
  if (!saved) return 'redwood-teal-light';
  if (THEME_IDS.includes(saved as Theme)) return saved as Theme;
  return 'redwood-teal-light';
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => {
    if (typeof window === 'undefined') return 'redwood-teal-light';
    return normalizeSavedTheme(localStorage.getItem('theme'));
  });

  useLayoutEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const setTheme = (newTheme: Theme) => {
    setThemeState(newTheme);
    applyTheme(newTheme);
    if (typeof window !== 'undefined') {
      localStorage.setItem('theme', newTheme);
    }
  };

  return (
    <ThemeContext.Provider value={{ theme, setTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  const context = useContext(ThemeContext);
  if (context === undefined) {
    throw new Error('useTheme must be used within a ThemeProvider');
  }
  return context;
}
