---
status: approved
issue: 118
author: olafkfreund
---

# Intent for support opt-in OCR language packs

## Problem

The pinned Tesseract package ships English. Users working with another locale can get empty or inaccurate OCR results even when a region is captured correctly.

## Proposed outcome

Users can enable the recognition languages they need and see which ones are available. The default installation continues to use the English-only model files.

## Affected users and systems

Nix packaging, the OCR tool and CLI, diagnostics, and users of non-English desktop applications.

## Constraints

Validate each requested language against installed models. Preserve capture privacy checks, input coordinate mapping, and output limits. Verify with a synthetic image in a non-English language.

## Open questions

Choose whether language selection belongs in the call, in installation configuration, or both.
