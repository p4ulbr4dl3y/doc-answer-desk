# Local OCR-RAG stand on Windows + CUDA: the three llama.cpp model servers of the Colab preset
# (Gemma 4 E2B, Giga-Embeddings, ru-reranker-edge-150m), the API on those live models and the
# web UI. Every service is a detached process with its own log, so it outlives the terminal.
#
#   powershell -ExecutionPolicy Bypass -File labs/win_stand.ps1 up      # start what is down
#   powershell -ExecutionPolicy Bypass -File labs/win_stand.ps1 status
#   powershell -ExecutionPolicy Bypass -File labs/win_stand.ps1 down
#
# Needs: a llama.cpp CUDA build (OCRAG_LLAMA_SERVER, default ~/.local/llama.cpp/llama-server.exe)
# and the three GGUF files in OCRAG_GGUF_DIR (default ~/models/gguf), see docs/PRODUCTION_STACK.md.
# State and logs go to OCRAG_STAND_HOME (default ~/.local/ocrrag-stand).
param([ValidateSet('up', 'down', 'status')][string]$Mode = 'status')

$Repo   = Split-Path -Parent $PSScriptRoot
$Llama  = if ($env:OCRAG_LLAMA_SERVER) { $env:OCRAG_LLAMA_SERVER } else { Join-Path $HOME '.local\llama.cpp\llama-server.exe' }
$Models = if ($env:OCRAG_GGUF_DIR) { $env:OCRAG_GGUF_DIR } else { Join-Path $HOME 'models\gguf' }
$Home2  = if ($env:OCRAG_STAND_HOME) { $env:OCRAG_STAND_HOME } else { Join-Path $HOME '.local\ocrrag-stand' }
$Logs   = Join-Path $Home2 'logs'
$State  = Join-Path $Home2 'state'
New-Item -ItemType Directory -Force $Logs | Out-Null

$Services = [ordered]@{
  rerank = @{ Port = 18090; File = $Llama; Cwd = $Home2; Args = @(
      '-m', "$Models\edge150m-Q8_0.gguf", '--host', '127.0.0.1', '--port', '18090', '--reranking',
      '-ngl', '99', '-c', '8192', '-b', '8192', '-ub', '8192', '-np', '4', '--alias', 'ru-reranker-edge-150m') }
  embed = @{ Port = 18098; File = $Llama; Cwd = $Home2; Args = @(
      '-m', "$Models\giga-embeddings-480m-0826-q8_0.gguf", '--host', '127.0.0.1', '--port', '18098',
      '--embeddings', '--pooling', 'mean', '-ngl', '99', '-c', '16384', '-b', '4096', '-ub', '4096',
      '-np', '4', '--alias', 'giga-embeddings') }
  answerer = @{ Port = 18081; File = $Llama; Cwd = $Home2; Args = @(
      '-m', "$Models\gemma-4-E2B-it-Q4_K_M.gguf", '--host', '127.0.0.1', '--port', '18081', '--jinja',
      '--reasoning', 'off', '-ngl', '99', '-fa', 'on', '-c', '65536', '-np', '4', '-b', '2048', '-ub', '512',
      '--temp', '1.0', '--top-p', '0.95', '--top-k', '64', '--alias', 'gemma-4-E2B-it') }
  api = @{ Port = 8000; File = 'uv'; Cwd = $Repo; Args = @(
      'run', 'python', 'scripts/demo_stand.py', '--host', '127.0.0.1', '--port', '8000',
      '--state-dir', $State, '--llm-url', 'http://127.0.0.1:18081/v1', '--llm-model', 'gemma-4-E2B-it',
      '--embed-url', 'http://127.0.0.1:18098', '--rerank-url', 'http://127.0.0.1:18090') }
  web = @{ Port = 5173; File = 'npm.cmd'; Cwd = (Join-Path $Repo 'apps\web'); Args = @(
      'run', 'dev', '--', '--host', '127.0.0.1', '--port', '5173') }
}

function Test-Port([int]$Port) {
  [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

switch ($Mode) {
  'up' {
    $env:OCRAG_LLM_EXTRA_BODY_JSON = '{"chat_template_kwargs":{"enable_thinking":false},"top_p":0.8,"top_k":20,"min_p":0.0}'
    $env:OCRAG_API = 'http://127.0.0.1:8000'
    foreach ($name in $Services.Keys) {
      $s = $Services[$name]
      if (Test-Port $s.Port) { "{0,-9} already up :{1}" -f $name, $s.Port; continue }
      $p = Start-Process -FilePath $s.File -ArgumentList $s.Args -WorkingDirectory $s.Cwd -WindowStyle Hidden `
        -RedirectStandardOutput "$Logs\$name.out.log" -RedirectStandardError "$Logs\$name.err.log" -PassThru
      Set-Content -Path "$Logs\$name.pid" -Value $p.Id
      for ($i = 0; $i -lt 120 -and -not (Test-Port $s.Port); $i++) { Start-Sleep -Milliseconds 500 }
      "{0,-9} {1} :{2} (pid {3})" -f $name, $(if (Test-Port $s.Port) { 'up' } else { 'STARTING/FAILED, see logs' }), $s.Port, $p.Id
    }
  }
  'down' {
    foreach ($name in $Services.Keys) {
      $port = $Services[$name].Port
      Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
      "{0,-9} down" -f $name
    }
  }
  'status' {
    foreach ($name in $Services.Keys) {
      "{0,-9} {1} :{2}" -f $name, $(if (Test-Port $Services[$name].Port) { 'up  ' } else { 'down' }), $Services[$name].Port
    }
    "logs: $Logs"
  }
}
