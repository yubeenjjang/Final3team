import "@testing-library/jest-dom/vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { KakaoMapsNamespace } from "@/lib/kakao";

const map = { setCenter: vi.fn(), setLevel: vi.fn(), setBounds: vi.fn() };
const maps = {
  LatLng: vi.fn(function (this: object, lat: number, lng: number) {
    Object.assign(this, { lat, lng });
  }),
  LatLngBounds: vi.fn(function (this: { extend: () => void }) {
    this.extend = vi.fn();
  }),
  Size: vi.fn(function () { return {}; }),
  MarkerImage: vi.fn(function () { return {}; }),
  Map: vi.fn(function () {
    return map;
  }),
  Marker: vi.fn(function (this: { setMap: () => void }) {
    this.setMap = vi.fn();
  }),
  Polyline: vi.fn(function (this: { setMap: () => void }) {
    this.setMap = vi.fn();
  }),
  Polygon: vi.fn(function (this: { setMap: () => void }) {
    this.setMap = vi.fn();
  }),
} as unknown as KakaoMapsNamespace;

vi.mock("@/lib/kakao", () => ({
  getKakaoJsKey: () => "test-key",
  loadKakaoMaps: () => Promise.resolve(maps),
}));

import { KakaoMap } from "./KakaoMap";

describe("KakaoMap view range", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("fits bounds once per center and does not refit when only markers change", async () => {
    const center = { lat: 37.57, lng: 126.98 };
    const two = [
      { lat: 37.57, lng: 126.98 },
      { lat: 35.16, lng: 129.16 },
    ];
    const { rerender } = render(<KakaoMap center={center} markers={two} />);
    await waitFor(() => expect(map.setBounds).toHaveBeenCalledTimes(1));

    rerender(<KakaoMap center={center} markers={[...two, { lat: 36.35, lng: 127.38 }]} />);
    await waitFor(() => expect(maps.Marker).toHaveBeenCalledTimes(5));
    expect(map.setBounds).toHaveBeenCalledTimes(1);
    expect(map.setCenter).not.toHaveBeenCalled();

    rerender(<KakaoMap center={{ lat: 35.16, lng: 129.16 }} markers={two} />);
    await waitFor(() => expect(map.setBounds).toHaveBeenCalledTimes(2));
    expect(map.setCenter).toHaveBeenCalledTimes(1);
  });

  it("keeps the selected festival center when a map contains distant festival markers", async () => {
    render(<KakaoMap center={{ lat: 37.57, lng: 126.98 }} level={5} fitBounds={false}
      markers={[{ lat: 37.57, lng: 126.98 }, { lat: 35.16, lng: 129.16 }]} />);
    await waitFor(() => expect(maps.Marker).toHaveBeenCalledTimes(2));
    expect(map.setBounds).not.toHaveBeenCalled();
  });

  it("draws the festival pin, population area, and road link together", async () => {
    render(<KakaoMap center={{ lat: 37.559542, lng: 126.994739 }} fitBounds={false}
      markers={[{ lat: 37.559542, lng: 126.994739, title: "서울한국춤페스티벌" }]}
      crowdPolygons={[{ areaCode: "POI091", name: "남산공원", level: "여유", rings: [[[37.55, 126.99], [37.56, 126.99], [37.56, 127]]] }]}
      roadLines={[{ linkId: "road-1", name: "퇴계로", level: "서행", speedKmh: 20, observedAt: "2026-12-01T10:00:00+09:00", path: [[37.55, 126.99], [37.56, 127]] }]}
    />);
    await waitFor(() => expect(maps.Polygon).toHaveBeenCalledOnce());
    expect(maps.Marker).toHaveBeenCalledOnce();
    expect(maps.Polyline).toHaveBeenCalledTimes(2);
    expect(maps.Polyline).toHaveBeenNthCalledWith(1, expect.objectContaining({ strokeColor: "#ffffff" }));
    expect(map.setBounds).not.toHaveBeenCalled();
  });

  it("draws incident markers with a distinct image", async () => {
    render(<KakaoMap center={{ lat: 37.57, lng: 126.98 }} fitBounds={false}
      incidentMarkers={[{ lat: 37.571, lng: 126.981, title: "교통 돌발 · 사고" }]} />);
    await waitFor(() => expect(maps.Marker).toHaveBeenCalledOnce());
    expect(maps.MarkerImage).toHaveBeenCalledWith("/map/traffic-incident.svg", expect.anything());
    expect(maps.Marker).toHaveBeenCalledWith(expect.objectContaining({ image: expect.anything(), title: "교통 돌발 · 사고" }));
  });
});
