import { Black_Han_Sans } from "next/font/google";

import { CheerBoardView } from "@/features/festivals/onsite/board/CheerBoardView";

// 전광판 글자에만 쓰는 굵은 한글 글꼴. 한글 조각이 많아 미리 받지 않고 필요한 글자만 받는다.
const boardFont = Black_Han_Sans({ weight: "400", preload: false, display: "swap", variable: "--font-board" });

export interface CheerBoardPageProps {
  params: Promise<{ festivalId: string }>;
}

export default async function CheerBoardPage({ params }: CheerBoardPageProps) {
  const { festivalId } = await params;
  return (
    <div className={boardFont.variable}>
      <CheerBoardView festivalId={festivalId} />
    </div>
  );
}
