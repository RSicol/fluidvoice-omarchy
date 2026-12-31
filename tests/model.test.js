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
// -- Design B: the area catalog, its source information and the review basket --
//
// The captain's design choice (card-141e5372): a category sidebar mirroring
// FluidVoice's own areas, with the custom dictionary as the only editable area
// and an honest status everywhere else. These tests pin the catalog the panel
// renders, the source information the first mate confirmed against the
// FluidVoice 1.6.15 source (commit bfd81e2), and the basket's rules.

test("the catalog lists the nine areas the design names, grouped as the captain asked", () => {
  const areas = Model.areaList()
  assert.deepEqual(areas.map((area) => area.id), [
    "dashboard", "history", "stats", "speech", "dictionary", "command", "file", "meet", "general"
  ])
  // Activity: Dashboard, History, Stats. Configure: Speech and AI, Custom
  // Dictionary. Use: Command Mode, File Transcription, Fluid Meet. Plus the
  // general settings the captain asked for.
  assert.deepEqual(Model.areaList().filter((a) => a.group === "activity").map((a) => a.id),
    ["dashboard", "history", "stats"])
  assert.deepEqual(Model.areaList().filter((a) => a.group === "configure").map((a) => a.id),
    ["speech", "dictionary"])
  assert.deepEqual(Model.areaList().filter((a) => a.group === "use").map((a) => a.id),
    ["command", "file", "meet"])
  assert.deepEqual(Model.areaList().filter((a) => a.group === "settings").map((a) => a.id),
    ["general"])
  assert.deepEqual(Model.areaGroups(), ["activity", "configure", "use", "settings"])
  // Only the dictionary has routes in the 1.6.15 Local API; everything else
  // must stay an honest status, never a field.
  assert.deepEqual(areas.filter((area) => area.supported).map((area) => area.id), ["dictionary"])
  assert.equal(Model.areaById("dictionary").supported, true)
  assert.equal(Model.areaById("history").supported, false)
  assert.equal(Model.areaById("nope"), null)
})

test("the source notes quote the pinned source and never invent product values", () => {
  // Speech and AI: the three settings the first mate confirmed.
  const speech = Model.sourceNotesFor("speech")
  assert.equal(speech.length, 3)
  assert.ok(speech.some((n) => n.label === "Faster Long Dictation" && /Parakeet/.test(n.detail)))
  assert.ok(speech.some((n) => n.label === "Screen context" && /isAvailable/.test(n.detail)))
  assert.ok(speech.some((n) => n.label === "Private AI context" && /2048-8192/.test(n.detail)))
  // File Transcription: diarization, speaker count, the shared preview field
  // and the first-use download hint. Speech and File Transcription share the
  // preview store field, so it is named as shared, not duplicated.
  const file = Model.sourceNotesFor("file")
  assert.equal(file.length, 4)
  assert.ok(file.some((n) => n.label === "Speaker diarization"))
  assert.ok(file.some((n) => n.label === "Expected speaker count" && /0 = auto, or 2-8/.test(n.detail)))
  assert.ok(file.some((n) => n.label === "Transcription preview" && /shared store field with Speech and AI/.test(n.detail)))
  // Fluid Meet: the two integration bools stay separate entries (SettingsStore
  // 2031-2050, MeetingAgentIntegrations 67-76), the recording source is stored
  // with the last applied setting and published via Notification
  // (SettingsStore 2121-2169), and the meeting draft needs its checks
  // (MeetingRecordingSettings 182-227).
  const meet = Model.sourceNotesFor("meet")
  assert.equal(meet.length, 5)
  const meetingAccess = meet.find((n) => n.label === "Meeting access")
  const agentSharing = meet.find((n) => n.label === "FluidServe agent sharing")
  assert.ok(meetingAccess && agentSharing, "both bools are listed")
  assert.notEqual(meetingAccess, agentSharing)
  assert.ok(/separate bool/.test(agentSharing.detail) && /not the Local API switch/.test(agentSharing.detail))
  assert.ok(meet.some((n) => n.label === "Meeting recording source" && /Notification/.test(n.detail)))
  assert.ok(meet.some((n) => n.label === "Meeting microphone and language" && /Parakeet-v3/.test(n.detail)))
  // General: the Fluid Server facts (LocalAPIModels 8-22), direct audio
  // recording is constant true and not a setting (SettingsStore 2071-2076),
  // and the visualizer ranges differ between UI and store.
  const general = Model.sourceNotesFor("general")
  assert.equal(general.length, 9)
  assert.ok(general.some((n) => n.label === "Fluid Server (Local API)" && /LocalAPIEnabled and LocalAPIPort/.test(n.detail)))
  assert.ok(general.some((n) => n.label === "Direct audio recording" && /constant true in 1.6.15, not a setting/.test(n.detail)))
  assert.ok(general.some((n) => n.label === "Visualizer Sensitivity" && /UI 0.01-0.8/.test(n.detail) && /store range 0-0.95/.test(n.detail)))
  // Areas without confirmed native settings carry none, and the supported
  // dictionary area is not given source notes of its own.
  for (const id of ["dashboard", "history", "stats", "command", "dictionary", "unknown"]) {
    assert.deepEqual(Model.sourceNotesFor(id), [])
  }
  // Every note names its source file and line range, so a reader can check it.
  for (const id of ["speech", "file", "meet", "general"]) {
    for (const note of Model.sourceNotesFor(id)) {
      assert.ok(note.label.length > 0 && note.detail.length > 0)
      assert.match(note.source, /\.swift:\d+/)
    }
  }
})

