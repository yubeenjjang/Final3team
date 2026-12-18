import "@testing-library/jest-dom/vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { KakaoMapsNamespace } from "@/lib/kakao";
import { MAP_PALETTE } from "@/lib/mapPalette";

const map = { setCenter: vi.fn(), setLevel: vi.fn(), setBounds: vi.fn(), getBounds: vi.fn() };
const idleEvents = { addListener: vi.fn(), removeListener: vi.fn() };
const maps = {
  event: idleEvents,
  LatLng: vi.fn(function (this: object, lat: number, lng: number) {
    Object.assign(this, { lat, lng });
  }),
  LatLngBounds: vi.fn(function (this: { extend: () => void }) {
    this.extend = vi.fn();
  }),
  Map: vi.fn(function () {
    return map;
  }),
  Marker: vi.fn(function (this: { setMap: () => void }) {
    this.setMap = vi.fn();
  }),
  CustomOverlay: vi.fn(function (this: { setMap: () => void }) {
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

  it("reports the latest idle bounds without re-centering when viewport roads change", async () => {
    const center = { lat: 37.57, lng: 126.98 };
    const onViewportChange = vi.fn();
    const setBounds = (south: number, north: number) => map.getBounds.mockReturnValue({
      getSouthWest: () => ({ getLat: () => south, getLng: () => 126.96 }),
      getNorthEast: () => ({ getLat: () => north, getLng: () => 127.01 }),
    });
    setBounds(37.55, 37.60);
    const { rerender, unmount } = render(
      <KakaoMap center={center} fitBounds={false} onViewportChange={onViewportChange} />,
    );
    await waitFor(() => expect(onViewportChange).toHaveBeenLastCalledWith({
      south: 37.55, west: 126.96, north: 37.60, east: 127.01,
    }));

    setBounds(37.56, 37.58);
    const listener = idleEvents.addListener.mock.calls.at(-1)?.[2];
    expect(listener).toBeTypeOf("function");
    listener();
    expect(onViewportChange).toHaveBeenLastCalledWith({
      south: 37.56, west: 126.96, north: 37.58, east: 127.01,
    });
    rerender(<KakaoMap center={center} fitBounds={false} onViewportChange={onViewportChange}
      styledPolylines={[{ id: "road", path: [[37.56, 126.97], [37.57, 126.98]], strokeColor: "red" }]}
    />);
    await waitFor(() => expect(maps.Polyline).toHaveBeenCalled());
    expect(map.setCenter).not.toHaveBeenCalled();
    expect(map.setLevel).not.toHaveBeenCalled();
    const currentListener = idleEvents.addListener.mock.calls.at(-1)?.[2];
    unmount();
    expect(idleEvents.removeListener).toHaveBeenCalledWith(map, "idle", currentListener);
  });

  it("keeps the configured zoom when nearby markers arrive and when a marker becomes the center", async () => {
    const center = { lat: 37.57, lng: 126.98 };
    const facility = { lat: 37.58, lng: 126.99 };
    const { rerender } = render(
      <KakaoMap center={center} markers={[center]} level={3} fitBounds={false} />,
    );
    await waitFor(() => expect(maps.Map).toHaveBeenCalledWith(
      expect.any(HTMLElement),
      { center, level: 3 },
    ));

    rerender(<KakaoMap center={center} markers={[center, facility]} level={3} fitBounds={false} />);
    await waitFor(() => expect(maps.Marker).toHaveBeenCalledTimes(3));
    expect(map.setBounds).not.toHaveBeenCalled();
    expect(map.setLevel).not.toHaveBeenCalled();

    rerender(<KakaoMap center={facility} markers={[center, facility]} level={3} fitBounds={false} />);
    await waitFor(() => expect(map.setCenter).toHaveBeenCalledWith(facility));
    expect(map.setLevel).toHaveBeenCalledWith(3);
    expect(map.setBounds).not.toHaveBeenCalled();
  });

  it("centers a round bus stop overlay on its coordinate and pans without resetting zoom", async () => {
    const center = { lat: 37.5692, lng: 126.9776 };
    const stop = { lat: 37.5688, lng: 126.9773 };
    const marker = { ...stop, variant: "transport" as const, centered: true };
    const { rerender } = render(<KakaoMap center={center} markers={[center, marker]} />);
    await waitFor(() => expect(map.setBounds).toHaveBeenCalledTimes(1));
    expect(maps.CustomOverlay).toHaveBeenCalledWith(expect.objectContaining({
      position: stop, xAnchor: 0.5, yAnchor: 0.5,
    }));

    rerender(<KakaoMap center={center} markers={[center, { ...marker, selected: true }]} />);
    await waitFor(() => expect(maps.CustomOverlay).toHaveBeenCalledTimes(2));
    expect(map.setCenter).not.toHaveBeenCalled();

    rerender(<KakaoMap center={center} focusPoint={stop} markers={[center, marker]} />);
    await waitFor(() => expect(map.setCenter).toHaveBeenCalledWith(stop));
    expect(map.setLevel).not.toHaveBeenCalled();
    expect(map.setBounds).toHaveBeenCalledTimes(1);
  });

  it("draws a crowd boundary polygon without changing the marker size", async () => {
    render(
      <KakaoMap
        center={{ lat: 37.57, lng: 126.98 }}
        areas={[{
          id: "crowd-1",
          label: "혼잡도 보통",
          fillColor: MAP_PALETTE.crowdYellow,
          strokeColor: MAP_PALETTE.crowdYellow,
          paths: [[
            { lat: 37.56, lng: 126.97 },
            { lat: 37.58, lng: 126.97 },
            { lat: 37.58, lng: 126.99 },
          ]],
        }]}
      />,
    );
    await waitFor(() => expect(maps.Polygon).toHaveBeenCalledTimes(1));
  });

  it("draws route legs with their own colors and line styles", async () => {
    render(
      <KakaoMap
        center={{ lat: 37.57, lng: 126.98 }}
        styledPolylines={[
          {
            id: "walk-0",
            path: [[37.57, 126.98], [37.571, 126.981]],
            strokeColor: MAP_PALETTE.walk,
            strokeStyle: "shortdash",
            strokeWeight: 5,
          },
          {
            id: "bus-1",
            path: [[37.571, 126.981], [37.58, 126.99]],
            strokeColor: MAP_PALETTE.bus,
            strokeWeight: 7,
          },
        ]}
      />,
    );

    await waitFor(() => expect(maps.Polyline).toHaveBeenCalledTimes(2));
    expect(maps.Polyline).toHaveBeenNthCalledWith(1, expect.objectContaining({
      strokeColor: MAP_PALETTE.walk, strokeStyle: "shortdash", strokeWeight: 5,
    }));
    expect(maps.Polyline).toHaveBeenNthCalledWith(2, expect.objectContaining({
      strokeColor: MAP_PALETTE.bus, strokeStyle: "solid", strokeWeight: 7,
    }));
  });
});
