import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";

import "@copilotkit/react-core/v2/styles.css";
import "../styles/brand.generated.css";
import "../mira/catalog/catalog.css";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });

export const metadata: Metadata = {
  title: "Mira | Ceylon Compass Holidays",
  description: "Plan and price a Sri Lanka trip with Mira, the Ceylon Compass travel assistant.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#F26B1D",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en-LK" className={`${inter.variable} h-full antialiased`}>
      <body className="min-h-full">{children}</body>
    </html>
  );
}
