@echo off
rem Открыть веб-интерфейс Event Map, развёрнутый в Kubernetes (Docker Desktop).
rem В Docker Desktop с кластером на основе kind порт NodePort 30080 не
rem пробрасывается на компьютер, поэтому интерфейс открывается через
rem kubectl port-forward в отдельном свёрнутом окне (не закрывать во время показа).
chcp 65001 >nul
curl -s -o nul --max-time 3 http://localhost:30080/healthz && goto open
rem Старый port-forward мог остаться привязанным к удалённому поду — перезапускаем.
taskkill /f /im kubectl.exe >nul 2>&1
powershell -NoProfile -Command "Start-Process kubectl -ArgumentList '-n','event-map','port-forward','--address','127.0.0.1','svc/frontend','30080:8080' -WindowStyle Minimized"
for /l %%i in (1,1,30) do (
  curl -s -o nul --max-time 2 http://localhost:30080/healthz && goto open
  powershell -NoProfile -Command "Start-Sleep -Seconds 1"
)
echo Не удалось открыть порт 30080. Проверьте: kubectl -n event-map get pods
exit /b 1
:open
echo Интерфейс: http://localhost:30080
if not "%1"=="--no-browser" start "" http://localhost:30080
exit /b 0
