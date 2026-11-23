"use client";

import { createContext, useContext, type ReactNode } from "react";
import { request } from "@/lib/api";
import { translateText, type TextTranslations } from "@/lib/i18n";
import { useResource } from "@/lib/use-resource";

const TranslationContext = createContext<TextTranslations | undefined>(undefined);

export function useTranslations(path: string) {
  return useResource(`zh:${path}`, (signal) => path ? request<TextTranslations>(`${path}/translations`, { signal }) : Promise.resolve(undefined)).data;
}

export function useZh() {
  const map = useContext(TranslationContext);
  return (original: string) => translateText(map, original);
}

export function TranslationProvider({ value, children }: { value?: TextTranslations; children: ReactNode }) {
  return <TranslationContext.Provider value={value}>{children}</TranslationContext.Provider>;
}

export function TranslationNotice({ value }: { value?: TextTranslations }) {
  if (!value) return null;
  const translated = Object.keys(value.translated).length > 0;
  if (!translated && !value.pending && !value.failed) return null;
  return <p className="small muted">
    {translated && "部分内容为简体中文机器译文。"}
    {!!value.pending && "待翻译的内容保留原文。"}
    {!!value.failed && "翻译未完成的内容保留原文。"}
  </p>;
}
