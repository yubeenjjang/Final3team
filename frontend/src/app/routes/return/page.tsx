import { ReturnRouteView } from "@/features/routes/return/ReturnRouteView";

interface ReturnRoutePageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export default async function ReturnRoutePage({ searchParams }: ReturnRoutePageProps) {
  const { festivalId, id, direction, assistantRequest } = await searchParams;
  const initialFestivalId = typeof festivalId === "string" ? festivalId : undefined;
  const routeId = typeof id === "string" && id ? id : undefined;
  const assistantRequestId = typeof assistantRequest === "string" ? assistantRequest : undefined;
  const initialDirection = routeId || direction === "return" ? "return" : "visit";

  return (
    <ReturnRouteView
      key={JSON.stringify([initialFestivalId, routeId, initialDirection, assistantRequestId])}
      assistantRequestId={assistantRequestId}
      festivalId={initialFestivalId}
      routeId={routeId}
      initialDirection={initialDirection}
    />
  );
}
