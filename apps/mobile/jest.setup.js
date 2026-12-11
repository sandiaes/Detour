jest.mock("@maplibre/maplibre-react-native", () => require("./src/testing/maplibreMock"));
jest.mock("expo-sqlite", () => ({ openDatabaseAsync: jest.fn() }));
// The native file module is never reached in tests: screens get testing/fakeFiles.ts.
jest.mock("expo-file-system", () => ({ Directory: class {}, File: class {}, Paths: {} }));
jest.mock("expo-sharing", () => ({ isAvailableAsync: jest.fn(), shareAsync: jest.fn() }));
// The native notifications are never reached in tests: screens get testing/fakeNotifier.ts.
jest.mock("expo-notifications", () => ({
  setNotificationHandler: jest.fn(),
  setNotificationChannelAsync: jest.fn(),
  getPermissionsAsync: jest.fn(),
  requestPermissionsAsync: jest.fn(),
  getAllScheduledNotificationsAsync: jest.fn(),
  scheduleNotificationAsync: jest.fn(),
  cancelScheduledNotificationAsync: jest.fn(),
  addNotificationResponseReceivedListener: jest.fn(),
  getLastNotificationResponseAsync: jest.fn(),
  clearLastNotificationResponseAsync: jest.fn(),
  getDevicePushTokenAsync: jest.fn(),
  addPushTokenListener: jest.fn(),
  AndroidImportance: { DEFAULT: 3, HIGH: 4 },
  SchedulableTriggerInputTypes: { DATE: "date" },
}));
