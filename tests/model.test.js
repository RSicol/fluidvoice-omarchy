const test = require("node:test")
const assert = require("node:assert/strict")
const fs = require("node:fs")
const path = require("node:path")
const vm = require("node:vm")

// Model.js runs inside Quickshell, so its QML directives are not JavaScript.
// They become blank lines here and the rest is loaded as a CommonJS module,
// which is exactly what the file's own `typeof module` guard expects.
function loadModel() {
  const file = path.join(__dirname, "..", "Model.js")
  const source = fs.readFileSync(file, "utf8").replace(/^\.(pragma|import)\b.*$/gm, "")
  const moduleObject = { exports: {} }
  vm.compileFunction(source, ["module"], { filename: file })(moduleObject)
  return moduleObject.exports
}

const Model = loadModel()

test("parseReply reads the last JSON line and nothing else", () => {
  assert.deepEqual(Model.parseReply('{"ok":true,"count":2}\n'), { ok: true, count: 2 })
  assert.deepEqual(Model.parseReply('\n\n{"ok":false,"kind":"limit"}\n\n'), { ok: false, kind: "limit" })
  assert.deepEqual(Model.parseReply(""), { ok: false, kind: "parse", error: "no output" })
  assert.equal(Model.parseReply("not json").kind, "parse")
  // A JSON array is not the object the helper promises.
  assert.equal(Model.parseReply("[1,2]").kind, "parse")
})

test("error keys cover every kind the helper can print", () => {
  for (const kind of ["connection", "timeout", "http", "parse", "deny", "limit", "notfound", "usage", "readback"]) {
    assert.match(Model.errorKey(kind), /^error\.[a-z]+$/)
  }
  assert.equal(Model.errorKey("nonsense"), "error.unknown")
})

test("wordList keeps text, weight and aliases and drops junk", () => {
  const items = Model.wordList({
    items: [
      { text: "Ansible", weight: 1.5, aliases: ["ansibel", " ansible "] },
      { text: "", weight: 1 },
      null,
      { text: "OhneGewicht" }
    ]
  })
  assert.deepEqual(items, [
    { text: "Ansible", weight: 1.5, aliases: ["ansibel", "ansible"] },
    { text: "OhneGewicht", weight: null, aliases: [] }
  ])
  assert.deepEqual(Model.wordList(undefined), [])
  assert.deepEqual(Model.wordList({ items: "nope" }), [])
})

test("search matches the word and its aliases, case-insensitively", () => {
  const items = Model.wordList({ items: [{ text: "Kubergruen", aliases: ["kubergrün"] }] })
  assert.equal(Model.filterWords(items, "kube").length, 1)
  assert.equal(Model.filterWords(items, "GRÜN").length, 1)
  assert.equal(Model.filterWords(items, "  ").length, 1)
  assert.equal(Model.filterWords(items, "zahnrad").length, 0)
})

test("arrays that came through a QML var property are still read", () => {
  // QML hands a nested list back as list<QVariant>: .length and [i] work,
  // Array.isArray does not. Every alias would vanish otherwise.
  const listLike = { length: 2, 0: "ansibel", 1: "ansible" }
  assert.deepEqual(Model.aliasList(listLike), ["ansibel", "ansible"])
  assert.deepEqual(Model.wordList({ items: { length: 1, 0: { text: "Wort", aliases: listLike } } }),
    [{ text: "Wort", weight: null, aliases: ["ansibel", "ansible"] }])
  assert.deepEqual(Model.filterWords({ length: 1, 0: { text: "Wort", aliases: listLike } }, "ansib").length, 1)
  assert.deepEqual(Model.aliasList(undefined), [])
})

test("alias parsing and formatting round-trip", () => {
  assert.deepEqual(Model.splitAliases(" a , b ,, a "), ["a", "b", "a"])
  assert.equal(Model.aliasText(["a", "b"]), "a, b")
  assert.deepEqual(Model.splitAliases(""), [])
  assert.equal(Model.aliasText(undefined), "")
})

