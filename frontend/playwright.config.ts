import { defineConfig } from "@playwright/test";
const run = Date.now();
export default defineConfig({
  testDir: "./tests",
  timeout: 90000,
  expect: { timeout: 40000 },
  use: { baseURL: "http://127.0.0.1:8349" },
  webServer: {
    command: "uv run --frozen uvicorn backend.app.main:app --port 8349",
    cwd: "..",
    url: "http://127.0.0.1:8349/api/health",
    timeout: 120000,
    env: {
      DATABASE_URL: `sqlite:///browser-${run}.db`,
      CHECKPOINT_PATH: `browser-state-${run}.db`,
      MODE: "demo",
      SANDBOX: process.env.TEST_RUNTIME || "preview",
      S3_BUCKET: "",
      OPA_URL: "",
      MODEL_PROVIDER: "rules",
      BGE_URL: "",
      OPENSEARCH_URL: "",
      BROKER_URL: "",
    },
  },
});
