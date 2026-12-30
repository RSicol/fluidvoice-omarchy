.pragma library

// Pure helpers for the FluidVoice panel: reply parsing, filtering, and the
// validation both the fields and the helper agree on. Nothing here touches the
// network or the shell, so every function is testable in Node (tests/model.test.js).

var WORD_LIMIT = 256
var MAX_TEXT_LENGTH = 128
var MAX_ALIASES = 32
var MAX_WEIGHT = 100

// One JSON line on stdout is the whole contract with bin/fvctl.py.
function lastJsonLine(raw) {
  var lines = String(raw === undefined || raw === null ? "" : raw).split("\n")
  for (var i = lines.length - 1; i >= 0; i--) {
    var line = lines[i].trim()
    if (line !== "") return line
  }
  return ""
}

function parseReply(raw) {
  var line = lastJsonLine(raw)
  if (line === "") return { ok: false, kind: "parse", error: "no output", parsed: false }
  var parsed
  try {
    parsed = JSON.parse(line)
  } catch (e) {
    return { ok: false, kind: "parse", error: String(e), parsed: false }
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, kind: "parse", error: "not an object", parsed: false }
  }
  return parsed
}

function wordList(payload) {
  var items = toArray(payload && payload.items)
  if (items.length === 0) return []
  var result = []
  for (var i = 0; i < items.length; i++) {
    var entry = items[i]
    if (!entry || typeof entry !== "object") continue
    var text = String(entry.text === undefined || entry.text === null ? "" : entry.text)
    if (text === "") continue
    result.push({
      text: text,
      weight: entry.weight === undefined || entry.weight === null ? null : Number(entry.weight),
      aliases: aliasList(entry.aliases)
    })
  }
  return result
}

// An array that travelled through a QML `property var` comes back as a
// list<QVariant>, which answers to .length and [i] but is not an Array - so
// Array.isArray alone would silently empty every alias list. Both shapes are
// read the same way here.
function toArray(value) {
  if (value === undefined || value === null) return []
  if (Array.isArray(value)) return value
  if (typeof value === "object" && typeof value.length === "number") {
    var copy = []
    for (var i = 0; i < value.length; i++) copy.push(value[i])
    return copy
  }
  return []
}

function aliasList(value) {
  var source = toArray(value)
  var result = []
  for (var i = 0; i < source.length; i++) {
    var alias = String(source[i] === undefined || source[i] === null ? "" : source[i]).trim()
    if (alias !== "") result.push(alias)
  }
  return result
}

function aliasText(aliases) {
  return aliasList(aliases).join(", ")
}

// Aliases are typed as one comma-separated line; the app lower-cases,
// deduplicates and sorts whatever arrives, and the panel shows that read-back.
function splitAliases(text) {
  var parts = String(text === undefined || text === null ? "" : text).split(",")
  return aliasList(parts)
}

function wordMatches(entry, query) {
  var needle = String(query === undefined || query === null ? "" : query).trim().toLowerCase()
  if (needle === "") return true
  if (!entry) return false
  if (String(entry.text || "").toLowerCase().indexOf(needle) >= 0) return true
  var aliases = aliasList(entry.aliases)
  for (var i = 0; i < aliases.length; i++) {
    if (aliases[i].toLowerCase().indexOf(needle) >= 0) return true
  }
  return false
}

function filterWords(items, query) {
  var result = []
  var source = toArray(items)
  for (var i = 0; i < source.length; i++) {
    if (wordMatches(source[i], query)) result.push(source[i])
  }
  return result
}

function parseWeight(text) {
  var raw = String(text === undefined || text === null ? "" : text).trim()
  if (raw === "") return { ok: true, value: null }
  var normalized = raw.replace(",", ".")
  if (!/^[0-9]+([.][0-9]+)?$/.test(normalized)) return { ok: false, reason: "weight.invalid" }
  var value = Number(normalized)
  if (!isFinite(value)) return { ok: false, reason: "weight.invalid" }
  if (value <= 0) return { ok: false, reason: "weight.tooSmall" }
  if (value > MAX_WEIGHT) return { ok: false, reason: "weight.tooLarge" }
  return { ok: true, value: value }
}

