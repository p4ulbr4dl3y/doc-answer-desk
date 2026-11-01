# plugin-ocr-unlimited

`ocr@1` engine over Unlimited-OCR-2 served by a patched `llama.cpp`. The plugin speaks the
**v2** wire format (`<PAGE><BLOCK>type[x0,y0,x1,y1]<FORK>text`); v1 checkpoints use
`<|det|>…<|/det|>` and are rejected with an explicit error instead of an empty page.

## What the server must be

- weights: `unlimited-ocr2` (`general.architecture = unlimited-ocr2`), not
  `deepseek2-ocr`. `llama-server` refuses the wrong architecture, but a *different* file
  with the same name is easy to serve by accident - check `general.name` with
  `llama-gguf` or the startup log;
- `llama.cpp` built with both model patches:
  - `unlimited-ocr2.patch` - the architecture itself;
  - `no-repeat-ngram.patch` - the sampler. Without it the server ignores
    `no_repeat_ngram_size` and dense table pages loop until `max_tokens`.
- `--mmproj` next to the model. Without the projector the page never reaches the model.

## Run

```bash
cd ~/llama.cpp
git apply ~/models/uocr2/llama.cpp-patch/unlimited-ocr2.patch
git apply ~/models/uocr2/llama.cpp-patch/no-repeat-ngram.patch
cmake --build build -j4 --target llama-server

./build/bin/llama-server \
  -m ~/models/uocr2/uocr2-Q4_K_M.gguf \
  --mmproj ~/models/uocr2/mmproj-uocr2-f16.gguf \
  -c 8192 -np 1 --temp 0 --host 127.0.0.1 --port 8099 --threads 10 \
  --no-repeat-ngram-size 24 --no-repeat-ngram-window 1024
```

`-c 8192` covers one dense A4 page: the model emits up to ~8k tokens for a page of small
print. `-np 1` because a second slot doubles KV memory and this box has 11.8 GB total.

## Prompt order is part of the contract

The model was trained on `<PAGE><image>Multi page parsing.` - the page marker comes
**before** the image, the instruction after it. Any other order produces garbage that
still looks like text, so the client (`client.py`) builds the content list in exactly
that order and a test pins it.

## Failures you should see

| symptom | cause | plugin reaction |
|---|---|---|
| `<|det|>` in the response | v1 weights on the server | `OcrFailed`: "uses Unlimited-OCR v1 markers" |
| page parses to zero blocks | wrong dialect / truncated stream | `OcrFailed` from the parser, not an empty page |
| `finish_reason=length` | page hit `max_tokens` | `OcrFailed`: "truncated" |
| loops on table rows | server built without `no-repeat-ngram.patch` | the sampler field is silently ignored - rebuild |
