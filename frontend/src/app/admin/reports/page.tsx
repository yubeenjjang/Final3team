import { ReportsManagement } from "@/features/admin/management/ReportsManagement";

export default async function Page({ searchParams }: { searchParams: Promise<{ report_id?: string | string[] }> }) {
  const { report_id } = await searchParams;
  const id = typeof report_id === "string" && /^rpt_[0-9A-Za-z]{6,26}$/.test(report_id) ? report_id : null;
  return <ReportsManagement key={id} initialReportId={id} />;
}