test("the area search matches labels and details, case-insensitively", () => {
  const notes = Model.sourceNotesFor("file")
  assert.equal(Model.filterSourceNotes(notes, "").length, 4)
  assert.equal(Model.filterSourceNotes(notes, "diarization").length, 2)
  assert.equal(Model.filterSourceNotes(notes, "SPEAKER COUNT").length, 1)
  assert.equal(Model.filterSourceNotes(notes, "200 MB").length, 0)
  assert.equal(Model.noteMatches(null, "x"), false)
})

test("the review basket collects form drafts, changed edits and saves on their way", () => {
  // An empty form is no draft.
  assert.deepEqual(Model.basketRows({}, null, []), [])
  assert.deepEqual(Model.basketRows(null, null, null), [])
  // A typed word with weight and an alias line becomes one add entry.
  const added = Model.basketRows({ text: "Wort", weight: "1.4", aliases: "a, b" }, null, [])
  assert.equal(added.length, 1)
  assert.equal(added[0].kind, "add")
  assert.equal(added[0].word, "Wort")
  assert.equal(added[0].detail, "1.4 · a, b")
  assert.equal(added[0].state, "draft")
  // An edit form that still holds its stored values is not a draft.
  const stored = { text: "A", weight: 1.333, aliases: ["x"] }
  assert.deepEqual(Model.basketRows(null, { ...stored, draftWord: "A", draftWeight: "1.333", draftAliases: "x" }, []), [])
  // A changed edit is one draft entry pointing at the new word.
  const edited = Model.basketRows(null, { ...stored, draftWord: "B", draftWeight: "2", draftAliases: "y" }, [])
  assert.equal(edited.length, 1)
  assert.equal(edited[0].kind, "edit")
  assert.equal(edited[0].word, "A")
  assert.equal(edited[0].detail, "→ B · 2 · y")
  // The matching pending save turns the same entry into "being applied", not a
  // second row.
  const sending = Model.basketRows(null,
    { ...stored, draftWord: "B", draftWeight: "2", draftAliases: "y" },
    [{ word: "A", draftWord: "B" }])
  assert.equal(sending.length, 1)
  assert.equal(sending[0].state, "sending")
  // A pending save whose form is gone still shows as being applied.
  const orphan = Model.basketRows(null, null, [{ word: "C", draftWord: "D", weight: "3", aliases: "p" }])
  assert.equal(orphan.length, 1)
  assert.equal(orphan[0].word, "C")
  assert.equal(orphan[0].detail, "→ D · 3 · p")
  assert.equal(orphan[0].state, "sending")
  // Aliases arrive as a raw line or as the stored list; both are one list.
  assert.deepEqual(Model.aliasInput("a, b"), ["a", "b"])
  assert.deepEqual(Model.aliasInput(["a", "b"]), ["a", "b"])
  assert.equal(Model.basketDetail("", "  "), "")
})

