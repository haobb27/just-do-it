import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ImpactReviews from "@/components/impact-reviews";
import type { ImpactGraph } from "@/lib/types";

const graph = {event_id:"e", impacts:[{id:"i", description:"撞击后的光学变化"}]} as ImpactGraph;
const snapshot = {event_title:"DART", path:[{target:"观测对象", description:"光学变化", reasoning:"观测证据"}],
  changes:[], evidence:[{id:"q", source:"ESO", url:"https://www.eso.org/", quote:"Optical evidence"}]};
afterEach(() => vi.unstubAllGlobals());

it("shows the per-path evidence and requires an explicit decision before recording history", async () => {
  let version = 0;
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      const body = JSON.parse(String(init.body));
      expect(body).toMatchObject({confirmed:true, expected_version:0, fingerprint:"current", decision:"INSUFFICIENT_EVIDENCE"});
      version++;
    }
    const status = version ? "INSUFFICIENT_EVIDENCE" : "PENDING_REVIEW";
    return Response.json(url.endsWith("/impact-reviews") ? {i:{status,version}} : {status,version,fingerprint:"current",snapshot,
      history:version ? [{status,version,reason:"欠缺轨道测量",reviewer:"测试",reviewed_at:"2026-01-01",snapshot}] : []});
  });
  vi.stubGlobal("fetch", fetcher);
  render(<ImpactReviews graph={graph}/>);
  fireEvent.click(await screen.findByRole("button", {name:/撞击后的光学变化 · 待人工审核/}));
  expect(await screen.findByRole("link",{name:/ESO/})).toHaveAttribute("href","https://www.eso.org/");
  fireEvent.change(screen.getByLabelText("审核结论"),{target:{value:"INSUFFICIENT_EVIDENCE"}});
  fireEvent.change(screen.getByLabelText("审核理由"),{target:{value:"欠缺轨道测量"}});
  fireEvent.change(screen.getByLabelText("审核人"),{target:{value:"测试"}});
  expect(screen.getByRole("button",{name:"保存人工审核"})).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button",{name:"保存人工审核"}));
  expect(await screen.findByText("第 1 版 · 依据不足 · 测试")).toBeInTheDocument();
});
