import { ReturnRouteView } from "@/features/routes/return/ReturnRouteView";

interface ReturnRoutePageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export default async function ReturnRoutePage({ searchParams }: ReturnRoutePageProps) {
  const { festivalId, id, direction } = await searchParams;
  const initialFestivalId = typeof festivalId === "string" ? festivalId : undefined;
  const routeId = typeof id === "string" && id ? id : undefined;
  const initialDirection = routeId || direction === "return" ? "return" : "visit";

  return (
    <ReturnRouteView
      key={JSON.stringify([initialFestivalId, routeId, initialDirection])}
      festivalId={initialFestivalId}
      routeId={routeId}
      initialDirection={initialDirection}
    />
  );
}
