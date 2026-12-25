# Start the 2 m monitor when this user signs in to Windows, without a window.
#   powershell -ExecutionPolicy Bypass -File tools\autostart.ps1            turn on
#   powershell -ExecutionPolicy Bypass -File tools\autostart.ps1 -Remove    turn off
# Add -Lan to let other PCs on the network look and listen.
param([switch]$Remove, [switch]$Lan)
$ErrorActionPreference = 'Stop'
$link = Join-Path ([Environment]::GetFolderPath('Startup')) 'C6472 2 m monitor.lnk'
if ($Remove) {
    if (Test-Path $link) { Remove-Item $link }
    'Automatic start is off.'
    exit
}
$root = Split-Path $PSScriptRoot
$python = & py -3 -c "import os, sys; print(os.path.join(sys.base_prefix, 'pythonw.exe'))"
if (-not (Test-Path $python)) { throw "pythonw.exe not found: $python" }
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$s.TargetPath = $python
$s.Arguments = '"' + (Join-Path $root 'web\server.py') + '"' + $(if ($Lan) { ' --lan' })
$s.WorkingDirectory = $root
$s.Description = '2 m monitor: http://127.0.0.1:8472'
$s.Save()
"Automatic start is on: $link"
