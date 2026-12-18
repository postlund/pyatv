/** Unit tests for pyatv.auth.hap_tlv8. */

import { expect, test } from "bun:test";
import { readTlv, writeTlv } from "../../src/auth/hap_tlv8.ts";
import { b } from "../utils.ts";

const SINGLE_KEY_IN = new Map([[10, b("123")]]);
const SINGLE_KEY_OUT = b("\x0a\x03\x31\x32\x33");

const DOUBLE_KEY_IN = new Map([
  [1, b("111")],
  [4, b("222")],
]);
const DOUBLE_KEY_OUT = b("\x01\x03\x31\x31\x31\x04\x03\x32\x32\x32");

const LARGE_KEY_IN = new Map([[2, b("\x31".repeat(256))]]);
const LARGE_KEY_OUT = b("\x02\xff" + "\x31".repeat(255) + "\x02\x01\x31");

test("write single key", () => expect(writeTlv(SINGLE_KEY_IN)).toEqual(SINGLE_KEY_OUT));
test("write two keys", () => expect(writeTlv(DOUBLE_KEY_IN)).toEqual(DOUBLE_KEY_OUT));
test("write key larger than 255 bytes", () => expect(writeTlv(LARGE_KEY_IN)).toEqual(LARGE_KEY_OUT));
test("read single key", () => expect(readTlv(SINGLE_KEY_OUT)).toEqual(SINGLE_KEY_IN));
test("read two keys", () => expect(readTlv(DOUBLE_KEY_OUT)).toEqual(DOUBLE_KEY_IN));
test("read key larger than 255 bytes", () => expect(readTlv(LARGE_KEY_OUT)).toEqual(LARGE_KEY_IN));