function weightText(value) {
  if (value === null || value === undefined) return ""
  var number = Number(value)
  if (!isFinite(number)) return ""
  return String(Math.round(number * 100) / 100)
}

// The value the edit form starts with: the stored weight itself, so saving a
// change to another field cannot round 1.333 down to 1.33. Float noise is
// dropped by keeping twelve significant digits.
function weightDraft(value) {
  if (value === null || value === undefined) return ""
  var number = Number(value)
  if (!isFinite(number)) return ""
  return String(Number(number.toPrecision(12)))
}

// Validate a new or edited word before the helper is asked to write it.
// `currentText` is the word being edited, so it does not collide with itself.
function validateWord(text, items, currentText) {
  var value = String(text === undefined || text === null ? "" : text).trim().replace(/\s+/g, " ")
  if (value === "") return { ok: false, reason: "word.empty" }
  if (value.length > MAX_TEXT_LENGTH) return { ok: false, reason: "word.tooLong" }
  var editing = String(currentText === undefined || currentText === null ? "" : currentText).toLowerCase()
  var source = toArray(items)
  for (var i = 0; i < source.length; i++) {
    var existing = String(source[i] && source[i].text || "").toLowerCase()
    if (existing === value.toLowerCase() && existing !== editing) {
      return { ok: false, reason: "word.duplicate" }
    }
  }
  return { ok: true, value: value }
}

function limitReached(count, limit) {
  var cap = Number(limit || WORD_LIMIT)
  return Number(count || 0) >= cap
}

function counterText(count, limit) {
  var cap = Number(limit || WORD_LIMIT)
  return String(Number(count || 0)) + "/" + String(cap)
}

// Whether a send can be attempted at all. Kept separate so the panel can grey
// the button out instead of letting the user discover the same answer from an
// error line afterwards.
function canSubmitWord(text, items, currentText, count, limit) {
  var checked = validateWord(text, items, currentText)
  if (!checked.ok) return checked
  var editing = String(currentText === undefined || currentText === null ? "" : currentText) !== ""
  if (!editing && limitReached(count, limit)) return { ok: false, reason: "word.limit" }
  return checked
}

// -- the corrected-word prompt -----------------------------------------------
//
// The watcher reports a word Voxtype delivered and the user then changed:
// { id, heard, corrected }. Adding it means the corrected word as a custom
// word with the heard word as an alias, which is what FluidVoice's own Mac
// correction prompt writes. A pair already reachable through a custom word
// alias or a replacement trigger is not asked about again.

function pairKey(value) {
  return String(value === undefined || value === null ? "" : value).trim().toLowerCase()
}

function correctionCovered(suggestion, words, rules) {
  if (!suggestion) return false
  var heard = pairKey(suggestion.heard)
  var corrected = pairKey(suggestion.corrected)
  if (heard === "" || corrected === "") return false
  var wordSource = toArray(words)
  for (var i = 0; i < wordSource.length; i++) {
    var aliases = aliasList(wordSource[i] && wordSource[i].aliases)
    for (var j = 0; j < aliases.length; j++) {
      if (pairKey(aliases[j]) === heard) return true
    }
  }
  var ruleSource = toArray(rules)
  for (var k = 0; k < ruleSource.length; k++) {
    var triggers = aliasList(ruleSource[k] && ruleSource[k].triggers)
    for (var m = 0; m < triggers.length; m++) {
      if (pairKey(triggers[m]) === heard) return true
    }
  }
  return false
}

