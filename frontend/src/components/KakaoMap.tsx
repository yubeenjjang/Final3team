"use client";

import { useEffect, useRef, useState } from "react";
import { MapPinOff } from "lucide-react";
import {
  getKakaoJsKey,
  loadKakaoMaps,
  type KakaoMapInstance,
  type KakaoMarkerInstance,
  type KakaoPolylineInstance,
  type KakaoPolygonInstance,
} from "@/lib/kakao";
import type { CrowdPolygon, RoadLine } from "@/features/festivals/map/crowdLayer";
import { crowdColor, roadStyle } from "@/features/festivals/map/crowdLayer";

export interface KakaoMapPoint {
  lat: number;
  lng: number;
}

export interface KakaoMapMarker extends KakaoMapPoint {
  title?: string;
  onClick?: () => void;
  iconUrl?: string;
}

export type KakaoMapPolyline = Array<[number, number]>;

export interface KakaoMapProps {
  center: KakaoMapPoint;
  onLoadFailure?: () => void;
  markers?: KakaoMapMarker[];
  polylines?: KakaoMapPolyline[];
  crowdPolygons?: CrowdPolygon[];
  roadLines?: RoadLine[];
  incidentMarkers?: KakaoMapMarker[];
  metroMarkers?: KakaoMapMarker[];
  fitBounds?: boolean;
  level?: number;
  className?: string;
}

const FALLBACK_MESSAGE = "지도를 불러올 수 없어요(지도 키 확인)";

function resolveAccentStrokeColor(): string {
  if (typeof window === "undefined") {
    return "currentColor";
  }
  const value = window
    .getComputedStyle(document.documentElement)
    .getPropertyValue("--color-brand")
    .trim();
  return value || "currentColor";
}

function resolveSurfaceStrokeColor(): string {
  if (typeof window === "undefined") return "white";
  return window.getComputedStyle(document.documentElement).getPropertyValue("--color-surface").trim() || "white";
}

