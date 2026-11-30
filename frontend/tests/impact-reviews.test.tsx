import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ImpactReviews from "@/components/impact-reviews";
import type { ImpactGraph } from "@/lib/types";

const graph = {event_id:"e", impacts:[{id:"i", description:"撞击后的光学变化"}]} as ImpactGraph;
const snapshot = {event_title:"DART", path:[{id:"i", target:"观测对象", description:"光学变化", reasoning:"观测证据",
  evidence_ids:["q"], change_ids:["change"], parent_ids:[]}],
  changes:[{id:"change",description:"起始观测",evidence_ids:["up"]}], evidence:[
    {id:"q", news_id:"news", source:"ESO", url:"https://www.eso.org/", quote:"Optical evidence"},
    {id:"up", news_id:"news2", source:"任务组", url:"https://example.org/report", quote:"Initial observation"}]};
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
  const node = await screen.findByText("观测对象 · 光学变化");
  fireEvent.click(node);
  const ref = within(node.parentElement!).getByRole("link",{name:"[引文 1]"}).getAttribute("href")!;
  expect(document.getElementById(ref.slice(1))).toHaveTextContent("Optical evidence");
  expect(within(document.getElementById(ref.slice(1))!).getByRole("link",{name:/www.eso.org/})).toHaveAttribute("href","https://www.eso.org/");
  expect(within(node.parentElement!).getByText("上游间接证据：")).toHaveTextContent("[引文 2]");
  fireEvent.change(screen.getByLabelText("审核结论"),{target:{value:"INSUFFICIENT_EVIDENCE"}});
  fireEvent.change(screen.getByLabelText("审核理由"),{target:{value:"欠缺轨道测量"}});
  fireEvent.change(screen.getByLabelText("审核人"),{target:{value:"测试"}});
  expect(screen.getByRole("button",{name:"保存人工审核"})).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button",{name:"保存人工审核"}));
  expect(await screen.findByText("第 1 版 · 依据不足 · 测试")).toBeInTheDocument();
  const cards = document.querySelectorAll('[data-evidence-id="q"]');
  expect(cards).toHaveLength(2);
  expect(cards[0].id).not.toBe(cards[1].id);
});

it("keeps missing references explicit without linking to unrelated evidence", async () => {
  const path = [{...snapshot.path[0], evidence_ids:["unknown"], change_ids:[]}];
  vi.stubGlobal("fetch", async (url: string) => Response.json(url.endsWith("/impact-reviews")
    ? {i:{status:"PENDING_REVIEW",version:0}} : {status:"PENDING_REVIEW",snapshot:{...snapshot,path},history:[]}));
  render(<ImpactReviews graph={graph}/>);
  fireEvent.click(await screen.findByRole("button",{name:/待人工审核/}));
  const node = await screen.findByText("观测对象 · 光学变化");
  fireEvent.click(node);
  expect(node.parentElement).toHaveTextContent("引文缺失，当前快照无法定位");
  expect(node.parentElement).toHaveTextContent("上游间接证据：暂无对应引文");
  expect(within(node.parentElement!).queryByRole("link")).toBeNull();
});
