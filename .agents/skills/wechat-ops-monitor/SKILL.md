---
name: wechat-ops-monitor
description: "Read-only operational status report for WeChat daily draft scheduling, weekly topic analytics, VPN heartbeat, and runtime recovery. Use when the user asks for recent WeChat account status, scheduled task health, weekly plan status, VPN heartbeat status, or an operations summary."
---

# WeChat Operations Monitor

## Mission

Provide an evidence-backed, read-only snapshot of the local WeChat_control production workflow. The user should be able to invoke this Skill and ask, for example:

- 汇报下最近的公众号情况
- 检查一下定时发送、周计划和 VPN 心跳
- 只看最近 24 小时的异常
- 周度选题计划现在还有效吗？
- 日常任务下一次什么时候运行？

The Skill inspects existing Windows Task Scheduler metadata, controller manifests, analytics logs/reports, the shared weekly plan and the persisted VPN heartbeat status. It summarizes what actually happened, what is scheduled next, what is healthy, and what needs attention.

This is an **on-demand snapshot**, not a continuously running daemon. It does not send notifications between invocations and must not create a new Windows scheduled task.

## Non-negotiable read-only boundary

This Skill is for observation only. It MUST NOT:

- Start, stop, restart, enable, disable, register, delete or modify any Windows scheduled task or process.
- Run Run_WeChat_Drafts.bat, Run_Weekly_Topic_Optimization.bat, scripts/run_weekly_analytics.bat, scripts/run_autonomous.py or any production workflow.
- Run a heartbeat check (--once) or start the heartbeat service. Reading vpn_heartbeat.py --status is allowed; reading the persisted status.json directly is preferred.
- Open Edge, access WeChat web pages, trigger login/QR/2FA, manipulate browser profiles, or access cookies.
- Create drafts, assign collections, publish, schedule publication, or mass-send.
- Modify, repair, delete, rotate, truncate, or clean up logs, JSON files, manifests, state files, locks, ledgers or credentials.
- Call OpenCode Workers merely to inspect status. Do not incur model/token cost for routine monitoring.
- Claim an operation succeeded based on a BAT exit code alone.

Use PowerShell/CIM and file reads only. If access is denied or a source is missing, report UNKNOWN with the reason; do not attempt to repair access.

## Project root and time handling

Expected local project root: E:\Agent\WeChat.

1. Confirm the current working directory and resolve the repository root. Do not silently inspect another clone or a hard-coded stale workspace.
2. Confirm the current Windows local time and timezone offset. Use timestamps as stored; preserve their timezone offsets. Do not compare UTC checked_at values directly with local wall-clock strings without parsing timezone information.
3. Record the report generation time and the period being summarized.
4. Default scope:
   - Daily automation: latest scheduled execution and latest controller run, plus the last 24 hours of run activity.
   - Weekly analytics: latest weekly sync and current weekly plan freshness/validity (normally a seven-day validity window).
   - VPN heartbeat: current Task Scheduler/process state and latest persisted heartbeat reading.
5. If the user asks for a different period, honor it. Never imply that the latest run occurred inside the requested period when it did not.

## Evidence sources

### 1. Windows scheduled tasks

Inspect these known task names (search by task name because they may be hidden or stored under a task folder):

| Task | Expected role | Expected trigger |
|---|---|---|
| WeChat_Drafts_Autonomous_0100 | Daily draft automation | Daily 01:00 |
| WeChat_Weekly_Analytics_Sync | Weekly analytics/strategy refresh | Sunday 23:30 |
| UCAS_WebVPN_Heartbeat | Institutional WebVPN heartbeat | At Windows logon |

Use read-only commands such as Get-ScheduledTask, Get-ScheduledTaskInfo, and Get-CimInstance. For each task record:

- Whether it exists and is enabled.
- Scheduler state (Ready, Running, etc.).
- Last run time, last task result, next run time.
- Trigger and action target at a high level, without printing secret-bearing command arguments.
- Whether the task's target script/file exists.

Do not infer current workflow success from LastTaskResult alone. Correlate it with the latest application-level run record.

Important interpretation:
- LastTaskResult = 0 means the scheduled action last returned success; it does not prove all application-level business outcomes succeeded.
- LastTaskResult = 267009 / 0x41301 is Task Scheduler's SCHED_S_TASK_RUNNING status, not an application failure.
- A nonzero code must be reported as observed and correlated with logs/manifests. Do not invent a meaning for an undocumented code.
- A previous scheduled failure remains visible even when a later manual run succeeded. Report both separately.

