import { HealingTabs } from "@/features/admin/operations/HealingTabs";

export default function OperationsLayout({ children }: { children: React.ReactNode }) {
  return <div className="space-y-4"><HealingTabs />{children}</div>;
}
