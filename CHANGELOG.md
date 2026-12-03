# Changelog

## Public edition

- Branded the app as PostStudio by KeRnWS and introduced a new color palette.
- Localized the interface, sample, and documentation in English.
- Added a sample echo request, local demo server, quickstart, and screenshots.
- Published the source under Apache License 2.0.
- Fixed a browser startup delay while enabling DevTools events.

## 1.1.0 — 2026-11-12

- Added browser mode for a separate Microsoft Edge or Google Chrome profile. It can display, pause, edit, forward, or block matching requests and save them to the library.
- Added optional Windows DPAPI storage for recognized credential fields. Saved test cases and value sets omit those fields. Templates and run data can contain plaintext.
- Preserved form values and the library selection while saving or editing a request.
- Fixed test case selection, hidden buttons in small windows, the history tab shortcut, and timeout analysis.
- Used the selected HTTP method when sending a request.
- Imported compatible JSON files from the application folder on first launch.

## 1.0.0 — 2026-11-12

- Added request imports for tool configurations, tool schemas, cURL, raw HTTP requests, and JSON bodies.
- Generated form fields and a checklist from placeholders, schema parameters, and empty body fields.
- Added a template editor, request preview, response timings, and analysis.
- Stored requests, named test cases, and run history in a local SQLite library.
- Added a standalone Windows executable build.
