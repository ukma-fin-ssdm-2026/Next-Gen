import assert from "node:assert/strict";
import { test } from "node:test";

import { phoneError } from "../src/phone.ts";

test("правдоподібні номери проходять", () => {
  for (const value of ["+380501234567", "+38 (050) 123-45-67", "0501234567", "050 123 45 67", "+48 600 123 456", "+380777777777", "+1 (415) 555-2671", "4155552671", ""]) {
    assert.equal(phoneError(value), null, value);
  }
});

test("нулі, зайві цифри й літери відхиляються", () => {
  for (const value of ["+3800000000000", "+380000000000", "0000000000", "+380501234", "123456", "+1234567890123456", "телефон", "+380 50 123 45 6a"]) {
    assert.ok(phoneError(value), value);
  }
});
