import assert from "node:assert/strict"
import test from "node:test"
import { changeRange, showWhitespace } from "../src/approval-records.ts"

test("displays whitespace, escaped notation and invisible Unicode without ambiguity", () => {
  assert.equal(showWhitespace("a \t\r\n\u00a0␠↵\\n"), "a␠⇥␍↵\n\\u{A0}\\u{2420}\\u{21B5}\\\\n")
})

test("shows the changed span while preserving both full values", () => {
  assert.deepEqual(changeRange("A 😀\nB", "A 🦊\nB"), [["A ", "😀", "\nB"], ["A ", "🦊", "\nB"]])
  assert.deepEqual(changeRange("one space", "one  space"), [["one space"], ["one ", " ", "space"]])
  assert.deepEqual(changeRange("same", "same"), [["same"], ["same"]])
})

test("separates distant edits and exposes invisible changes", () => {
  const unchanged = " same ".repeat(1200)
  assert.deepEqual(changeRange("X" + unchanged + "Y", "A" + unchanged + "B"),
    [["", "X", unchanged, "Y", ""], ["", "A", unchanged, "B", ""]])
  const [, next] = changeRange("AB", "A\u034F\uFE0FB")
  assert.equal(showWhitespace(next[1]), "\\u{34F}\\u{FE0F}")
  assert.equal(showWhitespace("e\u0301\u2800"), "e\\u{301}\\u{2800}")
  assert.equal(changeRange("a".repeat(16000), "b".repeat(16000)), undefined)
})
