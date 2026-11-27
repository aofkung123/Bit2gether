@echo off
rem ขุด Monero ด้วย XMRig ตาม xmrig-config.json (กด Ctrl+C เพื่อหยุด)
chcp 65001 >nul
cd /d "%~dp0"
if not exist "tools\xmrig\xmrig.exe" (
  echo ไม่พบ tools\xmrig\xmrig.exe - อาจถูก Windows Defender กักไว้ ดู docs\XMRIG.md หัวข้อ Defender
  pause
  exit /b 1
)
"tools\xmrig\xmrig.exe" --config="%~dp0xmrig-config.json"
pause
