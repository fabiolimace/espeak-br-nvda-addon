#!/usr/bin/env python3
"""Build, compile (optional), and validate the eSpeak BR NVDA add-on (.nvda-addon)."""

from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
ADDON_DIR = ROOT_DIR / "addon"
MANIFEST_PATH = ADDON_DIR / "manifest.ini"
DEFAULT_ESPEAK_SRC = ROOT_DIR / "espeak-br"
DEFAULT_SONIC_SRC = ROOT_DIR / "sonic"
DEFAULT_BUILD_DIR = ROOT_DIR / "build" / "espeak-win64"

REQUIRED_MANIFEST_KEYS = (
	"name",
	"summary",
	"version",
	"author",
	"description",
	"minimumNVDAVersion",
	"lastTestedNVDAVersion",
)

REQUIRED_DLL_EXPORTS = (
	"espeak_Info",
	"espeak_Initialize",
	"espeak_Synth",
	"espeak_ng_Cancel",
	"espeak_SetParameter",
	"espeak_GetParameter",
	"espeak_ListVoices",
	"espeak_GetCurrentVoice",
	"espeak_SetVoiceByName",
	"espeak_SetVoiceByProperties",
	"espeak_SetSynthCallback",
	"espeak_Terminate",
)

REQUIRED_DATA_FILES = (
	"intonations",
	"phondata",
	"phondata-manifest",
	"phonindex",
	"phontab",
	"pt_dict",
	"lang/roa/pt-BR",
)

REQUIRED_DATA_DIRS = (
	"voices/!v",
)

EXTRA_DICT_LANGS = ("ru", "cmn", "yue")
ESPEAK_LICENSE_FILES = ("COPYING", "COPYING.APACHE", "COPYING.BSD2", "COPYING.UCD")
SONIC_LICENSE_FILES = ("COPYING", "LICENSE")

ALLOWED_LOCALE_MANIFEST_KEYS = frozenset({"summary", "description"})

