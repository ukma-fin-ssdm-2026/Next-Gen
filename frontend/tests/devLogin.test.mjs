import assert from "node:assert/strict";
import test from "node:test";

import { getDevAccounts, loginUrl } from "../src/api.ts";

const originalFetch = globalThis.fetch;
const originalWindow = globalThis.window;

test.afterEach(() => {
  globalThis.fetch = originalFetch;
  globalThis.window = originalWindow;
});

function mockFetch(body) {
  const calls = [];
  globalThis.window = { location: { origin: "https://baraholka-naukma.example" } };
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  return calls;
}

test("login url keeps the plain form when no dev account is requested", () => {
  assert.equal(loginUrl(), "/api/v1/auth/login");
  assert.equal(loginUrl("/favorites"), "/api/v1/auth/login?next=%2Ffavorites");
});

test("login url adds dev_account alongside the return path", () => {
  assert.equal(loginUrl("/favorites", "user"), "/api/v1/auth/login?next=%2Ffavorites&dev_account=user");
  assert.equal(loginUrl(undefined, "admin"), "/api/v1/auth/login?dev_account=admin");
});

test("dev accounts are read from the dedicated public endpoint", async () => {
  const calls = mockFetch({ enabled: true, accounts: [{ id: "admin", label: "Адміністратор", email: "developer@ukma.edu.ua" }] });
  const result = await getDevAccounts();
  assert.equal(calls[0].url.pathname, "/api/v1/auth/dev-accounts");
  assert.equal(result.enabled, true);
  assert.equal(result.accounts[0].id, "admin");
});
