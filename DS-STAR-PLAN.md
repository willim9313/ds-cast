# DS-STAR for Claude Code — 框架設計藍圖

> 參考 paper：DS-STAR: Data Science Agent for Solving Diverse Tasks across Heterogeneous
> Formats and Open-Ended Queries（arXiv:2509.21825, Google Cloud / KAIST）
>
> 目標：以本專案資料夾為框架，實作一套 **Claude Code 專屬** 的 DS-STAR，
> 用 subagents / skills / hooks 等原生原語還原 paper 的多代理迭代規劃與驗證流程。
>
> 本版已併入第一～四輪 review 的修訂（見文末「修訂紀錄」）。

---

## 0. 已鎖定的決策

| # | 決策點 | 結論 |
|---|---|---|
| 1 | 驗證/路由的判斷與強制力 | **subagent 判斷 + Stop hook 確定性閘門 + SubagentStop schema 驗證** |
| 2 | 首版範圍 | **DS-STAR 核心 + DS-STAR+ 研究報告**（Algorithm 1 + Algorithm 2） |
| 3 | 執行環境 | **uv 管理的隔離環境**（`pyproject.toml`，所有程式一律 `uv run …`） |

### 貫穿全篇的核心原則

**LLM 只做語意判斷；所有改動 state 結構的動作、以及一切被 hook 信任的旗標，都由確定性腳本獨佔寫入。**
語意判斷（sufficient 與否、add/backtrack、子問題拆解）交 LLM/subagent；
「判斷如何變成結構化狀態」「result 如何擷取」「plan 如何截斷」「`iter`/`status` 如何推進」
全部走 helper 腳本，主 session 一律不准手寫這些欄位——否則閘門會吊在 LLM 自填的旗標上（見 §3、§4）。

---

## 1. Paper 精確演算法（設計地基）

### DS-STAR 核心（Algorithm 1，well-defined query）

1. **Analyze**：對每個資料檔 `Dᵢ`，analyzer 產生 Python 檢視腳本 `s_desc`，執行後得描述 `dᵢ`
   （結構化檔 → schema/dtype/sample；非結構化 → metadata/文字摘要）。可平行、可自我 debug。
2. **Init plan**：`p₀ = Planner(q, {dᵢ})` → `s₀ = Coder(p₀)` → `r₀ = exec(s₀)`，`p = {p₀}`。
3. **迭代迴圈** `k = 0..M-1`：
   - `v = Verifier(p, q, sₖ, rₖ)` → **sufficient / insufficient**（LLM-as-judge）
   - 若 sufficient → break
   - 若 insufficient → `w = Router(p, q, rₖ, {dᵢ})`：
     - `w = "Add Step"` → 計畫正確但不完整，保留 `p`，`l = k`
     - `w = 索引 l` → 第 `l` 步有誤，**截斷回 `{p₀..p_{l-1}}`**（刻意截斷重生，而非原地修補）
   - `p_{l+1} = Planner(p, q, rₖ, {dᵢ})` → Coder 重新實作 → exec → `iter++`
4. 直到 sufficient 或達 `M`。輸出最終 solution。

**索引語意（嚴格遵循 Algorithm 1 第 18–25 行）**：
`w ∈ {0..len(p)-1}` → `l = w-1`，`p ← {p₀..p_l}` 後重生 `p_{l+1}`；
`w = "Add Step"` → `l = k`，保留 `p` 後追加 `p_{k+1}`。

**與 paper 的有意識偏離（已回原文核對，標籤確認準確）**：
- Verifier prompt（**Listing 52**）明文 `response should be one of 'Yes' or 'No'`——輸出**純二元，無 feedback 字串**。
- Planner prompt（**Listing 48** 初始 + 後續輪）吃 question / summaries / plans / result，**不吃 verifier feedback**；eq(6) 亦僅 conditioned on `r_k`。
- 故本設計**刻意**做三層增強：(a) verifier 多吐一個 `feedback` 欄位；(b) 把它注入 planner；
  (c) verifier 再吐一個 `0..1 的 sufficiency score`，**僅供 best-effort 終止時排序候選快照、不參與 gate**
  （gate 仍用二元 `value`，§6）。三者皆超出 paper、非還原，特此標明——這是設計選擇，不是對 paper 的詮釋。

