import { AutoHealingDashboard } from "@/features/admin/operations/AutoHealingDashboard";
import { WorkerTrialHistory } from "@/features/admin/operations/WorkerTrialHistory";
import { IncidentList } from "@/features/admin/operations/RecoveryMonitoring";

export default function AdminIncidentsPage() {
  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-black">시험 및 복구 기록</h1>
      <WorkerTrialHistory />
      <IncidentList />
      <AutoHealingDashboard historyOnly />
    </div>
  );
}
