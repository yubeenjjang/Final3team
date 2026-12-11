import { GlowStickView } from "@/features/festivals/onsite/glow/GlowStickView";

export interface GlowPageProps {
  params: Promise<{ festivalId: string }>;
}

export default async function GlowPage({ params }: GlowPageProps) {
  const { festivalId } = await params;
  return <GlowStickView festivalId={festivalId} />;
}