**附加模組**
- **Debugger**：用 traceback + 資料描述修腳本（eq 8 修描述腳本、eq 9 修解法腳本）。
- **Retriever**：檔案 > 100 時用 embedding 取 top-K 描述（首版不納入，列為後續）。

### DS-STAR+（Algorithm 2，open-ended query）

Analyze → `Generator` 把大哉問拆成子問題 `{fᵢ}`（數量由模型動態決定，eq 10）
→ 每個子問題跑一次 DS-STAR 核心得 `aᵢ`
→ `Writer` 產生**帶子問題引用**的報告 `R`（eq 12）
→ 迭代精煉 K 輪（以現有報告回灌 Generator 補問 → 重寫）。

> **巢狀執行採 headless 子行程 + 顯式預算上限**：每個子問題以獨立 `claude -p` 子行程跑完整核心迴圈，
> 各帶自己的 `DSSTAR_RUN_ID`（獨立 run 目錄/Stop hook 生命週期）；主 session 只 fan-out + 收 `aᵢ`。
> 預算封頂：`N_subq_max`（子問題數）與 `K_max`（精煉輪數），避免 `子問題 × M × K` 失控。理由見 §9。

---

## 2. DS-STAR → Claude Code 元件映射

| DS-STAR Agent | Claude Code 對應 | 模型分級 | 角色說明 |
|---|---|---|---|
| Analyzer | **subagent**（平行 fan-out） | **Haiku** | 每檔一個、隔離 context、描述生成機械（eq 2） |
| Planner | **subagent** `ds-planner`（薄 Skill 啟動）| Sonnet | 產 plan.md + 回摘要，注入 verdict.feedback（eq 3/6） |
| Coder | **主 session** | Opus | 唯一具完整工具權，`uv run dsstar-run` 執行 |
| Verifier | 判斷=**subagent** `ds-verifier`（窄 Write）；驗檔=**SubagentStop** | **Sonnet（單點最高風險，預設 Sonnet）** | 寫 `verdict.json`（eq 4） |
| Router | 語意決策=**subagent** `ds-router`（窄 Write）；迴圈閘門=**Stop hook**；驗檔=**SubagentStop** | Sonnet | 寫 `router.json`，add/backtrack（eq 5） |
| Debugger | **subagent** `ds-debugger` | Sonnet | 隔離 debug context（eq 9） |
| Finalizer | **Skill** `/ds-finalize` | 主 session | 格式化 + 晉升交付物 |
| Generator (DS-STAR+) | **subagent** `ds-generator` | Sonnet | 開放式 query → 子問題（eq 10） |
| Writer (DS-STAR+) | **Skill** `/ds-research` 內 | 主 session | 產生帶引用報告（eq 12） |

> 模型分級理由：verifier 是全系統最高風險的單點判斷（誤判 sufficient 直接帶爛答案收工、
> 誤判 insufficient 白燒一輪），每輪只跑一次、相對 Coder 多步工作省的 token 有限，
> 故**預設 Sonnet**；analyzer 才是該吃 Haiku 的角色。

### Router 的混合分工

- **要不要繼續 refine** = 確定性（讀產物推導，見 §3/§7）→ **Stop hook**，不可規避。
- **加一步 vs 回退到第 l 步** = LLM 語意（eq 5）→ **subagent**，落 `router.json`，SubagentStop 驗 schema。

---

## 3. Stop hook 的確定性「界線」+ 不信任 LLM 旗標

Stop hook 真正保證的只有兩件事：
1. **這個 turn 不會提早結束**（迴圈未完成時 block）。
2. **一定會終止、不會無限 block 卡死**——由 **block-count backstop** 保證（見下），**不依賴 `iter`**。

它**不**保證「verifier → router → 截斷 → 重規劃 → 重作」每輪都正確執行——
那條流程仍是 CLAUDE.md 指示 + 主 session 自由發揮在驅動，屬 **prompt-contract，非程式保證**。此界線必須寫進 CLAUDE.md。

**liveness 不得吊在「LLM 記得呼叫 advance」上。**
`iter≥M` 這條閘門前提是 `iter` 有被推進；但 advance 是主 session 裸呼叫的指令，LLM 漏叫 → iter 凍住 →
`iter≥M` 永不成立 → 永久 block。故真正的終止保證改由 **loop_controller 自維護的 stall 計數**承擔。

