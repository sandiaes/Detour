// The app never asks for the phone's location or to draw over other apps (docs/privacy.md). MapLibre
// and Expo declare those permissions in their own manifests; app.json removes them from the APK
// with Expo's blockedPermissions (no native project is edited).
const app = require("../app.json");

test("location and drawing over other apps are removed from the APK", () => {
  expect(app.expo.android.blockedPermissions).toEqual(
    expect.arrayContaining([
      "android.permission.ACCESS_COARSE_LOCATION",
      "android.permission.ACCESS_FINE_LOCATION",
      "android.permission.SYSTEM_ALERT_WINDOW",
    ]),
  );
});

test("Android's automatic cloud backup is off: documents stay on the phone (ADR 023)", () => {
  expect(app.expo.android.allowBackup).toBe(false);
});

// Check-in reminders (ADR 035 decisions 10 to 12): notifications are the one permission the app
// asks for, through expo-notifications' config plugin; exact alarms are never declared, so a
// reminder may arrive a few minutes late and Android shows no "alarms and reminders" screen.
test("expo-notifications is added through its config plugin", () => {
  expect(app.expo.plugins).toContain("expo-notifications");
});

test("exact alarms are removed from the APK, and notifications are not", () => {
  const blocked = app.expo.android.blockedPermissions;
  expect(blocked).toEqual(
    expect.arrayContaining([
      "android.permission.SCHEDULE_EXACT_ALARM",
      "android.permission.USE_EXACT_ALARM",
    ]),
  );
  expect(blocked).not.toContain("android.permission.POST_NOTIFICATIONS");
});

// The permissions the library itself declares are merged into the APK when it is built. If an
// upgrade adds one, this fails so that docs/security.md section 2.3a and docs/privacy.md are read
// again (and a permission the app should not have goes into blockedPermissions).
test("expo-notifications declares only the permissions the documents name", () => {
  const fs = require("node:fs");
  const path = require("node:path");
  const manifest = fs.readFileSync(
    path.join(
      path.dirname(require.resolve("expo-notifications/package.json")),
      "android/src/main/AndroidManifest.xml",
    ),
    "utf8",
  );
  const declared = [...manifest.matchAll(/<uses-permission[^>]*android:name="([^"]+)"/g)]
    .map((m) => m[1])
    .sort();
  expect(declared).toEqual([
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.RECEIVE_BOOT_COMPLETED",
  ]);
});
