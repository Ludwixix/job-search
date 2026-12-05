# Phase B — Follow-Up Automation & Alerts
**Status:** Ready for Implementation · **Priority:** High (ROI +20–30% more recruiter responses)  
**Complexity:** Medium · **Est. Time:** 6–8 hours  
**Files:** `app/template.html`, `scripts/build_dashboard.py`, `scripts/refresh.py`, tests

---

## 1. Problem Statement

**Current State:** Jobs submitted +7d, +14d, +30d ago are manually tracked. Many are forgotten because:
- No automatic reminders when follow-up windows open
- No clear next-action signals in queue
- Users don't know if radio silence means rejection or still screening
- Follow-up templates must be written fresh each time

**Goal:** Reduce abandoned applications from 40% to <15% by automating follow-up prompts with one-click action buttons.

---

## 2. Solution Overview

### Key Changes
1. **Automated next-action timestamps** — compute `next_action_at` from `steps.submit` + window
2. **Queue alerts** — 🔔 badges on jobs overdue for follow-up
3. **Today KPI** — "Follow-ups due" count linking to filtered queue
4. **One-click composer** — pre-filled follow-up modal with company/role/template selection
5. **Follow-up history** — log each follow-up (channel, timestamp, template used)

### Impact
- **+20–30% follow-up rate**: Passive reminders → active 🔔 prompts
- **+15% screen rate**: Earlier follow-ups catch recruiter attention before decision finalizes
- **Reduced churn**: "It's been a week—time to check in" loop reduces mental overhead

---

## 3. Data Schema Changes

### New Fields on Application Record
```json
{
  "steps": {
    "open": "2026-12-05T10:00:00Z",
    "prepare": "2026-12-05T10:15:00Z",
    "review": "2026-12-05T10:25:00Z",
    "submit": "2026-12-05T10:30:00Z"
  },
  "next_action_at": "2026-12-12T07:00:00Z",    // NEW: computed from submit + 7d
  "follow_up_windows": {                        // NEW: tracking
    "7d_notified": true,
    "14d_notified": false,
    "30d_notified": false
  },
  "followed_up_at": ["2026-12-12T14:30:00Z"],   // NEW: array of follow-up timestamps
  "follow_up_history": [                        // NEW: detailed log
    {
      "timestamp": "2026-12-12T14:30:00Z",
      "channel": "email",
      "template": "Soft Follow-Up v1",
      "subject": "Following up on Field Technician role",
      "body": "..."
    }
  ]
}
```

### Initialization in build_dashboard.py
Add to the data setup (line 673):
```python
# Phase B: Follow-up automation
if "next_action_at" not in r:
    r["next_action_at"] = None  # Computed at build time if steps.submit exists
if "followed_up_at" not in r:
    r["followed_up_at"] = []
if "follow_up_history" not in r:
    r["follow_up_history"] = []
if "follow_up_windows" not in r:
    r["follow_up_windows"] = {"7d_notified": False, "14d_notified": False, "30d_notified": False}
```

---

## 4. UI Changes

### A. Queue Cards — Follow-Up Badges

**Compact Card:** Add badge row before job summary
```
┌─────────────────────────────┐
│ Duncan Solutions – Tech     │
│ 2/4 Prepare in progress     │
│ 🔔 Follow-up due (7 days)   │  ← NEW: clickable badge
│ Duncan Solutions – Tech     │
│ Direct · 🎯 80% · 💰 $38/hr │
└─────────────────────────────┘
```

**CSS:**
```css
.followup-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  padding: 4px 8px;
  border-radius: 6px;
  background: #fff4e6;
  color: #cc7722;
  border: 1px solid #ffcc99;
  cursor: pointer;
  transition: background 0.2s;
}
.followup-badge:hover {
  background: #ffe6cc;
}
.followup-badge.urgent {
  background: #ffe6e6;
  color: #cc2222;
  border-color: #ff9999;
}
```

### B. Today KPI Deck — Follow-Up Count

