.pragma library

// Pure helpers for the FluidVoice panel: reply parsing, filtering, and the
// validation both the fields and the helper agree on. Nothing here touches the
// network or the shell, so every function is testable in Node (tests/model.test.js).

var WORD_LIMIT = 256
var MAX_TEXT_LENGTH = 128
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
  if (line === "") return { ok: false, kind: "parse", error: "no output" }
  var parsed
  try {
    parsed = JSON.parse(line)
  } catch (e) {
    return { ok: false, kind: "parse", error: String(e) }
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, kind: "parse", error: "not an object" }
  }
  return parsed
}

// A stable key per failure, translated in the panel. Diagnostics stay raw so a
// screenshot of the panel can be compared with the helper's own output.
function errorKey(kind) {
  var known = {
    connection: "error.connection",
    timeout: "error.timeout",
    http: "error.http",
    parse: "error.parse",
    deny: "error.deny",
    limit: "error.limit",
    notfound: "error.notfound",
    usage: "error.usage",
    readback: "error.readback"
  }
  return known[String(kind || "")] || "error.unknown"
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

// The app keeps the list in its own order; the panel shows it as it arrived so
// what the user sees is what FluidVoice has, not a local re-sorting of it.
function sameWords(a, b) {
  return JSON.stringify(a || []) === JSON.stringify(b || [])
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

function ruleTriggers(rule) {
  return aliasText(rule && rule.triggers)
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
    errorKey: errorKey,
    wordList: wordList,
    toArray: toArray,
    aliasList: aliasList,
    aliasText: aliasText,
    splitAliases: splitAliases,
    wordMatches: wordMatches,
    filterWords: filterWords,
    sameWords: sameWords,
    parseWeight: parseWeight,
    weightText: weightText,
    validateWord: validateWord,
    limitReached: limitReached,
    counterText: counterText,
    canSubmitWord: canSubmitWord,
    ruleList: ruleList,
    ruleTriggers: ruleTriggers,
    ruleMatches: ruleMatches,
    filterRules: filterRules,
    plain: plain,
    glyphPath: glyphPath,
    glyphBadgePath: glyphBadgePath
  }
}