**計數基準必須是「自上次 iter 推進以來連續 block 幾次」，不是單調總 block 數。**
一輪迴圈裡主 session 會 stop 多次（verifier 回、router 回、debugger 回各停一次），
單調 +1 會讓健康 run 在第 4～5 真實輪就撞上限被誤殺。正解：loop_controller 持久化 `(last_seen_iter, stall_blocks)`，
每次 block 時——`state.iter > last_seen_iter`（有真實進展）→ `stall_blocks=0` 並更新 last_seen_iter；
否則 `stall_blocks++`。`stall_blocks ≥ 上限`（如 2×M，需大於單輪正常停頓次數）→ 無條件放行（`termination_reason=liveness_backstop`）。
這仍是純產物推導（讀 `state.iter`），且 LLM 漏叫 advance → iter 凍住 → stall_blocks 持續累加 → 正確觸發（那本就是 stall）。

**分工**：**backstop 抓「iter 完全不推進」的 stall；oscillation 抓「iter 在推進但原地繞」**，互補不重疊。

**關鍵：閘門不得吊在 LLM 維護的旗標上。**
若 loop_controller 信任主 session 自填的 `status`，就回到循環依賴——
會忠實設 `status` 的模型本來就會跑完迴圈；不忠實的模型會把 `status` 留錯讓 hook 放它走。
故 **loop_controller 完全不讀 `status` 做判斷**，改從**確定性產物**推導迴圈是否該繼續（見 §7）。
`status` 僅保留為人類除錯/診斷用的 advisory 欄位，由 `dsstar-state` 寫，不被信任。

---

## 4. 狀態落地成檔案（single source of truth）

`.dsstar/runs/<run-id>/` 為單一事實來源；所有寫入走 **write-temp-then-rename 原子寫**。
**`iter` 與 `status` 的轉換由 `dsstar-state` helper 獨佔**（見 §7 契約），主 session 不准手寫：
- `dsstar-state advance`：`iter++`，且**拒絕在當前 iter 尚無合法 `verdict.json` 時推進**（防 iter 被灌高假裝撞 M）。
- `dsstar-state set-phase <p>`：寫 advisory `status`。

`verdict.json` / `router.json` 每輪覆寫，故**必帶 `iter` 戳記**；任何 consumer 讀取時須檢查
`file.iter == state.iter`，不符即視為「本輪尚無判斷」（防讀到 backtrack 截斷後的上一輪舊判斷）。

**`plan` 的單一事實來源是 `plan.md`，state.json 不再重複存 `plan:[]`**（雙寫會被 `dsstar-plan truncate`
弄成 desync）。需要計畫內容的 subagent/hook 一律讀 `plan.md`。

**終止與成本計數**（皆確定性、不靠 LLM bookkeeping）：
- `termination_reason`（state）：`sufficient` / `max_rounds` / `oscillation` / `debug_failed` / `liveness_backstop` / `abort`。
- `stall_blocks`（檔）：loop_controller 維護的 backstop 計數 = 自上次 iter 推進以來連續 block 數（見 §3）。
- `debug_attempts`（檔，**由 `dsstar-state advance` 在推進 iter 時歸零**）：`dsstar-run` 在 exec 失敗時累加，達 `max_debug_attempts` 即該輪標 `debug_failed`。

---

## 5. 目錄與檔案佈局