IGNORED_DIR_NAMES = frozenset({"__pycache__", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache"})
IGNORED_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
IGNORED_SUFFIXES = frozenset({".pyc", ".pyo", ".bak", ".orig", ".nvda-addon"})

NVDA_VERSION_RE = re.compile(r"^\d{4}\.\d+(?:\.\d+)?$")
ADDON_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

PE_MACHINE_AMD64 = 0x8664
PE_CHARACTERISTIC_DLL = 0x2000
PE32_PLUS_MAGIC = 0x20B

_SMOKE_TEST_SCRIPT = r"""
import ctypes
import os
import sys

dll_path, data_root, expect_sonic_flag = sys.argv[1], sys.argv[2], sys.argv[3]
expect_sonic = expect_sonic_flag == "1"
required_exports = sys.argv[4:]

dll = ctypes.CDLL(dll_path)
missing = [sym for sym in required_exports if not hasattr(dll, sym)]
if missing:
	raise SystemExit(f"Compiled DLL is missing required exports: {', '.join(missing)}")

CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
total_samples = 0

@CALLBACK
def on_synth(wav, numsamples, events):
	global total_samples
	if wav and numsamples > 0:
		total_samples += numsamples
	return 0

dll.espeak_Info.argtypes = (ctypes.c_void_p,)
dll.espeak_Info.restype = ctypes.c_char_p
dll.espeak_Initialize.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int)
dll.espeak_Initialize.restype = ctypes.c_int
dll.espeak_SetSynthCallback.argtypes = (CALLBACK,)
dll.espeak_SetSynthCallback.restype = None
dll.espeak_SetVoiceByName.argtypes = (ctypes.c_char_p,)
dll.espeak_SetVoiceByName.restype = ctypes.c_int
dll.espeak_SetParameter.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_int)
dll.espeak_SetParameter.restype = ctypes.c_int
dll.espeak_Synth.argtypes = (
	ctypes.c_char_p,
	ctypes.c_size_t,
	ctypes.c_uint,
	ctypes.c_int,
	ctypes.c_uint,
	ctypes.c_uint,
	ctypes.POINTER(ctypes.c_uint),
	ctypes.c_void_p,
)
dll.espeak_Synth.restype = ctypes.c_int
dll.espeak_ng_Cancel.argtypes = ()
dll.espeak_ng_Cancel.restype = ctypes.c_int
dll.espeak_Terminate.argtypes = ()
dll.espeak_Terminate.restype = ctypes.c_int

version_bytes = dll.espeak_Info(None)
version_str = version_bytes.decode("utf-8", errors="replace") if version_bytes else "<unknown>"

# AUDIO_OUTPUT_SYNCHRONOUS = 2, espeakINITIALIZE_DONT_EXIT = 0x8000
sample_rate = dll.espeak_Initialize(2, 300, os.fsencode(data_root), 0x8000)
if sample_rate <= 0:
	raise SystemExit(f"espeak_Initialize failed with code {sample_rate} (data root: {data_root})")

try:
	dll.espeak_SetSynthCallback(on_synth)
	res = dll.espeak_SetVoiceByName(b"pt-br")
	if res != 0:
		raise SystemExit(f"espeak_SetVoiceByName('pt-br') failed with code {res}")
	if expect_sonic:
		# espeakRATE = 1; >450 WPM exercises libsonic acceleration
		res = dll.espeak_SetParameter(1, 600, 0)
		if res != 0:
			raise SystemExit(f"espeak_SetParameter(espeakRATE, 600) failed with code {res}")
	text = "Ol\u00e1, mundo!".encode("utf-8")
	uid = ctypes.c_uint()
	# espeakCHARS_UTF8 = 1
	res = dll.espeak_Synth(text, len(text) + 1, 0, 0, 0, 1, ctypes.byref(uid), None)
	if res != 0:
		raise SystemExit(f"espeak_Synth failed with code {res}")
	if total_samples <= 0:
		raise SystemExit("espeak_Synth produced 0 audio samples")
	dll.espeak_ng_Cancel()
finally:
	dll.espeak_Terminate()

rate_note = ", rate=600 WPM (sonic)" if expect_sonic else ""
print(
	f"Smoke test passed: eSpeak NG {version_str} "
	f"(sample rate {sample_rate} Hz, voice pt-br, {total_samples} samples{rate_note})"
)
"""


def _parse_single_line_quoted(val: str, path: Path, line_num: int, key: str) -> str:
	"""Parse a single-line quoted value with optional escapes and trailing # comment."""
	quote = val[0]
	chars: list[str] = []
	i = 1
	while i < len(val):
		ch = val[i]
		if ch == "\\" and i + 1 < len(val) and val[i + 1] in (quote, "\\"):
			chars.append(val[i + 1])
			i += 2
			continue
		if ch == quote:
			trailing = val[i + 1 :].strip()
			if trailing and not trailing.startswith("#"):
				raise ValueError(
					f"{path}:{line_num}: Unexpected trailing content after closing {quote} for key {key!r}"
				)
			return "".join(chars)
		chars.append(ch)
		i += 1
	raise ValueError(f"{path}:{line_num}: Unterminated quoted string for key {key!r}")


def parse_manifest(path: Path) -> dict[str, str]:
	"""Parse an NVDA manifest.ini file (flat ConfigObj key = value format)."""
	if not path.is_file():
		raise FileNotFoundError(f"Manifest file not found: {path}")

	raw = path.read_bytes()
	if raw.startswith(b"\xef\xbb\xbf"):
		raise ValueError(f"{path}: UTF-8 BOM detected; save manifest.ini as plain UTF-8 without BOM")
	text = raw.decode("utf-8")
	lines = text.splitlines()
	data: dict[str, str] = {}
	idx = 0

	while idx < len(lines):
		line_num = idx + 1
		stripped = lines[idx].strip()
		idx += 1

		if not stripped or stripped.startswith("#"):
			continue

		if "=" not in stripped:
			raise ValueError(f"{path}:{line_num}: Expected 'key = value', got: {stripped!r}")

		key, raw_value = stripped.split("=", 1)
		key = key.strip()
		val = raw_value.strip()

		if not key:
			raise ValueError(f"{path}:{line_num}: Empty key before '='")
		if key in data:
			raise ValueError(f"{path}:{line_num}: Duplicate key {key!r}")

		# Handle triple-quoted (possibly multiline) strings
		if val.startswith('"""') or val.startswith("'''"):
			quote = val[:3]
			rest = val[3:]
			if quote in rest:
				end_pos = rest.index(quote)
				trailing = rest[end_pos + 3 :].strip()
				if trailing and not trailing.startswith("#"):
					raise ValueError(f"{path}:{line_num}: Unexpected trailing content after closing {quote}")
				data[key] = rest[:end_pos]
			else:
				parts = [rest]
				closed = False
				while idx < len(lines):
					close_line_num = idx + 1
					next_line = lines[idx]
					idx += 1
					if quote in next_line:
						end_pos = next_line.index(quote)
						trailing = next_line[end_pos + 3 :].strip()
						if trailing and not trailing.startswith("#"):
							raise ValueError(
								f"{path}:{close_line_num}: Unexpected trailing content after closing {quote}"
							)
						parts.append(next_line[:end_pos])
						closed = True
						break
					parts.append(next_line)
				if not closed:
					raise ValueError(f"{path}:{line_num}: Unterminated multiline string for key {key!r}")
				data[key] = "\n".join(parts)
		elif val.startswith('"') or val.startswith("'"):
			data[key] = _parse_single_line_quoted(val, path, line_num, key)
		else:
			data[key] = val

	return data


def _parse_version_tuple(version: str) -> tuple[int, int, int]:
	if not NVDA_VERSION_RE.match(version):
		raise ValueError(
			f"Invalid NVDA version format: {version!r} (expected Year.Major or Year.Major.Minor, e.g. '2026.3' or '2026.3.0')"
		)
	parts = [int(part) for part in version.split(".")]
	if len(parts) == 2:
		parts.append(0)
	return (parts[0], parts[1], parts[2])


def verify_windows_x64_dll(dll_path: Path) -> None:
	"""Verify that dll_path is a valid 64-bit Windows PE32+ DLL (x86-64)."""
	if not dll_path.is_file() or dll_path.stat().st_size < 64:
		raise ValueError(f"Missing or truncated DLL: {dll_path}")

	with dll_path.open("rb") as f:
		dos_header = f.read(64)
		if dos_header[:2] != b"MZ":
			raise ValueError(f"{dll_path} is not a Windows PE binary (missing MZ header)")
		pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
		f.seek(pe_offset)
		pe_header = f.read(26)

	if len(pe_header) < 26 or pe_header[:4] != b"PE\x00\x00":
		raise ValueError(f"{dll_path} is not a valid PE binary (missing PE signature)")

	machine = struct.unpack_from("<H", pe_header, 4)[0]
	characteristics = struct.unpack_from("<H", pe_header, 22)[0]
	optional_magic = struct.unpack_from("<H", pe_header, 24)[0]

	if machine != PE_MACHINE_AMD64 or optional_magic != PE32_PLUS_MAGIC:
		raise ValueError(
			f"{dll_path} is not a 64-bit PE32+ x86-64 DLL "
			f"(machine=0x{machine:04x}, optional_magic=0x{optional_magic:04x})"
		)
	if not (characteristics & PE_CHARACTERISTIC_DLL):
		raise ValueError(f"{dll_path} does not have the PE DLL flag set (characteristics=0x{characteristics:04x})")


def smoke_test_windows_dll(dll_path: Path, data_dir: Path, expect_sonic: bool = False) -> None:
	"""Exercise the compiled 64-bit espeak-ng.dll in an isolated child process on 64-bit Windows."""
	if sys.platform != "win32" or struct.calcsize("P") != 8:
		return

	cmd = [
		sys.executable,
		"-c",
		_SMOKE_TEST_SCRIPT,
		str(dll_path.resolve()),
		str(data_dir.resolve().parent),
		"1" if expect_sonic else "0",
		*REQUIRED_DLL_EXPORTS,
	]
	result = subprocess.run(cmd, capture_output=True, text=True)
	if result.stdout:
		print(result.stdout.rstrip())
	if result.returncode != 0:
		details = (result.stderr or result.stdout or "").strip()
		raise RuntimeError(f"DLL smoke test failed (exit code {result.returncode}): {details}")


def _format_cmd(cmd: list[str]) -> str:
	if sys.platform == "win32":
		return subprocess.list2cmdline(cmd)
	return shlex.join(cmd)


def _run(cmd: list[str], cwd: Path | None = None) -> None:
	print(f"+ {_format_cmd(cmd)}")
	subprocess.run(cmd, cwd=cwd, check=True)


def _require_tool(name: str, install_hint: str) -> str:
	found = shutil.which(name)
	if not found:
		raise RuntimeError(f"Required tool {name!r} not found on PATH. {install_hint}")
	return found


def _windows_generator_info(explicit_generator: str | None) -> tuple[str | None, bool]:
	"""Return (generator_to_pass, is_visual_studio_multi_config) for Windows CMake builds."""
	effective = explicit_generator or os.environ.get("CMAKE_GENERATOR", "").strip()
	is_vs = (not effective) or effective.startswith("Visual Studio")
	return (explicit_generator, is_vs)


def _build_sonic_static(
	sonic_dir: Path,
	build_dir: Path,
	jobs: int,
	toolchain_file: Path | None = None,
	cmake_generator: str | None = None,
) -> Path:
	"""Build libsonic as a static library matching the target Windows x64 toolchain."""
	sonic_c = sonic_dir / "sonic.c"
	sonic_h = sonic_dir / "sonic.h"
	if not sonic_c.is_file() or not sonic_h.is_file():
		raise FileNotFoundError(
			f"sonic.c and sonic.h not found in {sonic_dir}. "
			"Initialize submodules with: git submodule update --init --recursive "
			"(or pass --no-sonic to build without Rate Boost)."
		)

	sonic_cmake_src = build_dir / "sonic-cmake"
	sonic_build_dir = build_dir / "sonic-build"
	sonic_cmake_src.mkdir(parents=True, exist_ok=True)
	(sonic_cmake_src / "CMakeLists.txt").write_text(
		"cmake_minimum_required(VERSION 3.10)\n"
		"project(sonic C)\n"
		'add_library(sonic STATIC "${SONIC_SRC_DIR}/sonic.c")\n'
		'target_include_directories(sonic PUBLIC "${SONIC_SRC_DIR}")\n',
		encoding="utf-8",
	)

	cfg_cmd = [
		"cmake",
		"-S",
		str(sonic_cmake_src),
		"-B",
		str(sonic_build_dir),
		f"-DSONIC_SRC_DIR={sonic_dir.resolve().as_posix()}",
	]
	build_cmd = ["cmake", "--build", str(sonic_build_dir), "--parallel", str(jobs)]

	if toolchain_file is not None:
		cfg_cmd += [
			f"-DCMAKE_TOOLCHAIN_FILE={toolchain_file.resolve().as_posix()}",
			"-DCMAKE_BUILD_TYPE=Release",
		]
	else:
		gen_arg, is_vs = _windows_generator_info(cmake_generator)
		if gen_arg:
			cfg_cmd += ["-G", gen_arg]
		if is_vs:
			cfg_cmd += [
				"-A",
				"x64",
				"-DCMAKE_POLICY_DEFAULT_CMP0091=NEW",
				"-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded",
			]
			build_cmd += ["--config", "Release"]
		else:
			cfg_cmd += [
				"-DCMAKE_BUILD_TYPE=Release",
				"-DCMAKE_POLICY_DEFAULT_CMP0091=NEW",
				"-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded",
			]

	_run(cfg_cmd)
	_run(build_cmd)

	candidates = [
		sonic_build_dir / "Release" / "sonic.lib",
		sonic_build_dir / "sonic.lib",
		sonic_build_dir / "libsonic.a",
	]
	for candidate in candidates:
		if candidate.is_file():
			return candidate
	raise FileNotFoundError(f"Built sonic static library not found in {sonic_build_dir}")


def _prepare_sonic_flags(
	sonic_dir: Path | None,
	build_dir: Path,
	jobs: int,
	toolchain_file: Path | None = None,
	cmake_generator: str | None = None,
) -> list[str]:
	if sonic_dir is None:
		print(
			"WARNING: Building without libsonic (NVDA Rate Boost >450 WPM requires --sonic-dir).",
			file=sys.stderr,
		)
		return ["-DUSE_LIBSONIC=OFF"]

	sonic_lib = _build_sonic_static(
		sonic_dir=sonic_dir,
		build_dir=build_dir,
		jobs=jobs,
		toolchain_file=toolchain_file,
		cmake_generator=cmake_generator,
	)
	return [
		f"-DSONIC_LIB:FILEPATH={sonic_lib.resolve().as_posix()}",
		f"-DSONIC_INC:PATH={sonic_dir.resolve().as_posix()}",
		"-DUSE_LIBSONIC=ON",
	]


def compile_espeak_win64(
	espeak_src: Path,
	build_dir: Path,
	sonic_dir: Path | None = None,
	jobs: int | None = None,
	clean: bool = False,
	cmake_generator: str | None = None,
	with_extra_dicts: bool = False,
	run_tests: bool = False,
) -> tuple[Path, Path]:
	"""Compile espeak-ng.dll (Windows x86-64) and espeak-ng-data from espeak-br source."""
	espeak_src = espeak_src.resolve()
	build_dir = build_dir.resolve()
	if sonic_dir is not None:
		sonic_dir = sonic_dir.resolve()

	if not (espeak_src / "CMakeLists.txt").is_file():
		raise FileNotFoundError(
			f"eSpeak source not found at {espeak_src}. "
			"Initialize the submodule with: git submodule update --init --recursive"
		)

	_require_tool("cmake", "Install CMake (https://cmake.org/download/).")
	jobs = jobs if jobs is not None else (os.cpu_count() or 2)

	if clean and build_dir.exists():
		shutil.rmtree(build_dir)
	build_dir.mkdir(parents=True, exist_ok=True)

	win64_build_dir = build_dir / "win64"

	extra_dict_value = "ON" if with_extra_dicts else "OFF"
	extra_dict_flags = [f"-DEXTRA_{lang}={extra_dict_value}" for lang in EXTRA_DICT_LANGS]

	common_flags = [
		"-DBUILD_SHARED_LIBS=ON",
		"-DUSE_ASYNC=OFF",
		"-DUSE_KLATT=ON",
		"-DUSE_SPEECHPLAYER=ON",
		"-DUSE_LIBPCAUDIO=OFF",
		"-DUSE_MBROLA=OFF",
		"-DCOMPILE_INTONATIONS=ON",
		"-DESPEAK_BUILD_MANPAGES=OFF",
		"-DESPEAK_COMPAT=OFF",
		*extra_dict_flags,
	]

	if sys.platform == "win32":
		if run_tests:
			_require_tool("ctest", "Install CMake (includes ctest).")
		sonic_flags = _prepare_sonic_flags(
			sonic_dir=sonic_dir,
			build_dir=build_dir,
			jobs=jobs,
			cmake_generator=cmake_generator,
		)
		gen_arg, is_vs = _windows_generator_info(cmake_generator)

		cfg_cmd = ["cmake", "-S", str(espeak_src), "-B", str(win64_build_dir)]
		if gen_arg:
			cfg_cmd += ["-G", gen_arg]
		if is_vs:
			cfg_cmd += ["-A", "x64"]
		else:
			cfg_cmd += ["-DCMAKE_BUILD_TYPE=Release"]
		cfg_cmd += [
			"-DCMAKE_POLICY_DEFAULT_CMP0091=NEW",
			"-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded",
			f"-DENABLE_TESTS={'ON' if run_tests else 'OFF'}",
			*common_flags,
			*sonic_flags,
		]

		targets = ["espeak-ng", "data"]
		if run_tests:
			targets.append("tests")
		build_cmd = ["cmake", "--build", str(win64_build_dir), "--target", *targets, "--parallel", str(jobs)]
		if is_vs:
			build_cmd += ["--config", "Release"]

		_run(cfg_cmd)
		_run(build_cmd)

		if run_tests:
			ctest_cmd = [
				"ctest",
				"--test-dir",
				str(win64_build_dir),
				"--parallel",
				str(jobs),
				"--output-on-failure",
			]
			if is_vs:
				ctest_cmd += ["-C", "Release"]
			_run(ctest_cmd)

		dll_candidates = [
			win64_build_dir / "src" / "Release" / "espeak-ng.dll",
			win64_build_dir / "src" / "espeak-ng.dll",
			win64_build_dir / "src" / "libespeak-ng.dll",
		]
	elif sys.platform.startswith("linux"):
		if run_tests:
			print(
				"WARNING: Skipping ctest under Linux MinGW-w64 cross-compilation "
				"(eSpeak NG disables target tests when CMAKE_CROSSCOMPILING is set).",
				file=sys.stderr,
			)
		mingw_hint = "On Debian/Ubuntu install with: sudo apt-get install cmake gcc mingw-w64"
		_require_tool("x86_64-w64-mingw32-gcc", mingw_hint)
		_require_tool("x86_64-w64-mingw32-g++", mingw_hint)
		_require_tool("x86_64-w64-mingw32-windres", mingw_hint)

		# 1. Build a minimal native host espeak-ng binary to compile intonations, phonemes, and dictionaries
		native_build_dir = build_dir / "native"
		_run(
			[
				"cmake",
				"-S",
				str(espeak_src),
				"-B",
				str(native_build_dir),
				"-DCMAKE_BUILD_TYPE=Release",
				"-DBUILD_SHARED_LIBS=OFF",
				"-DUSE_ASYNC=OFF",
				"-DUSE_KLATT=OFF",
				"-DUSE_SPEECHPLAYER=OFF",
				"-DUSE_LIBPCAUDIO=OFF",
				"-DUSE_MBROLA=OFF",
				"-DUSE_LIBSONIC=OFF",
				"-DCOMPILE_INTONATIONS=OFF",
				"-DESPEAK_BUILD_MANPAGES=OFF",
				"-DESPEAK_COMPAT=OFF",
				"-DENABLE_TESTS=OFF",
			]
		)
		_run(
			[
				"cmake",
				"--build",
				str(native_build_dir),
				"--target",
				"espeak-ng-bin",
				"--parallel",
				str(jobs),
			]
		)

		native_bin_dir = native_build_dir / "src"
		if not (native_bin_dir / "espeak-ng").is_file():
			raise FileNotFoundError(f"Native espeak-ng binary not found in {native_bin_dir}")

		# 2. Generate MinGW-w64 x86-64 CMake toolchain file
		toolchain_file = build_dir / "mingw-w64-x86_64.cmake"
		toolchain_file.write_text(
			"set(CMAKE_SYSTEM_NAME Windows)\n"
			"set(CMAKE_SYSTEM_PROCESSOR x86_64)\n"
			"set(CMAKE_C_COMPILER x86_64-w64-mingw32-gcc)\n"
			"set(CMAKE_CXX_COMPILER x86_64-w64-mingw32-g++)\n"
			"set(CMAKE_RC_COMPILER x86_64-w64-mingw32-windres)\n"
			"set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)\n"
			"set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)\n"
			"set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)\n",
			encoding="utf-8",
		)

		# 3. Optional libsonic static build for Windows x64
		sonic_flags = _prepare_sonic_flags(
			sonic_dir=sonic_dir,
			build_dir=build_dir,
			jobs=jobs,
			toolchain_file=toolchain_file,
		)

		# 4. Cross-compile espeak-ng.dll and compile espeak-ng-data using the native binary
		_run(
			[
				"cmake",
				"-S",
				str(espeak_src),
				"-B",
				str(win64_build_dir),
				f"-DCMAKE_TOOLCHAIN_FILE={toolchain_file.resolve().as_posix()}",
				"-DCMAKE_BUILD_TYPE=Release",
				f"-DNativeBuild_DIR={native_bin_dir.resolve().as_posix()}",
				"-DENABLE_TESTS=OFF",
				*common_flags,
				*sonic_flags,
			]
		)
		_run(
			[
				"cmake",
				"--build",
				str(win64_build_dir),
				"--target",
				"espeak-ng",
				"data",
				"--parallel",
				str(jobs),
			]
		)

		dll_candidates = [
			win64_build_dir / "src" / "espeak-ng.dll",
			win64_build_dir / "src" / "libespeak-ng.dll",
		]
	else:
		raise RuntimeError(
			f"Unsupported host platform for compiling Windows x64 espeak-ng: {sys.platform}. "
			"Use Windows (MSVC + CMake) or Linux (MinGW-w64 + CMake)."
		)

	dll_path = next((p for p in dll_candidates if p.is_file()), None)
	if dll_path is None:
		raise FileNotFoundError(
			f"Compiled DLL not found in any of: {', '.join(str(p) for p in dll_candidates)}"
		)

	data_dir = win64_build_dir / "espeak-ng-data"
	if not data_dir.is_dir():
		raise FileNotFoundError(f"Compiled espeak-ng-data directory not found at {data_dir}")

	verify_windows_x64_dll(dll_path)
	smoke_test_windows_dll(dll_path, data_dir, expect_sonic=sonic_dir is not None)

	print(f"Compiled DLL:  {dll_path} ({dll_path.stat().st_size / 1024:.1f} KiB)")
	print(f"Compiled data: {data_dir}")
	return dll_path, data_dir


def sync_compiled_to_addon(dll_path: Path, data_dir: Path) -> None:
	"""Safely replace espeak-ng.dll and espeak-ng-data inside addon/synthDrivers/."""
	target_dir = ADDON_DIR / "synthDrivers"
	target_dll = target_dir / "espeak-ng.dll"
	target_data = target_dir / "espeak-ng-data"

	tmp_dll = target_dir / ".espeak-ng.dll.tmp"
	tmp_data = target_dir / ".espeak-ng-data.tmp"
	backup_data = target_dir / ".espeak-ng-data.old"

	for stale in (tmp_dll, tmp_data, backup_data):
		if stale.is_dir():
			shutil.rmtree(stale)
		elif stale.exists():
			stale.unlink()

	try:
		shutil.copy2(dll_path, tmp_dll)
		shutil.copytree(data_dir, tmp_data)
		tmp_dll.replace(target_dll)
		if target_data.exists():
			target_data.rename(backup_data)
		tmp_data.rename(target_data)
	except Exception:
		if not target_data.exists() and backup_data.exists():
			backup_data.rename(target_data)
		for leftover in (tmp_dll, tmp_data):
			if leftover.is_dir():
				shutil.rmtree(leftover, ignore_errors=True)
			elif leftover.exists():
				leftover.unlink(missing_ok=True)
		raise
	finally:
		if backup_data.exists():
			shutil.rmtree(backup_data, ignore_errors=True)

	print(f"Synced compiled binaries into {target_dir}")


def validate_metadata_and_sources(expected_version: str | None = None) -> dict[str, str]:
	"""Validate manifest, localized manifests, and Python source files (fast pre-build check)."""
	errors: list[str] = []

	if not ADDON_DIR.is_dir():
		raise ValueError(f"Add-on directory not found: {ADDON_DIR}")

	manifest = parse_manifest(MANIFEST_PATH)

	for key in REQUIRED_MANIFEST_KEYS:
		if not manifest.get(key, "").strip():
			errors.append(f"Missing or empty required key {key!r} in {MANIFEST_PATH}")

	name = manifest.get("name", "")
	if name and not ADDON_NAME_RE.match(name):
		errors.append(f"Invalid add-on name {name!r}: only letters, digits, '.', '_', '-' are allowed")

	min_ver_str = manifest.get("minimumNVDAVersion", "")
	last_ver_str = manifest.get("lastTestedNVDAVersion", "")
	min_ver = last_ver = None
	if min_ver_str:
		try:
			min_ver = _parse_version_tuple(min_ver_str)
		except ValueError as exc:
			errors.append(f"minimumNVDAVersion: {exc}")
	if last_ver_str:
		try:
			last_ver = _parse_version_tuple(last_ver_str)
		except ValueError as exc:
			errors.append(f"lastTestedNVDAVersion: {exc}")
	if min_ver is not None and last_ver is not None and min_ver > last_ver:
		errors.append(
			f"minimumNVDAVersion ({min_ver_str}) is greater than lastTestedNVDAVersion ({last_ver_str})"
		)

	if expected_version is not None:
		normalized_expected = expected_version.removeprefix("v")
		actual_version = manifest.get("version", "")
		if actual_version != normalized_expected:
			errors.append(
				f"Manifest version ({actual_version!r}) does not match expected version ({normalized_expected!r})"
			)

	# Validate optional docFileName against addon/doc/<lang>/<docFileName>
	doc_file_name = manifest.get("docFileName", "").strip()
	if doc_file_name and doc_file_name.lower() != "none":
		if "/" in doc_file_name or "\\" in doc_file_name or doc_file_name in (".", ".."):
			errors.append(f"Invalid docFileName {doc_file_name!r}: must be a plain filename without path separators")
		else:
			doc_dir = ADDON_DIR / "doc"
			matches = [p for p in doc_dir.glob(f"*/{doc_file_name}") if p.is_file()] if doc_dir.is_dir() else []
			if not matches:
				errors.append(
					f"docFileName is set to {doc_file_name!r}, but no matching file was found under {doc_dir}/<lang>/"
				)

	# Validate locale manifests (NVDA only supports summary and description overrides)
	locale_dir = ADDON_DIR / "locale"
	if locale_dir.is_dir():
		for locale_manifest in sorted(locale_dir.glob("*/manifest.ini")):
			try:
				parsed = parse_manifest(locale_manifest)
				if not parsed:
					errors.append(f"Locale manifest is empty: {locale_manifest}")
				for key, val in parsed.items():
					if key not in ALLOWED_LOCALE_MANIFEST_KEYS:
						allowed = ", ".join(sorted(ALLOWED_LOCALE_MANIFEST_KEYS))
						errors.append(
							f"Unsupported key {key!r} in {locale_manifest} (NVDA only supports: {allowed})"
						)
					elif not val.strip():
						errors.append(f"Empty value for key {key!r} in {locale_manifest}")
			except (OSError, ValueError) as exc:
				errors.append(str(exc))

	# Validate Python syntax without creating __pycache__
	py_files = [
		py_file
		for py_file in sorted(ADDON_DIR.rglob("*.py"))
		if not any(part in IGNORED_DIR_NAMES for part in py_file.relative_to(ADDON_DIR).parts)
	]
	if not py_files:
		errors.append(f"No Python files found under {ADDON_DIR}")
	for py_file in py_files:
		try:
			source = py_file.read_text(encoding="utf-8")
			ast.parse(source, filename=str(py_file))
		except (OSError, SyntaxError) as exc:
			errors.append(f"Python syntax error in {py_file}: {exc}")

	if errors:
		bullet_list = "\n".join(f"  - {err}" for err in errors)
		raise ValueError(f"Add-on validation failed:\n{bullet_list}")

	return manifest


def validate_espeak_assets(
	espeak_dll: Path | None = None,
	espeak_data_dir: Path | None = None,
) -> None:
	"""Validate espeak-ng.dll (PE32+ x86-64) and required espeak-ng-data contents."""
	errors: list[str] = []

	dll_path = espeak_dll if espeak_dll is not None else (ADDON_DIR / "synthDrivers" / "espeak-ng.dll")
	try:
		verify_windows_x64_dll(dll_path)
	except (OSError, ValueError) as exc:
		errors.append(str(exc))

	data_dir = (
		espeak_data_dir if espeak_data_dir is not None else (ADDON_DIR / "synthDrivers" / "espeak-ng-data")
	)
	if not data_dir.is_dir():
		errors.append(f"Missing eSpeak NG data directory: {data_dir}")
	else:
		for rel in REQUIRED_DATA_FILES:
			entry = data_dir / rel
			if not entry.is_file() or entry.stat().st_size == 0:
				errors.append(f"Missing or empty eSpeak NG data file: {entry}")
		for rel in REQUIRED_DATA_DIRS:
			entry = data_dir / rel
			if not entry.is_dir() or not any(entry.iterdir()):
				errors.append(f"Missing or empty eSpeak NG data directory: {entry}")

	if errors:
		bullet_list = "\n".join(f"  - {err}" for err in errors)
		hint = ""
		if espeak_dll is None and espeak_data_dir is None:
			hint = (
				"\nHint: compiled eSpeak NG binaries are not tracked in Git. "
				"Run with --compile-espeak (e.g. 'python3 build.py --compile-espeak') "
				"to compile them from espeak-br/."
			)
		raise ValueError(f"eSpeak NG asset validation failed:\n{bullet_list}{hint}")


def _walk_dir_files(base_dir: Path, archive_prefix: str = "") -> list[tuple[Path, str]]:
	files: list[tuple[Path, str]] = []
	for dirpath, dirnames, filenames in os.walk(base_dir):
		dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIR_NAMES)
		current_dir = Path(dirpath)
		for filename in sorted(filenames):
			if filename in IGNORED_FILE_NAMES:
				continue
			file_path = current_dir / filename
			if file_path.suffix.lower() in IGNORED_SUFFIXES:
				continue
			rel = file_path.relative_to(base_dir).as_posix()
			arcname = f"{archive_prefix}/{rel}" if archive_prefix else rel
			files.append((file_path, arcname))
	return files


def collect_license_files(
	espeak_src: Path | None = None,
	sonic_dir: Path | None = None,
) -> list[tuple[Path, str]]:
	"""Collect add-on and third-party license notices to bundle in the .nvda-addon archive."""
	licenses: list[tuple[Path, str]] = []
	root_license = ROOT_DIR / "LICENSE"
	if root_license.is_file():
		licenses.append((root_license, "COPYING"))
	if espeak_src is not None and espeak_src.is_dir():
		for filename in ESPEAK_LICENSE_FILES:
			candidate = espeak_src / filename
			if candidate.is_file():
				licenses.append((candidate, f"licenses/espeak-ng/{filename}"))
	if sonic_dir is not None and sonic_dir.is_dir():
		for filename in SONIC_LICENSE_FILES:
			candidate = sonic_dir / filename
			if candidate.is_file():
				licenses.append((candidate, f"licenses/sonic/{filename}"))
	return licenses


def iter_addon_files(
	espeak_dll: Path | None = None,
	espeak_data_dir: Path | None = None,
	espeak_src: Path | None = None,
	sonic_dir: Path | None = None,
) -> list[tuple[Path, str]]:
	"""Return sorted (absolute_path, archive_relative_posix_path) pairs for packaging."""
	replace_binaries = espeak_dll is not None and espeak_data_dir is not None
	files: list[tuple[Path, str]] = []
	seen_arcnames: set[str] = set()

	for file_path, arcname in _walk_dir_files(ADDON_DIR):
		if replace_binaries and (
			arcname == "synthDrivers/espeak-ng.dll"
			or arcname.startswith("synthDrivers/espeak-ng-data/")
		):
			continue
		files.append((file_path, arcname))
		seen_arcnames.add(arcname)

	if replace_binaries:
		assert espeak_dll is not None and espeak_data_dir is not None
		files.append((espeak_dll, "synthDrivers/espeak-ng.dll"))
		seen_arcnames.add("synthDrivers/espeak-ng.dll")
		for file_path, arcname in _walk_dir_files(espeak_data_dir, archive_prefix="synthDrivers/espeak-ng-data"):
			files.append((file_path, arcname))
			seen_arcnames.add(arcname)

	for file_path, arcname in collect_license_files(espeak_src=espeak_src, sonic_dir=sonic_dir):
		if arcname not in seen_arcnames:
			files.append((file_path, arcname))
			seen_arcnames.add(arcname)

	files.sort(key=lambda item: item[1])
	return files


def sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as f:
		for chunk in iter(lambda: f.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def build_addon(
	output_dir: Path,
	manifest: dict[str, str],
	espeak_dll: Path | None = None,
	espeak_data_dir: Path | None = None,
	espeak_src: Path | None = None,
	sonic_dir: Path | None = None,
) -> tuple[Path, str, int]:
	"""Atomically package addon/ into <output_dir>/<name>-<version>.nvda-addon and verify archive."""
	output_dir.mkdir(parents=True, exist_ok=True)
	addon_filename = f"{manifest['name']}-{manifest['version']}.nvda-addon"
	addon_path = output_dir / addon_filename

	entries = iter_addon_files(
		espeak_dll=espeak_dll,
		espeak_data_dir=espeak_data_dir,
		espeak_src=espeak_src,
		sonic_dir=sonic_dir,
	)
	fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".nvda-addon", dir=output_dir)
	os.close(fd)
	tmp_path = Path(tmp_name)

	try:
		with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
			for file_path, arcname in entries:
				zf.write(file_path, arcname=arcname)

		# Verify archive integrity and expected layout before publishing to addon_path
		with zipfile.ZipFile(tmp_path, mode="r") as zf:
			bad_file = zf.testzip()
			if bad_file is not None:
				raise RuntimeError(f"Corrupt file in generated archive: {bad_file}")
			names = set(zf.namelist())
			if "manifest.ini" not in names:
				raise RuntimeError("Generated archive is missing root 'manifest.ini'")
			if "synthDrivers/espeak-ng.dll" not in names:
				raise RuntimeError("Generated archive is missing 'synthDrivers/espeak-ng.dll'")

		checksum = sha256_file(tmp_path)
		tmp_path.replace(addon_path)
	except Exception:
		tmp_path.unlink(missing_ok=True)
		raise

	return addon_path, checksum, len(entries)


def write_github_outputs(outputs: dict[str, str]) -> None:
	github_output = os.environ.get("GITHUB_OUTPUT")
	if not github_output:
		return
	for key, value in outputs.items():
		if "\n" in value or "\r" in value:
			raise ValueError(f"GITHUB_OUTPUT value for {key!r} must not contain newlines")
	with Path(github_output).open("a", encoding="utf-8") as f:
		for key, value in outputs.items():
			f.write(f"{key}={value}\n")


def _positive_int(raw: str) -> int:
	try:
		value = int(raw)
	except ValueError as exc:
		raise argparse.ArgumentTypeError(f"expected a positive integer, got {raw!r}") from exc
	if value < 1:
		raise argparse.ArgumentTypeError(f"expected a positive integer (>= 1), got {value}")
	return value


def _is_within(path: Path, parent: Path) -> bool:
	try:
		path.resolve().relative_to(parent.resolve())
		return True
	except ValueError:
		return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
	parser = argparse.ArgumentParser(description="Validate, compile, and package the eSpeak BR NVDA add-on.")
	parser.add_argument(
		"-o",
		"--output-dir",
		type=Path,
		default=ROOT_DIR / "dist",
		help="Directory where the .nvda-addon archive will be written (default: ./dist).",
	)
	parser.add_argument(
		"--compile-espeak",
		action="store_true",
		help="Compile espeak-ng.dll (Windows x64) and espeak-ng-data from the espeak-br submodule.",
	)
	parser.add_argument(
		"--espeak-src",
		type=Path,
		default=DEFAULT_ESPEAK_SRC,
		help="Path to the espeak-br source directory (default: ./espeak-br).",
	)
	parser.add_argument(
		"--build-dir",
		type=Path,
		default=DEFAULT_BUILD_DIR,
		help="CMake build directory for compiling espeak-ng (default: ./build/espeak-win64).",
	)
	parser.add_argument(
		"--sonic-dir",
		type=Path,
		default=None,
		help="Path to espeak-ng/sonic source (default: ./sonic submodule).",
	)
	parser.add_argument(
		"--no-sonic",
		action="store_true",
		help="Compile without libsonic (disables NVDA Rate Boost >450 WPM).",
	)
	parser.add_argument(
		"--with-extra-dicts",
		action="store_true",
		help="Include extended ru/cmn/yue dictionaries when compiling espeak-ng (disabled by default to reduce size).",
	)
	parser.add_argument(
		"--run-tests",
		action="store_true",
		help="Build and run eSpeak NG's CTest unit test suite on native Windows builds.",
	)
	parser.add_argument(
		"--generator",
		default=None,
		help="Optional CMake generator for Windows builds (e.g. 'Visual Studio 17 2022', 'Ninja').",
	)
	parser.add_argument(
		"--jobs",
		type=_positive_int,
		default=None,
		help="Parallel build jobs for CMake (default: CPU count).",
	)
	parser.add_argument(
		"--clean-build",
		action="store_true",
		help="Remove --build-dir before compiling espeak-ng.",
	)
	parser.add_argument(
		"--sync-addon",
		action="store_true",
		help="With --compile-espeak, also copy compiled binaries into addon/synthDrivers/.",
	)
	parser.add_argument(
		"--check-only",
		action="store_true",
		help="Only validate manifest, Python syntax, and bundled assets without building the archive.",
	)
	parser.add_argument(
		"--expected-version",
		help="Fail if addon/manifest.ini version does not match this value (leading 'v' is ignored).",
	)
	parser.add_argument(
		"--github-output",
		action="store_true",
		help="Write build metadata to $GITHUB_OUTPUT when running in GitHub Actions.",
	)

	args = parser.parse_args(argv)

	if not args.compile_espeak:
		compile_only_flags = [
			flag
			for flag, enabled in (
				("--sync-addon", args.sync_addon),
				("--sonic-dir", args.sonic_dir is not None),
				("--no-sonic", args.no_sonic),
				("--with-extra-dicts", args.with_extra_dicts),
				("--run-tests", args.run_tests),
				("--clean-build", args.clean_build),
				("--generator", args.generator is not None),
			)
			if enabled
		]
		if compile_only_flags:
			parser.error(f"{', '.join(compile_only_flags)} require --compile-espeak")

	if args.no_sonic and args.sonic_dir is not None:
		parser.error("--no-sonic cannot be combined with --sonic-dir")

	if args.check_only and args.sync_addon:
		parser.error("--sync-addon cannot be combined with --check-only")

	if not args.check_only and _is_within(args.output_dir, ADDON_DIR):
		parser.error(f"--output-dir ({args.output_dir}) must not be inside {ADDON_DIR}")

	return args


def main(argv: list[str] | None = None) -> int:
	args = parse_args(argv)

	# 1. Fast pre-build validation (manifest, version match, locale manifests, Python syntax)
	try:
		manifest = validate_metadata_and_sources(expected_version=args.expected_version)
	except (OSError, ValueError) as exc:
		print(f"ERROR: {exc}", file=sys.stderr)
		return 1

	# 2. Optional compilation of Windows x64 espeak-ng.dll and espeak-ng-data
	espeak_dll: Path | None = None
	espeak_data_dir: Path | None = None
	effective_sonic_dir = None if args.no_sonic else (args.sonic_dir or DEFAULT_SONIC_SRC)

	if args.compile_espeak:
		try:
			espeak_dll, espeak_data_dir = compile_espeak_win64(
				espeak_src=args.espeak_src,
				build_dir=args.build_dir,
				sonic_dir=effective_sonic_dir,
				jobs=args.jobs,
				clean=args.clean_build,
				cmake_generator=args.generator,
				with_extra_dicts=args.with_extra_dicts,
				run_tests=args.run_tests,
			)
			if args.sync_addon:
				sync_compiled_to_addon(espeak_dll, espeak_data_dir)
		except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
			print(f"ERROR: {exc}", file=sys.stderr)
			return 1

	# 3. Validate DLL and espeak-ng-data assets
	default_dll = ADDON_DIR / "synthDrivers" / "espeak-ng.dll"
	default_data = ADDON_DIR / "synthDrivers" / "espeak-ng-data"
	has_local_binaries = default_dll.exists() or default_data.exists()

	if args.check_only and not args.compile_espeak and not has_local_binaries:
		print(
			"Note: skipping eSpeak NG binary checks (not present in addon/synthDrivers/; "
			"pass --compile-espeak to compile and validate them)."
		)
	else:
		try:
			validate_espeak_assets(espeak_dll=espeak_dll, espeak_data_dir=espeak_data_dir)
		except (OSError, ValueError) as exc:
			print(f"ERROR: {exc}", file=sys.stderr)
			return 1

	print(
		f"Validated {manifest['name']} {manifest['version']} "
		f"(NVDA {manifest['minimumNVDAVersion']} - {manifest['lastTestedNVDAVersion']})"
	)

	if args.check_only:
		return 0

	# 4. Package .nvda-addon archive atomically
	try:
		addon_path, checksum, file_count = build_addon(
			args.output_dir,
			manifest,
			espeak_dll=espeak_dll,
			espeak_data_dir=espeak_data_dir,
			espeak_src=args.espeak_src,
			sonic_dir=effective_sonic_dir,
		)
	except (OSError, RuntimeError) as exc:
		print(f"ERROR: {exc}", file=sys.stderr)
		return 1

	size_mb = addon_path.stat().st_size / (1024 * 1024)
	print(f"Built: {addon_path} ({file_count} files, {size_mb:.2f} MiB)")
	print(f"SHA-256: {checksum}")

	if args.github_output:
		write_github_outputs(
			{
				"addon_path": addon_path.as_posix(),
				"addon_filename": addon_path.name,
				"addon_name": manifest["name"],
				"version": manifest["version"],
				"sha256": checksum,
			}
		)

	return 0


if __name__ == "__main__":
	raise SystemExit(main())
