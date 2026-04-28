import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ChainGuard AI | Supply Chain Intelligence",
  description: "Autonomous supply chain disruption intelligence and automated mitigation.",
  icons: {
    icon: "/icon",
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <head>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
      </head>
      <body className="bg-bg text-text-primary antialiased">
        {children}
      </body>
    </html>
  );
}