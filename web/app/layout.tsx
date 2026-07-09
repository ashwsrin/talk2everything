import type { Metadata } from "next";
import { Suspense } from "react";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { ThemeProvider } from "./contexts/ThemeContext";
import { ApiConfigProvider } from "./contexts/ApiConfigContext";
import { NavigationProvider } from "./contexts/NavigationContext";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Talk2Everything",
  description: "Chat with AI and tools (Talk2Everything)",
  icons: { icon: "/logo.png" },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const themeScript = `
(function() {
  var t = localStorage.getItem('theme');
  if (['light','dark','redwood-light','redwood-teal-light','redwood-dark','redwood-plum-dark','worley'].indexOf(t) === -1) t = 'worley';
  document.documentElement.setAttribute('data-theme', t);
  var worleyVars = {
    '--background':'#F7F5EC',
    '--foreground':'#003846',
    '--app-bg':'#F7F5EC',
    '--app-surface':'#FFFEFB',
    '--app-sidebar-bg':'#EAF7F6',
    '--app-border':'#BDDDD9',
    '--app-text':'#003846',
    '--app-text-muted':'#557078',
    '--app-accent':'#20BFB8',
    '--app-message-bg':'#FFFEFB',
    '--app-message-text':'#003846',
    '--app-message-icon-bg':'#20BFB8',
    '--app-user-bubble-bg':'#003846',
    '--app-user-bubble-text':'#FFFFFF',
    '--app-sidebar-item-bg':'transparent',
    '--app-sidebar-item-hover':'#D8F0ED',
    '--app-sidebar-item-text':'#174E59',
    '--app-selected-bg':'#CFF1EE',
    '--app-selected-border':'#20BFB8',
    '--app-message-shadow':'0 12px 34px rgba(0, 56, 70, 0.075)',
    '--app-message-border':'#D2E7E4',
    '--app-user-message-shadow':'0 10px 24px rgba(0, 56, 70, 0.18)',
    '--app-user-message-border':'transparent',
    '--app-header-bg':'#003846',
    '--app-header-border':'#0A5560',
    '--app-header-text':'#FFFFFF',
    '--app-header-muted':'rgba(255, 255, 255, 0.82)',
    '--app-header-hover':'rgba(38, 198, 190, 0.16)',
    '--app-avatar-bg':'#78D900',
    '--app-avatar-icon':'#003846',
    '--app-highlight':'#78D900',
    '--app-coral':'#FF4057',
    '--app-aqua-soft':'#79D8D5'
  };
  Object.keys(worleyVars).forEach(function(k) {
    if (t === 'worley') document.documentElement.style.setProperty(k, worleyVars[k]);
    else document.documentElement.style.removeProperty(k);
  });
  if (t === 'dark' || t === 'redwood-dark' || t === 'redwood-plum-dark') document.documentElement.classList.add('dark');
  else document.documentElement.classList.remove('dark');
})();
`;

  return (
    <html lang="en" suppressHydrationWarning>
      <body
        className={`${geistSans.variable} ${geistMono.variable} antialiased`}
      >
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
        <ThemeProvider>
          <ApiConfigProvider>
            <NavigationProvider>
              <Suspense fallback={<div className="flex h-screen items-center justify-center bg-app-bg"><div className="animate-spin rounded-full h-8 w-8 border-b-2 border-app-accent" /></div>}>
                {children}
              </Suspense>
            </NavigationProvider>
          </ApiConfigProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
