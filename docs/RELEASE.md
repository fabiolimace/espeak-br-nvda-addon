# Releasing the eSpeak BR NVDA Add-on via GitHub Actions

This guide explains how to build, test, and publish new releases of the eSpeak BR NVDA add-on automatically using GitHub Actions ([`.github/workflows/build.yml`](../.github/workflows/build.yml)) and [`build.py`](../build.py).

For local building instructions, see [`BUILD.md`](BUILD.md).

## Contents

- [Release Pipeline Overview](#release-pipeline-overview)
- [Workflow Triggers & Permissions](#workflow-triggers--permissions)
- [Pre-Release Checklist](#pre-release-checklist)
- [What Happens Inside Each Job](#what-happens-inside-each-job)
- [Versioning & NVDA Compatibility](#versioning--nvda-compatibility)
- [Step-by-Step Release Process](#step-by-step-release-process)
- [Manual Test Builds (Without Releasing)](#manual-test-builds-without-releasing)
- [Common Pitfalls & Troubleshooting](#common-pitfalls--troubleshooting)

---

## Release Pipeline Overview

```mermaid
flowchart LR
    A["Push tag v*"] --> B["build (windows-latest)"]
    B --> C["Pre-build checks & version match"]
    C --> D["Compile sonic + espeak-br (x64)"]
    D --> E["CTest + Windows DLL smoke test"]
    E --> F["Package .nvda-addon & upload artifact"]
    F --> G["release (ubuntu-latest)"]
    G --> H["Create or update GitHub Release"]
```

---

## Workflow Triggers & Permissions

[`.github/workflows/build.yml`](../.github/workflows/build.yml) responds to four events:

| Trigger | Runs `build` job? | Runs `release` job? | Typical use |
| --- | --- | --- | --- |
| Push to `main` | Yes | No | Verify commits and produce a downloadable test `.nvda-addon` artifact |
| Pull request to `main` | Yes | No | Validate PRs before merging (superseded PR runs are auto-cancelled) |
| Manual **Run workflow** (`workflow_dispatch`) | Yes | No | Trigger a fresh build on demand from the GitHub Actions UI |
| Push tag matching `v*` (e.g., `v26.12.1`) | Yes (enforces version match) | Yes | Build and publish an official GitHub Release (never auto-cancelled) |

**Permissions**: No personal access token or custom repository secrets are required. The workflow uses GitHub's built-in `GITHUB_TOKEN`, with `contents: read` at the top level and `contents: write` scoped exclusively to the `release` job. Ensure GitHub Actions is enabled under **Settings → Actions → General**.

---

## Pre-Release Checklist

Before creating a release tag:

- [ ] Any new commits in `espeak-br/` are already pushed to `https://github.com/fabiolimace/espeak-br`.
- [ ] The `espeak-br` submodule pointer in this repo is committed (`git submodule status` shows no `+` or `-` prefix).
- [ ] `version`, `minimumNVDAVersion`, and `lastTestedNVDAVersion` in [`addon/manifest.ini`](../addon/manifest.ini) are up to date.
- [ ] The `main` branch build artifact from GitHub Actions has been downloaded and tested in 64-bit NVDA.
- [ ] The planned Git tag matches `v<version>` in `addon/manifest.ini` (e.g., `v26.12.1` for `version = "26.12.1"`).

---

## What Happens Inside Each Job

### Job 1: `build` (`windows-latest`)

1. **Checkout code & dependencies**:
   - Checks out this repository along with both the `espeak-br/` and `sonic/` submodules (`submodules: recursive`) at the exact commits recorded in Git.
2. **Pre-build validation (fail-fast)**:
   - [`build.py`](../build.py) validates [`addon/manifest.ini`](../addon/manifest.ini) (required fields, UTF-8 without BOM, 2/3-part NVDA version bounds), localized manifests (`addon/locale/*/manifest.ini`), and Python syntax.
   - On `v*` tags, it passes `--expected-version` so a mismatch between the tag and `manifest.ini` fails within seconds—before CMake starts.
3. **Compile eSpeak BR for Windows 64-bit**:
   - Compiles `sonic.lib` as a 64-bit static MSVC library (`/MT`).
   - Configures and compiles `espeak-br` with CMake + MSVC x64 (`MultiThreaded` static runtime, `BUILD_SHARED_LIBS=ON`, `USE_LIBSONIC=ON`, `USE_KLATT=ON`, `USE_SPEECHPLAYER=ON`, `USE_ASYNC=OFF`, extended `ru`/`cmn`/`yue` dictionaries disabled).
   - Generates `espeak-ng.dll` and compiles `espeak-ng-data/` (intonations, phonemes, and all language dictionaries).
4. **Automated testing**:
   - Runs `ctest` on eSpeak NG's compiled C unit tests (`--run-tests`).
   - Verifies `espeak-ng.dll` has a valid PE32+ x86-64 DLL header.
   - Runs an isolated 64-bit Windows `ctypes` smoke test that loads `espeak-ng.dll`, checks all 12 exports used by [`addon/synthDrivers/_espeakbr.py`](../addon/synthDrivers/_espeakbr.py), initializes against `espeak-ng-data`, selects `pt-br`, and synthesizes `"Olá, mundo!"` at `600 WPM` (verifying both synthesis and `libsonic`).
5. **Package & upload artifact**:
   - Atomically builds `dist/eSpeakBR-<version>.nvda-addon` using the freshly compiled DLL and data, bundles third-party license notices under `licenses/`, checks ZIP integrity, prints the SHA-256 checksum, and uploads the `.nvda-addon` file as a workflow artifact.

### Job 2: `release` (`ubuntu-latest`, only on `v*` tags)

1. Downloads the verified `eSpeakBR-<version>.nvda-addon` artifact produced by the `build` job.
2. Publishes via the GitHub CLI (`gh release`):
   - **If no GitHub Release exists for that tag yet**: creates a new release titled `eSpeakBR <version>` with auto-generated release notes (`--generate-notes`) and attaches the `.nvda-addon` file.
   - **If a release already exists for that tag**: attaches or replaces the `.nvda-addon` asset (`--clobber`) while preserving your existing release title and description.

---

## Versioning & NVDA Compatibility

- **Add-on version (`version`)**: Uses [calendar-style versioning](https://calver.org/) (`YY.0M.P`, e.g., `26.12.0`), ideally matching the corresponding `espeak-br` release tag.
- **Git tag format**: Must be prefixed with `v` (e.g., `v26.12.1`) to trigger the release job and satisfy `--expected-version`.
- **NVDA compatibility fields**: Both `minimumNVDAVersion` and `lastTestedNVDAVersion` in [`addon/manifest.ini`](../addon/manifest.ini) must follow NVDA's `Year.Major` or `Year.Major.Minor` format (e.g., `"2026.3.0"`), with `minimumNVDAVersion <= lastTestedNVDAVersion`.

---

## Step-by-Step Release Process

### Step 1: Update `espeak-br` (optional) and bump the version

1. Point the `espeak-br` submodule to the desired upstream tag or commit:
   ```bash
   git -C espeak-br fetch --tags
   git -C espeak-br checkout v26.12.1
   ```
2. Update `version` in [`addon/manifest.ini`](../addon/manifest.ini):
   ```ini
   version = "26.12.1"
   ```
3. Commit and push to `main`:
   ```bash
   git add espeak-br addon/manifest.ini
   git commit -m "Release 26.12.1"
   git push origin main
   ```

### Step 2: Test the `main` build artifact (recommended)

1. Open **GitHub → Actions** and wait for the `main` workflow run to turn green.
2. Download the `eSpeakBR-26.12.1` artifact ZIP, extract `eSpeakBR-26.12.1.nvda-addon`, and verify it in 64-bit NVDA (`>= 2026.3.0`).
3. You can also inspect the printed `SHA-256` checksum in the **Compile eSpeak BR (Windows x64) and package .nvda-addon** step log.

### Step 3: Publish the release

Choose either of the two equivalent methods:

#### Option A — From the command line (auto-generated release notes)

Create and push a `v`-prefixed tag matching `addon/manifest.ini`:

```bash
git tag v26.12.1
git push origin v26.12.1
```

Once the workflow finishes (~2–4 minutes), the release appears under **GitHub → Releases** with `eSpeakBR-26.12.1.nvda-addon` attached. You can edit the generated notes in the GitHub UI afterward if desired.

#### Option B — From the GitHub Web UI (custom release notes up front)

1. Go to **GitHub → Releases → Draft a new release**.
2. Enter a new tag matching `addon/manifest.ini` (e.g., `v26.12.1`), target `main`, write your custom title and release notes, and click **Publish release** (without uploading any files manually).
3. Publishing creates the tag and triggers the workflow. When the `build` job succeeds, the `release` job detects the existing release and automatically uploads `eSpeakBR-26.12.1.nvda-addon` onto it.

---

## Manual Test Builds (Without Releasing)

To trigger a CI build at any time without pushing a commit or tag:

1. Go to **GitHub → Actions → Build and Release NVDA Add-on**.
2. Click **Run workflow**, select a branch (e.g., `main`), and click **Run workflow**.
3. Download the built `.nvda-addon` from the run's **Artifacts** section.

---

## Common Pitfalls & Troubleshooting

- **Tag / manifest version mismatch**: Pushing tag `v26.12.1` while [`addon/manifest.ini`](../addon/manifest.ini) still says `26.12.0` fails immediately during pre-build validation. Update `manifest.ini`, commit and push to `main`, then move the tag:
  ```bash
  git tag -f v26.12.1
  git push -f origin v26.12.1
  ```
- **Unpushed `espeak-br` commits**: If you committed changes inside `espeak-br/` locally, push `espeak-br` to `https://github.com/fabiolimace/espeak-br` *before* pushing the updated submodule pointer in this repository; otherwise GitHub Actions cannot fetch that commit during checkout.
- **Uncommitted submodule pointer**: After `git -C espeak-br checkout <tag>`, check `git status` at the repository root and make sure `espeak-br` is staged and committed (`git add espeak-br && git commit`).
- **Reusing an existing tag**: Avoid pushing a tag name that already exists on an older commit unless you intentionally replace it with `git tag -f <tag> && git push -f origin <tag>`.
- **Transient runner or network failures**: Click **Re-run failed jobs** in the GitHub Actions UI—no need to delete or recreate the tag.
