# Building the eSpeak BR NVDA Add-on

This guide explains how to validate, compile, and package the eSpeak BR `.nvda-addon` archive locally using [`build.py`](../build.py).

For automated GitHub Actions builds and publishing releases, see [`RELEASE.md`](RELEASE.md).

## Contents

- [Build Modes at a Glance](#build-modes-at-a-glance)
- [Option 1: Full Build from Source on Linux (Windows x64 Cross-Compile)](#option-1-full-build-from-source-on-linux-windows-x64-cross-compile)
- [Option 2: Native Build on Windows (x64)](#option-2-native-build-on-windows-x64)
- [Option 3: Validate Only or Repackage Without Recompiling](#option-3-validate-only-or-repackage-without-recompiling)
- [Setting the Version Number](#setting-the-version-number)
- [CLI Options Reference](#cli-options-reference)
- [Package Output & Structure](#package-output--structure)
- [Installing in NVDA](#installing-in-nvda)
- [Troubleshooting](#troubleshooting)

---

## Build Modes at a Glance

| Mode | Host OS | Required Tools | Compiles `espeak-br`? | Runs CTest + DLL Smoke Test? |
| --- | --- | --- | --- | --- |
| Full cross-compile | Linux | Python 3.9+, CMake, `gcc`, `mingw-w64` | Yes (Windows x64 DLL + data) | PE32+ header & data checks |
| Full native build | Windows x64 | Python 3.9+, CMake, Visual Studio (C++) | Yes (Windows x64 DLL + data) | Yes (`--run-tests` + live `ctypes` test) |
| Validate / repackage locally | Any | Python 3.9+ (stdlib only) | No (`--check-only`, or repackage after `--sync-addon`) | Manifest, docs & Python AST checks |

> `build.py` uses only the Python standard library—no `pip` dependencies or virtual environments are required.

---

## Option 1: Full Build from Source on Linux (Windows x64 Cross-Compile)

This compiles a fresh 64-bit Windows `espeak-ng.dll` and `espeak-ng-data/` directly from the `espeak-br/` submodule and packages everything into `dist/eSpeakBR-<version>.nvda-addon` without modifying files inside `addon/`.

### 1. Install build tools (Debian / Ubuntu)

```bash
sudo apt-get update
sudo apt-get install -y cmake gcc mingw-w64
```

### 2. Initialize submodules (`espeak-br` and `sonic`)

On a fresh clone (or if `espeak-br/` or `sonic/` are empty):

```bash
git submodule update --init --recursive
```

### 3. Compile and package

`build.py` automatically compiles the `sonic/` submodule (`libsonic`) for NVDA **Rate Boost** (>450 WPM):

```bash
python3 build.py --compile-espeak
```

*(Pass `--no-sonic` if you explicitly want to compile without `libsonic`.)*

**What happens during the build:**
1. Validates [`addon/manifest.ini`](../addon/manifest.ini), localized manifests, `docFileName`, and Python syntax first (fail-fast).
2. Builds a minimal native Linux `espeak-ng` binary in `build/espeak-win64/native/` solely to compile intonations, phonemes, and dictionaries.
3. Compiles `libsonic.a` from `sonic/` (unless `--no-sonic` is passed) and cross-compiles `espeak-ng.dll` (PE32+ x86-64, statically linked) + `espeak-ng-data/` into `build/espeak-win64/win64/`.
4. Verifies the PE32+ x86-64 DLL header and required `espeak-ng-data` files.
5. Atomically writes `dist/eSpeakBR-<version>.nvda-addon`, verifies ZIP integrity, and prints the SHA-256 checksum.

---

## Option 2: Native Build on Windows (x64)

Requires Python 3.9+, CMake, and Visual Studio (with the **Desktop development with C++** workload).

```powershell
git submodule update --init --recursive
python build.py --compile-espeak --run-tests
```

On 64-bit Windows, this builds `espeak-ng.dll` with MSVC x64 and the static C runtime (`/MT`), runs eSpeak NG's CTest unit test suite (`--run-tests`), and executes an isolated `ctypes` smoke test that loads `espeak-ng.dll`, checks all 12 exports used by NVDA, selects `pt-br`, and synthesizes `"Olá, mundo!"` at `600 WPM`.

---

## Option 3: Validate Only or Repackage Without Recompiling

Compiled `espeak-ng.dll` and `espeak-ng-data/` are not tracked in Git. On a fresh checkout, you can run fast validation checks (manifest, localized manifests, `docFileName`, and Python syntax) without compiling eSpeak NG:

```bash
python3 build.py --check-only
```

If you have previously synced compiled binaries into `addon/synthDrivers/` using `python3 build.py --compile-espeak --sync-addon` (these paths are gitignored), you can repackage after editing Python or manifest files without recompiling:

```bash
python3 build.py
```

---

## Setting the Version Number

The build version is read directly from the `version` field in [`addon/manifest.ini`](../addon/manifest.ini):

```ini
version = "26.12.0"
```

`build.py` uses this value automatically to name the generated package (e.g., `dist/eSpeakBR-26.12.0.nvda-addon`).

When updating `version` field, follow the Ubuntu versioning format: `Year.Month.Patch`, e.g., `"26.03.0"`. Year is short, Month is zero padded, and Patch starts with zero every month. In short, this is the [calendar versioning](https://calver.org/) format: `YY.0M.P`.

When updating NVDA compatibility versions (`minimumNVDAVersion`, `lastTestedNVDAVersion`), follow the NVDA Developer Guide format (`Year.Major` or `Year.Major.Minor`, e.g., `"2026.3"` or `"2026.3.0"`), with `minimumNVDAVersion <= lastTestedNVDAVersion`.

To publish a release on GitHub after updating `version`, see [`RELEASE.md`](RELEASE.md).

---

## CLI Options Reference

| Flag | Requires `--compile-espeak`? | Purpose |
| --- | --- | --- |
| `-o`, `--output-dir <dir>` | No | Directory where `.nvda-addon` is written (default: `./dist`, cannot be inside `addon/`). |
| `--compile-espeak` | — | Compile `espeak-ng.dll` (Windows x64) and `espeak-ng-data/` from `espeak-br/`. |
| `--espeak-src <dir>` | No | Path to the `espeak-br` source tree (default: `./espeak-br`). |
| `--build-dir <dir>` | No | CMake build directory (default: `./build/espeak-win64`). |
| `--sonic-dir <dir>` | Yes | Custom path to `espeak-ng/sonic` source (default: `./sonic` submodule). |
| `--no-sonic` | Yes | Compile without `libsonic` (disables NVDA Rate Boost >450 WPM). |
| `--with-extra-dicts` | Yes | Include extended `ru`/`cmn`/`yue` dictionaries (~11 MB uncompressed; disabled by default). |
| `--run-tests` | Yes | Build and run eSpeak NG's CTest unit test suite on native Windows builds. |
| `--clean-build` | Yes | Delete `--build-dir` before compiling (recommended after updating `espeak-br`). |
| `--sync-addon` | Yes | Also copy freshly compiled `espeak-ng.dll` and `espeak-ng-data/` into `addon/synthDrivers/`. |
| `--generator <name>` | Yes | Explicit CMake generator on Windows (e.g., `Visual Studio 17 2022`, `Ninja`). |
| `--jobs <N>` | No | Parallel CMake build jobs (`>= 1`; defaults to CPU count). |
| `--check-only` | No | Validate metadata, Python syntax, and assets without building the archive. |
| `--expected-version <ver>` | No | Fail if `addon/manifest.ini` `version` does not match `<ver>` (leading `v` ignored). |
| `--github-output` | No | Write build metadata (`addon_path`, `addon_filename`, `addon_name`, `version`, `sha256`) to `$GITHUB_OUTPUT`. |

---

## Package Output & Structure

By default, `build.py` writes `dist/eSpeakBR-<version>.nvda-addon` (leaving `addon/` untouched unless `--sync-addon` is passed). Inside the archive:

```text
eSpeakBR-<version>.nvda-addon
├── COPYING                      # GNU GPLv3 add-on license
├── manifest.ini
├── doc/
│   ├── en/readme.html
│   ├── pt/readme.html
│   └── pt_BR/readme.html
├── locale/
│   ├── pt/manifest.ini
│   └── pt_BR/manifest.ini
├── synthDrivers/
│   ├── espeakbr.py
│   ├── _espeakbr.py
│   ├── espeak-ng.dll            # 64-bit Windows PE32+ DLL
│   └── espeak-ng-data/          # Compiled intonations, phonemes, voices & dicts
└── licenses/
    ├── espeak-ng/COPYING*       # Bundled eSpeak NG license notices
    └── sonic/LICENSE            # Bundled unless --no-sonic is used
```

---

## Installing in NVDA

Copy `dist/eSpeakBR-<version>.nvda-addon` to a Windows machine running 64-bit NVDA (`>= 2026.3.0`) and either:
- Double-click the `.nvda-addon` file, or
- Open **NVDA Menu → Tools → Add-on Store → Install from external source** and select the file.

---

## Troubleshooting

- **`Can't read dictionary file: '.../<lang>_dict'` during dictionary compilation**: Normal upstream eSpeak NG output on a clean build—`espeak-ng --compile=<lang>` tries to load the existing `<lang>_dict` before generating it. As long as `build.py` exits with code `0` and prints `Built: ...`, all dictionaries compiled successfully.
- **`Required tool 'x86_64-w64-mingw32-gcc' not found on PATH`**: On Linux, install the MinGW-w64 cross-compiler before running `--compile-espeak` (`sudo apt-get update && sudo apt-get install -y cmake gcc mingw-w64` on Debian/Ubuntu).
- **`eSpeak source not found` or `sonic.c and sonic.h not found`**: Initialize the Git submodules with `git submodule update --init --recursive`.
- **Stale build or dictionary files after updating `espeak-br`**: Re-run with `--clean-build` so CMake reconfigures and rebuilds `espeak-ng-data/` cleanly.
- **`WARNING: Building without libsonic`**: Only shown when `--no-sonic` is passed; NVDA's Rate Boost (>450 WPM) requires `libsonic` (enabled by default via the `sonic/` submodule).
- **Windows `CMAKE_GENERATOR=Ninja` conflicts**: `build.py` automatically detects non-Visual-Studio generators via `CMAKE_GENERATOR` (or `--generator`) and avoids passing Visual Studio's `-A x64` flag. If building with Ninja on Windows, run from an **x64 Native Tools Command Prompt for VS**.
- **Manifest UTF-8 BOM error**: Save `addon/manifest.ini` and `addon/locale/*/manifest.ini` as plain UTF-8 without BOM.
- **Inspecting a built package**: You can double-check the generated archive contents and integrity anytime with `python3 -m zipfile -l dist/eSpeakBR-<version>.nvda-addon` and `python3 -m zipfile -t dist/eSpeakBR-<version>.nvda-addon`.
