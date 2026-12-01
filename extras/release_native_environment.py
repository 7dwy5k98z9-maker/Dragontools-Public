"""Select native Windows build inputs without inheriting unrelated tool DLLs."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys


OPENSSL_NAMES = ("libcrypto-3-x64.dll", "libssl-3-x64.dll")


def clean_search_path(python_prefixes, windows_root, openssl_root):
    candidates = [openssl_root]
    for prefix in python_prefixes:
        candidates.extend((prefix, prefix / "Scripts", prefix / "DLLs"))
    candidates.extend((windows_root / "System32", windows_root))
    return os.pathsep.join(dict.fromkeys(str(path) for path in candidates if path.is_dir()))


def binary_version(path):
    import pefile

    with pefile.PE(str(path), fast_load=False) as image:
        if image.FILE_HEADER.Machine != 0x8664:
            raise RuntimeError(f"Keine x64-Bibliothek: {path}")
        info = getattr(image, "VS_FIXEDFILEINFO", ())
        if not info:
            raise RuntimeError(f"Bibliothek ohne pruefbare Versionsinformation: {path}")
        version = info[0]
        return (version.FileVersionMS >> 16, version.FileVersionMS & 0xffff,
                version.FileVersionLS >> 16, version.FileVersionLS & 0xffff)


def select_native_inputs(windows_root, openssl_root, *, version_reader=binary_version,
                         expected_version=(3, 5, 0)):
    pair = [openssl_root / name for name in OPENSSL_NAMES]
    present = [path.is_file() for path in pair]
    if not all(present):
        raise RuntimeError(f"Unvollstaendiges OpenSSL-Paar in {openssl_root}. "
                           "DRAGONTOOLS_OPENSSL_DIR auf den freigegebenen DLL-Ordner setzen.")
    versions = [version_reader(path) for path in pair]
    if versions[0] != versions[1] or versions[0][0] != 3:
        raise RuntimeError(f"OpenSSL muss ein zusammengehoeriges x64-3.x-Paar sein: {versions}")
    if versions[0][:3] != expected_version:
        raise RuntimeError(f"OpenSSL-Version {versions[0][:3]} ist nicht freigegeben; erwartet {expected_version}. "
                           "Eine neue Kombination erst testen und dann DRAGONTOOLS_OPENSSL_VERSION setzen.")
    selected = list(pair)
    print(f"[INFO] OpenSSL {'.'.join(map(str, versions[0]))}: {openssl_root}")
    runtime = windows_root / "System32" / "ucrtbase.dll"
    if not runtime.is_file():
        raise RuntimeError(f"Windows-Laufzeitbibliothek fehlt: {runtime}")
    version_reader(runtime)
    selected.append(runtime)
    return selected


def prepare_native_environment():
    if sys.platform != "win32":
        return []
    windows_root = Path(os.environ["SystemRoot"]).resolve()
    configured = os.environ.get("DRAGONTOOLS_OPENSSL_DIR")
    openssl_root = Path(configured).resolve() if configured else windows_root / "System32"
    # Do this BEFORE importing OpenCV, PyInstaller or their dependency hooks.
    os.environ["PATH"] = clean_search_path(
        [Path(sys.executable).parent, Path(sys.prefix), Path(sys.base_prefix)],
        windows_root, openssl_root,
    )
    if configured and not all((openssl_root / name).is_file() for name in OPENSSL_NAMES):
        raise RuntimeError(f"DRAGONTOOLS_OPENSSL_DIR enthaelt kein vollstaendiges Paar: {openssl_root}")
    version_text = os.environ.get("DRAGONTOOLS_OPENSSL_VERSION", "3.5.0")
    try:
        expected_version = tuple(int(part) for part in version_text.split("."))
    except ValueError as exc:
        raise RuntimeError("DRAGONTOOLS_OPENSSL_VERSION muss drei Versionszahlen enthalten.") from exc
    if len(expected_version) != 3 or expected_version[0] != 3 or min(expected_version) < 0:
        raise RuntimeError("DRAGONTOOLS_OPENSSL_VERSION muss eine OpenSSL-3.x-Version wie 3.5.0 sein.")
    return select_native_inputs(windows_root, openssl_root, expected_version=expected_version)


def snapshot_native_inputs(paths):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


def verify_native_bundle(data_root, expected):
    for name, digest in expected.items():
        path = data_root / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Build enthaelt eine unerwartete native Bibliothek: {path}")


def bundle_data_root(arguments):
    def option(name, default):
        for index, arg in enumerate(arguments):
            if arg == name:
                return arguments[index + 1]
            if arg.startswith(name + "="):
                return arg.split("=", 1)[1]
        return default
    name = option("--name", "DragonToolsV9")
    contents = option("--contents-directory", "_internal")
    root = Path(option("--distpath", "dist")) / name
    return root if contents == "." else root / contents


if __name__ == "__main__":
    prepare_native_environment()
