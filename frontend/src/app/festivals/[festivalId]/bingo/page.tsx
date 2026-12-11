import { BingoView } from "@/features/festivals/onsite/bingo/BingoView";

export interface BingoPageProps {
  params: Promise<{ festivalId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export default async function BingoPage({ params, searchParams }: BingoPageProps) {
  const { festivalId } = await params;
  const { board } = await searchParams;
  return <BingoView festivalId={festivalId} boardId={typeof board === "string" && board ? board : undefined} />;
}
