import assert from "node:assert/strict";
import { test } from "node:test";

import { LOCATION_PREFIX, PHONE_PREFIX, packContact, unpackContact } from "../src/contactFormat.ts";

test("pack і unpack взаємно обернені", () => {
  const parts = { main: "user@ukma.edu.ua", phone: "+380501234567", location: "Київ" };
  assert.deepEqual(unpackContact(packContact(parts)), parts);
});

test("порожні частини не потрапляють у контакт, старий формат читається як є", () => {
  assert.equal(packContact({ main: "@seller", phone: "", location: "" }), "@seller");
  assert.deepEqual(unpackContact("@seller"), { main: "@seller", phone: "", location: "" });
});

test("префікси зафіксовані (дзеркало бекенду)", () => {
  assert.equal(PHONE_PREFIX, "Тел.: ");
  assert.equal(LOCATION_PREFIX, "Локація: ");
});
