import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "sumiq-brain",
  description: "Portable second brain and MCP hub maintained by AI agents",
};

const THEME_INIT = `try{var t=localStorage.getItem("sumiq-theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
