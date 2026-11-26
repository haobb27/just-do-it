import NewsReader from "@/components/news-reader";
export const metadata = { title: "资讯简报" };
export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <NewsReader key={id} id={id} />;
}
