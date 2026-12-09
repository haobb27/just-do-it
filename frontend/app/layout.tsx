import type { Metadata } from "next";
import AppShell from "@/components/app-shell";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "FutureLens · 未来透镜", template: "%s · FutureLens" },
  description: "全球 AI 与科技情报聚合、3D 因果透镜推演与可验证未来预测工作台。",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
