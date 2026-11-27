"""Parse worker: the isolated half of ingest (ADR-0074 §6).

The API stages uploads and admits jobs; this process claims and parses them. Same image
as the API, separate container, no HTTP surface: native parsers (pdfium, paddle) run
here, far from the process that holds key digests, behind the container limits in
`docker-compose.yml`.
"""

from ocrrag_worker.__main__ import main

__all__ = ["main"]
