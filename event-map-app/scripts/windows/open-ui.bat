@echo off
rem Открыть веб-интерфейс Event Map, развёрнутый в Kubernetes (Docker Desktop).
rem В Docker Desktop с кластером на основе kind порт NodePort 30080 не
rem пробрасывается на компьютер, поэтому интерфейс открывается через
rem kubectl port-forward в отдельном окне (окно не закрывать во время показа).
chcp 65001 >nul
curl -s -o nul --max-time 3 http://localhost:30080/healthz && goto open
start "Event Map: port-forward 30080 (не закрывать)" /min kubectl -n event-map port-forward --address 127.0.0.1 svc/frontend 30080:8080
set /a N=0
:wait
timeout /t 1 /nobreak >nul
curl -s -o nul --max-time 2 http://localhost:30080/healthz && goto open
set /a N+=1
if %N% LSS 20 goto wait
echo Не удалось открыть порт 30080. Проверьте: kubectl -n event-map get pods
exit /b 1
:open
start "" http://localhost:30080
exit /b 0
