import {
  type ReminderDatabase,
  createMemoryReminderStore,
  createSqliteReminderStore,
} from "./store";

// The reminder settings kept on the phone (ADR 035 decision 8), against a memory store and against a
// small stand-in for the SQLite file.

function fakeDatabase(): ReminderDatabase & { rows: Map<string, [string, number]> } {
  const rows = new Map<string, [string, number]>();
  const row = (id: string) => {
    const r = rows.get(id);
    return r ? { item_id: id, trip_id: r[0], hours: r[1] } : null;
  };
  return {
    rows,
    execAsync: async () => undefined,
    getFirstAsync: async <T>(_sql: string, ...p: (string | number)[]) =>
      row(String(p[0])) as unknown as T | null,
    getAllAsync: async <T>() => [...rows.keys()].map((id) => row(id)) as unknown as T[],
    runAsync: async (sql: string, ...p: (string | number)[]) => {
      if (sql.startsWith("INSERT")) rows.set(String(p[0]), [String(p[1]), Number(p[2])]);
      else if (sql.startsWith("DELETE")) rows.delete(String(p[0]));
    },
  };
}

describe.each([
  ["memory", () => createMemoryReminderStore()],
  ["sqlite", () => createSqliteReminderStore(async () => fakeDatabase())],
])("the %s store", (_name, make) => {
  test("keeps a choice, off included, and forgets one", async () => {
    const store = make();
    await store.put({ itemId: "a", tripId: "t1", hours: 24 });
    await store.put({ itemId: "b", tripId: "t1", hours: null });
    expect(await store.get("a")).toEqual({ itemId: "a", tripId: "t1", hours: 24 });
    expect(await store.get("b")).toEqual({ itemId: "b", tripId: "t1", hours: null });
    expect(await store.get("c")).toBeNull();
    await store.put({ itemId: "a", tripId: "t1", hours: 6 });
    expect((await store.all()).map((s) => [s.itemId, s.hours])).toEqual([
      ["a", 6],
      ["b", null],
    ]);
    await store.remove("a");
    expect(await store.get("a")).toBeNull();
  });

  test("forgets the settings of trips that are gone", async () => {
    const store = make();
    await store.put({ itemId: "a", tripId: "t1", hours: 24 });
    await store.put({ itemId: "b", tripId: "t2", hours: 24 });
    await store.removeTripsExcept(["t2"]);
    expect((await store.all()).map((s) => s.itemId)).toEqual(["b"]);
  });
});