```
專案根/
├── CLAUDE.md                       # 協定總覽、§3 界線、迴圈不變量、主 session 守則
├── pyproject.toml                  # uv 依賴 + console_scripts（dsstar-run/dsstar-plan/dsstar-state）
├── src/dsstar/                     # 確定性 helper（純 stdlib，不依賴重套件）
│   ├── run.py                      # dsstar-run：跑 solution.py → 寫【完整】result.txt/last_exec，只回 tail
│   ├── plan.py                     # dsstar-plan truncate <l>：原子截斷 + history 快照
│   └── state.py                    # dsstar-state advance/set-phase；原子讀寫；descriptions 彙整
├── .claude/
│   ├── settings.json               # hooks 註冊 + 權限 allowlist
│   ├── skills/{ds-star,ds-plan,ds-finalize,ds-research}/SKILL.md
│   ├── agents/{ds-analyzer,ds-planner,ds-verifier,ds-router,ds-debugger,ds-generator}.md
│   └── hooks/
│       ├── loop_controller.py        # Stop hook：產物推導 gating（不讀 status）+ oscillation
│       ├── validate_subagent.py      # SubagentStop hook：驗 verdict/router schema + iter 戳記
│       └── lib/state.py              # hook 用的純 stdlib 狀態讀取（含 DSSTAR_RUN_ID 解析）
├── .dsstar/
│   ├── current_run                  # 互動模式預設 run-id（headless 子行程改用 DSSTAR_RUN_ID）
│   └── runs/<run-id>/
│       ├── state.json               # iter / status(advisory) / descriptions / 預算上限 / termination_reason
│       ├── verdict.json             # 當輪 verifier 輸出（iter 戳記 + value + feedback + score，subagent 落檔）
│       ├── router.json              # 當輪 router 輸出（含 iter 戳記，subagent 落檔）
│       ├── descriptions/d_*.md      # analyzer 各寫各的
│       ├── plan.md                  # 累積計畫 p = [p₀..pₖ]（plan 的唯一 SSOT）
│       ├── solution.py              # 當前程式 sₖ
│       ├── result.txt               # 【完整】最近執行結果（由 dsstar-run 落檔，含上限）
│       ├── stall_blocks             # loop_controller backstop：自上次 iter 推進以來連續 block 數 + last_seen_iter
│       ├── debug_attempts           # 當輪 debug 次數（dsstar-run 累加，advance 時歸零）
│       └── history/round_<k>/       # 每回合快照：plan/solution/result/verdict/router
├── data/                            # 【輸入】唯讀來源
└── outputs/<run-id>/                # 【交付物】保留、可發現；由 Finalizer/Writer 原子晉升
    ├── answer.md                    # 核心模式最終答案（= finalize 標記）
    ├── solution.py                  # 通過 verifier 的最終程式碼（非中途回退版）
    ├── report.md                    # DS-STAR+ 帶引用研究報告（= research finalize 標記）
    ├── artifacts/                   # 程式產出：圖表/處理後資料/訓練模型
    ├── subquestions/                # DS-STAR+ 的 {fᵢ, aᵢ} 證據
    └── manifest.json                # query/mode/status/回合數/指回 .dsstar trace
```

### 三層分離原則

| 區域 | 路徑 | 性質 | 內容 |
|---|---|---|---|
| 輸入 | `data/` | 唯讀來源 | CSV/JSON/TXT… |
| 內部狀態 | `.dsstar/runs/<run-id>/` | 暫時、可清、gitignore | plan 各輪、history、verdict/router、迭代中 solution |
| 交付物 | `outputs/<run-id>/` | 保留、可發現 | 最終答案/程式/報告/產出 |

**Promotion（晉升）**：Finalizer/Writer 把最終版**以 temp-then-rename 原子複製**進 `outputs/`
（中途中斷不留半套交付物）。`.dsstar/` 可整個清除而不丟交付物。
**程式產出檔落點**：`dsstar-run` 透過 env var `DSSTAR_OUT` 指定輸出目錄，確定性捕捉後再晉升。

**非 sufficient 終止 ≠ 成功**（liveness 路徑的關鍵）：撞 `max_rounds` / `oscillation` / `debug_failed` /
`liveness_backstop` 而結束時，最新 verdict 仍是 insufficient。此時 finalize **不得盲抓當前 solution.py**
（它可能是 backtrack-重生週期中途的半成品），而是從 `history/round_<k>/` 挑「**exec 成功且 verdict.score 最高**」
的快照晉升（無 exec-ok 快照才退回最後一版），並在 `answer.md` 頂端與 `manifest.json` 標明
**best-effort / unverified** 及 `termination_reason`。只有 `termination_reason=sufficient` 才是已驗證交付。

### `state.json` / `verdict.json` / `router.json` schema

```json
// state.json（不含 plan：plan 的 SSOT 是 plan.md）
{ "run_id":"...", "query":"...", "mode":"core|research",
  "max_rounds_M":10, "max_subq":8, "max_refine_K":3, "max_debug_attempts":3,
  "iter":0, "status":"<advisory>", "descriptions":[...],
  "termination_reason": null,   // sufficient|max_rounds|oscillation|debug_failed|liveness_backstop|abort
  "last_exec":{ "ok":true, "exit_code":0, "stderr_tail":"" } }

// verdict.json  { "iter": <int>, "value":"sufficient|insufficient", "feedback":"...", "score": 0.0 }  // score 僅供排序，不參與 gate
// router.json   { "iter": <int>, "w":"add_step | <int l>", "rationale":"..." }
```

---

## 6. 控制流（端到端）

