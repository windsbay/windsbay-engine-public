# WindsBay Engine

This repository publishes a development snapshot of the WindsBay Engine native runtime, the WindsBay editor, and the engine's asset-import utilities. It is not a game release. The native engine derives from [Storm Engine](https://github.com/storm-devs/storm-engine).

The native Windows renderer uses D3D11. The source snapshot is not a self-contained, tested build. It does not include third-party SDK payloads, binary materials, private telemetry configuration, game resources, or the separately developed Charlies Godot game. FMOD and other external dependencies must be obtained separately under their own terms. The legacy non-Windows D3DX compatibility implementation is excluded pending a provenance and licensing review. Historic upstream instructions may not describe the current WindsBay runtime.

See [LICENSE.txt](LICENSE.txt) for the existing GNU GPL v3 text. Retained third-party source files carry their existing copyright and license notices.

## Opt-in reproducibility profile for Windows PCM

For the tested Windows x64 Release configuration, add
`-DWINDSBAY_MSVC_RELEASE_REPRO=ON` to the existing CMake configure command.
This opt-in requires MSVC 19.44.35228 and the SDL PCM configuration. Leave it
off for ordinary builds. Keep the same verified dependency graph and the same
native build watermark when comparing clean outputs from different roots.

The profile retains source-relative diagnostic filenames, complete PDB
generation and existing compiler/linker optimizations. The PE records only
the PDB basename. Compare the raw PE hashes: handling paths does not make
the PDB files themselves byte-reproducible, attest different toolchain or
dependency versions, or qualify a binary for guarded packaging.