test("the corrected-word prompt checks coverage through aliases and triggers", () => {
  const words = [
    { text: "Welt", weight: 1.2, aliases: ["Wlet", "Weld"] },
    { text: "Haus", weight: null, aliases: ["Hauss"] }
  ]
  const rules = [{ id: "r1", triggers: ["Maus"], replacement: "Mausi", caseSensitive: false }]
  assert.equal(Model.correctionCovered({ heard: "wlet", corrected: "Welt" }, words, rules), true)
  assert.equal(Model.correctionCovered({ heard: " WELD ", corrected: "Welt" }, words, rules), true)
  assert.equal(Model.correctionCovered({ heard: "hauss", corrected: "Haus" }, words, rules), true)
  assert.equal(Model.correctionCovered({ heard: "Maus", corrected: "Mausi" }, words, rules), true)
  assert.equal(Model.correctionCovered({ heard: "Wlte", corrected: "Welt" }, words, rules), false)
  assert.equal(Model.correctionCovered({ heard: "Wlet", corrected: "Welt" }, [], []), false)
  assert.equal(Model.correctionCovered(null, words, rules), false)
})

test("the correction plan adds a new word or merges an alias into an existing one", () => {
  const fresh = Model.correctionPlan({ heard: "Wlet", corrected: "Welt" }, [{ text: "Haus", weight: 1, aliases: [] }], 256)
  assert.equal(fresh.ok, true)
  assert.equal(fresh.kind, "add")
  assert.equal(fresh.text, "Welt")
  assert.equal(fresh.aliasLine, "Wlet")

  const existing = [{ text: "welt", weight: 1.25, aliases: ["Weld"] }]
  const merged = Model.correctionPlan({ heard: "Wlet", corrected: "Welt" }, existing, 256)
  assert.equal(merged.ok, true)
  assert.equal(merged.kind, "update")
  assert.equal(merged.word, "welt")
  assert.equal(merged.text, "welt")
  assert.equal(merged.newText, "Welt")
  assert.equal(merged.weight, 1.25)
  assert.deepEqual(merged.aliases, ["Weld", "Wlet"])
  assert.equal(merged.aliasLine, "Weld, Wlet")

  const duplicate = Model.correctionPlan({ heard: "wlet", corrected: "Welt" }, [{ text: "Welt", weight: null, aliases: ["Wlet"] }], 256)
  assert.deepEqual(duplicate.aliases, ["Wlet"])

  const full = Model.correctionPlan({ heard: "Wlet", corrected: "Welt" }, [{ text: "A", weight: null, aliases: [] }], 1)
  assert.deepEqual(full, { ok: false, reason: "word.limit" })
  // Updating an existing word does not need a free slot.
  const fullUpdate = Model.correctionPlan({ heard: "Wlet", corrected: "A" }, [{ text: "A", weight: null, aliases: [] }], 1)
  assert.equal(fullUpdate.ok, true)

  const aliasFull = []
  for (let i = 0; i < 32; i++) aliasFull.push("a" + i)
  const noAliasRoom = Model.correctionPlan({ heard: "Wlet", corrected: "Welt" }, [{ text: "Welt", weight: null, aliases: aliasFull }], 256)
  assert.deepEqual(noAliasRoom, { ok: false, reason: "alias.limit" })

  assert.equal(Model.correctionPlan(null, [], 256).reason, "correction.invalid")
  assert.equal(Model.correctionPlan({ heard: "Welt", corrected: "welt" }, [], 256).reason, "correction.invalid")
  assert.equal(Model.correctionPlan({ heard: "Wlet", corrected: "" }, [], 256).reason, "correction.invalid")

  // A corrected phrase is stored as a multi-word word with the heard phrase as alias.
  const phrase = Model.correctionPlan({ heard: "Guten Morgen", corrected: "Hallo Welt" }, [], 256)
  assert.equal(phrase.ok, true)
  assert.equal(phrase.kind, "add")
  assert.equal(phrase.text, "Hallo Welt")
  assert.equal(phrase.aliasLine, "Guten Morgen")
  // The dictionary entry limit is 128 characters, the watcher's candidate limit.
  const longest = Model.correctionPlan({ heard: "a".repeat(128), corrected: "b".repeat(128) }, [], 256)
  assert.equal(longest.ok, true)
  assert.equal(Model.correctionPlan({ heard: "a".repeat(129), corrected: "b".repeat(128) }, [], 256).reason, "word.tooLong")
})
