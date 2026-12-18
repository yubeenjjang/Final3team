import { PhotoFrameView } from "@/features/festivals/onsite/frame/PhotoFrameView";

export interface PhotoFramePageProps {
  params: Promise<{ festivalId: string }>;
}

export default async function PhotoFramePage({ params }: PhotoFramePageProps) {
  const { festivalId } = await params;
  return <PhotoFrameView festivalId={festivalId} />;
}
