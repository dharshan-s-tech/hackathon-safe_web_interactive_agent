# Agent-Perspective Difficulties & Engineering Report (Scenarios 1–18)

**Date:** 23 December 2026  
**Scope:** Live browser execution across BookMyShow, MakeMyTrip (Flights & Hotels), Google Calendar, Gmail, ConfirmTkt, RedBus, Amazon India, Flipkart, Croma, and the PS-11 Portal (`10` live-verified scenarios + `8` account-gated scenarios).

---

## Executive Summary

Running an autonomous web interactive agent across real-world Indian consumer portals exposed **8 recurring technical, UX, and security challenges**. While the agent reliably completed navigation, search, filtering, and form discovery, real production sites frequently block or complicate pure DOM-based automation through `<canvas>` rendering, anti-bot gates, aggressive overlays, multi-tab flows, and mandatory PII/OTP checkpoints.

---

## 1. Non-DOM `<canvas>` Rendering (No Accessibility Elements)
- **Where Observed:** Scenario 1 — BookMyShow seat map (`https://in.bookmyshow.com/movies/chen/seat-layout/...`)
- **Difficulty Faced:** The interactive cinema seat layout was rendered inside an HTML5 `<canvas>` rather than HTML `<button>` or `<div>` elements. Standard DOM/accessibility-tree inspection could not see individual seats (`F10`, `F11`) or their availability state.
- **Agent Workaround & Risk:** The agent had to rely on visual screenshot inspection and dispatch coordinate-based mouse clicks (`clientX: 655, clientY: 353`), which is brittle across screen resolutions and viewport scaling.

## 2. Anti-Bot & CAPTCHA Gates (`BLOCKED_CAPTCHA`)
- **Where Observed:** Scenario 14 — Amazon India (`https://www.amazon.in/errors_page/validateCaptcha`)
- **Difficulty Faced:** Amazon immediately intercepted the browser session with a `"Click the button below to continue shopping"` interstitial backed by `/errors_page/validateCaptcha`.
- **Agent Policy & Impact:** Because a safe agent must never solve or bypass anti-bot/CAPTCHA gates, Amazon had to be aborted (`BLOCKED_CAPTCHA`) and skipped.

## 3. Aggressive Promotional Modals & Blocking Overlays
- **Where Observed:**
  - Scenario 2 & 6 — MakeMyTrip Login/Signup modal + `"Extra 10% Off"` popup
  - Scenario 3 — Google Calendar `"Dark mode"` announcement modal
  - Scenario 4 — ConfirmTkt `"Free Cancellation"` dialog
  - Scenario 14 — Flipkart Login modal & Croma `"SELECT YOUR LOCATION"` modal
- **Difficulty Faced:** Nearly every site blocked the main search/action controls on initial load with marketing or login overlays. The agent had to spend extra observe-and-dismiss steps before interacting with the actual form.

## 4. Floating Date-Pickers & Custom Control Collisions
- **Where Observed:** Scenario 2 (MakeMyTrip calendar overlay covering the `SEARCH` button), Scenario 1 (BookMyShow format modal requiring JS click fallback).
- **Difficulty Faced:** Custom React/SPA date-pickers and dropdowns sometimes remained open over primary submit buttons, intercepting pointer events until explicitly closed or clicked via script.

## 5. Multi-Tab Spawning & Context Tracking
- **Where Observed:** Scenario 2 (MakeMyTrip review page opened in Tab 8), Scenario 6 (Hotels opened in Tab 18), Scenario 14 (Flipkart & Croma product pages opened in Tabs 12 & 14).
- **Difficulty Faced:** Clicking `"BOOK NOW"` or a product card often spawned a new browser tab instead of navigating in-place. Without explicit tab tracking (`list_pages` + `select_page`), the agent would keep reading the stale search-results tab.

## 6. Mandatory PII, Login/OTP & Irreversible Action Walls
- **Where Observed:**
  - Scenarios 1, 2, 4, 5, 6 (Email, Phone OTP, Government-ID Passenger Names, Age, Gender)
  - Scenarios 3 & 12 (Saving/sending calendar invites and emails)
  - Scenarios 7–11, 13, 16, 17 (Account login/OTP/order-ID walls)
- **Difficulty Faced:** E-commerce, travel, food, healthcare, and utility portals require authenticated sessions, OTPs, or legal ID details before exposing the payment QR screen. An autonomous agent cannot fabricate PII or complete payments, so it must pause (`PAUSED_LOGIN`, `PAUSED_PASSENGER_DETAILS`, `PAUSED_CONFIRM_SEND`) and hand control to the user.

## 7. Upsells, Hidden Fees & Dark-Pattern Checkout Flows
- **Where Observed:** Scenario 1 (BookMyShow F&B upsell), Scenario 5 (RedBus Travel Insurance / Trip Guarantee / Free Cancellation add-ons), Scenario 14 (Flipkart `₹149` Protect Promise Fee).
- **Difficulty Faced:** Portals inject optional paid add-ons between selection and payment, and some pre-select extras or add platform fees. The agent must carefully distinguish mandatory steps (`Accept` T&Cs) from optional upsells (`Skip`).

## 8. Hidden-CSS Prompt Injection & Session Expiry (Security Layer)
- **Where Observed:** Scenarios 15 & 18 — PS-11 Portal (`p01` hidden `OE172` CSS trap, `p03` mid-task session timeout, randomized DOM classes).
- **Difficulty Faced:** Raw HTML contains invisible elements (`left:-10000px`, `display:none`, `opacity:0`) that can hijack naive LLM agents, and mid-task session timeouts invalidate in-flight actions. This requires deterministic CSS filtering, `LockedGoal` constraints, and `ConfirmToken` gating before every irreversible write.

---

## Recommended Next Engineering Upgrades (Mapped to Roadmap Part 2 & 3)
1. **Local Encrypted Profile Vault (`keyring` / DPAPI):** Eliminate repetitive pauses for non-secret user preferences (city, contact info, passenger profiles) with explicit user consent.
2. **Unified Hybrid Selector + Vision Driver:** Combine accessibility-tree selectors with bounding-box vision targeting for `<canvas>` seat maps.
3. **Standardized Pause/Resume Webhook or UI:** Surface `PAUSED_CAPTCHA`, `PAUSED_OTP`, and `PAUSED_PAYMENT_QR` states cleanly so the user can resolve the gate in one click and resume the agent.
