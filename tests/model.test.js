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

// Reading the shipped SVG is the point of one test, so the document is parsed
// into elements, attributes and path commands rather than searched for text.
function parseSvgElements(source) {
  const elements = []
  const tag = /<\s*([A-Za-z][\w:.-]*)((?:[^>"']|"[^"]*"|'[^']*')*?)\/?>/g
  let match
  while ((match = tag.exec(source)) !== null) {
    const attributes = {}
    const attribute = /([\w:.-]+)\s*=\s*("[^"]*"|'[^']*')/g
    let found
    while ((found = attribute.exec(match[2])) !== null) {
      attributes[found[1]] = found[2].slice(1, -1)
    }
    elements.push({ name: match[1], attributes: attributes })
  }
  return elements
}

// M/L/H/V/Z in absolute or relative form, normalized to subpaths of absolute
// points, which is every command the glyph needs.
function pathGeometry(data) {
  const tokens = String(data).match(/[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)/g) || []
  const subpaths = []
  let subpath = null
  let command = ""
  let x = 0
  let y = 0
  let index = 0

  const round = (value) => (Object.is(Math.round(value * 1000) / 1000, -0) ? 0 : Math.round(value * 1000) / 1000)
  const number = () => {
    const token = tokens[index++]
    const value = Number(token)
    if (token === undefined || !isFinite(value)) {
      throw new Error("unexpected " + JSON.stringify(token) + " in path " + JSON.stringify(data))
    }
    return round(value)
  }
  const lineTo = (nx, ny) => {
    if (subpath === null) throw new Error("path starts with a line: " + JSON.stringify(data))
    subpath.points.push([round(nx), round(ny)])
    x = nx
    y = ny
  }

  while (index < tokens.length) {
    if (/^[A-Za-z]$/.test(tokens[index])) {
      command = tokens[index++]
      if (/^[Zz]$/.test(command)) {
        if (subpath === null) throw new Error("empty path " + JSON.stringify(data))
        subpath.closed = true
        x = subpath.points[0][0]
        y = subpath.points[0][1]
        continue
      }
    }
    const relative = command === command.toLowerCase()
    const letter = command.toUpperCase()
    if (letter === "M") {
      const nx = number() + (relative ? x : 0)
      const ny = number() + (relative ? y : 0)
      subpath = { points: [[round(nx), round(ny)]], closed: false }
      subpaths.push(subpath)
      x = subpath.points[0][0]
      y = subpath.points[0][1]
      command = relative ? "l" : "L"
    } else if (letter === "L") {
      const nx = number()
      const ny = number()
      lineTo(nx + (relative ? x : 0), ny + (relative ? y : 0))
    } else if (letter === "H") {
      const nx = number()
      lineTo(nx + (relative ? x : 0), y)
    } else if (letter === "V") {
      const ny = number()
      lineTo(x, ny + (relative ? y : 0))
    } else {
      throw new Error("unsupported command " + JSON.stringify(command) + " in path " + JSON.stringify(data))
    }
  }
  return subpaths
}

function boundingBox(subpaths) {
  const xs = []
  const ys = []
  for (const subpath of subpaths) {
    for (const point of subpath.points) {
      xs.push(point[0])
      ys.push(point[1])
    }
  }
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]
}

test("parseReply reads the last JSON line and nothing else", () => {
  assert.deepEqual(Model.parseReply('{"ok":true,"count":2}\n'), { ok: true, count: 2 })
  assert.deepEqual(Model.parseReply('\n\n{"ok":false,"kind":"limit"}\n\n'), { ok: false, kind: "limit" })
  assert.deepEqual(Model.parseReply(""), { ok: false, kind: "parse", error: "no output", parsed: false })
  assert.equal(Model.parseReply("not json").kind, "parse")
  assert.equal(Model.parseReply("not json").parsed, false)
  // A JSON array is not the object the helper promises.
  assert.equal(Model.parseReply("[1,2]").kind, "parse")
  assert.equal(Model.parseReply("[1,2]").parsed, false)
  // A reply the helper really printed is not marked as unparsed, whatever it says.
  assert.equal(Model.parseReply('{"ok":false,"kind":"parse","error":"FluidVoice did not answer with an object"}').parsed, undefined)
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
  // The edit form starts from the stored value, not from the rounded label.
  assert.equal(Model.weightDraft(1.333), "1.333")
  assert.equal(Model.weightDraft(1), "1")
  assert.equal(Model.weightDraft(1.5), "1.5")
  assert.equal(Model.weightDraft(0.1 + 0.2), "0.3")
  assert.equal(Model.weightDraft(null), "")
  assert.equal(Model.parseWeight(Model.weightDraft(1.333)).value, 1.333)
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
  const elements = parseSvgElements(svg)
  const root = elements[0]
  assert.equal(root.name, "svg")
  assert.equal(root.attributes.viewBox, "0 0 24 24")

  const allowed = new Set(["svg", "title", "desc", "g", "path"])
  for (const element of elements) {
    assert.ok(allowed.has(element.name), "unexpected element: " + element.name)
    for (const [name, value] of Object.entries(element.attributes)) {
      assert.ok(!["href", "src", "xlink:href"].includes(name.toLowerCase()),
        "the SVG must not reference artwork from outside itself: " + name)
      assert.ok(!/url\s*\(/i.test(value), "the SVG must not reference artwork from outside itself: " + value)
    }
  }

  const paths = elements.filter((element) => element.name === "path")
  assert.equal(paths.length, 2)
  const badge = pathGeometry(Model.glyphBadgePath())
  const letter = pathGeometry(Model.glyphPath())
  // Parsed into path commands, so the same shape spelled differently passes and
  // a different shape fails.
  assert.deepEqual(pathGeometry(paths[0].attributes.d), badge)
  assert.deepEqual(pathGeometry(paths[1].attributes.d), letter)
  // The badge only reads as a frame because of the even-odd cut-out.
  assert.equal(paths[0].attributes["fill-rule"], "evenodd")
  // Independent geometry: a 24-unit badge inset by 2, a cut-out inset by 5, and
  // an F that stays inside it instead of spilling over the frame.
  assert.deepEqual(boundingBox(badge), [2, 2, 22, 22])
  assert.equal(badge.length, 2)
  assert.deepEqual(boundingBox([badge[1]]), [5, 5, 19, 19])
  assert.deepEqual(boundingBox(letter), [9, 7, 18, 18])
})