```
/ds-star "<query>"  ── ds-star Skill 接手，主 session = Controller + Coder
│
├─ Phase 0 Init      建 run、寫 state（含預算上限）、掃 data/、設 run-id（current_run 或 DSSTAR_RUN_ID）
├─ Phase 1 Analyze   平行 spawn ds-analyzer × N → 各寫 d_*.md
│                     → 全部 return 後，主 session 用 dsstar-state 一次彙整 descriptions[]（避免 race）
├─ Phase 2 Init Plan  ds-planner → plan.md(p0) ; Coder 寫 solution.py ; `uv run dsstar-run`
│                     └─ dsstar-run 寫【完整】result.txt/last_exec、只回 tail
└─ Phase 3 迴圈
     ├─ spawn ds-verifier（讀 disk 上【完整】result.txt）→ 寫 verdict.json(iter 戳記)
     │   └─ SubagentStop 驗 schema + iter==state.iter，不合法 block 重產
     ├─ verdict(本輪).value == sufficient? ──是──► Phase 4
     └─ 否 ► spawn ds-router → 寫 router.json(iter 戳記)
            ► `uv run dsstar-plan truncate <l>`（原子 + 快照） ► ds-planner 產 p_{l+1}（注入 verdict.feedback）
            ► Coder 重作 ► `uv run dsstar-run`
                └─ exec 失敗 → spawn ds-debugger → 重跑（dsstar-run 累加 debug_attempts）
                   達 max_debug_attempts → 該輪標 debug_failed → 交 router（backtrack 或 abort）
            ► `uv run dsstar-state advance`（iter++ staleness 戳記用，需當前 iter 已有合法 verdict；歸零 debug_attempts）
            ▼
        【主 session 嘗試結束】→ Stop hook loop_controller（純產物推導，不讀 status）：
            block 時更新 (last_seen_iter, stall_blocks)：iter 變大 → stall_blocks=0，否則 ++
            release if  本輪 verdict.value==sufficient  OR  finalize 標記存在  OR  iter≥M
                        OR  oscillation（停滯訊號，見 §7）  OR  stall_blocks≥2×M（backstop）
            放行時寫 termination_reason；else block
└─ Phase 4 Finalize  /ds-finalize：
        termination_reason==sufficient → 晉升當前 solution；否則 best-effort 選 history 最佳快照（§5）
        → 原子晉升 outputs/<run>/answer.md（非 sufficient 標 unverified）

DS-STAR+（/ds-research）：
  Analyze → ds-generator 產子問題 {fᵢ}（≤ N_subq_max）
  → 每個 fᵢ 以 headless `claude -p`（帶自身 DSSTAR_RUN_ID）跑核心 → 收 aᵢ
  → Writer 產帶引用報告 → K 輪精煉（≤ K_max）→ 原子晉升 outputs/<run>/report.md
```

---

## 7. 各元件契約

### Helper（確定性，console_scripts）
- **dsstar-run**：執行 `solution.py`（`DSSTAR_OUT` 指定產出目錄）→ 將 **stdout/stderr 完整寫入 `result.txt`**
  （設合理位元組上限防爆量）+ 更新 `last_exec`；**stdout 只回印 tail** 給 session。result 擷取因此確定性，無 PostToolUse。
  **exec 失敗時累加 `debug_attempts`（按 iter）**，達 `max_debug_attempts` 回傳「budget exhausted」訊號供控制流標 debug_failed。
- **dsstar-plan truncate `<l>`**：原子截斷 `plan.md`（plan 唯一 SSOT）至 `p₀..p_l` + 寫 `history/round_<k>/` 快照，
  並**把被截掉的輪次（k > l-1）對應快照標記 `superseded`**，供 best-effort 選取時排除廢分支。
- **dsstar-state**：`advance`（`iter++`，拒絕在當前 iter 無合法 verdict 時推進；**歸零 `debug_attempts`**）／
  `set-phase <p>`（寫 advisory status）／`set-termination <reason>`／`merge-descriptions`。**iter/status/termination 僅此元件可寫。**

### Subagents
- **ds-analyzer**（Haiku；Read/Bash/Write）：寫檢視腳本（`uv run`）→ **只寫自己的** `d_*.md`，不碰 state.json。
- **ds-planner**（Sonnet；Read/Write[plan.md]）：輸入 query+descriptions+last result+**verdict.feedback** → 產/追加 plan.md。
- **ds-verifier**（Sonnet；Read/Write[**僅 verdict.json**]）：**從 disk 讀完整 result.txt**（非 session tail）→
  寫含 iter 戳記的 verdict（`value` 二元供 gate + `feedback` + `score` 0..1 供 best-effort 排序）。
