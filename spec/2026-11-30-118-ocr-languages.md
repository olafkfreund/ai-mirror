---
status: approved
issue: 118
intent: intent/2026-11-30-118-ocr-languages.md
---

# Optional OCR language models

## Design

Keep English as the default. Add validated optional language selection to the CLI and MCP OCR call and expose which models the selected Tesseract executable can load through `doctor`. Package the selected trained-data models through the existing Nix override. Expose an opt-in Home Manager language list using the same package code as the default build. Preserve existing English invocation when no language is requested.

Use one selected language per call in the first delivery. Validate against the effective engine's installed languages and give an actionable error for missing models. Resolve the engine consistently so the reported languages, available data and actual invocation agree. Keep region and window checks, sensitive capture refusal, geometry, and result limits unchanged.

[Tesseract language data](https://tesseract-ocr.github.io/tessdoc/Data-Files-in-different-versions.html)

## Alternatives rejected

Bundling every language would grow the default closure. Automatic language detection would add ambiguity and compute cost to short UI labels.

## Risks

Nix installations can prefer executables on PATH. Diagnostics and OCR need to use the same executable. Different model versions may recognize short strings differently.

## Verification

Test the default English path, a missing model, invalid language values, and a configured non-English model. Use a synthetic German language image with diacritics and verify both text and box mapping. Compare default package inputs with the existing closure.
