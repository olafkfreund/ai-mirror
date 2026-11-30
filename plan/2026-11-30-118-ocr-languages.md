---
status: approved
issue: 118
spec: spec/2026-11-30-118-ocr-languages.md
coders:
  1: "codex — select and validate the effective recognition language"
  2: "codex — make additional models opt-in in Nix"
  3: "agy — prove a real non-English case"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Allow one installed OCR language per call

Keep the default English Tesseract build. Add explicit selection of one installed language through the CLI and MCP, an opt-in Home Manager model list, and read-only language diagnostics. Keep screenshot privacy, geometry and result limits.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Select and validate the effective recognition language.** In ocr.py around _recognise and read (lines 68 and 85), resolve the Tesseract program once for both installed-language enumeration and OCR execution. Use bounded --list-langs, validate the optional single language against the effective models and reject invalid or missing language identifiers with a useful error. Use the validated value as one -l argument. Preserve English behavior when omitted and retain existing privacy checks, capture timeouts, crop and output handling. Pass the value through api.py run (lines 292–310), mcp.py TOOLS (line 85), and the CLI OCR parser near cli.py line 62. Have api.py doctor (line 145) report installed languages using the same resolver. Unit-test missing tools, absent languages, invalid characters, default argv and explicit language argv.
   Verify with `python3 -m unittest tests.test_rdp tests.test_ocr_languages`.
   Trap. The configured engine and model path must agree with doctor.
2. **Make additional models opt-in in Nix.** At flake.nix Tesseract and package definitions (lines 36–59) and Home Manager option/config (lines 98–133), use one package builder parameterized by the configured language list. Keep eng in every configured package and preserve an English-only package output by default. Avoid PATH ambiguity between the selected packaged engine and diagnostic calls. Ensure the Home Manager selected package is also the one called from its plugin and generated integration if they invoke ai-mirror. Verify an English-only and an English/German module evaluation and build. Avoid adding a language pack for users who never enable one.
   Verify with `nix flake check`.
   Trap. Keep English as the default and retain the selected package in the plugin wrapper.
3. **Prove a real non-English case.** Add a reproducible non-English OCR assertion using a synthetic German image with diacritics and the pinned package. Check returned text and layout-pixel boxes under a stubbed capture origin using the real engine. Keep images and logs synthetic. Update docs/usage.md and README.md to describe selection, available models, and default closure. Use existing test patterns in tests/test_rdp.py and keep the Nix CI OCR check isolated.
   Verify with `nix build .#checks.x86_64-linux.ocr-de`.
   Trap. The default test environment has English models only.

## Implementation boundaries

- The CLI flag is `--language`, the MCP argument is `language`, and diagnostics use `ocr_languages`. Accept one installed trained-data model of at most 40 characters matching `[A-Za-z0-9][A-Za-z0-9_-]*`, excluding `osd`. Reject empty strings, options, whitespace and combined models. Bound engine enumeration to two seconds and 64 KiB, parse language rows on stdout, and report a diagnostic on failure.

- Expose `programs.ai-mirror.ocr.languages` as a list of strings. Default to English and deduplicate `eng` across user and default entries. Use the resolved Nix executable and an explicit packaged data directory so ambient PATH or TESSDATA_PREFIX does not change availability. Unknown packaged models must fail evaluation or build with a clear model name. Source checkouts continue to use the effective local engine.

- Run the German fixture in a dedicated Nix check that selects `deu`. Keep normal unit tests independent of installed non-English data. Verify the default closure with `nix path-info -r .#ai-mirror` plus the selected engine's `--list-langs`. Use one fixture for schema validation and one for the actual German text/geometry.

## Tests

Run the Python suite and nix flake check, build both package variants, and verify doctor and OCR agree about available languages for each. Confirm the default closure includes no new model files.

## Rollback

Remove the optional language list or set it to English before reverting the package. Calls with no language keep their existing contract.
