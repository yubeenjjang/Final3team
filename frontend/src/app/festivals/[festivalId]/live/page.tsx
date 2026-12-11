import { LiveModeView } from "@/features/festivals/onsite/live/LiveModeView";

export interface LiveModePageProps {
  params: Promise<{ festivalId: string }>;
}

export default async function LiveModePage({ params }: LiveModePageProps) {
  const { festivalId } = await params;
  return <LiveModeView festivalId={festivalId} />;
}