// What accepting a suggestion would write, worked out against the last known
// list so the panel can grey out an impossible add before submitting.
function correctionPlan(suggestion, words, limit) {
  if (!suggestion) return { ok: false, reason: "correction.invalid" }
  var heard = String(suggestion.heard === undefined || suggestion.heard === null ? "" : suggestion.heard).trim()
  var corrected = String(suggestion.corrected === undefined || suggestion.corrected === null ? "" : suggestion.corrected).trim()
  if (heard === "" || corrected === "") return { ok: false, reason: "correction.invalid" }
  if (pairKey(heard) === pairKey(corrected)) return { ok: false, reason: "correction.invalid" }
  if (corrected.length > MAX_TEXT_LENGTH || heard.length > MAX_TEXT_LENGTH) {
    return { ok: false, reason: "word.tooLong" }
  }
  var source = toArray(words)
  var existing = null
  for (var i = 0; i < source.length; i++) {
    if (pairKey(source[i] && source[i].text) === pairKey(corrected)) {
      existing = source[i]
      break
    }
  }
  if (existing !== null) {
    var aliases = aliasList(existing.aliases)
    var present = false
    for (var j = 0; j < aliases.length; j++) {
      if (pairKey(aliases[j]) === pairKey(heard)) present = true
    }
    if (!present) {
      if (aliases.length >= MAX_ALIASES) return { ok: false, reason: "alias.limit" }
      aliases.push(heard)
    }
    return {
      ok: true,
      kind: "update",
      word: String(existing.text),
      text: String(existing.text),
      newText: corrected,
      weight: existing.weight === undefined ? null : existing.weight,
      aliases: aliases,
      aliasLine: aliasText(aliases)
    }
  }
  if (limitReached(source.length, limit)) return { ok: false, reason: "word.limit" }
  return {
    ok: true,
    kind: "add",
    word: corrected,
    text: corrected,
    aliasLine: heard
  }
}

// Replacements have no text field: they carry triggers, a replacement and the
// id that FluidVoice's pronunciation profiles point at, so they need their own
// reader instead of wordList().
function ruleList(payload) {
  var items = toArray(payload && payload.items)
  if (items.length === 0) return []
  var result = []
  for (var i = 0; i < items.length; i++) {
    var entry = items[i]
    if (!entry || typeof entry !== "object") continue
    var replacement = String(entry.replacement === undefined || entry.replacement === null ? "" : entry.replacement)
    if (replacement === "") continue
    result.push({
      id: entry.id === undefined || entry.id === null ? "" : String(entry.id),
      triggers: aliasList(entry.triggers),
      replacement: replacement,
      caseSensitive: entry.caseSensitive === true
    })
  }
  return result
}

function ruleMatches(rule, query) {
  var needle = String(query === undefined || query === null ? "" : query).trim().toLowerCase()
  if (needle === "") return true
  if (!rule) return false
  if (String(rule.replacement || "").toLowerCase().indexOf(needle) >= 0) return true
  var triggers = aliasList(rule.triggers)
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].toLowerCase().indexOf(needle) >= 0) return true
  }
  return false
}

function filterRules(items, query) {
  var result = []
  var source = toArray(items)
  for (var i = 0; i < source.length; i++) {
    if (ruleMatches(source[i], query)) result.push(source[i])
  }
  return result
}

// -- Design B: the areas the panel mirrors ----------------------------------
//
// The eight FluidVoice areas the captain named (Activity: Dashboard, History,
// Stats; Configure: Speech and AI, Custom Dictionary; Use: Command Mode, File
// Transcription, Fluid Meet) plus general settings. Only the custom dictionary
// has read/write routes in the FluidVoice 1.6.15 Local API; every other area
// is shown with an honest "not remotely configurable today" status and, where
// the version-pinned source documents them, as clearly labelled source
// information. None of it is a field the plugin writes, and no example value
// from the design preview is a product value here.

var AREAS = [
  { id: "dashboard", group: "activity", supported: false },
  { id: "history", group: "activity", supported: false },
  { id: "stats", group: "activity", supported: false },
  { id: "speech", group: "configure", supported: false },
  { id: "dictionary", group: "configure", supported: true },
  { id: "command", group: "use", supported: false },
  { id: "file", group: "use", supported: false },
  { id: "meet", group: "use", supported: false },
  { id: "general", group: "settings", supported: false }
]