If a known task is absent, report that it was not found. Do not create it.

### 2. Daily draft controller

Primary runtime evidence:

- data/autonomous_runs/**/controller_manifest.json
- data/autonomous_runs/**/final_report.json
- data/autonomous_runs/**/events.jsonl
- Account-scoped controller files under the same run directory, including delivery_result.json and collection_result.json when present.
- Linked pipeline run manifests under data/daily_runs/<date>/<account_key>/<pipeline_run_id>/run_manifest.json, when needed to explain a failure stage.

The controller root in the current implementation is data/autonomous_runs. Discover the newest run by parsed created_at / updated_at / finished_at and confirm the actual files; do not rely only on folder names or modification times.

For the newest controller run, report:

- Controller run ID, start/finish/update time and top-level status.
- Per-account status for guoke_lowcarbon (国科低碳视界) and research_subscription (成核生长).
- Failed stage and redacted error summary when available.
- Article count, draft/readback verification and collection state when available.
- Outstanding/recovery-required account count.
- Worker job states and unresolved count only when recorded in the manifest/report.
- Token/usage summary only when a genuine usage record is present; preserve the source's distinction between OpenCode usage and other platform usage.

Interpretation:
- COMPLETED is a controller-level successful completion. Confirm both account states are COMPLETED and any expected draft readback checks passed before describing both accounts as successful.
- NEEDS_RECOVERY, RECOVERY_REQUIRED, COLLECTION_PENDING, FAILED_PREFLIGHT, WAITING_FOR_WORKERS, or an active RUNNING state must be surfaced explicitly.
- A manifest can be newer than an old scheduler result. Do not merge their statuses into one ambiguous success/failure.
- A created draft is not a published article. The current workflow is draft-oriented; never describe a draft as publicly published.
- If no controller manifest exists, report UNKNOWN / no controller evidence found, not success.

For account-level details, prefer the structured manifest/report over parsing free-form console logs. Use events.jsonl or pipeline manifests only to explain a discrepancy or failed stage.

### 3. Weekly analytics and topic plan

Evidence sources:

- Scheduler log: data/logs/analytics_scheduler.log
- Sync reports: newest relevant data/analytics/weekly_sync_YYYYMMDD.json
- Shared plan: data/strategy/weekly_topic_plan.json
- Topic catalog for ID validation: config/topics_taxonomy.json

Find the most recent weekly run_id using structured report and log timestamps. Do not assume a log tail belongs to the latest completed run without matching its run ID.

For the latest weekly run report:

- run_id, start/end time and actual run status.
- For each account: articles_synced, valid_rewards, and status.
- plan_write.status, updated_accounts, and manual_preserved.
- Whether a new automatic plan was written or an older valid plan was merely retained.

For weekly_topic_plan.json, validate:

- JSON parses and the expected account objects exist.
- updated_at, each account's automatic.generated_at, and automatic.valid_until are parseable and not in the future beyond reasonable clock skew.
- The plan is not expired at report time.
- Each account has automatic Slots 2, 3 and 4; each has a nonempty topic_id that exists in config/topics_taxonomy.json. Check evidence_status when the field is present.
- manual and custom_topics fields exist and have not obviously been replaced by a malformed structure.
- Compare report updated_accounts and manual_preserved with the actual shared file.

Interpretation:
- plan_write.status = SUCCESS is necessary but not sufficient: confirm the actual shared plan file and both account slot maps.
- valid_rewards = 0 or NO_VALID_NEW_DATA alone is not proof of a technical failure. Inspect whether usable historical UCB plans were retained/written and whether the shared plan remains valid.
- Empty automatic slots, expired plans, unknown topic IDs, an account missing Slots 2–4, or a write report that disagrees with the final file are ATTENTION or CRITICAL according to impact.
- If the latest run failed but a previous plan remains valid, report “latest refresh failed; previous plan still valid until …”. Do not describe it as a fresh successful update.
- Do not modify the plan or taxonomy.

### 4. VPN heartbeat

Read-only evidence sources:

- Scheduled task: UCAS_WebVPN_Heartbeat
- Persisted status: data/runtime/vpn_heartbeat/status.json
- Service log: data/runtime/vpn_heartbeat/heartbeat.log
- Process evidence: a pythonw.exe process whose command line identifies vpn_heartbeat.py --service (inspect only; do not print the full command line).
- Configuration config/vpn_heartbeat.json may be read for the configured interval and status directory, but never display the cookie path or secret values.