- **ds-router**（Sonnet；Read/Write[**僅 router.json**]）：嚴格遵循 Algorithm 1 索引語意，寫含 iter 戳記的 router。
- **ds-debugger**（Sonnet；Read/Edit/Bash）：失敗腳本+traceback+描述 → 可執行修正腳本；
  **單輪內呼叫次數由 `dsstar-run` 的 `debug_attempts` 確定性封頂**，非靠 LLM 自律。
- **ds-generator**（Sonnet；Read/Write）：開放式 query+描述 → 子問題清單（≤ N_subq_max）。
- **Finalizer**（`/ds-finalize` Skill；主 session）：依 `termination_reason` 分流——sufficient 晉升當前解；
  否則 best-effort 從 history 挑「**非 superseded、exec-ok、score 最高**」快照（同分取最近輪），標 unverified（§5）。產 `manifest.json`、原子晉升。

### Hooks
- `Stop` → `loop_controller.py`：**純產物推導 gating，不讀 status**。
  release 條件（任一成立即放行，放行時 `set-termination`）：本輪 `verdict.iter==state.iter && value==sufficient`／
  finalize 標記（`outputs/<run>/answer.md` 或 `report.md` 存在）／`iter≥M`／oscillation／`stall_blocks≥2×M`。皆否 → block。
  **stall backstop**：終止的最終保證 = **自上次 iter 推進以來連續 block 數**（block 時 iter 變大則歸零），
  抓「iter 完全不推進」的 stall，**不依賴 LLM 是否呼叫 advance**（§3）；非單調總 block 數（會誤殺健康多次停頓）。
  **Oscillation**（抓「iter 在推進但原地繞」，**用停滯訊號非字面相等**）：router.w 連 N 輪回退到**同一個 `l`**／
  `verdict.score` 連 N 輪無改善／`plan.md` hash 連兩輪不變。**`add_step` 重複不算** oscillation（那是正常前進）。
  **run-id 解析**：優先讀 env `DSSTAR_RUN_ID`，無則 fallback `current_run`；非 active run 一律放行。
- `SubagentStop` → `validate_subagent.py`：對應 ds-verifier/ds-router，驗 `verdict.json`/`router.json`
  存在、schema 合法、`iter==state.iter`；否則 block 逼重產。**僅驗檔、不賭 transcript**。
- hook 為純 stdlib，不依賴專案 uv 環境。

---

## 8. 執行環境（uv）、併發與權限

- `pyproject.toml` + `uv`；helper 以 `console_scripts` 暴露（`dsstar-run`/`dsstar-plan`/`dsstar-state`）。
- 所有程式執行一律 `uv run …`；write-temp-then-rename 原子寫。
- **併發**：headless 子行程各帶 `DSSTAR_RUN_ID`，`current_run` 僅互動模式預設 → 平行子 run 互不搶寫全域指標。
- **依賴併發 race**：平行子行程共用 `pyproject.toml`/`uv.lock`，同時 `uv add` = lockfile 寫 race（與 `current_run` 同類）。
  首版規定 **fan-out 前一次把所有可能依賴 resolve 完，子 run 期間禁止 `uv add`**（§11 不變量）；子行程 allowlist 不含 `uv add`。
- `settings.json` allowlist（主 run）：`Bash(uv run *)`、`Bash(uv add *)`、`Bash(uv sync *)`、`Write(.dsstar/**)`、
  `Write(outputs/**)`、`Read(data/**)`；**headless 子 run 移除 `Bash(uv add *)`**。

---

## 9. 建置里程碑

1. `pyproject.toml`+`uv sync`+`src/dsstar/`（state/run/plan helper，含 advance 的 verdict 前置檢查）+ 目錄骨架/schema。
2. `ds-analyzer` + `ds-planner` + 主 session Coder（描述→計畫→`dsstar-run` 單向跑通）。
3. `ds-verifier` + `ds-router` + `Stop`（產物推導 gating + `block_count` backstop）+ `SubagentStop`（schema + iter 戳記）
   + **best-effort 終止（termination_reason + history 最佳快照挑選）**——與「核心迴圈收斂」驗收綁定，優先做。