var AREA_GROUPS = ["activity", "configure", "use", "settings"]

// Source information per area: what the FluidVoice 1.6.15 source (commit
// bfd81e2) documents about the native settings of that area. Each entry names
// its file and line range, so a reader can check it against the pinned source.
// These are descriptions of native settings, never live values: the plugin
// reads none of them. Language-neutral on purpose - they quote the native
// setting names and ranges, which are the same in every locale.
var SOURCE_NOTES = {
  speech: [
    { label: "Faster Long Dictation", detail: "bool; Parakeet only, falls back to normal transcription", source: "SettingsView.swift:649-684" },
    { label: "Screen context", detail: "behind PrivateAIProviderFeature.isAvailable", source: "SettingsView.swift:649-684" },
    { label: "Private AI context", detail: "2048-8192 tokens, step 512, default 4096; Private AI depends on PRIVATE_AI_PROVIDER and the runtime check isAvailable", source: "SettingsStore.swift:29-34" }
  ],
  file: [
    { label: "Speaker diarization", detail: "bool", source: "FileTranscriptionView.swift:315-343" },
    { label: "Expected speaker count", detail: "0 = auto, or 2-8; the group only shows while SpeakerDiarizationService.isSupported and transcription is inactive", source: "FileTranscriptionView.swift:315-343" },
    { label: "Transcription preview", detail: "50-800 characters, step 50, default 150; shared store field with Speech and AI", source: "SettingsStore.swift:29-34" },
    { label: "First-use model download", detail: "native hint before the first transcription model download", source: "FileTranscriptionView.swift:315-343" }
  ],
  meet: [
    { label: "Meeting access", detail: "separate bool from Fluid Server and FluidServe agent sharing", source: "SettingsStore.swift:2031-2050; MeetingAgentIntegrations.swift:67-76" },
    { label: "FluidServe agent sharing", detail: "separate bool; not the Local API switch", source: "SettingsStore.swift:2031-2050; MeetingAgentIntegrations.swift:67-76" },
    { label: "Meeting recording source", detail: "stored with the last applied setting, then published via Notification", source: "SettingsStore.swift:2121-2169" },
    { label: "Meeting microphone and language", detail: "separate draft; saving needs a valid Parakeet-v3 language, an available microphone and, where required, the app", source: "MeetingRecordingSettings.swift:182-227" },
    { label: "Meeting model preparation", detail: "starts when the section opens; possible download of about 200 MB", source: "MeetingModelSettingsSection.swift:9-53" }
  ],
  general: [
    { label: "Fluid Server (Local API)", detail: "LocalAPIEnabled and LocalAPIPort are read at app start; no visible UI binding found in 1.6.15; this plugin connects through this server", source: "LocalAPIModels.swift:8-22; SettingsStore.swift:2031-2050" },
    { label: "Launch at Startup", detail: "bool via setLaunchAtStartup", source: "SettingsView.swift:575-580" },
    { label: "Bottom Offset", detail: "20-500 px", source: "SettingsView.swift:134-138" },
    { label: "Visualizer Sensitivity", detail: "UI 0.01-0.8 in 0.01 steps; store range 0-0.95", source: "SettingsView.swift:426-436" },
    { label: "Audio output", detail: "locked while recording", source: "SettingsView.swift:595-601" },
    { label: "Output device", detail: "switching also changes the macOS default output", source: "SettingsView.swift:429-440" },
    { label: "Direct audio recording", detail: "constant true in 1.6.15, not a setting", source: "SettingsStore.swift:2071-2076" },
    { label: "Primary hotkeys", detail: "normalized; auto-send assignments are cleaned up", source: "SettingsStore.swift:1894-1963" },
    { label: "holdSpaceToMute", detail: "sends a Notification", source: "SettingsStore.swift:1894-1963" }
  ]
}

