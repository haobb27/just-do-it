import type { Metadata } from "next";
import ForecastCenterWorkspace from "@/components/forecast-center";

export const metadata: Metadata = {
  title: "预测中心与校准看板",
  description: "跨事件查看所有预测、到期核验队列、分领域统计与布里尔分数校准曲线。",
};

export default function ForecastsCenterPage() {
  return <ForecastCenterWorkspace />;
}
