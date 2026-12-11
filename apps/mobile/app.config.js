// Extends app.json. Every build gets the release-signing plugin, which signs with the project's
// own key only when the build provides one (docs/android-release.md). Only the end-to-end build
// (DETOUR_E2E=1, .github/workflows/e2e-android.yml) also allows plain HTTP to the backend on the
// CI runner.
//
// Flight alerts (ADR 037): when the build provides the Firebase file (DETOUR_GOOGLE_SERVICES_FILE,
// the path the "Android APK" workflow writes the secret to), the app is built with it and can get a
// push token. Without it the app builds and runs as before; the "Flight alerts on this phone"
// switch then says that alerts are not set up in this build. The file is never committed.
const fs = require("fs");

const googleServicesFile = process.env.DETOUR_GOOGLE_SERVICES_FILE;
const hasGoogleServices = Boolean(googleServicesFile) && fs.existsSync(googleServicesFile);

module.exports = ({ config }) => ({
  ...config,
  android: {
    ...config.android,
    ...(hasGoogleServices ? { googleServicesFile } : {}),
  },
  plugins: [
    ...(config.plugins ?? []),
    "./plugins/withReleaseSigning",
    ...(process.env.DETOUR_E2E === "1" ? ["./plugins/withCleartextTraffic"] : []),
  ],
});