// The navigation groups, in the order the sidebar shows them.
function areaGroups() {
  var result = []
  var source = toArray(AREA_GROUPS)
  for (var i = 0; i < source.length; i++) result.push(source[i])
  return result
}

function areaList() {
  var result = []
  var source = toArray(AREAS)
  for (var i = 0; i < source.length; i++) result.push(source[i])
  return result
}

function areaById(id) {
  var wanted = String(id === undefined || id === null ? "" : id)
  var source = toArray(AREAS)
  for (var i = 0; i < source.length; i++) {
    if (String(source[i].id) === wanted) return source[i]
  }
  return null
}

// The areas of one navigation group, in catalog order.
function areasInGroup(group) {
  var wanted = String(group === undefined || group === null ? "" : group)
  var result = []
  var source = toArray(AREAS)
  for (var i = 0; i < source.length; i++) {
    if (String(source[i].group) === wanted) result.push(source[i])
  }
  return result
}

// The source information of an area; areas without documented native settings
// (or the supported dictionary area) have none.
function sourceNotesFor(areaId) {
  var notes = SOURCE_NOTES[String(areaId === undefined || areaId === null ? "" : areaId)]
  return toArray(notes)
}

function noteMatches(note, query) {
  var needle = String(query === undefined || query === null ? "" : query).trim().toLowerCase()
  if (needle === "") return true
  if (!note) return false
  if (String(note.label || "").toLowerCase().indexOf(needle) >= 0) return true
  return String(note.detail || "").toLowerCase().indexOf(needle) >= 0
}

function filterSourceNotes(notes, query) {
  var result = []
  var source = toArray(notes)
  for (var i = 0; i < source.length; i++) {
    if (noteMatches(source[i], query)) result.push(source[i])
  }
  return result
}

// -- the review basket --------------------------------------------------------
//
// Design B collects planned changes before they are applied. In this plugin the
// only writes are the dictionary's own, so the basket gathers what the two
// dictionary forms hold and which edit saves are already on their way. It never
// writes anything by itself: applying a draft stays the form's Save/Add button
// or the delete confirmation, and replacements stay read-only.

// Aliases arrive either as the raw comma line of a text field or as the
// stored list; both become one list here.
function aliasInput(value) {
  if (typeof value === "string") return splitAliases(value)
  return aliasList(value)
}

function basketDetail(weightText, aliases) {
  var parts = []
  var weight = String(weightText === undefined || weightText === null ? "" : weightText).trim()
  var list = aliasInput(aliases)
  if (weight !== "") parts.push(weight)
  if (list.length > 0) parts.push(aliasText(list))
  return parts.join(" · ")
}

