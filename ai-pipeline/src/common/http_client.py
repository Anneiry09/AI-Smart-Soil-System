from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import requests

CHUNK_SIZE = 65536


def _validate_magic(path: Path, expected_magic: bytes | tuple[bytes, ...]) -> None:
    prefixes = (expected_magic,) if isinstance(expected_magic, bytes) else tuple(expected_magic)
    max_len = max((len(prefix) for prefix in prefixes), default=0)
    with path.open("rb") as fh:
        header = fh.read(max_len)
    if not any(header.startswith(prefix) for prefix in prefixes):
        raise ValueError(
            f"Invalid file magic {header!r} for {path}; expected one of {prefixes!r}"
        )


def download_file(
    url: str,
    dest: Path,
    timeout: float = 60.0,
    retries: int = 3,
    expected_magic: bytes | tuple[bytes, ...] | None = None,
    overwrite: bool = False,
    params: dict[str, Any] | list[tuple[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> Path:
    dest = Path(dest)
    if dest.exists() and not overwrite:
        if expected_magic is not None:
            _validate_magic(dest, expected_magic)
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_suffix(dest.suffix + ".part")
    attempts = max(1, retries)
    last_error: Exception | None = None

    for attempt in range(attempts):
        try:
            with requests.get(
                url,
                params=params,
                headers=headers,
                timeout=timeout,
                stream=True,
            ) as resp:
                if resp.status_code >= 500:
                    raise requests.HTTPError(
                        f"Transient HTTP {resp.status_code} for {url}",
                        response=resp,
                    )
                if resp.status_code != 200:
                    raise RuntimeError(f"Unexpected HTTP {resp.status_code} for {url}")

                with part_path.open("wb") as fh:
                    for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                        if chunk:
                            fh.write(chunk)

            if expected_magic is not None:
                _validate_magic(part_path, expected_magic)

            part_path.replace(dest)
            return dest
        except ValueError:
            part_path.unlink(missing_ok=True)
            raise
        except requests.RequestException as exc:
            part_path.unlink(missing_ok=True)
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(2 ** (attempt + 1))
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

    assert last_error is not None
    raise last_error