4. `ds-debugger` + **`max_debug_attempts` 封頂**（同屬收斂驗收，與 milestone 3 一起或緊接其後）。
5. `/ds-finalize`（核心輸出 + 原子晉升）。
6. **DS-STAR+**：`ds-generator` + `/ds-research`（Writer + K 輪 + headless 子行程 + 預算上限）。
7. 端到端測試：合成異質資料 + 已知答案 query，驗證收斂與 staleness/早退防護；開放式 query 驗證報告引用。

---

## 10. 已知風險與緩解

| 風險 | 緩解 |
|---|---|
| 閘門吊在 LLM 自填的 `status`/`iter`（循環依賴，早退/卡死） | loop_controller 純產物推導不讀 status；iter/status 收歸 `dsstar-state` 獨佔，advance 需前置 verdict |
| verdict/router 覆寫式檔案 staleness（讀到上一輪判斷） | 加 `iter` 戳記；consumer 與 SubagentStop 皆檢查 `==state.iter` |
| result 只存 tail → verifier 瞎判 | `result.txt` 落**完整**輸出（設上限），verifier 讀 disk 全貌，session 只看 tail |
| verifier 用 Haiku 省錯地方（賭整 run 正確性） | 預設 **Sonnet**；analyzer 才吃 Haiku |
| DS-STAR+ 預算失控（子問題 × M × K） | 顯式 `N_subq_max` + `K_max` 上限 |
| 平行子行程搶寫 `current_run` | run-id 優先讀 `DSSTAR_RUN_ID`，current_run 僅互動預設 |
| 主 session LLM 解析 subagent 輸出（string-parsing 脆弱） | 窄 Write 落 verdict/router.json + SubagentStop 驗 schema |
| Coder 留主線 → context 膨脹 | dsstar-run 只回 tail；Planner 移 subagent；history 落檔 |
| Stop hook 對「想停下問使用者」誤 block | 產物推導 gating：非 active run / 無未完成迴圈一律放行 |
| analyzer 平行寫 state.json race | 只寫各自 d_*.md，`dsstar-state merge-descriptions` 事後彙整；原子寫 |
| 晉升中途中斷留半套交付物 | promotion 走 temp-then-rename |
| **非 sufficient 終止偽裝成成功，靜默交付未驗證結果** | `termination_reason` + finalize 標 unverified + 從 history 挑 **非 superseded** 的 exec-ok/score 最高快照 |
| best-effort 撈回被 router 刻意 backtrack 掉的廢分支 | truncate 標 `superseded`，選取時排除；同分取最近輪 |
| **M-cap liveness 吊在「LLM 記得叫 advance」（iter 凍住 → 永久 block）** | loop_controller stall backstop（連續 block 數，`≥2×M` 放行），不依賴 iter/advance |
| **stall backstop 用單調 block 數會誤殺健康多次停頓** | 改數「自上次 iter 推進以來連續 block 數」，iter 一動即歸零 |
| **oscillation 用 (value,w) 相等會誤殺正常 `add_step` 前進路徑** | 改用停滯訊號：同一 `l` 連 N 輪回退／score 連 N 輪無改善／plan hash 不變；add_step 不計 |
| **debugger 內迴圈無上限（結構性失敗單輪無限 spawn，M 管不到）** | `max_debug_attempts`（dsstar-run 確定性累加）→ debug_failed → router/abort |
| **DS-STAR+ 平行子行程併發 `uv add` 對 lockfile 寫 race** | fan-out 前一次 resolve 完、子 run 禁 `uv add`（§11 不變量） |
| **plan 在 state.json 與 plan.md 雙寫 desync** | plan.md 為唯一 SSOT，state 不存 plan；truncate 只動 plan.md |
| 檔案數 > 100 超出 context | Retriever（embedding top-K），列首版後續 |

---

## 11. 待實作時驗證的不確定項（Claude Code 行為）

- `SubagentStop` 是否支援 by-agent-type matcher → 設計已不依賴 transcript（落檔驗檔），但 matcher 行為需確認。
- Skill/subagent 的 fork/context 隔離確切機制（Planner 移出主線）→ 落地以「Planner 走 subagent」為準。
- headless `claude -p` 子行程內 hook 生命週期與 `DSSTAR_RUN_ID` 的隔離行為（DS-STAR+）。
- Stop hook 能否穩定取得 `DSSTAR_RUN_ID`（env 是否傳入 hook 執行環境）→ 影響併發隔離，須先實測。

