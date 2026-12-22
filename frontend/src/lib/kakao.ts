export interface KakaoLatLng {
  getLat(): number;
  getLng(): number;
}

export interface KakaoLatLngBounds {
  extend(latlng: KakaoLatLng): void;
  getSouthWest(): KakaoLatLng;
  getNorthEast(): KakaoLatLng;
}

export interface KakaoMapInstance {
  setCenter(latlng: KakaoLatLng): void;
  setLevel(level: number): void;
  setBounds(bounds: KakaoLatLngBounds): void;
  getBounds(): KakaoLatLngBounds;
}

export interface KakaoMarkerInstance {
  setMap(map: KakaoMapInstance | null): void;
}

export interface KakaoCustomOverlayInstance {
  setMap(map: KakaoMapInstance | null): void;
}

export interface KakaoPolylineInstance {
  setMap(map: KakaoMapInstance | null): void;
}

export interface KakaoPolygonInstance {
  setMap(map: KakaoMapInstance | null): void;
}

export interface KakaoMapsNamespace {
  event: {
    addListener(map: KakaoMapInstance, name: "idle", callback: () => void): void;
    removeListener(map: KakaoMapInstance, name: "idle", callback: () => void): void;
  };
  load(callback: () => void): void;
  LatLng: new (lat: number, lng: number) => KakaoLatLng;
  LatLngBounds: new () => KakaoLatLngBounds;
  Map: new (
    container: HTMLElement,
    options: { center: KakaoLatLng; level?: number },
  ) => KakaoMapInstance;
  Marker: new (options: {
    position: KakaoLatLng;
    map?: KakaoMapInstance;
    title?: string;
  }) => KakaoMarkerInstance;
  CustomOverlay: new (options: {
    position: KakaoLatLng;
    map?: KakaoMapInstance;
    content: HTMLElement;
    xAnchor?: number;
    yAnchor?: number;
    zIndex?: number;
  }) => KakaoCustomOverlayInstance;
  Polyline: new (options: {
    path: KakaoLatLng[];
    map?: KakaoMapInstance;
    strokeWeight?: number;
    strokeColor?: string;
    strokeOpacity?: number;
    strokeStyle?: string;
  }) => KakaoPolylineInstance;
  Polygon: new (options: {
    path: KakaoLatLng[] | KakaoLatLng[][];
    map?: KakaoMapInstance;
    strokeWeight?: number;
    strokeColor?: string;
    strokeOpacity?: number;
    strokeStyle?: string;
    fillColor?: string;
    fillOpacity?: number;
  }) => KakaoPolygonInstance;
}

export interface KakaoSDK {
  maps?: KakaoMapsNamespace;
}

declare global {
  interface Window {
    kakao?: KakaoSDK;
  }
}

const KAKAO_SDK_ATTR = "data-kakao-maps-sdk";
const KAKAO_SDK_STATUS_KEY = "noldaga.kakao-sdk-result";

let kakaoMapsPromise: Promise<KakaoMapsNamespace> | null = null;
let lastKakaoSdkCheck: string | null = null;

export function getKakaoSdkCheckSnapshot(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(KAKAO_SDK_STATUS_KEY) ?? lastKakaoSdkCheck;
  } catch {
    return lastKakaoSdkCheck;
  }
}

export function subscribeKakaoSdkCheck(listener: () => void): () => void {
  function onStorage(event: StorageEvent) {
    if (event.key === KAKAO_SDK_STATUS_KEY || event.key === null) listener();
  }
  window.addEventListener("storage", onStorage);
  window.addEventListener(KAKAO_SDK_STATUS_KEY, listener);
  return () => {
    window.removeEventListener("storage", onStorage);
    window.removeEventListener(KAKAO_SDK_STATUS_KEY, listener);
  };
}

function recordKakaoSdkCheck(result: "success" | "failed"): void {
  lastKakaoSdkCheck = `${result}|${new Date().toISOString()}`;
  try {
    window.localStorage.setItem(KAKAO_SDK_STATUS_KEY, lastKakaoSdkCheck);
  } catch {
    // Private browser settings can disable storage. Keep the result in this tab.
  }
  window.dispatchEvent(new Event(KAKAO_SDK_STATUS_KEY));
}

export function getKakaoJsKey(): string {
  return (process.env.NEXT_PUBLIC_KAKAO_JS_KEY ?? "").trim();
}

export function buildKakaoSdkUrl(appKey: string): string {
  return `//dapi.kakao.com/v2/maps/sdk.js?appkey=${encodeURIComponent(appKey)}&autoload=false`;
}

export function loadKakaoMaps(
  explicitKey?: string,
): Promise<KakaoMapsNamespace> {
  const key = (explicitKey ?? getKakaoJsKey()).trim();
  if (!key) {
    return Promise.reject(new Error("KAKAO_KEY_MISSING"));
  }

  if (typeof window === "undefined" || typeof document === "undefined") {
    return Promise.reject(new Error("KAKAO_BROWSER_ONLY"));
  }

  if (kakaoMapsPromise) return kakaoMapsPromise;
  if (window.kakao?.maps?.Map) return Promise.resolve(window.kakao.maps);

  const existingScript = document.querySelector<HTMLScriptElement>(
    `script[${KAKAO_SDK_ATTR}="true"]`,
  );
  const script = existingScript ?? document.createElement("script");

  kakaoMapsPromise = new Promise<KakaoMapsNamespace>((resolve, reject) => {
    let settled = false;
    const timeout = setTimeout(() => fail("KAKAO_SDK_TIMEOUT"), 10_000);

    function cleanup() {
      settled = true;
      clearTimeout(timeout);
      script.onload = null;
      script.onerror = null;
    }

    function fail(code: string) {
      if (settled) return;
      cleanup();
      script.remove();
      delete window.kakao;
      recordKakaoSdkCheck("failed");
      reject(new Error(code));
    }

    function finishLoad() {
      const maps = window.kakao?.maps;
      if (!maps || typeof maps.load !== "function") {
        fail("KAKAO_SDK_INVALID");
        return;
      }

      try {
        maps.load(() => {
          if (settled) return;
          const loaded = window.kakao?.maps;
          if (!loaded?.Map) {
            fail("KAKAO_SDK_INVALID");
            return;
          }
          cleanup();
          recordKakaoSdkCheck("success");
          resolve(loaded);
        });
      } catch {
        fail("KAKAO_SDK_INVALID");
      }
    }

    script.onload = finishLoad;
    script.onerror = () => fail("KAKAO_SDK_LOAD_FAILED");
    if (!existingScript) {
      script.src = buildKakaoSdkUrl(key);
      script.async = true;
      script.setAttribute(KAKAO_SDK_ATTR, "true");
      document.head.appendChild(script);
    } else if (window.kakao?.maps) {
      finishLoad();
    }
  }).catch((error: unknown) => {
    kakaoMapsPromise = null;
    throw error;
  });

  return kakaoMapsPromise;
}

export function resetKakaoLoaderForTest(): void {
  kakaoMapsPromise = null;
  lastKakaoSdkCheck = null;
  if (typeof window !== "undefined") window.localStorage.removeItem(KAKAO_SDK_STATUS_KEY);
}