export function KakaoMap({
  center,
  onLoadFailure,
  markers = [],
  polylines = [],
  crowdPolygons = [],
  roadLines = [],
  incidentMarkers = [],
  metroMarkers = [],
  fitBounds = true,
  level = 4,
  className = "h-56 w-full",
}: KakaoMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<KakaoMapInstance | null>(null);
  const overlaysRef = useRef<{
    markers: KakaoMarkerInstance[];
    polylines: KakaoPolylineInstance[];
    crowdPolygons: KakaoPolygonInstance[];
    roadLines: KakaoPolylineInstance[];
  }>({ markers: [], polylines: [], crowdPolygons: [], roadLines: [] });
  // 마지막으로 화면 범위를 맞춘 기준(중심·확대 수준·경로). 마커만 바뀔 때는 범위를 다시 맞추지 않는다.
  const viewRef = useRef<{ key: string; fitted: boolean } | null>(null);

  const apiKey = getKakaoJsKey();
  const [failedKey, setFailedKey] = useState<string | null>(null);
  const loadFailed = !apiKey || failedKey === apiKey;

  useEffect(() => {
    if (!apiKey) {
      return;
    }

    let cancelled = false;

    loadKakaoMaps(apiKey)
      .then((maps) => {
        if (cancelled || !containerRef.current) {
          return;
        }

        const centerLatLng = new maps.LatLng(center.lat, center.lng);
        const viewKey = [
          center.lat,
          center.lng,
          level,
          fitBounds,
          polylines.map((path) => path.length).join("."),
        ].join("|");
        const viewChanged = viewRef.current?.key !== viewKey;
        if (!mapRef.current) {
          mapRef.current = new maps.Map(containerRef.current, {
            center: centerLatLng,
            level,
          });
        } else if (viewChanged) {
          mapRef.current.setCenter(centerLatLng);
          mapRef.current.setLevel(level);
        }
        if (viewChanged) {
          viewRef.current = { key: viewKey, fitted: false };
        }

        const map = mapRef.current;

        overlaysRef.current.markers.forEach((m) => m.setMap(null));
        overlaysRef.current.polylines.forEach((p) => p.setMap(null));
        overlaysRef.current.crowdPolygons.forEach((p) => p.setMap(null));
        overlaysRef.current.roadLines.forEach((p) => p.setMap(null));

        const nextMarkers: KakaoMarkerInstance[] = [];
        const nextPolylines: KakaoPolylineInstance[] = [];
        const nextCrowdPolygons: KakaoPolygonInstance[] = [];
        const nextRoadLines: KakaoPolylineInstance[] = [];
        const bounds = new maps.LatLngBounds();
        let pointCount = 0;

        for (const item of markers) {
          const position = new maps.LatLng(item.lat, item.lng);
          const marker = new maps.Marker({
            position,
            map,
            title: item.title,
          });
          nextMarkers.push(marker);
          bounds.extend(position);
          pointCount += 1;
        }

        if (incidentMarkers.length) {
          const icon = new maps.MarkerImage(
            "/map/traffic-incident.svg",
            new maps.Size(32, 36),
          );
          for (const item of incidentMarkers) {
            nextMarkers.push(new maps.Marker({
              position: new maps.LatLng(item.lat, item.lng),
              map,
              title: item.title,
              image: icon,
            }));
          }
        }

        if (metroMarkers.length) {
          for (const item of metroMarkers) {
            const marker = new maps.Marker({ position: new maps.LatLng(item.lat, item.lng), map, title: item.title,
              image: new maps.MarkerImage(item.iconUrl ?? "/map/metro-station-unknown.svg", new maps.Size(28, 34)) });
            if (item.onClick) maps.event.addListener(marker, "click", item.onClick);
            nextMarkers.push(marker);
          }
        }

        const strokeColor = resolveAccentStrokeColor();
        for (const pathCoords of polylines) {
          if (pathCoords.length < 2) {
            continue;
          }
          const path = pathCoords.map(([lat, lng]) => {
            const point = new maps.LatLng(lat, lng);
            bounds.extend(point);
            pointCount += 1;
            return point;
          });
          const polyline = new maps.Polyline({
            path,
            map,
            strokeWeight: 5,
            strokeColor,
            strokeOpacity: 0.9,
            strokeStyle: "solid",
          });
          nextPolylines.push(polyline);
        }

        for (const area of crowdPolygons) {
          const rings = area.rings.map((ring) => ring.map(([lat, lng]) => new maps.LatLng(lat, lng)));
          if (!rings.length) continue;
          nextCrowdPolygons.push(new maps.Polygon({
            path: rings.length === 1 ? rings[0] : rings,
            map,
            strokeWeight: 2,
            strokeColor: crowdColor(area.level),
            strokeOpacity: 0.9,
            fillColor: crowdColor(area.level),
            fillOpacity: 0.32,
          }));
        }
        for (const road of roadLines) {
          nextRoadLines.push(new maps.Polyline({
            path: road.path.map(([lat, lng]) => new maps.LatLng(lat, lng)),
            map, strokeWeight: roadStyle(road.level).weight + 2,
            strokeColor: resolveSurfaceStrokeColor(), strokeOpacity: 0.76, strokeStyle: "solid",
          }));
        }
        for (const road of roadLines) {
          nextRoadLines.push(new maps.Polyline({
            path: road.path.map(([lat, lng]) => new maps.LatLng(lat, lng)),
            map, strokeWeight: roadStyle(road.level).weight,
            strokeColor: roadStyle(road.level).color,
            strokeOpacity: roadStyle(road.level).opacity, strokeStyle: "solid",
          }));
        }

        overlaysRef.current = {
          markers: nextMarkers,
          polylines: nextPolylines,
          crowdPolygons: nextCrowdPolygons,
          roadLines: nextRoadLines,
        };

        // 검색어 입력 등으로 마커 수만 바뀔 때 매번 setBounds하면 지도가 갑자기 확대·축소된다.
        // 중심·경로가 바뀐 뒤 처음 한 번만 범위를 맞춘다.
        if (fitBounds && pointCount >= 2 && viewRef.current && !viewRef.current.fitted) {
          map.setBounds(bounds);
          viewRef.current.fitted = true;
        }
      })
      .catch(() => {
        if (!cancelled) {
          setFailedKey(apiKey);
          onLoadFailure?.();
        }
      });

    return () => {
      cancelled = true;
    };
  }, [apiKey, center.lat, center.lng, level, markers, polylines, crowdPolygons, roadLines, incidentMarkers, metroMarkers, fitBounds, onLoadFailure]);

  if (loadFailed) {
    return (
      <div
        role="img"
        aria-label={FALLBACK_MESSAGE}
        className={`flex flex-col items-center justify-center gap-2 rounded-card border border-line-light bg-muted/15 px-4 text-center text-sm font-medium text-muted ${className}`}
      >
        <MapPinOff className="h-5 w-5 text-muted" aria-hidden="true" />
        <span>{FALLBACK_MESSAGE}</span>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      data-testid="kakao-map-container"
      className={`overflow-hidden rounded-card border border-line-light bg-surface ${className}`}
    />
  );
}
