import { FourCutView } from "@/features/festivals/onsite/frame/FourCutView";

export interface FourCutPageProps {
  params: Promise<{ festivalId: string }>;
}

export default async function FourCutPage({ params }: FourCutPageProps) {
  const { festivalId } = await params;
  return <FourCutView festivalId={festivalId} />;
}
