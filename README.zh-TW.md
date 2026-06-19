<h1 align="center">DS-CAST</h1>
<p align="center"><b>Code, Analysis &amp; Structured Task</b></p>
<p align="center"><i>一套自動化的資料科學框架，涵蓋端對端的分析、建模與程式碼生成 —— 概念啟發自 DS-STAR。</i></p>

<p align="center"><a href="README.md">English</a> · <b>繁體中文</b></p>

---

DS-CAST 能把「一個資料夾的異質資料」加上「一句自然語言的問題」，轉化成一個
**經過驗證、可重現的答案** —— 做法是驅動一個 Claude Code agent 跑過
[DS-STAR 論文](https://arxiv.org/abs/2509.21825)（Google Cloud / KAIST）所提出的
plan → code → execute → verify → route 迴圈，並以 Claude Code 的*原生*基本元件重新實作：
**subagents、skills、hooks**。

它不是包一層 LLM 的 wrapper，而是一個**共生式的運作骨架（symbiotic operating harness）**：
LLM 只負責語意判斷，而每一個會變更狀態的動作 —— verdict 如何變成結構化狀態、結果如何被擷取、
計畫如何被截斷、`iter`/`status` 如何推進 —— 全都由決定論式的 Python 腳本掌管。正是這個分工，
讓迴圈能夠*確實終止*、*不會默默輸出未經驗證的結果*，並且*即使模型「健忘」也撐得住*。

## 運作方式

```
/ds-star "<你的問題>"
   │  （主 session = Controller + Coder，Opus）
   ├─ Phase 0  Init      建立 run + state.json，掃描 data/
   ├─ Phase 1  Analyze   並行的 ds-analyzer subagents → 每個檔案一份描述
   ├─ Phase 2  Init plan  ds-planner → plan.md ；Coder 寫 solution.py ；dsstar-run
   └─ Phase 3  Loop
        ├─ ds-verifier  → verdict.json  （是否足夠？—— LLM 當裁判，並有把關）
        ├─ sufficient → Phase 4
        └─ else ds-router → router.json （加一步 | 退回第 l 步）
                 dsstar-plan truncate → ds-planner 重新規劃 → Coder 重寫程式 → dsstar-run
                 （執行失敗時由 ds-debugger 處理，受 max_debug_attempts 上限約束）
        ▲ 一個 Stop hook（loop_controller）以決定論方式強制這個迴圈
   Phase 4  /ds-finalize → 原子性地昇級 outputs/<run>/answer.md
```

對於**開放式**問題，`/ds-research`（DS-STAR+）會把問題拆解成多個子問題，
在各自隔離的 headless 子 run 上跑核心迴圈 ——**嚴格一次只跑一個**。一個決定論式的
游標（`dsstar-state subq-next`）追蹤進度，所以已完成的子問題會被「落袋」，被中斷的那一個
會**從它的 `iter` 續跑**（從未推進過的子 run 永遠不會被誤判成完成）。協調器只負責拆題與
撰寫附引用的報告；每個子 run 的 Coder 釘在 **Sonnet**。序列化是刻意的 —— 所有 session
共用同一個用量額度，平行展開可能一次把額度耗盡、並讓所有進行中的工作同時付諸流水。

## DS-STAR → Claude Code 的對應

| DS-STAR agent | Claude Code 基本元件 | 模型 |
|---|---|---|
| Analyzer | subagent `ds-analyzer`（並行 fan-out） | Haiku |
| Planner | subagent `ds-planner` | Sonnet |
| Coder | **主 session** | Opus |
| Verifier | subagent `ds-verifier` + `SubagentStop` schema 把關 | Sonnet |
| Router | subagent `ds-router` + `Stop` 迴圈把關 | Sonnet |
| Debugger | subagent `ds-debugger` | Sonnet |
| Generator（DS-STAR+） | subagent `ds-generator` | Sonnet |
| Finalizer / Writer | skills `/ds-finalize`、`/ds-research` | 主 session |

> 各 subagent 的層級由其 frontmatter 設定。在 `/ds-research` 中，協調器與每個子 run 的
> Coder 都跑在 **Sonnet**（以 `claude -p --model sonnet` 釘住）；**Opus** 保留給最吃推理的
> 直接 `/ds-star` 寫程式（互動 session 的層級可用 `/model` 選擇）。

## 為什麼它夠穩健（設計不變式）

- **把關機制從不信任 LLM 寫的旗標。** `loop_controller` 純粹依據決定論式的產物來決定
  是否繼續；它從不讀那個僅供參考的 `status`。
- **終止由 stall backstop 保證**，而非靠 `iter≥M` —— 它計算*自 iter 上次推進以來連續被擋下的次數*，
  所以就算模型忘了呼叫 `advance`，迴圈仍會終止。
- **結果以決定論方式被擷取。** `dsstar-run` 把完整輸出寫到 `result.txt`；
  verifier 直接從磁碟讀整份內容，而 session 本身只看到一段 tail。
- **非 `sufficient` 的終止絕不會被偽裝成成功。** Finalize 會把這類答案標記為 `unverified`，
  並從歷史中昇級那個 `exec-ok`、分數最高、且未被取代的快照。
- **每個事實只有單一真實來源：** 計畫只存在於 `plan.md`；`iter`/`status`/
  `termination_reason` 只由 `dsstar-state` 寫入。
- **研究 fan-out 是序列且可續跑的。** 子問題一次只跑一個；`dsstar-state subq-next` 游標
  會把已完成的工作落袋，並讓被中斷的子 run 從它的 `iter` 續跑，所以撞到用量上限只會損失
  正在進行的那一個（標記為 `aborted_quota`）—— 而非整個 run。

## 目錄結構

```
CLAUDE.md            協定總覽 + 主 session 規則（先讀這個）
pyproject.toml       uv 依賴 + console_scripts（dsstar-run/plan/state/finalize）
src/dsstar/          決定論式的輔助腳本（純 stdlib）
.claude/
  settings.json      hook 註冊 + 權限 allowlist
  skills/            ds-star、ds-plan、ds-finalize、ds-research
  agents/            ds-analyzer、ds-planner、ds-verifier、ds-router、ds-debugger、ds-generator
  hooks/             loop_controller.py（Stop）、validate_subagent.py（SubagentStop）
.dsstar/runs/<id>/   內部狀態（暫存、gitignored）
data/                唯讀的輸入
outputs/<id>/        持久化的成果物（answer.md / report.md / solution.py / artifacts）
```

## 快速開始

```bash
uv sync                         # 建立隔離的環境
cp your_data.csv data/          # 把輸入丟進 data/
# 接著，在 Claude Code 裡：
/ds-star "What drives churn in this dataset, and quantify it."
/ds-research "Give me a full report on the sales trends and their causes."
```

## 環境設定

需要 [uv](https://docs.astral.sh/uv/) 與 Claude Code。執行 `uv sync` 之後，
輔助 CLI 可透過 `uv run dsstar-run` / `uv run dsstar-plan` / `uv run dsstar-state` 使用。
當你在 Claude Code 中打開這個專案時，`.claude/` 目錄會自動接好 subagents、skills 與 hooks。

## 授權

採用 [Apache License 2.0](LICENSE) 授權 © 2026 William Huang。

本專案是依 DS-STAR 論文（[arXiv:2509.21825](https://arxiv.org/abs/2509.21825)，CC BY 4.0）
獨立進行的 clean-room 重新實作；不含原作者的任何程式碼，亦未與其有任何關聯或獲其背書。

---

<p align="center"><sub>啟發自 DS-STAR（arXiv:2509.21825）。為 Claude Code 而打造。</sub></p>
