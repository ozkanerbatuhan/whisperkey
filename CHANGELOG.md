# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Add German, Spanish, French and Portuguese voice commands (#273, #274, #275, #276)
- Add an optional `max_duration` limit for key-started dictation; `0` keeps recordings unlimited (#240)
- Test Windows clipboard text round trips on GitHub-hosted runners (#63)
- Offer every Whisper language in Settings (#256)
- Warn when a setting name in `config.json` does not exist (#255)
- Read short Markdown tables row by row instead of dropping them (#257)
- Wrap long subtitle cues into two lines (#242)
- Wrap long Chinese and Japanese subtitle cues without spaces (#261)
- Turn spoken punctuation on in Settings (#221)
- Add opt-in spoken punctuation for English and Turkish dictation (#212)
- Split exported subtitles using word timestamps (#210)
- Write timed SRT and WebVTT subtitles from file transcriptions (#207)
- Edit the initial prompt and word replacements in Settings (#202)
- Show first-run Whisper model download progress in the overlay and console (#197)
- Detect microphones connected after WhisperKey starts (#187)
- Print the version and exit before the app starts (#179)
- Expand wildcard paths for batch transcription (#151)
- ci: add Python 3.11 to the test matrix and classifiers (#137)
- Apply user-defined whole-word corrections after dictation cleanup (#127)
- feat(voice): add timeouts to voice-command dictation (#122)
- feat(voice): rate-limit voice-command dictation triggers (#121)
- Warn when multiple actions share a keyboard shortcut (#119)
- feat(output): optional Claude Desktop dictation target (#95)
- feat: add Polish voice command support (#86)
- ci: add Python 3.13 and 3.14 support (#83)

### Changed

- Move Paste again and slow shortcut work off the keyboard hook (#200)
- chore: move soundfile to dev extra (#174)
- refactor: move whole-utterance matching into templates (#96)

### Fixed

- Keep pasted dictation out of Windows clipboard history and the cloud clipboard (#241)
- Say "file not found" instead of continuing the old text after a switch to a missing read-aloud file (#260)
- Print one line instead of a traceback when `--selftest` cannot read the file (#263)
- Keep ordinal numbers with the following lowercase word when splitting read-aloud sentences (#224)
- Read short Markdown tables inside blockquotes, including nested quotes, and drop oversized quoted tables (#259)
- Prevent `--force` from replacing subtitles already written earlier in the same batch (#262)
- Stop hands-free dictation in steady room noise (#223)
- Say when there is nothing to read aloud (#254)
- Leave the running config unchanged when Settings rejects a value (#253)
- Apply the read-aloud file and speed from Settings without a restart (#252)
- Report a missing voice model or microphone and show voice commands as off until they are switched on again (#245)
- Keep the tray tooltip current when status messages are long or multiline (#249)
- Skip FTP and file URLs when reading text aloud (#248)
- Report stream errors when resuming or replaying read-aloud text instead of getting stuck (#250)
- Refresh the recognizer when voice phrases change while idle (#244)
- Keep dictation tails unless a spoken command stopped recording (#243)
- Show the configured silence and the real dictation target in the voice commands dialog (#246)
- Check the language code of `--transcribe` before loading the model, and accept uppercase codes (#251)
- Validate Whisper language codes when loading settings (#220)
- Preserve a broken config.json before defaults overwrite it (#219)
- Load a single voice phrase as one command and warn on unknown actions (#218)
- Warn when two voice commands share a phrase, in Settings and at start (#247)
- Preserve clipboard formats when pasting dictation (#211)
- Stop waiting when the engine exits during startup (#209)
- Play bundled feedback WAVs without blocking (#205)
- Recover from unknown configured hotkeys (#204)
- Keep dictation running after a delivery error (#203)
- Keep active dictation intact when saving settings (#201)
- Report engine worker exits during model loading and clean up the process (#199)
- Place the recording overlay and tray panel on the correct monitor (#198)
- fix(reading): drop leading YAML front matter before reading aloud (#186)
- Skip Markdown tables without leading pipes during read-aloud (#185)
- Filter trailing multilingual Whisper credits, outros and audio tags (#184)
- fix(reading): normalize left, long and bidirectional arrows (#183)
- fix(reading): keep list continuations and nested lists after blank lines (#182)
- Keep the sentence mark after a removed URL (#181)
- Read links whose path looks like an HTML tag (#180)
- Split read-aloud sentences at Chinese, Japanese and Hindi punctuation (#178)
- Keep page, volume and section references in one sentence (#177)
- Keep read-aloud idle when the Piper voice cannot be opened (#176)
- fix(speaker): decode UTF-16, UTF-8 BOM, and ANSI source files (#175)
- Validate device, precision, output and shortcuts on config load (#157)
- fix(cli): clean transcriptions by default and support --raw (#156)
- Fix CLI audio decoding and resampling (#155)
- Handle help and invalid CLI arguments before starting the tray app (#154)
- Range-check voice timeouts, voice limits, samplerate and overlay_offset (#153)
- fix(config): share the number range check between load and Settings (#152)
- Strip asterisk emphasis that sits inside a word (#141)
- Filter English subscribe outros only at sentence boundaries (#140)
- Keep read-aloud sentences together after an ellipsis before lowercase text (#139)
- fix(hotkeys): title-case short word keys in pretty() (#135) (#138)
- Reject bare printable and editing keys in global shortcut validation (#130)
- Release configured shortcut keys before paste and repaste (#129)
- Keep defaults and warn on mistyped configuration values (#128)
- Drop LaTeX math from read-aloud text (#126)
- Read highlighted text, subscripts and superscripts without Markdown markers (#125)
- Capitalize each word in multiword shortcut names (#124)
- Skip emoji shortcodes when preparing text for read-aloud (#123)
- Fix leading colons in Markdown definition lists (#120)
- fix: reject shortcuts with two main keys or empty parts (#118)
- Remove trailing English and Turkish sound tags from dictation (#117)
- Load settings from UTF-8 files with a byte order mark (#116)
- fix(reading): strip closing ATX heading markers (#115)
- Keep defaults for out-of-range numeric settings (#113)
- Read GitHub alerts as labels at the start of a blockquote (#112)
- fix(paster): free clipboard handle on failure and guard GlobalLock NULL (#98)
- Skip bare www addresses during read-aloud cleanup (#97)
- fix(engine): fall back to CPU on CUDA failures (#93)
- Strip trailing music notes and silence tags from dictation (#92)
- Replace config.json atomically after writing settings (#91)
- Skip Markdown hard-break backslashes in read-aloud text (#89)
- fix(reading): strip nested blockquote markers (#88)
- Keep combining marks attached to words in voice commands (#87)
- Use default settings when config.json contains a non-object value (#84)

## [0.1.0] - 2026-12-20

First release on PyPI.

### Added

- docs: add CODE_OF_CONDUCT.md and link from CONTRIBUTING.md (#69)
- Test config loading with malformed files and round-trip settings (#10)

### Fixed

- Honor the copy_modifier setting instead of hard-coding Ctrl (#68)
- Fix backslash-escaped ASCII punctuation in read-aloud text (#42) (#46)
- Skip parenthesis-style ordered list markers in read-aloud text (#45)
- Keep words separate across block HTML tags during read-aloud (#44)
- Skip Markdown thematic breaks in read-aloud text and chapters (#40)
- fix(reading): drop indented code blocks from read-aloud text (#39)
- Read setext headings as chapters and drop their underlines (#38)
- Read Markdown reference links as their labels and skip definitions (#37)
- fix(reading): drop angle-bracket autolinks (#36)
- Handle balanced parentheses in Markdown link and image URLs (#35)
- fix(reading): keep titles and reference abbreviations in sentences (#34)
- Skip tilde and unfinished code fences in read-aloud text and chapters (#33)
- fix(reading): keep dotted abbreviations in sentences (#24)
- Drop task-list checkboxes and footnote markers before reading aloud (#23)
- Drop inline HTML tags and comments, decode entities before reading aloud (#22)
- Read image markdown as its alt text, without the leading "!" (#20)
- Match uppercase Whisper subtitle credits (#19)
- Avoid repeating chapter headings after a leading newline (#18)
- Keep abbreviations and initials together during read-aloud (#9)
- Preserve multiplication signs and separate snake_case words in read-aloud text (#8)

[Unreleased]: https://github.com/ozkanerbatuhan/whisperkey/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/ozkanerbatuhan/whisperkey/releases/tag/v0.1.0