test("weights are validated the same way the helper does it", () => {
  assert.deepEqual(Model.parseWeight("1.5"), { ok: true, value: 1.5 })
  assert.deepEqual(Model.parseWeight("1,5"), { ok: true, value: 1.5 })
  assert.deepEqual(Model.parseWeight(""), { ok: true, value: null })
  assert.equal(Model.parseWeight("0").reason, "weight.tooSmall")
  assert.equal(Model.parseWeight("101").reason, "weight.tooLarge")
  assert.equal(Model.parseWeight("viel").reason, "weight.invalid")
  assert.equal(Model.parseWeight("1e3").reason, "weight.invalid")
  assert.equal(Model.weightText(1.333), "1.33")
  assert.equal(Model.weightText(null), "")
})

test("validateWord rejects empty, long and duplicate words", () => {
  const items = [{ text: "Ansible", weight: 1, aliases: [] }]
  assert.equal(Model.validateWord("  ", items).reason, "word.empty")
  assert.equal(Model.validateWord("x".repeat(129), items).reason, "word.tooLong")
  assert.equal(Model.validateWord("ansible", items).reason, "word.duplicate")
  // Editing a word does not collide with itself.
  assert.deepEqual(Model.validateWord("Ansible", items, "Ansible"), { ok: true, value: "Ansible" })
  assert.deepEqual(Model.validateWord("  Zahnrad  pumpe ", items), { ok: true, value: "Zahnrad pumpe" })
})

test("the 256-word limit blocks adding but not editing", () => {
  const full = []
  for (let index = 0; index < 256; index++) full.push({ text: "W" + index, aliases: [] })
  assert.equal(Model.limitReached(full.length, 256), true)
  assert.equal(Model.canSubmitWord("Neu", full, "", full.length, 256).reason, "word.limit")
  assert.deepEqual(Model.canSubmitWord("W1", full, "W1", full.length, 256), { ok: true, value: "W1" })
  assert.equal(Model.counterText(24, 256), "24/256")
})

test("replacements are filtered by trigger and replacement", () => {
  const rules = [
    { triggers: ["kubegruen"], replacement: "Kubergruen", caseSensitive: false },
    { triggers: ["an sible"], replacement: "Ansible", caseSensitive: true }
  ]
  assert.equal(Model.filterRules(rules, "kubergr").length, 1)
  assert.equal(Model.filterRules(rules, "ansible").length, 1)
  assert.equal(Model.filterRules(rules, "zahnrad").length, 0)
  assert.equal(Model.ruleTriggers(rules[0]), "kubegruen")
})

test("plain() neutralizes markup before it reaches a shared text sink", () => {
  assert.equal(Model.plain('<img src="https://example.invalid/x">Wort'), 'img src="https://example.invalid/x"Wort')
  assert.ok(!Model.plain("<b>Wort</b>").includes("<"))
  assert.equal(Model.plain("Ansible\nZahnrad"), "Ansible Zahnrad")
  assert.equal(Model.plain(undefined), "")
  assert.equal(Model.plain("  FluidVoice  "), "FluidVoice")
})

test("the glyph is our own square badge and letter, drawn from the same paths as icons/fluidvoice.svg", () => {
  const svg = fs.readFileSync(path.join(__dirname, "..", "icons", "fluidvoice.svg"), "utf8")
  assert.ok(svg.includes(Model.glyphBadgePath()), "badge path missing from the SVG")
  assert.ok(svg.includes(Model.glyphPath()), "letter path missing from the SVG")
  assert.ok(!/Assets\.car|MenuBarIcon|AppIcon/.test(svg), "the SVG must not reference FluidVoice's app artwork")
})

test("sameWords compares the list the panel shows with the read-back", () => {
  assert.equal(Model.sameWords([{ text: "a" }], [{ text: "a" }]), true)
  assert.equal(Model.sameWords([{ text: "a" }], [{ text: "b" }]), false)
  assert.equal(Model.sameWords(null, []), true)
})