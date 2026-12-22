"use client";

import { useEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import type { Layer as LeafletLayer, Map as LeafletMap, Marker as LeafletMarker } from "leaflet";
import type { KakaoMapArea, KakaoMapMarker, KakaoMapPoint, KakaoMapStyledPolyline, MapViewport } from "./KakaoMap";
import { getMapMarkerIconMarkup } from "./mapMarkerIcons";

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character] ?? character);
}

export function buildOpenStreetMapLink(point: KakaoMapPoint): string {
  return `https://www.openstreetmap.org/?mlat=${point.lat}&mlon=${point.lng}#map=14/${point.lat}/${point.lng}`;
}

export function OpenStreetMap({ center, focusPoint, title, initialZoom = 14, markers = [], areas = [], styledPolylines = [], onMarkerClick, onViewportChange, className = "h-80 w-full" }: {
  center: KakaoMapPoint;
  focusPoint?: KakaoMapPoint;
  title: string;
  initialZoom?: number;
  markers?: Array<KakaoMapMarker & { title: string; label: string }>;
  areas?: KakaoMapArea[];
  styledPolylines?: KakaoMapStyledPolyline[];
  onViewportChange?: (viewport: MapViewport) => void;
  onMarkerClick?: (marker: KakaoMapMarker) => void;
  className?: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<LeafletMap | null>(null);
  const markersRef = useRef<LeafletMarker[]>([]);
  const areasRef = useRef<LeafletLayer[]>([]);
  const linesRef = useRef<LeafletLayer[]>([]);
  const [mapReady, setMapReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      if (cancelled || !containerRef.current || mapRef.current) return;
      const map = leaflet.map(containerRef.current, {
        center: [center.lat, center.lng],
        zoom: initialZoom,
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
      areasRef.current = [];
      linesRef.current = [];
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
    if (focusPoint) mapRef.current?.panTo([focusPoint.lat, focusPoint.lng]);
  }, [focusPoint, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    if (!mapReady || !map || !onViewportChange || !map.getBounds) return;
    const reportViewport = () => {
      const bounds = map.getBounds();
      onViewportChange({
        south: bounds.getSouth(), west: bounds.getWest(), north: bounds.getNorth(), east: bounds.getEast(),
      });
    };
    map.on("moveend", reportViewport);
    reportViewport();
    return () => { map.off("moveend", reportViewport); };
  }, [mapReady, onViewportChange]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      const map = mapRef.current;
      if (cancelled || !map) return;
      markersRef.current.forEach((marker) => marker.remove());
      markersRef.current = markers.map((point) => {
        const safeIconUrl = point.iconUrl?.startsWith("/map/") ? point.iconUrl : null;
        const symbol = safeIconUrl
          ? `<img src="${safeIconUrl}" alt="" width="24" height="28" />`
          : getMapMarkerIconMarkup(point.icon) ?? escapeHtml(point.label ?? "●");
        const icon = leaflet.divIcon({
          className: "",
          html: `<span class="festival-map-marker festival-map-marker--${point.variant ?? "festival"}${point.centered ? " festival-map-marker--centered" : ""}${point.selected ? " festival-map-marker--selected" : ""}" aria-hidden="true"><span class="festival-map-marker__symbol">${symbol}</span>${point.caption ? `<span class="festival-map-marker__caption">${escapeHtml(point.caption)}</span>` : ""}</span>`,
          iconSize: point.variant === "festival" ? [40, 40] : [32, 32],
          iconAnchor: point.variant === "festival" ? [20, 40] : [16, point.centered ? 16 : 32],
        });
        const marker = leaflet.marker([point.lat, point.lng], { icon, title: point.title })
          .bindTooltip(point.title, { direction: "top", offset: [0, -14] })
          .addTo(map);
        if (onMarkerClick) marker.on("click", () => onMarkerClick(point));
        return marker;
      });
    });
    return () => { cancelled = true; };
  }, [mapReady, markers, onMarkerClick]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      const map = mapRef.current;
      if (cancelled || !map) return;
      areasRef.current.forEach((area) => area.remove());
      areasRef.current = areas.flatMap((area) => area.paths
        .filter((ring) => ring.length >= 3)
        .map((ring) => leaflet.polygon(
          ring.map((point) => [point.lat, point.lng]),
          {
            className: "festival-map-area",
            color: area.strokeColor,
            weight: area.strokeWeight ?? 2,
            opacity: area.strokeOpacity ?? 0.9,
            fillColor: area.fillColor,
            fillOpacity: area.fillOpacity ?? 0.28,
          },
        ).bindTooltip(area.label).addTo(map)));
    });
    return () => { cancelled = true; };
  }, [areas, mapReady]);

  useEffect(() => {
    let cancelled = false;
    void import("leaflet").then((leaflet) => {
      const map = mapRef.current;
      if (cancelled || !map) return;
      linesRef.current.forEach((line) => line.remove());
      linesRef.current = styledPolylines
        .filter((line) => line.path.length >= 2)
        .map((line) => leaflet.polyline(line.path, {
          color: line.strokeColor,
          weight: line.strokeWeight ?? 6,
          opacity: line.strokeOpacity ?? 0.95,
          dashArray: line.strokeStyle === "solid" || !line.strokeStyle ? undefined : "8 8",
        }).addTo(map));
    });
    return () => { cancelled = true; };
  }, [mapReady, styledPolylines]);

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
