import type { Metadata } from "next";
import ReviewQueueWorkspace from "@/components/review-queue";
import TeamGate from "@/components/team-gate";

export const metadata: Metadata = {
  title: "团队内部工作台",
  robots: { index: false, follow: false },
};

export default function ReviewsPage() {
  return (
    <TeamGate>
      <ReviewQueueWorkspace />
    </TeamGate>
  );
}
