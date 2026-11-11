---
id: fmt3-images
owner: arena
scope:
  - docs/tasks/fmt3-images.md
  - packages/lib-storage/**
  - packages/lib-pdf/**
  - packages/plugin-connector-files/**
  - apps/api/**
  - apps/web/src/components/Uploads.tsx
  - apps/web/src/lib/wire.ts
depends_on: [fmt0-foundation, fmt2-pdf-scan]
status: doing
dod:
  - exif-transpose-in-open-image
  - gif-multiframe-support
  - explicit-heic-svg-errors
  - make-check-green
---

# fmt3-images: EXIF-ориентация фотографий, покадровый GIF и явный отказ HEIC/SVG

## Цель
Применять `ImageOps.exif_transpose` при открытии изображений, добавить покадровую поддержку
GIF (`image/gif`) в хранилище, коннектор и API, а также выдавать понятный `UnsupportedFormat`
при загрузке HEIC/HEIF и SVG.
