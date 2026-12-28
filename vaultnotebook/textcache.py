# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Cache for the text of pages."""

import logging
import pathlib
import time

logger = logging.getLogger(__name__)

CACHE_EXPIRY_SECONDS = 300  # 5 minutes
MTIME_PRECISION_SECONDS = 2  # FAT is the least precise


class TextCache:
    """Cache for file contents to improve search performance.

    A cached text is used while size and modification time of the file stay the same.
    File systems store that time with limited precision, so a file that was changed
    just before reading it is read again the next time.
    """

    def __init__(self, expiry_seconds: float = CACHE_EXPIRY_SECONDS) -> None:
        # path -> (text, (modification time, size), time of reading)
        self.cache: dict[pathlib.Path, tuple[str, tuple[int, int], float]] = {}
        self.expiry_seconds = expiry_seconds

    def get_file_content(self, file_path: pathlib.Path) -> str | None:
        """Get file content from cache or read from disk.

        Args:
            file_path: Path to the file

        Returns:
            File content as string or None if error
        """
        try:
            stat = file_path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            now = time.time()

            cached = self.cache.get(file_path)
            if cached and cached[1] == signature and now - cached[2] < self.expiry_seconds:
                return cached[0]

            content = file_path.read_text(encoding="utf-8", errors="ignore")
            if abs(now - stat.st_mtime) > MTIME_PRECISION_SECONDS:
                self.cache[file_path] = (content, signature, now)
            else:
                self.cache.pop(file_path, None)
            return content

        except FileNotFoundError:
            self.cache.pop(file_path, None)
            return None
        except Exception as e:
            logger.error(f"Error reading file {file_path}: {e}")
            return None

    def clear_cache(self) -> None:
        """Clear the entire cache."""
        self.cache.clear()
        logger.info("Search cache cleared")

    def remove_expired(self) -> None:
        """Remove expired entries from cache."""
        now = time.time()
        expired = [
            path for path, entry in self.cache.items() if now - entry[2] >= self.expiry_seconds
        ]
        for path in expired:
            del self.cache[path]
        if expired:
            logger.info(f"Removed {len(expired)} expired cache entries")


# Shared by search and maintenance page
text_cache = TextCache()
