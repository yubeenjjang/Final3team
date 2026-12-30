import { FourCutView } from "@/features/festivals/onsite/frame/FourCutView";

export interface FourCutPageProps {
  params: Promise<{ festivalId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export default async function FourCutPage({ params, searchParams }: FourCutPageProps) {
  const { festivalId } = await params;
  const { board } = await searchParams;
  return <FourCutView festivalId={festivalId} boardId={typeof board === "string" && board ? board : undefined} />;
}