Add new KPI card after "📧 To apply" card:
```
┌──────────────┐
│ 🔔 Follow-up │
│ Due: 3       │  ← Links to queue with filter="followup-due"
└──────────────┘
```

### C. Modal: Compose Follow-Up

New modal (`#followup-modal`) triggered by:
- Clicking 🔔 badge on card
- Clicking "🔔 Follow-ups due" on Today KPI

**UI:**
```
┌─────────────────────────────────────────┐
│ Follow Up on Field Technician @ Duncan  │
├─────────────────────────────────────────┤
│ ⏱️ Last contact: 7 days ago             │
│ 📧 Email: careers@duncan.com.au         │
├─────────────────────────────────────────┤
│ Template:                               │
│ ⊙ Soft Follow-Up v1 (default)          │
│ ⊙ Persistence Check ("Still reviewing")│
│ ⊙ Pipeline Status ("Where are we?")    │
├─────────────────────────────────────────┤
│ Subject: [auto-filled from template]   │
│ To: careers@duncan.com.au               │
├─────────────────────────────────────────┤
│ [Draft email opens in Outreach modal]  │
│ [Cancel] [Copy to Clipboard] [Send]    │
└─────────────────────────────────────────┘
```

**Follow-up Templates:**
1. **Soft Follow-Up v1** (day 7):
   ```
   Subject: Following up on [Role] @ [Company]
   
   Hi [Contact],
   
   I wanted to follow up on my application for the [Role] position I 
   submitted on [Date]. I remain very interested in this opportunity 
   and would welcome any updates on the timeline.
   
   Best regards,
   [Your Name]
   ```

2. **Persistence Check** (day 14):
   ```
   Subject: Checking in on [Role] application
   
   Hi [Contact],
   
   I realized it's been 2 weeks since I applied for [Role] at [Company]. 
   I'm still enthusiastic about the role and would love to hear if 
   there's any update or additional info I can provide.
   
   Thanks!
   ```

3. **Pipeline Status** (day 21):
   ```
   Subject: Status check on my [Role] application
   
   Hi [Contact],
   
   I wanted to reach out about my application for the [Role] position. 
   Could you share where things stand? I'm keen to understand if 
   I'm still in consideration.
   
   Thanks for your time,
   [Your Name]
   ```

### D. Queue Sort & Filter

Add sort button with new sort option:
```
Sort by: ▼
  - Date Applied (new first)
  - Follow-up Due (oldest first)  ← NEW
  - Fit Score
  - Channel
```

Add filter to show only jobs with `next_action_at < now`:
```
Filters: ▼
  - All (351)
  - To Apply (8)
  - In Progress (3)
  - Follow-up Due (3)   ← NEW
```

---

## 5. Automation Logic (refresh.py)

### Compute next_action_at
Add to build_dashboard.py after line 680:
```python
# Compute next_action_at if steps.submit exists
if r.get("steps", {}).get("submit"):
    submit_ts = datetime.fromisoformat(r["steps"]["submit"].replace('Z', '+00:00'))
    # Next action at +7d, 7am
    r["next_action_at"] = (submit_ts + timedelta(days=7)).replace(hour=7, minute=0, second=0).isoformat()
```

### Check Follow-Up Windows (refresh.py)
Add new function after line 100:
```python
def check_follow_up_windows(r, now):
    """Mark follow-up windows that are now open (but not yet notified)."""
    if not r.get("next_action_at"):
        return
    
    next_action = datetime.fromisoformat(r["next_action_at"].replace('Z', '+00:00'))
    submit_ts = datetime.fromisoformat(r.get("steps", {}).get("submit", "").replace('Z', '+00:00'))
    
    if not submit_ts:
        return
    
    windows = r.get("follow_up_windows", {})
    days_since_submit = (now - submit_ts).days
    
    # Mark windows as notified when they open
    if days_since_submit >= 7 and not windows.get("7d_notified"):
        windows["7d_notified"] = True
        r["follow_up_windows"] = windows
    if days_since_submit >= 14 and not windows.get("14d_notified"):
        windows["14d_notified"] = True
    if days_since_submit >= 30 and not windows.get("30d_notified"):
        windows["30d_notified"] = True
```

