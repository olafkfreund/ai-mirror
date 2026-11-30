---
status: approved
issue: 103
author: olafkfreund
---

# Intent: Short, requested desktop audio

## Problem

An agent can operate a desktop app but cannot tell whether it produced audible output. A completion cue or a short playback sample may be the only evidence that an action worked.

## Proposed outcome

When the user requests it, the agent holding control can listen to one short sample of desktop playback. The desktop indicates capture visibly. Revoking control stops capture and discards the in-flight sample.

## Affected users and systems

The user and agent sharing the desktop, ai-mirror's control and indicator, and the desktop's playback audio.

## Constraints

- Bind the request to the current control holder and generation. Recheck the grant before delivery.
- Bound each request by duration and size. Keep audio only for the request, in memory.
- The desktop playback mix can include other apps and calls. The indicator must make it clear when that playback is being captured.
- If microphone support is pursued, require separate explicit consent.

## Open questions

- Which real playback or completion cue should serve as the first acceptance case?
- Should the first delivery cover desktop playback only? The proposed first step is a desktop sample. Microphone capture, transcription and speech output each need a use case and a scope decision.