// One row per non-empty draft. `add` is the add form's three fields, `edit`
// describes the open edit form (its stored row plus the typed draft), and
// `pending` the edit saves already sent and not yet confirmed. An edit form
// that still holds its stored values is not a draft; a save on its way shows
// the form's own row as being applied instead of a second draft row.
function basketRows(add, edit, pending) {
  var rows = []
  var pendingList = toArray(pending)
  var addWord = String(add && add.text !== undefined && add.text !== null ? add.text : "").trim()
  var addWeight = String(add && add.weight !== undefined && add.weight !== null ? add.weight : "").trim()
  var addAliases = add && add.aliases !== undefined ? add.aliases : ""
  if (addWord !== "" || addWeight !== "" || aliasInput(addAliases).length > 0) {
    rows.push({ kind: "add", word: addWord, detail: basketDetail(addWeight, addAliases), state: "draft" })
  }
  // Pending saves the open edit form already shows as being applied are not
  // listed twice; every other pending save gets its own "being applied" row.
  var covered = []
  for (var i = 0; i < pendingList.length; i++) covered.push(false)
  if (edit) {
    var from = String(edit.text === undefined || edit.text === null ? "" : edit.text)
    var to = String(edit.draftWord === undefined || edit.draftWord === null ? "" : edit.draftWord)
    var draftWeight = String(edit.draftWeight === undefined || edit.draftWeight === null ? "" : edit.draftWeight)
    var draftAliases = edit.draftAliases === undefined || edit.draftAliases === null ? "" : edit.draftAliases
    var sending = -1
    for (var p = 0; p < pendingList.length; p++) {
      var save = pendingList[p]
      if (save && String(save.word || "") === from && String(save.draftWord || "") === to) {
        sending = p
        covered[p] = true
      }
    }
    var changed = to !== from
      || draftWeight !== weightDraft(edit.weight)
      || String(draftAliases) !== aliasText(edit.aliases)
    if (changed) {
      var detail = "→ " + to.trim()
      var extras = basketDetail(draftWeight, draftAliases)
      if (extras !== "") detail += " · " + extras
      rows.push({ kind: "edit", word: from, detail: detail, state: sending >= 0 ? "sending" : "draft" })
    }
  }
  for (var q = 0; q < pendingList.length; q++) {
    if (covered[q]) continue
    var rest = pendingList[q]
    if (!rest) continue
    var restWord = String(rest.word === undefined || rest.word === null ? "" : rest.word)
    var restTo = String(rest.draftWord === undefined || rest.draftWord === null ? "" : rest.draftWord)
    var restDetail = "→ " + restTo.trim()
    var restExtras = basketDetail(rest.weight, rest.aliases)
    if (restExtras !== "") restDetail += " · " + restExtras
    rows.push({ kind: "edit", word: restWord, detail: restDetail, state: "sending" })
  }
  return rows
}

// The one glyph this plugin draws: a rounded-square badge with an F. It is our
// own shape, not FluidVoice's app icon; icons/fluidvoice.svg carries the same
// outline for documentation and preview rendering.
var GLYPH_BADGE = "M2 2 H22 V22 H2 Z M5 5 V19 H19 V5 Z"
var GLYPH_LETTER = "M9 7 H18 V10 H12 V12 H17 V15 H12 V18 H9 Z"

// Any text that goes to a component whose Text format the plugin cannot set
// (tooltips, confirmation dialogs owned by Omarchy) is neutralized first: it is
// data from FluidVoice, so markup characters have no business travelling on.
function plain(text) {
  return String(text === undefined || text === null ? "" : text)
    .replace(/[<>]/g, "")
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .trim()
}

function glyphPath() {
  return GLYPH_LETTER
}

function glyphBadgePath() {
  return GLYPH_BADGE
}
// The Node tests load this file as a CommonJS module; QML has no `module` at
// all, so the guard is what keeps the loader working on both sides.
if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    WORD_LIMIT: WORD_LIMIT,
    MAX_TEXT_LENGTH: MAX_TEXT_LENGTH,
    MAX_WEIGHT: MAX_WEIGHT,
    lastJsonLine: lastJsonLine,
    parseReply: parseReply,
    wordList: wordList,
    toArray: toArray,
    aliasList: aliasList,
    aliasText: aliasText,
    splitAliases: splitAliases,
    wordMatches: wordMatches,
    filterWords: filterWords,
    parseWeight: parseWeight,
    weightText: weightText,
    weightDraft: weightDraft,
    validateWord: validateWord,
    limitReached: limitReached,
    counterText: counterText,
    canSubmitWord: canSubmitWord,
    correctionCovered: correctionCovered,
    correctionPlan: correctionPlan,
    ruleList: ruleList,
    ruleMatches: ruleMatches,
    filterRules: filterRules,
    areaList: areaList,
    areaGroups: areaGroups,
    areaById: areaById,
    areasInGroup: areasInGroup,
    sourceNotesFor: sourceNotesFor,
    noteMatches: noteMatches,
    filterSourceNotes: filterSourceNotes,
    aliasInput: aliasInput,
    basketDetail: basketDetail,
    basketRows: basketRows,
    plain: plain,
    glyphPath: glyphPath,
    glyphBadgePath: glyphBadgePath
  }
}