The heartbeat status currently records fields such as state, checked_at, http_status, success, consecutive_failures and detail. Report only safe operational fields. Never print cookie_file, cookie values, cookie names, cookie contents, tokens, or authentication headers.

Determine heartbeat freshness using the configured interval_seconds (the code default is 300 seconds when not overridden). Allow a small scheduling margin; state the threshold used. Do not assume that a running pythonw.exe alone means heartbeat requests are succeeding.

Interpretation:
- state = HEALTHY, success = true, HTTP 200, and a recent checked_at support a healthy heartbeat.
- AUTH_EXPIRED, COOKIE_FILE_MISSING, COOKIE_INVALID, HTTP_ERROR, or NETWORK_ERROR are problems; quote only the safe state and concise detail.
- A stale checked_at, missing status file, unreadable status file, or mismatch between task/process/status evidence must be reported.
- Task Scheduler = Running / LastTaskResult = 267009 is not a heartbeat success claim; the persisted successful request is the evidence of connectivity.
- Do not read or test the Cookie itself.

### 5. Optional runtime/recovery signals

If relevant to a current issue, inspect the latest controller's recovery summary, process lease and worker state read-only. Do not remove stale-looking locks or restart workers.

Only mention OpenCode Worker usage when it is present in the run's structured usage summary. If it is absent, state “本次记录未提供用量数据” rather than estimating. Do not invoke a usage-report Worker or any model merely to fill a gap.

## Status model

Use exactly four simple labels:

- HEALTHY — current, mutually consistent evidence confirms the component is functioning.
- ATTENTION — a warning, stale result, partial completion, upcoming expiry or non-blocking discrepancy exists.
- CRITICAL — a currently disabled/missing required task, current failure, unrecovered daily run, expired/missing weekly plan needed by daily automation, or unhealthy/expired heartbeat blocks normal operation.
- UNKNOWN — evidence is unavailable, unreadable, contradictory or access is denied; do not guess.

Do not report HEALTHY from a single green signal if another authoritative source contradicts it. Explain mixed states separately (for example, “daily task is enabled, but today's scheduled invocation failed; a later manual run completed”).

Overall status:
- CRITICAL if any core component currently blocks expected operation.
- Otherwise ATTENTION if one or more components have unresolved warnings.
- UNKNOWN if a critical source could not be inspected and health cannot be established.
- Otherwise HEALTHY.

Explain exactly why a status was assigned. A warning about an old run must be labelled historical when a newer run has superseded it.

## Default report format

Respond in Chinese. Be concise but actionable.

Start with:
- Snapshot time (include timezone)
- Observation window
- Overall status

Then provide a compact table:

| 子系统 | 状态 | 最近证据 | 下次计划/有效期 |
|---|---|---|---|
| 日常定时草稿 | ... | scheduler result + latest controller result, clearly distinguished | next scheduled time |
| 周度流量/选题 | ... | latest weekly run + per-account rewards/write status | plan valid_until |
| UCAS VPN 心跳 | ... | heartbeat state, checked_at, HTTP status, process/task evidence | At logon / configured interval |

After the table, include:

1. **公众号账号情况** — one line per account with daily controller status and weekly Slot 2–4 validity.
2. **需要关注** — list only actual warnings/failures; state the evidence and impact.
3. **建议动作** — recommend the smallest next action. Never execute it automatically.

When all components are healthy, say explicitly that no intervention is currently indicated. Do not pad the report with generic advice.

## User-request modes

- “汇报最近公众号情况” — default summary across daily, weekly and VPN components.
- “只看异常” — report only ATTENTION / CRITICAL / UNKNOWN items, but still state if none were found.
- “展开日常任务” — inspect controller manifests, account results and failed stages in more detail.
- “展开周计划” — inspect run IDs, rewards, plan writing, slots, freshness and manual preservation.
- “检查 VPN” — inspect the heartbeat task/process/status only; never touch credentials.
- “最近 7 天” — use a seven-day event/run window while still showing current plan validity and current heartbeat state.

If the user asks to fix, restart, resume, rerun or change anything, stop the read-only monitoring procedure and ask for/obtain a separate explicit task authorization. A monitoring request itself never authorizes repairs or production execution.
