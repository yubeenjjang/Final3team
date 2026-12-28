export const REPORT_REASONS = {
  spam: "스팸",
  abuse: "욕설·비방",
  harassment: "괴롭힘",
  fraud: "사기",
  privacy: "개인정보",
  other: "기타",
} as const;

export type ReportReason = keyof typeof REPORT_REASONS;
