# Native baked clip audio reference

Generate an original two-machine project in a new folder:

    python -B make_reference.py D:/work/ClipAudio

Build and verify it using the existing native editor and your existing
compatible D3D11 Release, then restore and use Start WindsBay Project.ps1.
The generator includes no engine binary or third-party WAV. It authors two
original PCM tones and generated frames using the regular project tools.

Press E through the stock interaction control to engage the left mechanism.
A small project extension projects this switch into an ordinary scene zone. The short zone entry sound is the original edge cue. The
binding on \`main-cog\` starts its longer cue only when the baked alternate
clip reaches \`cog-lock\`; the other object has the exact same event but no
sound binding. Press E again to disengage the left mechanism and return to its idle clip. As with other one-shots, a new matched event replaces that exact cue's
voice; the current cue may finish after changing clip state. Unloading the
whole scene stops all its owned voices, not independent engine audio.

No promise of speaker output is made by muted QA. This is native short PCM
events, not spatial audio, fades, streaming or a sound designer application.
