# Rebuilds Downloader.exe and Setup.exe (the installer).
# Needs: pip install pyinstaller pillow gallery-dl
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$tmp = Join-Path $env:TEMP "dl_build"
Set-Location $here
python music_dl.py --make-icon

# 1) the app
python -m PyInstaller --noconfirm --onefile --windowed --name Downloader --icon "$here\icon.ico" `
    --add-data "$here\logo.png;." --add-data "$here\egg_icon.png;." --add-data "$here\egg_logo.png;." --collect-all gallery_dl --distpath "$here" --workpath "$tmp\work1" --specpath "$tmp" music_dl.py

# 2) the installer (bundles Downloader.exe; asks for administrator rights because it writes to Program Files)
python -m PyInstaller --noconfirm --onefile --windowed --uac-admin --name Setup --icon "$here\icon.ico" `
    --add-data "$here\Downloader.exe;." --add-data "$here\icon.ico;." --add-data "$here\logo.png;." `
    --distpath "$here" --workpath "$tmp\work2" --specpath "$tmp" installer.py

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$here\__pycache__" -ErrorAction SilentlyContinue
Get-ChildItem "$here\*.exe" | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }

