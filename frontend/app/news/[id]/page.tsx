import NewsArticleDetail from "@/components/news-article-detail";

export const metadata = { title: "消息详情" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <NewsArticleDetail key={id} id={id} />;
}
