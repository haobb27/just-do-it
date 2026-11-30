import { useZh } from "./translation-context";

export default function ScenarioTitle({ title }: { title: string }) {
  const translated = useZh()(title);
  const hasChinese = /[\u3400-\u9fff]/u.test(translated);
  if (hasChinese && translated === title) return <span>{title}</span>;
  return <div>{hasChinese && <strong>{translated}</strong>}
    <details><summary>{hasChinese ? "查看原始事件标题" : "事件标题待译 · 查看原文"}</summary><p>{title}</p></details>
  </div>;
}
