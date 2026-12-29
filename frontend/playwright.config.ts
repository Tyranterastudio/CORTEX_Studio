import { defineConfig } from "@playwright/test";

const port = 8123;
const standInPort = 8124;
const baseURL = `http://localhost:${port}`;

// PLAYWRIGHT_BROWSER can be firefox, or webkit, which is what Safari is built on.
const browser = process.env.PLAYWRIGHT_BROWSER ?? "chromium";
if (browser !== "chromium" && browser !== "firefox" && browser !== "webkit") throw new Error(`No browser called ${browser}`);

/** Runs the production build, served by the real API, against a real Postgres. */
export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { browserName: browser, baseURL, trace: "retain-on-failure", viewport: { width: 1440, height: 900 } },
  webServer: [
    {
      command: "node e2e/stand-ins.mjs",
      url: `http://127.0.0.1:${standInPort}/api/tags`,
      reuseExistingServer: false,
      env: { PORT: String(standInPort) },
    },
    {
      command: `uv run alembic upgrade head && uv run uvicorn tyrantera.app:create_app --factory --loop tyrantera.core.loop:new_event_loop --port ${port}`,
      cwd: "../backend",
      url: `${baseURL}/readyz`,
      reuseExistingServer: false,
      env: {
        TYR_DATABASE_URL:
          process.env.TYR_E2E_DATABASE_URL ??
          "postgresql+psycopg://tyrantera:tyrantera@localhost:15432/tyrantera_e2e",
        TYR_OLLAMA_URL: `http://127.0.0.1:${standInPort}`,
        TYR_ANTHROPIC_URL: `http://127.0.0.1:${standInPort}`,
        TYR_OPENAI_URL: `http://127.0.0.1:${standInPort}/v1`,
        TYR_MODEL_PRIVATE_HOSTS: JSON.stringify([`127.0.0.1:${standInPort}`]),
        TYR_TOOL_PRIVATE_HOSTS: JSON.stringify([`127.0.0.1:${standInPort}`]),
        // Only for this throwaway database.
        TYR_SECRET_KEY: Buffer.alloc(32, "e2e").toString("base64"),
        TYR_LOG_LEVEL: "WARNING",
        TYR_STATIC_DIR: "../frontend/dist",
        TYR_ALLOWED_ORIGINS: JSON.stringify([baseURL]),
      },
    },
  ],
});
