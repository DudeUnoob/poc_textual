import { defineConfig } from "@playwright/test";
const baseURL = process.env.UI_TEST_URL;
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  use: { baseURL, channel: process.env.PW_CHANNEL || "chrome", screenshot: "only-on-failure" },
});
