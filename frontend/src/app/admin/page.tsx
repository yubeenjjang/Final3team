import { OperationsOverview } from "@/features/admin/operations/OperationsOverview";

export default function AdminIndexPage() {
  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-black">운영 대시보드</h1>
      <OperationsOverview />
    </div>
  );
}
