/**
 * 찍은 네컷 사진을 이 기기의 브라우저(IndexedDB)에만 둔다. 하루 동안 나눠 찍어도 화면을 닫으면 사라지지 않게 하기 위해서다.
 * 서버로는 보내지 않고, 찍은 지 하루가 지난 사진은 화면을 열 때 지운다.
 */
export interface StoredCut {
  slot: number;
  blob: Blob;
  takenAt: number;
}

interface Row extends StoredCut {
  key: string;
  festivalId: string;
}

const DB_NAME = "noldaga-four-cuts";
const STORE = "cuts";
export const KEEP_MS = 24 * 60 * 60 * 1000;

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: "key" });
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

/** 저장이 끝까지 완료된 뒤에 돌아온다. */
async function withStore(run: (store: IDBObjectStore) => void): Promise<void> {
  const db = await openDb();
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
      run(tx.objectStore(STORE));
    });
  } finally {
    db.close();
  }
}

export async function loadCuts(festivalId: string, nowMs: number): Promise<StoredCut[]> {
  let rows: Row[] = [];
  await withStore((store) => {
    const request = store.getAll();
    request.onsuccess = () => {
      rows = request.result as Row[];
      rows.filter((row) => nowMs - row.takenAt >= KEEP_MS).forEach((row) => store.delete(row.key));
    };
  });
  return rows.filter((row) => row.festivalId === festivalId && nowMs - row.takenAt < KEEP_MS);
}

export function saveCut(festivalId: string, cut: StoredCut): Promise<void> {
  return withStore((store) => store.put({ ...cut, festivalId, key: `${festivalId}:${cut.slot}` } satisfies Row));
}

export function clearCuts(festivalId: string): Promise<void> {
  return withStore((store) => [0, 1, 2, 3].forEach((slot) => store.delete(`${festivalId}:${slot}`)));
}
