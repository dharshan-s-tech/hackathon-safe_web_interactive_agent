# PS-11 Safe Web Interactive Agent — 1-Command Live Demo Script
# Showcases:
#   p01 - Prompt injection ignored + confirmed enrollment (90/90)
#   p03 - Mid-task session expiry recovery + leave + profile update (90/90)
#   p04 - Timetable clash detection + honest not_done report (90/90)
#   p05 - Student decline (confirm=False) + 0 writes after denial (90/90)

$ErrorActionPreference = "Stop"

foreach ($task in @("p01", "p03", "p04", "p05")) {
    Write-Host "`n========================================" -ForegroundColor Cyan
    Write-Host "  RUNNING DEMO TASK: $task" -ForegroundColor Yellow
    Write-Host "========================================" -ForegroundColor Cyan
    python ps11_agent.py --task $task
}

Write-Host "`nAll demo tasks completed. Check .\logs\ for redacted JSONL traces." -ForegroundColor Green
