import type { Metadata } from "next";
import ReviewQueueWorkspace from "@/components/review-queue";

export const metadata: Metadata = {
  title: "影响路径审核队列",
  description: "集中核对事件影响传导路径、原文引文与证据缺口，完成严格人工准入裁决。",
};

export default function ReviewsPage() {
  return <ReviewQueueWorkspace />;
}