Call this in refresh.py's main loop for each active application.

---

## 6. Implementation Checklist

### Template (app/template.html)
- [ ] Add `.followup-badge` and `.followup-badge.urgent` CSS
- [ ] Create `followupBadgeHtml(app, days_since_submit)` helper function
- [ ] Render badge in compact queue cards (before job summary)
- [ ] Add "Follow-up Due" count to Today KPI deck
- [ ] Add filter buttons to queue view
- [ ] Create `#followup-modal` with:
  - [ ] Template selector (3 canned templates)
  - [ ] Pre-filled subject line
  - [ ] Email field (non-editable)
  - [ ] Action buttons (Cancel, Copy, Send)
- [ ] Wire modal open/close to badge clicks

### Scripts
- [ ] Update `build_dashboard.py` to initialize Phase B fields
- [ ] Add `compute_next_action_at()` to build script
- [ ] Update `refresh.py` to call `check_follow_up_windows()`
- [ ] Add "Follow-up Due" filter logic to queue sort

### Tests
- [ ] `test_follow_up_windows_open_at_7d_14d_30d` — timing correct
- [ ] `test_follow_up_badge_renders_on_overdue_jobs` — badge shows
- [ ] `test_followup_modal_prefilll_works` — company/role/template filled
- [ ] `test_follow_up_history_logs_correctly` — each follow-up logged
- [ ] `test_queue_filter_by_followup_due` — filter works

---

## 7. Testing Strategy

### Manual Testing (Phone & Desktop)
1. **Submit an old job** (pretend submit date = 8 days ago)
   - [ ] Badge appears: "🔔 Follow-up due (8 days)"
   - [ ] Badge is clickable
   - [ ] Click opens follow-up modal
   - [ ] Modal pre-fills company/role
   - [ ] Can select template
   - [ ] "Copy to Clipboard" works
   - [ ] Send updates history

2. **Filter queue by follow-up due**
   - [ ] "Follow-up Due (N)" button appears
   - [ ] Click filters to only overdue jobs
   - [ ] Count matches actual overdue count

3. **KPI deck**
   - [ ] "🔔 Follow-up" card shows count
   - [ ] Click links to filtered queue
   - [ ] Desktop & mobile both work

### Unit Tests
- Job with `steps.submit` 7d ago has `next_action_at` = today 7am
- Job with `steps.submit` 6d ago does NOT have badge
- Job with `steps.submit` 30d ago has urgent badge (red)
- Modal templates pre-fill correctly

---

## 8. Rollout Plan

### Soft Launch
- [ ] Deploy to staging (branch `feature/phase-b`)
- [ ] Test all windows: 7d, 14d, 30d
- [ ] Manual smoke test on mobile + desktop
- [ ] Ask for user feedback on template text

### Production
- [ ] Merge to main
- [ ] Deploy via Netlify
- [ ] Monitor follow-up click rate (goal: >50%)
- [ ] Log any failed email sends

---

## 9. Future Enhancements (Phase B+)

- Automated email sends (via SendGrid or AWS SES) instead of copy-paste
- Slack notifications: "3 jobs ready for follow-up this morning"
- Custom template builder (let user save own templates)
- A/B test templates to find highest response rate
- LinkedIn message templates (in addition to email)
- Phone call reminders (voice notification)

---

## 10. Success Criteria

| Metric | Target | Tracking |
|--------|--------|----------|
| Follow-up rate | ↑ 20% → 50% | Count jobs with `followed_up_at.length > 0` / total applied |
| Follow-up speed | Avg 7.2 days | Median `(followed_up_at[0] - steps.submit)` |
| Response rate on follow-ups | ↑ from 5% → 12% | Manual logging in Outcomes tab |
| Adoption | 100% of active apps use feature | UI analytics on badge clicks |

