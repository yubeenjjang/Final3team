"use client";

import { useEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import type { Map as LeafletMap, Marker as LeafletMarker, Polygon as LeafletPolygon, Polyline as LeafletPolyline } from "leaflet";
import type { KakaoMapPoint } from "./KakaoMap";
import type { CrowdPolygon, RoadLine } from "@/features/festivals/map/crowdLayer";
import { crowdColor, roadStyle } from "@/features/festivals/map/crowdLayer";

export function buildOpenStreetMapLink(point: KakaoMapPoint): string {
  return `https://www.openstreetmap.org/?mlat=${point.lat}&mlon=${point.lng}#map=15/${point.lat}/${point.lng}`;
}

export function OpenStreetMap({ center, title, markers = [], crowdPolygons = [], roadLines = [], className = "h-80 w-full" }: {
  center: KakaoMapPoint;
  title: string;
  markers?: Array<KakaoMapPoint & { title: string; label?: string; color?: string; onClick?: () => void }>;
  crowdPolygons?: CrowdPolygon[];
  roadLines?: RoadLine[];
  className?: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<LeafletMap | null>(null);
  const markersRef = useRef<LeafletMarker[]>([]);
  const polygonsRef = useRef<LeafletPolygon[]>([]);
  const roadsRef = useRef<LeafletPolyline[]>([]);
  const [mapReady, setMapReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      if (cancelled || !containerRef.current || mapRef.current) return;
      const map = leaflet.map(containerRef.current, {
        center: [center.lat, center.lng],
        zoom: 15,
        zoomControl: true,
        attributionControl: true,
      });
      leaflet.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: "&copy; OpenStreetMap contributors",
        maxZoom: 19,
      }).addTo(map);
      mapRef.current = map;
      setMapReady(true);
    });
    return () => {
      cancelled = true;
      markersRef.current = [];
      polygonsRef.current = [];
      roadsRef.current = [];
      mapRef.current?.remove();
      mapRef.current = null;
    };
    // 지도 인스턴스는 한 번만 만들고 중심과 마커는 아래 effect에서 갱신합니다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const moveMap = () => mapRef.current?.setView(
      [center.lat, center.lng],
      mapRef.current.getZoom(),
      { animate: true },
    );
    if (mapRef.current) moveMap();
    else {
      const timer = window.setTimeout(moveMap, 0);
      return () => window.clearTimeout(timer);
    }
  }, [center.lat, center.lng, mapReady]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      const map = mapRef.current;
      if (cancelled || !map) return;
      markersRef.current.forEach((marker) => marker.remove());
      markersRef.current = markers.map((point) => {
        const label = document.createElement("span");
        label.className = point.label === "!" ? "festival-map-marker festival-map-incident-marker" : "festival-map-marker";
        label.setAttribute("aria-hidden", "true");
        label.textContent = point.label ?? "";
        if (point.color) label.style.backgroundColor = point.color;
        const icon = point.label ? leaflet.divIcon({
          className: "",
          html: label.outerHTML,
          iconSize: [32, 32],
          iconAnchor: [16, 16],
        }) : leaflet.icon({
          iconUrl: "/map/marker-icon.png",
          iconRetinaUrl: "/map/marker-icon-2x.png",
          shadowUrl: "/map/marker-shadow.png",
          iconSize: [25, 41],
          iconAnchor: [12, 41],
          shadowSize: [41, 41],
        });
        const tooltip = document.createElement("span");
        tooltip.textContent = point.title;
        const marker = leaflet.marker([point.lat, point.lng], { icon, title: point.title })
          .bindTooltip(tooltip, { direction: "top", offset: [0, -14] })
          .addTo(map);
        if (point.onClick) marker.on("click", point.onClick);
        return marker;
      });
    });
    return () => { cancelled = true; };
  }, [mapReady, markers]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      const map = mapRef.current;
      if (cancelled || !map) return;
      polygonsRef.current.forEach((polygon) => polygon.remove());
      polygonsRef.current = crowdPolygons.map((area) => leaflet.polygon(area.rings, {
        color: crowdColor(area.level), fillColor: crowdColor(area.level), fillOpacity: 0.32, weight: 2,
      }).bindTooltip(`${area.name}: ${area.level}`).addTo(map));
    });
    return () => { cancelled = true; };
  }, [mapReady, crowdPolygons]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      const map = mapRef.current;
      if (cancelled || !map) return;
      roadsRef.current.forEach((road) => road.remove());
      const casings = roadLines.map((road) => leaflet.polyline(road.path, {
        color: "#fff", weight: roadStyle(road.level).weight + 2,
        opacity: 0.76, interactive: false, lineCap: "round", lineJoin: "round",
      }).addTo(map));
      const cores = roadLines.map((road) => leaflet.polyline(road.path, {
        color: roadStyle(road.level).color,
        weight: roadStyle(road.level).weight,
        opacity: roadStyle(road.level).opacity,
        lineCap: "round", lineJoin: "round",
      }).bindTooltip(`${road.name}: ${road.level} · ${road.speedKmh}km/h`).addTo(map));
      roadsRef.current = [...casings, ...cores];
    });
    return () => { cancelled = true; };
  }, [mapReady, roadLines]);

  return (
    <div className="overflow-hidden rounded-card-lg border border-line-light bg-surface shadow-card">
      <div ref={containerRef} role="application" aria-label={`${title} 지도`} data-testid="openstreet-map-container" className={`relative z-0 ${className}`} />
      <div className="flex items-center justify-end px-3 py-2 text-[10px] text-muted">
        <a href={buildOpenStreetMapLink(center)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-bold text-ink hover:text-brand">
          크게 보기 <ExternalLink className="h-3 w-3" aria-hidden="true" />
        </a>
      </div>
    </div>
  );
}
