"""Download and verification script for candidate research papers.

Fetches authorized open-access papers from official publisher endpoints with
bounded timeouts, retries, and strict PDF magic-byte validation.
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEST_DIR = PROJECT_ROOT / "data" / "candidate_corpus"

DOWNLOADS = [
    {
        "filename": "cohan_2019_structural_scaffolds.pdf",
        "url": "https://aclanthology.org/N19-1361.pdf",
        "title": "Structural Scaffolds for Citation Intent Classification in Scientific Publications",
    },
    {
        "filename": "karpukhin_2020_dpr.pdf",
        "url": "https://aclanthology.org/2020.emnlp-main.550.pdf",
        "title": "Dense Passage Retrieval for Open-Domain Question Answering",
    },
    {
        "filename": "raffel_2020_t5.pdf",
        "url": "https://jmlr.org/papers/volume21/20-074/20-074.pdf",
        "title": "Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer",
    },
    {
        "filename": "lee_2022_ten_tips.pdf",
        "url": "https://journals.plos.org/ploscompbiol/article/file?id=10.1371/journal.pcbi.1009803&type=printable",
        "title": "Ten quick tips for deep learning in biology",
    },
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/pdf,*/*",
}


def download_file(url: str, dest_path: Path, max_retries: int = 3, timeout_sec: float = 60.0) -> bytes:
    for attempt in range(1, max_retries + 1):
        print(f"[Download] Fetching {url} (Attempt {attempt}/{max_retries})...")
        try:
            with httpx.Client(follow_redirects=True, timeout=timeout_sec, headers=HEADERS) as client:
                response = client.get(url)
                if response.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"HTTP {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                if response.status_code != 200:
                    raise RuntimeError(f"HTTP {response.status_code} on {url}: {response.text[:200]}")
                content = response.content
        except httpx.RequestError as exc:
            print(f"[Warning] Attempt {attempt} failed: {exc}")
            if attempt == max_retries:
                raise
            time.sleep(2.0 * attempt)
            continue
        except httpx.HTTPStatusError as exc:
            print(f"[Warning] Attempt {attempt} failed: {exc}")
            if attempt == max_retries:
                raise
            time.sleep(2.0 * attempt)
            continue
        except RuntimeError:
            raise

        if not content.startswith(b"%PDF-"):
            raise ValueError(f"Content from {url} is not a valid PDF! Starts with: {content[:32]!r}")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        import tempfile

        fd, temp_name = tempfile.mkstemp(prefix=f".{dest_path.name}.", suffix=".part", dir=dest_path.parent)
        part_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            part_path.replace(dest_path)
        finally:
            if part_path.exists():
                part_path.unlink()

        sha = hashlib.sha256(content).hexdigest()
        print(f"[Success] Saved {dest_path.name} ({len(content):,} bytes, SHA-256: {sha[:16]}...)")
        return content
    raise RuntimeError(f"Failed to download {url}")


def main() -> None:
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for item in DOWNLOADS:
        dest_file = DEST_DIR / item["filename"]
        content = download_file(item["url"], dest_file)
        sha = hashlib.sha256(content).hexdigest()
        results.append({
            "filename": item["filename"],
            "url": item["url"],
            "size_bytes": len(content),
            "sha256": sha,
            "title": item["title"],
        })

    print("\n" + "=" * 80)
    print("DOWNLOAD SUMMARY")
    print("=" * 80)
    for r in results:
        print(f"- {r['filename']}: {r['size_bytes']:,} bytes | SHA256: {r['sha256']}")


if __name__ == "__main__":
    main()
