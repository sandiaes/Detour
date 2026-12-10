import type { ReminderSetting } from "../domain/checkins";

// What the user chose for each flight's check-in reminder, kept on this phone only (ADR 035
// decision 8): a table in the app's SQLite database next to the cache and the documents. It is
// never uploaded, shared with the trip's members or put in a trip file. A flight with no row has the
// default (on, 48 h before), so only a choice that differs is stored.

export interface ReminderStore {
  all(): Promise<ReminderSetting[]>;
  get(itemId: string): Promise<ReminderSetting | null>;
  put(setting: ReminderSetting): Promise<void>;
  remove(itemId: string): Promise<void>;
  /** Forget the settings of trips that are gone. */
  removeTripsExcept(keepTripIds: string[]): Promise<void>;
}

export function createMemoryReminderStore(initial: ReminderSetting[] = []): ReminderStore {
  const map = new Map(initial.map((s) => [s.itemId, s]));
  return {
    all: async () => [...map.values()].map((s) => ({ ...s })),
    get: async (itemId) => {
      const s = map.get(itemId);
      return s ? { ...s } : null;
    },
    put: async (setting) => {
      map.set(setting.itemId, { ...setting });
    },
    remove: async (itemId) => {
      map.delete(itemId);
    },
    removeTripsExcept: async (keep) => {
      for (const s of [...map.values()]) if (!keep.includes(s.tripId)) map.delete(s.itemId);
    },
  };
}

/** The slice of expo-sqlite this store uses. */
export interface ReminderDatabase {
  execAsync(sql: string): Promise<void>;
  getFirstAsync<T>(sql: string, ...params: (string | number)[]): Promise<T | null>;
  getAllAsync<T>(sql: string, ...params: (string | number)[]): Promise<T[]>;
  runAsync(sql: string, ...params: (string | number)[]): Promise<unknown>;
}

type Row = { item_id: string; trip_id: string; hours: number };

// Off is stored as 0 hours: the reminder range starts at 1.
const toSetting = (r: Row): ReminderSetting => ({
  itemId: r.item_id,
  tripId: r.trip_id,
  hours: r.hours > 0 ? r.hours : null,
});

export function createSqliteReminderStore(open: () => Promise<ReminderDatabase>): ReminderStore {
  let ready: Promise<ReminderDatabase> | null = null;
  const db = () => {
    ready ??= open().then(async (d) => {
      await d.execAsync(
        "CREATE TABLE IF NOT EXISTS flight_reminder (item_id TEXT PRIMARY KEY NOT NULL, trip_id TEXT NOT NULL, hours INTEGER NOT NULL)",
      );
      return d;
    });
    return ready;
  };
  return {
    async all() {
      const rows = await (
        await db()
      ).getAllAsync<Row>("SELECT item_id, trip_id, hours FROM flight_reminder");
      return rows.map(toSetting);
    },
    async get(itemId) {
      const row = await (
        await db()
      ).getFirstAsync<Row>(
        "SELECT item_id, trip_id, hours FROM flight_reminder WHERE item_id = ?",
        itemId,
      );
      return row ? toSetting(row) : null;
    },
    async put(setting) {
      await (
        await db()
      ).runAsync(
        "INSERT OR REPLACE INTO flight_reminder (item_id, trip_id, hours) VALUES (?, ?, ?)",
        setting.itemId,
        setting.tripId,
        setting.hours ?? 0,
      );
    },
    async remove(itemId) {
      await (await db()).runAsync("DELETE FROM flight_reminder WHERE item_id = ?", itemId);
    },
    async removeTripsExcept(keep) {
      const database = await db();
      const rows = await database.getAllAsync<Row>(
        "SELECT item_id, trip_id, hours FROM flight_reminder",
      );
      for (const r of rows) {
        if (!keep.includes(r.trip_id)) {
          await database.runAsync("DELETE FROM flight_reminder WHERE item_id = ?", r.item_id);
        }
      }
    },
  };
}
