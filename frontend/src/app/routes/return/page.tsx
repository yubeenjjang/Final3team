import { ReturnRouteView } from "@/features/routes/return/ReturnRouteView";

interface ReturnRoutePageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export default async function ReturnRoutePage({ searchParams }: ReturnRoutePageProps) {
  const { festivalId, id, direction, lookup } = await searchParams;
  const initialFestivalId = typeof festivalId === "string" ? festivalId : undefined;
  const routeId = typeof id === "string" && id ? id : undefined;
  const initialDirection = routeId || direction === "return" ? "return" : "visit";

  const lookupFromChat = !routeId && initialDirection === "return" && lookup === "1";

  return (
    <ReturnRouteView
      key={JSON.stringify([initialFestivalId, routeId, initialDirection, lookupFromChat])}
      lookupFromChat={lookupFromChat}
      festivalId={initialFestivalId}
      routeId={routeId}
      initialDirection={initialDirection}
    />
  );
}
