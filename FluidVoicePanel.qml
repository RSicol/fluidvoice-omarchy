import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// The popup half: a small dictionary editor for FluidVoice on the Mac.
// It reads the whole list from FluidVoice, and every change goes out as a
// helper call whose answer (the read-back) replaces what the panel shows.
// Words can be added, edited and deleted; replacements are read-only here.
KeyboardPanel {
  id: panel

  // KeyboardPanel owns the required anchorItem and bar properties.
  property var settings: ({})
  property string pluginDir: ""

  property string tab: "words"
  // Design B navigation: the area the main view shows. The custom dictionary is
  // the only area FluidVoice 1.6.15's Local API can be read and written from
  // here; every other area shows an honest status page instead of fields.
  property string area: "dictionary"
  // The review basket ("Review changes"): it collects what the dictionary forms
  // hold and which saves are on their way. It never writes anything itself.
  property bool reviewOpen: false
  // Mirrors of the add form's three fields, for the review basket.
  property string addDraftText: ""
  property string addDraftWeight: ""
  property string addDraftAliases: ""
  property string query: ""
  property string editingText: ""
  // The edit form's own state. It lives here rather than in the row delegate so
  // a read-back that rebuilds the rows cannot change what is being typed.
  property string draftWord: ""
  property string draftWeight: ""
  property string draftAliases: ""
  // Whether the row being edited has a weight at all: an emptied field then
  // means "keep it", because this version cannot clear one.
  property bool draftHasWeight: false
  // Which field of the edit form holds the caret - "word", "weight", "aliases"
  // or "" for anywhere else. A read-back that rebuilds the rows puts it back
  // there, so typing never jumps to another field.
  property string editFocusField: ""
  // The field that had the caret when the delete confirmation opened. The
  // confirmation owns the keyboard while it is up, so the form loses it then and
  // gets it back - in that same field - once the confirmation closes.
  property string deleteReturnFocus: ""
  property string deleteTarget: ""
  signal editFocusRestored()
  // The saves sent and not yet confirmed, in submission order: the write queue
  // is FIFO, so each confirmation belongs to the oldest snapshot here.
  property var pendingSaves: []
  // A form that is opened again is a new form, even for the same word.
  property int editGeneration: 0

  // KeyboardPanel's default slot accepts visual items, not these panel objects.
  readonly property Commons.Translations translations: Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property color accent: Commons.Color.accent

  readonly property var filteredWords: Model.filterWords(fv.words, query)
  readonly property var filteredRules: Model.filterRules(fv.rules, query)

  // -- Design B: area labels, source information and the review basket -------
  function areaLabelFor(id) {
    var fallbacks = {
      dashboard: "Dashboard", history: "History", stats: "Stats",
      speech: "Speech and AI", dictionary: "Custom Dictionary",
      command: "Command Mode", file: "File Transcription", meet: "Fluid Meet",
      general: "General settings"
    }
    return strings.t("area." + id, fallbacks[id] || id)
  }
  function groupLabelFor(id) {
    var fallbacks = { activity: "Activity", configure: "Configure", use: "Use", settings: "Settings" }
    return strings.t("group." + id, fallbacks[id] || id)
  }
  readonly property string areaLabel: areaLabelFor(area)
  readonly property var areaNotes: Model.sourceNotesFor(area)
  readonly property var visibleNotes: Model.filterSourceNotes(areaNotes, query)
  readonly property bool areaLabelMatches: {
    var needle = String(query || "").trim().toLowerCase()
    if (needle === "") return false
    return areaLabel.toLowerCase().indexOf(needle) >= 0
  }
  readonly property var shownNotes: areaLabelMatches ? areaNotes : visibleNotes
  readonly property bool areaSearchEmpty: {
    var needle = String(query || "").trim()
    return needle !== "" && !areaLabelMatches && visibleNotes.length === 0
  }
  // What the area knows about itself beyond the status: only areas the project
  // notes confirm stay local get one; Speech and AI has no extra note.
  readonly property string areaHint: {
    var hints = {
      dashboard: strings.t("areaHint.dashboard", "The bar glyph is this plugin's only FluidVoice read: one health check against the Local API. The Dashboard's own content is not read."),
      history: strings.t("areaHint.history", "Transcription history stays on the Mac; this plugin does not read it."),
      stats: strings.t("areaHint.stats", "Statistics stay on the Mac; this plugin does not read them."),
      command: strings.t("areaHint.command", "Command mode stays on the Mac."),
      file: strings.t("areaHint.file", "File transcription and its contents stay on the Mac."),
      meet: strings.t("areaHint.meet", "Meetings and their recording source stay on the Mac."),
      general: strings.t("areaHint.general", "Devices, providers and accounts stay on the Mac.")
    }
    return hints[area] || ""
  }
  // The review basket's rows: what the two dictionary forms hold right now, and
  // which edit saves are still on their way. Pure derived state - applying a
  // draft stays the form's own Save/Add button or the delete confirmation.
  readonly property var basket: {
    var row = null
    if (area === "dictionary" && editingText !== "") {
      for (var i = 0; i < fv.words.length; i++) {
        if (String(fv.words[i].text || "") === editingText) { row = fv.words[i]; break }
      }
    }
    return Model.basketRows(
      { text: addDraftText, weight: addDraftWeight, aliases: addDraftAliases },
      row === null ? null : {
        text: row.text,
        weight: row.weight,
        aliases: row.aliases,
        draftWord: draftWord,
        draftWeight: draftWeight,
        draftAliases: draftAliases
      },
      pendingSaves)
  }
  readonly property int basketCount: basket.length
  // The form is only usable while its row is on screen; the key catcher and the
  // periodic re-read follow this, not a draft parked on another tab, in another
  // area, or behind a search that filters the row out.
  readonly property bool formOpen: {
    if (area !== "dictionary" || tab !== "words" || editingText === "") return false
    for (var i = 0; i < filteredWords.length; i++) {
      if (String(filteredWords[i].text || "") === editingText) return true
    }
    return false
  }
  readonly property string counter: Model.counterText(fv.words.length, fv.wordLimit)
  readonly property bool atLimit: Model.limitReached(fv.words.length, fv.wordLimit)

  // The corrected-word prompt: visible once the dictionary check finished and
  // the pair is not already covered by an alias or replacement trigger.
  readonly property bool correctionVisible: fv.pendingCorrection !== null && fv.correctionChecked
  readonly property string correctionHeard: fv.pendingCorrection ? String(fv.pendingCorrection.heard) : ""
  readonly property string correctionCorrected: fv.pendingCorrection ? String(fv.pendingCorrection.corrected) : ""
  readonly property var correctionPlanState: fv.pendingCorrection !== null
    ? Model.correctionPlan(fv.pendingCorrection, fv.words, fv.wordLimit)
    : null
  readonly property bool correctionAtLimit: correctionPlanState !== null
    && !correctionPlanState.ok && correctionPlanState.reason === "word.limit"
  readonly property bool correctionAliasLimit: correctionPlanState !== null
    && !correctionPlanState.ok && correctionPlanState.reason === "alias.limit"

  contentWidth: panel.fittedContentWidth(Style.space(580))
  contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(640))

  function toggle() { open = !open }
  function show() { open = true }
  function hide() { open = false }

  function refresh() {
    fv.refresh()
    if (tab === "rules") fv.refreshRules()
  }

  function resetSearch() {
    if (panel.loadedContent) panel.loadedContent.resetSearch()
    else query = ""
  }

  onOpenChanged: {
    if (!open) {
      editingText = ""
      deleteTarget = ""
      // A prompt the user closed without choosing is dismissed, so the
      // watcher applies its cooldown instead of showing it again next time.
      if (fv.pendingCorrection !== null) fv.dismissCorrection()
    }
    fv.setOpen(open)
    if (open) {
      panel.resetSearch()
      // The Replacements counter has to be right from the first render, so the
      // list is read on every open, not only when that tab is selected.
      fv.refreshRules()
      Qt.callLater(function() {
        if (panel.loadedContent) panel.loadedContent.forceActiveFocus()
      })
    }
  }

  onTabChanged: {
    if (tab === "rules") fv.refreshRules()
  }

  // Switching areas starts a clean search, like the design's navigation: a
  // query typed for one area must not silently filter another.
  onAreaChanged: resetSearch()

  function askDelete(text) {
    deleteReturnFocus = editFocusField
    editFocusField = ""
    deleteTarget = String(text || "")
    // Keys belong to the confirmation while it is up, not to the form behind it.
    if (loadedContent) loadedContent.forceActiveFocus()
  }

  onDeleteTargetChanged: {
    if (deleteTarget !== "" || deleteReturnFocus === "") return
    var field = deleteReturnFocus
    deleteReturnFocus = ""
    if (!open) return
    editFocusField = field
    editFocusRestored()
  }

  onEditingTextChanged: {
    if (editingText === "") editFocusField = ""
  }

  function beginEdit(row) {
    if (!row) return
    draftWord = String(row.text || "")
    draftWeight = Model.weightDraft(row.weight)
    draftAliases = Model.aliasText(row.aliases)
    draftHasWeight = row.weight !== undefined && row.weight !== null
    editFocusField = "word"
    editGeneration += 1
    editingText = String(row.text || "")
  }

  function cancelEdit() {
    editingText = ""
  }

  function saveEdit() {
    if (draftHasWeight) {
      var weight = Model.parseWeight(draftWeight)
      if (weight.ok && weight.value === null) {
        fv.setMessage("usage", "weight.required")
        return false
      }
    }
    var checked = Model.validateWord(draftWord, fv.words, editingText)
    if (!checked.ok) {
      fv.setMessage("usage", checked.reason)
      return false
    }
    var current = editingText
    if (!fv.updateWord(current, checked.value, draftWeight, draftAliases)) return false
    pendingSaves = pendingSaves.concat([{
      generation: editGeneration,
      word: current,
      draftWord: checked.value,
      weight: draftWeight,
      aliases: draftAliases
    }])
    return true
  }

  // A confirmation closes the form its own save submitted and nothing else: not
  // a form opened for another word meanwhile, and not one typed into since.
  function confirmSavedEdit(ok) {
    if (pendingSaves.length === 0) return
    var snapshot = pendingSaves[0]
    pendingSaves = pendingSaves.slice(1)
    if (!ok) return
    if (editingText === "" || editGeneration !== snapshot.generation) return
    if (editingText !== snapshot.word) return
    if (draftWord !== snapshot.draftWord) return
    if (draftWeight !== snapshot.weight) return
    if (draftAliases !== snapshot.aliases) return
    editingText = ""
  }

  function acceptCorrection() {
    return fv.acceptCorrection()
  }

  function ignoreCorrection() {
    fv.ignoreCorrection()
  }

  function addWord(text, weight, aliases) {
    var checked = Model.canSubmitWord(text, fv.words, "", fv.words.length, fv.wordLimit)
    if (!checked.ok) {
      fv.setMessage("usage", checked.reason)
      return false
    }
    return fv.addWord(checked.value, weight, aliases)
  }

  // A local validation reason arrives as a token ("word.duplicate"); anything
  // else is the helper's own sentence and is shown as it came. Both are
  // neutralized first, since both can reach a shared tooltip or dialog.
  function readable(text) {
    var value = Model.plain(text)
    if (/^[a-z]+\.[a-zA-Z]+$/.test(value)) return strings.t(value, value)
    return value
  }

  readonly property string metaText: {
    if (fv.errorKind === "conflict") return strings.t("state.conflict", "Write conflict")
    if (fv.errorKind === "readback") return strings.t("state.readback", "Write not verified")
    if (fv.hasError) return readable(fv.errorDetail) || strings.t("state.error", "FluidVoice is not reachable")
    if (!fv.statusKnown) return strings.t("state.connecting", "Talking to FluidVoice…")
    if (fv.transport !== "connected") return strings.t("state.error", "FluidVoice is not reachable")
    return strings.t("state.connected", "connected") + (fv.version === "" ? "" : " · v" + Model.plain(fv.version))
  }

  readonly property string hintText: {
    if (fv.errorKind === "conflict" || fv.errorKind === "readback") return readable(fv.errorDetail)
    if (fv.transport === "connection" || fv.transport === "timeout") return strings.t("hint.tunnel", "Is the FluidVoice tunnel running?")
    if (fv.transport === "http") return strings.t("hint.http", "FluidVoice refused the request. Check the endpoint and the Host port in the plugin settings.")
    if (fv.transport === "parse") return strings.t("hint.parse", "FluidVoice answered in a way this plugin does not understand. The tested version is 1.6.13.")
    if (fv.notice !== "") return readable(fv.notice)
    return ""
  }

  readonly property Service service: Service {
    id: fv
    settings: panel.settings
    pluginDir: panel.pluginDir
    editing: panel.formOpen
  }

  readonly property Connections writeReplies: Connections {
    // The form closes when the editor's own write is confirmed, so a rejected
    // edit keeps the word, weight and aliases the user typed on screen.
    target: fv
    function onWriteFinished(command, ok) {
      if (command !== "words update") return
      panel.confirmSavedEdit(ok)
    }
  }

  readonly property Connections correctionSignal: Connections {
    // A fresh suggestion opens the panel so the prompt is seen right away,
    // like the Mac overlay; closing the panel later dismisses it.
    target: fv
    function onCorrectionReady() {
      if (fv.pendingCorrection !== null && fv.correctionChecked && !panel.open) panel.show()
    }
  }

  content: Component {
    PanelKeyCatcher {
      id: catcher
      anchors.fill: parent
      implicitHeight: column.implicitHeight
      // Free typing: while a field is focused (or a word is being edited) the
      // key catcher steps aside and the fields get every key, j/k/h/l included.
      readonly property bool fieldFocused: titleField.focus || weightField.focus
        || aliasField.focus || searchField.focus
      blocked: panel.formOpen || fieldFocused
      onFieldFocusedChanged: if (fieldFocused) panel.editFocusField = ""
      onCloseRequested: panel.close()

      // The add form keeps what was typed until the reply says the add worked.
      property bool addPending: false

      // Defined here because the fields it reads live inside this component:
      // an id from a lazy Component is not reachable from the panel root.
      function submitWord() {
        if (catcher.addPending) return false
        if (!panel.addWord(titleField.text, weightField.text, aliasField.text)) return false
        catcher.addPending = true
        return true
      }

      function clearAddForm() {
        titleField.text = ""
        weightField.text = ""
        aliasField.text = ""
      }

      Connections {
        target: panel.service
        function onWriteFinished(command, ok) {
          if (!catcher.addPending || command !== "words add") return
          catcher.addPending = false
          if (ok) catcher.clearAddForm()
        }
      }

      function resetSearch() {
        if (searchField.text !== "") searchField.text = ""
      }

      Flickable {
        id: flick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: flick.width
          spacing: Style.space(10)

          // -- hero -------------------------------------------------------
          RowLayout {
            width: parent.width
            spacing: Style.space(10)

            FvGlyph {
              Layout.preferredWidth: Style.font.display
              Layout.preferredHeight: Style.font.display
              size: Style.font.display
              badge: true
              color: panel.accent
              opacity: fv.reachable ? 1.0 : 0.6
            }

            ColumnLayout {
              Layout.fillWidth: true
              spacing: 0

              Text {
                textFormat: Text.PlainText
                text: strings.t("panel.title", "FluidVoice")
                color: panel.foreground
                font.family: panel.fontFamily
                font.pixelSize: Style.font.title
                font.weight: Font.DemiBold
              }

              Text {
                textFormat: Text.PlainText
                text: panel.metaText
                color: fv.hasError ? Commons.Color.urgent : panel.dim
                font.family: panel.fontFamily
                font.pixelSize: Style.font.bodySmall
                elide: Text.ElideRight
                Layout.fillWidth: true
              }
            }

            Button {
              text: strings.t("action.refresh", "Refresh")
              onFocusChanged: if (focus) panel.editFocusField = ""
              fontSize: Style.font.bodySmall
              bordered: true
              foreground: panel.foreground
              fontFamily: panel.fontFamily
              onClicked: panel.refresh()
            }
          }

          Text {
            textFormat: Text.PlainText
            visible: text !== ""
            width: parent.width
            text: panel.hintText
            color: fv.hasError ? Commons.Color.urgent : panel.dim
            font.family: panel.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }


          Rectangle {
            id: correctionCard
            objectName: "correctionPrompt"
            visible: panel.correctionVisible
            width: parent.width
            implicitHeight: correctionColumn.implicitHeight + Style.space(16)
            height: implicitHeight
            radius: Style.cornerRadius
            color: "transparent"
            border.width: 1
            border.color: panel.accent

            ColumnLayout {
              id: correctionColumn
              anchors.fill: parent
              anchors.margins: Style.space(8)
              spacing: Style.space(6)

              Text {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                text: strings.t("correction.title", "Text corrected")
                color: panel.accent
                font.family: panel.fontFamily
                font.pixelSize: Style.font.bodySmall
                font.weight: Font.DemiBold
              }

              Text {
                objectName: "correctionText"
                Layout.fillWidth: true
                textFormat: Text.PlainText
                text: strings.t("correction.prompt", "FluidVoice heard “%1” and wrote “%2”. Add “%2” to your dictionary?")
                  .arg(Model.plain(panel.correctionHeard))
                  .arg(Model.plain(panel.correctionCorrected))
                color: panel.foreground
                font.family: panel.fontFamily
                font.pixelSize: Style.font.body
                wrapMode: Text.WordWrap
              }

              Text {
                objectName: "correctionAliasLimit"
                Layout.fillWidth: true
                visible: panel.correctionAliasLimit
                textFormat: Text.PlainText
                text: strings.t("alias.limit", "A custom word can have at most 32 aliases. Remove one first.")
                color: panel.dim
                font.family: panel.fontFamily
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
              }

              Text {
                Layout.fillWidth: true
                visible: panel.correctionAtLimit
                textFormat: Text.PlainText
                text: strings.t("words.limit", "The list is full (256 words). Delete one to add another.")
                color: panel.dim
                font.family: panel.fontFamily
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
              }

              RowLayout {
                Layout.fillWidth: true
                spacing: Style.space(8)

                Button {
                  objectName: "correctionAdd"
                  text: fv.correctionWriting
                    ? strings.t("correction.adding", "Adding…")
                    : strings.t("correction.add", "Add to dictionary")
                  fontSize: Style.font.bodySmall
                  selected: true
                  bordered: true
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                  enabled: panel.correctionVisible && !fv.correctionWriting
                    && !panel.correctionAtLimit && !panel.correctionAliasLimit
                  onFocusChanged: if (focus) panel.editFocusField = ""
                  onClicked: panel.acceptCorrection()
                }

                Button {
                  objectName: "correctionIgnore"
                  text: strings.t("correction.ignore", "Ignore")
                  fontSize: Style.font.bodySmall
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                  enabled: panel.correctionVisible && !fv.correctionWriting
                  onFocusChanged: if (focus) panel.editFocusField = ""
                  onClicked: panel.ignoreCorrection()
                }

                Item { Layout.fillWidth: true }
              }
            }
          }

          TextField {
            id: searchField
            width: parent.width
            placeholderText: panel.area !== "dictionary"
              ? strings.t("field.searchArea", "Search settings in this area")
              : (panel.tab === "words"
                ? strings.t("field.searchWords", "Search words and aliases")
                : strings.t("field.searchRules", "Search triggers and replacements"))
            foreground: panel.foreground
            onTextChanged: panel.query = text
            Keys.onEscapePressed: {
              if (text !== "") text = ""
              else panel.close()
            }
          }

          // -- navigation: the FluidVoice areas this plugin mirrors --------
          RowLayout {
            width: parent.width
            spacing: Style.space(12)

            Column {
              id: navColumn
              Layout.preferredWidth: Style.space(170)
              Layout.alignment: Qt.AlignTop
              spacing: Style.space(2)

              Repeater {
                model: Model.areaGroups()

                delegate: Column {
                  required property var modelData
                  required property int index

                  width: navColumn.width
                  spacing: Style.space(2)

                  Text {
                    textFormat: Text.PlainText
                    text: panel.groupLabelFor(modelData)
                    color: panel.dim
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    font.weight: Font.DemiBold
                    topPadding: index > 0 ? Style.space(8) : 0
                  }

                  Repeater {
                    model: Model.areasInGroup(modelData)

                    delegate: Button {
                      required property var modelData

                      width: navColumn.width
                      objectName: "areaNav-" + modelData.id
                      text: panel.areaLabelFor(modelData.id)
                      selected: panel.area === modelData.id
                      fontSize: Style.font.bodySmall
                      foreground: panel.foreground
                      fontFamily: panel.fontFamily
                      onClicked: {
                        if (panel.area !== modelData.id) panel.area = modelData.id
                        panel.resetSearch()
                      }
                    }
                  }
                }
              }
            }

            Column {
              id: mainColumn
              Layout.fillWidth: true
              Layout.alignment: Qt.AlignTop
              spacing: Style.space(8)

              // -- tabs -------------------------------------------------------
              RowLayout {
                width: parent.width
                spacing: Style.space(6)
                visible: panel.area === "dictionary"

                Button {
                  text: strings.t("tab.words", "Words") + " (" + panel.counter + ")"
                  onFocusChanged: if (focus) panel.editFocusField = ""
                  selected: panel.tab === "words"
                  fontSize: Style.font.bodySmall
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                  onClicked: panel.tab = "words"
                }

                Button {
                  text: strings.t("tab.rules", "Replacements") + " (" + fv.rules.length + ")"
                  onFocusChanged: if (focus) panel.editFocusField = ""
                  selected: panel.tab === "rules"
                  fontSize: Style.font.bodySmall
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                  onClicked: panel.tab = "rules"
                }

                Item { Layout.fillWidth: true }
              }

              // -- words ------------------------------------------------------
              Column {
                visible: panel.area === "dictionary" && panel.tab === "words"
                width: parent.width
                spacing: Style.space(8)

                Text {
                  textFormat: Text.PlainText
                  visible: panel.filteredWords.length === 0
                  width: parent.width
                  text: fv.words.length === 0
                    ? strings.t("words.empty", "No custom words yet.")
                    : strings.t("words.noMatch", "No word matches the search.")
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.body
                  horizontalAlignment: Text.AlignHCenter
                }

                Column {
                  id: wordColumn
                  width: parent.width
                  spacing: Style.space(6)

                  Repeater {
                    model: panel.filteredWords

                    delegate: ColumnLayout {
                      id: wordRow
                      required property var modelData
                      required property int index

                      readonly property bool isEditing: panel.editingText === modelData.text

                      width: wordColumn.width
                      spacing: Style.space(4)

                      RowLayout {
                        Layout.fillWidth: true
                        spacing: Style.space(8)

                        Text {
                          Layout.fillWidth: true
                          textFormat: Text.PlainText
                          text: Model.plain(wordRow.modelData.text)
                          color: panel.foreground
                          font.family: panel.fontFamily
                          font.pixelSize: Style.font.body
                          elide: Text.ElideRight
                        }

                        Text {
                          textFormat: Text.PlainText
                          text: Model.weightText(wordRow.modelData.weight)
                          color: panel.dim
                          font.family: panel.fontFamily
                          font.pixelSize: Style.font.bodySmall
                        }

                        Button {
                          text: strings.t("word.edit", "Edit")
                          onFocusChanged: if (focus) panel.editFocusField = ""
                          fontSize: Style.font.bodySmall
                          foreground: panel.foreground
                          fontFamily: panel.fontFamily
                          enabled: !wordRow.isEditing
                          onClicked: panel.beginEdit(wordRow.modelData)
                        }

                        Button {
                          text: strings.t("word.delete", "Delete")
                          onFocusChanged: if (focus) panel.editFocusField = ""
                          fontSize: Style.font.bodySmall
                          foreground: Commons.Color.urgent
                          fontFamily: panel.fontFamily
                          enabled: !wordRow.isEditing
                          onClicked: panel.askDelete(wordRow.modelData.text)
                        }
                      }

                      // Aliases get their own line: the app lower-cases and sorts
                      // them, and a line of its own keeps a long list readable.
                      Text {
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        visible: wordRow.modelData.aliases.length > 0
                        text: Model.aliasText(wordRow.modelData.aliases)
                        color: panel.dim
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.bodySmall
                        elide: Text.ElideRight
                      }

                      ColumnLayout {
                        id: editColumn
                        visible: wordRow.isEditing
                        Layout.fillWidth: true
                        spacing: Style.space(4)

                        // The form is filled from the panel's draft, never from the
                        // row, so it shows what will be saved. The text is bound so a
                        // delegate re-created by a read-back is born with the draft
                        // already in it; the focus is then put back only in the field
                        // the user was typing in, if that is still the form.
                        function fieldFor(name) {
                          if (name === "word") return editField
                          if (name === "weight") return editWeightField
                          if (name === "aliases") return editAliasField
                          return null
                        }

                        function restoreEditFocus() {
                          var target = editColumn.fieldFor(panel.editFocusField)
                          if (target !== null) target.forceActiveFocus()
                        }

                        onVisibleChanged: if (visible) Qt.callLater(function() { editColumn.restoreEditFocus() })
                        Component.onCompleted: if (wordRow.isEditing) Qt.callLater(function() { editColumn.restoreEditFocus() })
                        // The delete confirmation took the keyboard; closing it hands the
                        // caret back to the field it was in before, without waiting for
                        // the read-back to rebuild this row.
                        Connections {
                          target: panel
                          function onEditFocusRestored() {
                            if (wordRow.isEditing) Qt.callLater(function() { editColumn.restoreEditFocus() })
                          }
                        }

                        TextField {
                          id: editField
                          Layout.fillWidth: true
                          text: panel.draftWord
                          onTextChanged: panel.draftWord = text
                          onFocusChanged: if (focus) panel.editFocusField = "word"
                          foreground: panel.foreground
                          placeholderText: strings.t("field.word", "Word")
                          Keys.onReturnPressed: panel.saveEdit()
                          Keys.onEnterPressed: panel.saveEdit()
                          Keys.onEscapePressed: panel.cancelEdit()
                        }

                        RowLayout {
                          Layout.fillWidth: true
                          spacing: Style.space(6)

                          TextField {
                            id: editWeightField
                            Layout.preferredWidth: Style.space(90)
                            text: panel.draftWeight
                            onTextChanged: panel.draftWeight = text
                            onFocusChanged: if (focus) panel.editFocusField = "weight"
                            foreground: panel.foreground
                            placeholderText: strings.t("field.weight", "Weight")
                            Keys.onReturnPressed: panel.saveEdit()
                            Keys.onEnterPressed: panel.saveEdit()
                            Keys.onEscapePressed: panel.cancelEdit()
                          }

                          TextField {
                            id: editAliasField
                            Layout.fillWidth: true
                            text: panel.draftAliases
                            onTextChanged: panel.draftAliases = text
                            onFocusChanged: if (focus) panel.editFocusField = "aliases"
                            foreground: panel.foreground
                            placeholderText: strings.t("field.aliases", "Aliases, comma separated")
                            Keys.onReturnPressed: panel.saveEdit()
                            Keys.onEnterPressed: panel.saveEdit()
                            Keys.onEscapePressed: panel.cancelEdit()
                          }
                        }

                        RowLayout {
                          Layout.fillWidth: true
                          spacing: Style.space(6)

                          Button {
                            text: strings.t("action.save", "Save")
                            onFocusChanged: if (focus) panel.editFocusField = ""
                            fontSize: Style.font.bodySmall
                            selected: true
                            foreground: panel.foreground
                            fontFamily: panel.fontFamily
                            onClicked: panel.saveEdit()
                          }

                          Button {
                            text: strings.t("action.cancel", "Cancel")
                            onFocusChanged: if (focus) panel.editFocusField = ""
                            fontSize: Style.font.bodySmall
                            foreground: panel.foreground
                            fontFamily: panel.fontFamily
                            onClicked: panel.cancelEdit()
                          }

                          Item { Layout.fillWidth: true }
                        }
                      }

                      PanelSeparator { Layout.fillWidth: true; foreground: panel.foreground }
                    }
                  }
                }

                PanelSectionHeader {
                  text: strings.t("words.add", "Add a word")
                  foreground: panel.foreground
                  fontFamily: panel.fontFamily
                }

                RowLayout {
                  width: parent.width
                  spacing: Style.space(6)

                  TextField {
                    id: titleField
                    Layout.fillWidth: true
                    placeholderText: strings.t("field.word", "Word")
                    foreground: panel.foreground
                    onTextChanged: panel.addDraftText = text
                    Keys.onReturnPressed: catcher.submitWord()
                    Keys.onEnterPressed: catcher.submitWord()
                  }

                  TextField {
                    id: weightField
                    Layout.preferredWidth: Style.space(90)
                    placeholderText: strings.t("field.weight", "Weight")
                    foreground: panel.foreground
                    onTextChanged: panel.addDraftWeight = text
                    Keys.onReturnPressed: catcher.submitWord()
                    Keys.onEnterPressed: catcher.submitWord()
                  }
                }

                TextField {
                  id: aliasField
                  width: parent.width
                  placeholderText: strings.t("field.aliases", "Aliases, comma separated")
                  foreground: panel.foreground
                  onTextChanged: panel.addDraftAliases = text
                  Keys.onReturnPressed: catcher.submitWord()
                  Keys.onEnterPressed: catcher.submitWord()
                }

                RowLayout {
                  width: parent.width
                  spacing: Style.space(8)

                  Button {
                    text: fv.writing
                      ? strings.t("action.saving", "Saving…")
                      : strings.t("word.add", "Add word")
                    fontSize: Style.font.bodySmall
                    selected: true
                    bordered: true
                    foreground: panel.foreground
                    fontFamily: panel.fontFamily
                    enabled: !fv.writing && !panel.atLimit
                    onFocusChanged: if (focus) panel.editFocusField = ""
                    onClicked: catcher.submitWord()
                  }

                  Text {
                    textFormat: Text.PlainText
                    visible: panel.atLimit
                    text: strings.t("words.limit", "The list is full (256 words). Delete one to add another.")
                    color: panel.dim
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                  }
                }

                Text {
                  textFormat: Text.PlainText
                  width: parent.width
                  text: strings.t("words.hint", "Changes take effect from the next dictation. FluidVoice normalizes aliases (lower case, sorted, duplicates removed), so the list shows the read-back, not the input.")
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }
              }

              // -- replacements (read-only) -----------------------------------
              Column {
                visible: panel.area === "dictionary" && panel.tab === "rules"
                width: parent.width
                spacing: Style.space(8)

                Text {
                  textFormat: Text.PlainText
                  width: parent.width
                  text: strings.t("rules.readOnly", "Replacements are read-only in this version: FluidVoice can only rewrite the whole list, which is one confirmation too many for now.")
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                Text {
                  objectName: "rulesFailedHint"
                  textFormat: Text.PlainText
                  visible: fv.rulesFailed
                  width: parent.width
                  text: strings.t("rules.failed", "The replacements could not be read from FluidVoice: %1").arg(readable(fv.rulesError))
                  color: Commons.Color.urgent
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                Text {
                  objectName: "rulesEmptyState"
                  textFormat: Text.PlainText
                  visible: panel.filteredRules.length === 0 && !fv.rulesFailed
                  width: parent.width
                  text: fv.rules.length === 0
                    ? strings.t("rules.empty", "No replacements yet.")
                    : strings.t("rules.noMatch", "No replacement matches the search.")
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.body
                  horizontalAlignment: Text.AlignHCenter
                }

                Column {
                  id: ruleColumn
                  width: parent.width
                  spacing: Style.space(6)

                  Repeater {
                    model: panel.filteredRules

                    delegate: RowLayout {
                      id: ruleRow
                      required property var modelData
                      required property int index

                      width: ruleColumn.width
                      spacing: Style.space(8)

                      Text {
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        text: Model.aliasText(ruleRow.modelData.triggers)
                        color: panel.foreground
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.body
                        elide: Text.ElideRight
                      }

                      Text {
                        textFormat: Text.PlainText
                        text: "→"
                        color: panel.dim
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.body
                      }

                      Text {
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        text: Model.plain(ruleRow.modelData.replacement)
                        color: panel.foreground
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.body
                        elide: Text.ElideRight
                      }

                      Text {
                        textFormat: Text.PlainText
                        visible: ruleRow.modelData.caseSensitive === true
                        text: strings.t("rules.caseSensitive", "case")
                        color: panel.dim
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.bodySmall
                      }
                    }
                  }
                }
              }

              // -- status page: every area without a route ------------------
              Column {
                objectName: "areaStatusPage"
                visible: panel.area !== "dictionary"
                width: mainColumn.width
                spacing: Style.space(8)

                Text {
                  objectName: "areaTitle"
                  textFormat: Text.PlainText
                  text: panel.areaLabel
                  color: panel.foreground
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.title
                  font.weight: Font.DemiBold
                }

                Rectangle {
                  objectName: "areaStatusBadge"
                  width: badgeLabel.implicitWidth + Style.space(12)
                  height: badgeLabel.implicitHeight + Style.space(6)
                  radius: Style.cornerRadius
                  color: "transparent"
                  border.width: 1
                  border.color: panel.accent

                  Text {
                    id: badgeLabel
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: strings.t("status.notLinked", "Not remotely configurable today")
                    color: panel.accent
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    font.weight: Font.DemiBold
                  }
                }

                Text {
                  textFormat: Text.PlainText
                  width: parent.width
                  text: strings.t("status.reason", "FluidVoice 1.6.15's Local API has no read or write route for this area. Change this setting locally on the Mac, in FluidVoice's own settings.")
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                Text {
                  objectName: "areaHintText"
                  textFormat: Text.PlainText
                  visible: panel.areaHint !== ""
                  width: parent.width
                  text: panel.areaHint
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                PanelSeparator { width: parent.width; foreground: panel.foreground }

                Text {
                  objectName: "areaNotesHeader"
                  textFormat: Text.PlainText
                  visible: panel.shownNotes.length > 0
                  width: parent.width
                  text: strings.t("notes.header", "Known native settings (source information, FluidVoice 1.6.15)")
                  color: panel.foreground
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  font.weight: Font.DemiBold
                  wrapMode: Text.WordWrap
                }

                Column {
                  width: parent.width
                  spacing: Style.space(6)

                  Repeater {
                    model: panel.shownNotes

                    delegate: Column {
                      required property var modelData

                      width: parent.width
                      spacing: 2

                      Text {
                        textFormat: Text.PlainText
                        width: parent.width
                        text: Model.plain(modelData.label)
                        color: panel.foreground
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.body
                        elide: Text.ElideRight
                      }

                      Text {
                        textFormat: Text.PlainText
                        width: parent.width
                        text: Model.plain(modelData.detail)
                        color: panel.dim
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.bodySmall
                        wrapMode: Text.WordWrap
                      }

                      Text {
                        textFormat: Text.PlainText
                        width: parent.width
                        text: Model.plain(modelData.source)
                        color: panel.dim
                        font.family: panel.fontFamily
                        font.pixelSize: Style.font.bodySmall
                        elide: Text.ElideRight
                      }
                    }
                  }
                }

                Text {
                  objectName: "areaSearchEmpty"
                  textFormat: Text.PlainText
                  visible: panel.areaSearchEmpty
                  width: parent.width
                  text: strings.t("notes.empty", "No entry in this area matches the search.")
                  color: panel.dim
                  font.family: panel.fontFamily
                  font.pixelSize: Style.font.body
                  horizontalAlignment: Text.AlignHCenter
                }
              }

            }
          }

          // -- footer: the review basket toggle -----------------------------
          RowLayout {
            width: parent.width
            spacing: Style.space(8)

            Button {
              objectName: "reviewToggle"
              text: strings.t("review.open", "Review changes")
                + (panel.basketCount > 0 ? " (" + panel.basketCount + ")" : "")
              onFocusChanged: if (focus) panel.editFocusField = ""
              fontSize: Style.font.bodySmall
              selected: panel.reviewOpen
              foreground: panel.foreground
              fontFamily: panel.fontFamily
              onClicked: panel.reviewOpen = !panel.reviewOpen
            }

            Item { Layout.fillWidth: true }
          }

          // -- footer: the endpoint -----------------------------------------
          Text {
            textFormat: Text.PlainText
            width: parent.width
            text: fv.busy
              ? strings.t("footer.busy", "Talking to FluidVoice…")
              : strings.t("footer.endpoint", "Endpoint") + ": " + Model.plain(fv.endpoint)
            color: panel.dim
            font.family: panel.fontFamily
            font.pixelSize: Style.font.bodySmall
            elide: Text.ElideMiddle
          }

          // -- review basket (Design B): what the forms hold, nothing more --
          Column {
            objectName: "reviewPanel"
            visible: panel.reviewOpen
            width: parent.width
            spacing: Style.space(6)

            PanelSectionHeader {
              text: strings.t("review.title", "Review basket")
              foreground: panel.foreground
              fontFamily: panel.fontFamily
            }

            Text {
              objectName: "reviewEmpty"
              textFormat: Text.PlainText
              visible: panel.basketCount === 0
              width: parent.width
              text: strings.t("review.empty", "No changes planned.")
              color: panel.dim
              font.family: panel.fontFamily
              font.pixelSize: Style.font.bodySmall
            }

            Column {
              width: parent.width
              spacing: Style.space(4)

              Repeater {
                model: panel.basket

                delegate: RowLayout {
                  required property var modelData

                  width: parent.width
                  spacing: Style.space(6)

                  Text {
                    textFormat: Text.PlainText
                    text: modelData.kind === "add"
                      ? strings.t("review.kind.add", "New word")
                      : strings.t("review.kind.edit", "Edit")
                    color: panel.dim
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.bodySmall
                  }

                  Text {
                    Layout.fillWidth: true
                    textFormat: Text.PlainText
                    text: Model.plain(modelData.word)
                    color: panel.foreground
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.body
                    elide: Text.ElideRight
                  }

                  Text {
                    textFormat: Text.PlainText
                    text: Model.plain(modelData.detail)
                    color: panel.dim
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    elide: Text.ElideRight
                  }

                  Text {
                    textFormat: Text.PlainText
                    text: modelData.state === "sending"
                      ? strings.t("review.state.sending", "being applied…")
                      : strings.t("review.state.draft", "draft")
                    color: panel.accent
                    font.family: panel.fontFamily
                    font.pixelSize: Style.font.bodySmall
                  }
                }
              }
            }

            Text {
              textFormat: Text.PlainText
              width: parent.width
              text: strings.t("review.hint", "The basket collects what the dictionary forms hold. Saving or adding in a form applies it; deleting asks for confirmation. Replacements stay read-only, and nothing here writes to FluidVoice by itself.")
              color: panel.dim
              font.family: panel.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }
          }

        }
      }

      // Deleting a word rewrites the whole list, so it asks first.
      ConfirmDialog {
        id: deleteConfirm
        anchors.fill: parent
        z: 10
        opened: panel.deleteTarget !== ""
        message: strings.t("delete.confirm", "Delete this word from FluidVoice's dictionary?\n\n%1").arg(Model.plain(panel.deleteTarget))
        confirmText: strings.t("action.delete", "Delete")
        cancelText: strings.t("action.cancel", "Cancel")
        foreground: panel.foreground
        fontFamily: panel.fontFamily
        onConfirmed: {
          var text = panel.deleteTarget
          panel.deleteTarget = ""
          if (text !== "") fv.deleteWord(text)
        }
        onCanceled: panel.deleteTarget = ""
      }
    }
  }

}