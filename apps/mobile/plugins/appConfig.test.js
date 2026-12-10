// The Firebase file for flight alerts (ADR 037) is part of a build only when the build provides it:
// the repository is public, so the file is never committed, and a build without it must still work.
const fs = require("fs");
const os = require("os");
const path = require("path");

const base = { name: "Detour", android: { package: "org.example.detour", allowBackup: false } };

function configWith(env) {
  const saved = process.env.DETOUR_GOOGLE_SERVICES_FILE;
  if (env === undefined) delete process.env.DETOUR_GOOGLE_SERVICES_FILE;
  else process.env.DETOUR_GOOGLE_SERVICES_FILE = env;
  try {
    let result;
    jest.isolateModules(() => {
      result = require("../app.config.js")({ config: base });
    });
    return result;
  } finally {
    if (saved === undefined) delete process.env.DETOUR_GOOGLE_SERVICES_FILE;
    else process.env.DETOUR_GOOGLE_SERVICES_FILE = saved;
  }
}

test("without the Firebase file the build is as it was", () => {
  const cfg = configWith(undefined);
  expect(cfg.android.googleServicesFile).toBeUndefined();
  expect(cfg.android.package).toBe("org.example.detour");
  expect(cfg.android.allowBackup).toBe(false);
});

test("a path to a file that is not there is ignored", () => {
  expect(
    configWith("/nonexistent/google-services.json").android.googleServicesFile,
  ).toBeUndefined();
});

test("a Firebase file the build provides is used and the rest of the Android settings stay", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "detour-gs-"));
  const file = path.join(dir, "google-services.json");
  fs.writeFileSync(file, "{}");
  try {
    const cfg = configWith(file);
    expect(cfg.android.googleServicesFile).toBe(file);
    expect(cfg.android.package).toBe("org.example.detour");
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("no Firebase file is kept in the repository", () => {
  const root = path.join(__dirname, "..", "..", "..");
  expect(fs.existsSync(path.join(root, "apps/mobile/google-services.json"))).toBe(false);
  expect(fs.readFileSync(path.join(root, ".gitignore"), "utf8")).toMatch(/google-services\.json/);
});