**不變量（implementation invariants）**
- 子 run（headless）期間**禁止 `uv add`**；所有依賴於主 run fan-out 前一次 resolve 完。
- 終止保證來自 stall backstop，**不得**改回依賴 `iter≥M` 作為唯一終止條件。
- 唯一的「真實進展」訊號是 **iter 推進**；backstop 與 oscillation 都須綁此訊號，不得綁 stop 次數或輸出字面相等。
- oscillation 判定**不得**把 `add_step` 重複算進去（那是正常前進，非死循環）。
- `plan` 只存在 `plan.md`；任何元件不得把 plan 寫回 state.json。
- finalize 對 `termination_reason!=sufficient` 必標 unverified，且不得盲抓當前 solution.py。

---

## 修訂紀錄

**第四輪 review 併入（終止機制校準）：**
1. backstop 計數基準改為 **stall_blocks = 自上次 iter 推進以來連續 block 數**（iter 一動即歸零），
   修掉單調 +1 在健康 run 第 4～5 輪誤觸發；完全內生於 loop_controller（讀 state.iter）。
2. oscillation 重定義為**停滯訊號**（同一 `l` 連 N 輪回退／score 連 N 輪無改善／plan.md hash 不變），
   不再用 `(value,w)` 字面相等——修掉對正常 `add_step` 前進路徑的誤殺。
3. 釐清 backstop（抓 iter 不動）與 oscillation（抓 iter 動但原地繞）的互補分工；列入 §11 不變量。
4. best-effort 選取排除 `superseded`（被 truncate 截掉的廢分支）快照，同分取最近輪；truncate 負責標記。
5. `debug_attempts` 重置者明確化：`dsstar-state advance` 推進 iter 時歸零。

**第三輪 review 併入（unhappy-path / liveness）：**
1. 非 sufficient 終止不再偽裝成功：加 `termination_reason`、finalize 標 unverified、
   並從 history 挑「exec-ok 且 verdict.score 最高」快照晉升（非盲抓當前 solution.py）。
2. liveness 改由 loop_controller 的 `block_count` backstop 保證（`≥2×M` 無條件放行），
   不再依賴「LLM 記得叫 advance」；`iter` 降級為僅 staleness 戳記用。
3. debugger 內迴圈封頂 `max_debug_attempts`（dsstar-run 確定性累加，按 iter 重置）→ debug_failed → router/abort。
4. DS-STAR+ `uv add` 併發 race：fan-out 前一次 resolve、子 run 禁 `uv add`（列為 §11 不變量）。
5. plan 去重：plan.md 為唯一 SSOT，state.json 移除 `plan:[]`。
6. verifier 加 `score`（0..1，僅供 best-effort 排序、不參與二元 gate）—— 第三層 deliberate deviation。

**第二輪 review 併入：**
1. 修掉核心循環依賴：loop_controller 改純產物推導、不讀 `status`；`iter`/`status` 收歸 `dsstar-state` 獨佔
   （`advance` 需前置合法 verdict），補上 `dsstar-state` 契約。
2. `verdict.json`/`router.json` 加 `iter` 戳記，consumer 與 SubagentStop 皆驗 `==state.iter`，防 staleness。
3. 明確 `result.txt` 落完整輸出（設上限）、verifier 讀 disk 全貌、session 只看 tail。
4. verifier 預設模型 Haiku→**Sonnet**；analyzer 維持 Haiku。
5. DS-STAR+ 加 `N_subq_max`/`K_max` 預算上限；`current_run` 併發改 `DSSTAR_RUN_ID` 優先解析。
6. promotion 晉升走 temp-then-rename。
7. 回原文核對：verifier（Listing 52）僅輸出 Yes/No、planner（Listing 48）不吃 feedback，
   確認「注入 feedback」是超出 paper 的有意識增強，標籤準確。

**第一輪 review 併入：**窄 Write + SubagentStop 驗檔（消 string-parsing）、§3 Stop hook 界線、
helper 抽離（dsstar-run/dsstar-plan，移除 PostToolUse scrape）、Coder context 控制、
DS-STAR+ headless 子行程、Stop hook 嚴格 gating + oscillation、analyzer race 修正、per-agent 模型分級、
`/ds-plan` 注入 verdict.feedback、CLAUDE.md 框架定位、三層分離 + promotion。
