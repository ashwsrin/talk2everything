'use client';

import { createContext, useContext, useEffect, useState } from 'react';

export type Theme = 'light' | 'dark' | 'redwood-light' | 'redwood-teal-light' | 'redwood-dark' | 'redwood-plum-dark' | 'worley';

const THEME_IDS: Theme[] = ['light', 'dark', 'redwood-light', 'redwood-teal-light', 'redwood-dark', 'redwood-plum-dark', 'worley'];

interface ThemeContextType {
  theme: Theme;
  setTheme: (theme: Theme) => void;
}

const ThemeContext = createContext<ThemeContextType | undefined>(undefined);

function applyTheme(theme: Theme) {
  if (typeof document === 'undefined') return;
  const html = document.documentElement;
  html.setAttribute('data-theme', theme);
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
  const [theme, setThemeState] = useState<Theme>('redwood-teal-light');

  useEffect(() => {
    const saved = localStorage.getItem('theme');
    const initial = normalizeSavedTheme(saved);
    applyTheme(initial);
    setThemeState(initial);
  }, []);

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
