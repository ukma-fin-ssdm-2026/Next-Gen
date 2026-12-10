import assert from "node:assert/strict";
import test from "node:test";

import { getNotificationSettings, linkTelegram, unlinkTelegram, updateNotificationSettings } from "../src/api.ts";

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

test("telegram login data is sent unchanged so the server can verify the signature", async () => {
  const calls = mockFetch();
  const data = { id: 777, first_name: "Студент", username: "student", auth_date: 1765360800, hash: "abc123" };
  await linkTelegram(data);
  assert.ok(calls[0].url.endsWith("/api/v1/me/telegram"));
  assert.equal(calls[0].init.method, "PUT");
  assert.deepEqual(JSON.parse(calls[0].init.body), data);
});
