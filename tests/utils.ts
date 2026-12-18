/**
 * Byte string helper (like Python b"..." with \x escapes written as latin1).
 *
 * @param text Latin-1 encoded string representing raw bytes.
 * @returns Buffer containing the raw bytes.
 */
export function b(text: string): Buffer {
  return Buffer.from(text, "latin1");
}
