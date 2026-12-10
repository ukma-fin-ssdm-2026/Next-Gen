import assert from "node:assert/strict";
import test from "node:test";

import { getNotificationSettings, startTelegramLink, unlinkTelegram, updateNotificationSettings } from "../src/api.ts";

const originalFetch = globalThis.fetch;
const originalWindow = globalThis.window;

test.afterEach(() => {
  globalThis.fetch = originalFetch;
  globalThis.window = originalWindow;
});

function mockFetch() {
  const calls = [];
  globalThis.window = { location: { origin: "https://baraholka-naukma.example" } };
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  };
  return calls;
}

test("notification settings use the /me endpoints with the right verbs", async () => {
  const calls = mockFetch();
  await getNotificationSettings();
  await updateNotificationSettings({ telegram_contact_hidden: true });
  await unlinkTelegram();
  assert.ok(calls[0].url.endsWith("/api/v1/me/notifications"));
  assert.ok(calls[1].url.endsWith("/api/v1/me/notifications"));
  assert.equal(calls[1].init.method, "PATCH");
  assert.deepEqual(JSON.parse(calls[1].init.body), { telegram_contact_hidden: true });
  assert.ok(calls[2].url.endsWith("/api/v1/me/telegram"));
  assert.equal(calls[2].init.method, "DELETE");
});

test("telegram link is requested with POST and no body", async () => {
  const calls = mockFetch();
  await startTelegramLink();
  assert.ok(calls[0].url.endsWith("/api/v1/me/telegram/link"));
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.body, undefined);
});
