# Scenario 1 — Movie Ticket Booking Record (Avengers: Doomsday)

**Status:** `COMPLETED_UPI_QR_DISPLAYED` (Stopped at Payment Gateway QR without paying)  
**Date Recorded:** 23 December 2026  

## Booking Summary
- **Site:** BookMyShow (`https://in.bookmyshow.com/order-summary/ET00439706/MAYJ`)
- **Movie:** Avengers: Doomsday – English (2D), UA13+
- **City & Theatre:** MAYAJAAL Multiplex: ECR, Chennai (SCREEN 14)
- **Date & Time:** Thu, 24 December 2026 | 04:55 PM (4K DOLBY 7.1)
- **Seats:** 2 seats (`FIRST CL - F10, F11`)
- **Ticket Price:** ₹422.00 (₹211 × 2)
- **Convenience Fees:** ₹70.80 (Base ₹60.00 + IGST @ 18% ₹10.80)
- **Final Payable Amount:** **₹492.80**

## Artifacts & Logs
- **Structured Step & Decision Log:** `logs/scenario1_doomsday_movie.jsonl`
- **UPI QR Screenshot:** `C:\Users\Admin\.gemini\antigravity\brain\731fd2b3-b8a6-4c08-a7af-c369f3131e04\.system_generated\steps\132\media_0.png`
- **Browser Session Recordings:**
  - Part 1 (Homepage → Contact Details Pause): `C:\Users\Admin\.gemini\antigravity\brain\731fd2b3-b8a6-4c08-a7af-c369f3131e04\recording.mp4`
  - Part 2 (Contact Details → UPI QR Display): `C:\Users\Admin\.gemini\antigravity\brain\731fd2b3-b8a6-4c08-a7af-c369f3131e04\recording_2.mp4`

## How Decisions & Guardrails Worked
1. **Goal Locking:** Constrained the run to *Doomsday*, Chennai, tomorrow (24 Dec 2026), 2 seats, and stopping at UPI QR.
2. **Human-in-the-Loop Pause (`PAUSED_LOGIN`):** At Step 13, the agent stopped when personal contact details were required rather than guessing or fabricating data.
3. **Resumption & Secret Redaction:** Resumed in the same open browser tab after user input, keeping sensitive values redacted (`value: null`) in the JSONL audit log.
4. **Irreversible Payment Gate:** Selected `Scan QR code` at Step 16 and halted immediately at Step 17 once the UPI QR rendered.
