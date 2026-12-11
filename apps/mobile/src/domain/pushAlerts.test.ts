import {
  ALERT_KIND,
  SERVER_OFF_TEXT,
  UNSUPPORTED_TEXT,
  alertsDetail,
  classifyTokenError,
  readAlertData,
} from "./pushAlerts";

test("a missing Play services is told apart from a bad connection", () => {
  expect(classifyTokenError(new Error("MISSING_INSTANCEID_SERVICE"))).toBe("no_play_services");
  expect(
    classifyTokenError({ code: "ERR_NOTIFICATIONS_FCM", message: "Google Play services" }),
  ).toBe("no_play_services");
  // These are also what a lost connection looks like: trying again may work.
  expect(classifyTokenError(new Error("SERVICE_NOT_AVAILABLE"))).toBe("failed");
  expect(classifyTokenError(new Error("TIMEOUT"))).toBe("failed");
  expect(classifyTokenError(undefined)).toBe("failed");
});

test("a build made without the Firebase file is told apart", () => {
  expect(classifyTokenError(new Error("Default FirebaseApp is not initialized"))).toBe(
    "not_in_build",
  );
  expect(classifyTokenError(new Error("Make sure google-services.json is there"))).toBe(
    "not_in_build",
  );
});

test("the line under the switch says what is true in each state", () => {
  expect(alertsDetail({ phase: "server_off" })).toBe(SERVER_OFF_TEXT);
  expect(alertsDetail({ phase: "unsupported" })).toBe(UNSUPPORTED_TEXT);
  expect(alertsDetail({ phase: "on" })).toMatch(/Gate changes, delays/);
  expect(alertsDetail({ phase: "off" })).toMatch(/^Off\./);
  expect(alertsDetail({ phase: "unknown" })).toMatch(/Could not check/);
});

test("a tap on an alert is read from the data the server sent", () => {
  const data = {
    kind: ALERT_KIND,
    trip_id: "t1",
    day: "2",
    item_id: "fl1",
    code: "FLIGHT_DELAYED",
  };
  expect(readAlertData(data)).toEqual({ tripId: "t1", day: 2, itemId: "fl1" });
  expect(readAlertData({ ...data, item_id: undefined })).toEqual({
    tripId: "t1",
    day: 2,
    itemId: "",
  });
});

test("data that is not a flight alert is ignored", () => {
  expect(readAlertData(null)).toBeNull();
  expect(readAlertData({ kind: "checkin", trip_id: "t1", day: "1" })).toBeNull();
  expect(readAlertData({ kind: ALERT_KIND, trip_id: "", day: "1" })).toBeNull();
  expect(readAlertData({ kind: ALERT_KIND, trip_id: "t1", day: "0" })).toBeNull();
  expect(readAlertData({ kind: ALERT_KIND, trip_id: "t1", day: "x" })).toBeNull();
});
