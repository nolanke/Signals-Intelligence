# Install speech to text (Whisper small.en, about 800 MB) for the 2 m monitor in its
# own folder. Downloads from pypi.org and huggingface.co; afterwards it works offline.
#   powershell -ExecutionPolicy Bypass -File tools\setup_whisper.ps1
# To remove it, delete %LOCALAPPDATA%\C6472-whisper.
$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'C6472-whisper'
$python = Join-Path $dir 'venv\Scripts\python.exe'
if (-not (Test-Path $python)) { & py -3 -m venv (Join-Path $dir 'venv') }
& $python -m pip install --quiet --disable-pip-version-check faster-whisper==1.2.1
if ($LASTEXITCODE) { throw 'pip failed' }
$env:HF_HUB_DISABLE_TELEMETRY = '1'
& $python -c "import sys; from faster_whisper import download_model; download_model('small.en', output_dir=sys.argv[1])" (Join-Path $dir 'small.en')
if ($LASTEXITCODE) { throw 'The model could not be downloaded' }
'Speech to text is installed. Restart the monitor.'
