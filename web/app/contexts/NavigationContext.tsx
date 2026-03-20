'use client';

import { createContext, useContext } from 'react';
import { useRouter } from 'next/navigation';

const NavigationContext = createContext<{
  navigateToSettings: () => void;
  navigateToChat: () => void;
  navigateToDashboard: (dashboardId: number) => void;
} | undefined>(undefined);

export function NavigationProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();

  const navigateToSettings = () => {
    router.push('/settings');
  };
  const navigateToChat = () => {
    router.push('/');
  };
  const navigateToDashboard = (dashboardId: number) => {
    router.push(`/dashboard/${dashboardId}`);
  };

  return (
    <NavigationContext.Provider value={{ navigateToSettings, navigateToChat, navigateToDashboard }}>
      {children}
    </NavigationContext.Provider>
  );
}

export function useNavigation() {
  const ctx = useContext(NavigationContext);
  if (ctx === undefined) {
    throw new Error('useNavigation must be used within NavigationProvider');
  }
  return ctx;
}
