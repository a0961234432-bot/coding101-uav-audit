# AGENTS.md — `coding101-uav-audit` 專案規範

## 1. 四大合規紅線（不可違反）
1. **嚴格盲審**：零校名、零真實姓名、零師長或團隊身分資訊、零聯絡方式或個人本機絕對路徑。
2. **強制透明揭露**：於文件與報告中誠實揭露底層引用 MIT 授權之 `vortra-core`（`v1.1.1-General`）與 AI 輔助工具。
3. **零私有 IP 洩漏**：嚴禁引用或出現外部私有資料倉內容、私有代號或試飛資料；啟動與測試強制檢查 `VORTRA_DATA_DIR` 為空。
4. **工具合規**：零陸製 AI 模型、剪輯或配音工具。

## 2. 單向解耦與環境邊界
- **零修改 `vortra-core`**：`pyproject.toml` 鎖定 `vortra-core @ git+https://github.com/a0961234432-bot/vortra-core.git@v1.1.1-General`，禁止寫死本機絕對路徑，且 `git -C ../vortra-core status --porcelain` 必須維持為空。
- **正確匯入**：使用 `from vortra_core.physics.solver import solve_single` 與 `from vortra_core.schema.aircraft import AircraftSpec`。
- **埠號隔離**：本專案 FastAPI 預設綁定 `:8766`（避開 `vcore serve :8765`）。
- **主審計口徑**：預設 `caliber="bom"`（並同步對照 `mtow_limit_kg`），確保電池比能量聯動真實反映至 `v_stall_ms` 與結構載荷。

## 3. 8-Param SI 白名單與上下界（`patch_guard.py`）
| 參數路徑 | SI 合法範圍 | 備註 |
| --- | --- | --- |
| `wing.span_m` | `1.20 – 4.00` | 跨欄位檢查 `eff_mask_m < span_m`、`y_boom_m < 0.5 * span_m` |
| `wing.aspect_ratio` | `5.0 – 16.0` | |
| `structure.spar_od_m` | `0.016 – 0.055` | 跨欄位檢查 `spar_od_m > 2 * spar_thickness_m` |
| `structure.spar_thickness_m` | `0.0008 – 0.0040` | 同上 |
| `tail.arm_h_m` | `0.45 – 1.50` | |
| `tail.volume_h` | `0.25 – 0.85` | |
| `battery.capacity_ah` | `4.0 – 25.0` | 依基線比能量（`mass_kg / capacity_ah`）等比例縮放 `battery.mass_kg` |
| `mission.v_cruise_ms` | `14.0 – 30.0` | 跨欄位檢查 `v_cruise_ms > v_stall_req_ms` |

- 任何非白名單、越界或重建 `AircraftSpec` 觸發 `PhysicsValidationError` 者，一律 **Fail-Closed 整批拒收**。
- BYOK 金鑰僅允許經 HTTP Header `X-Gemini-Api-Key` 傳遞，嚴禁出現在 URL query、JSON body、日誌、磁碟或報告。

## 4. 逐 Slice Gate 與熔斷規則
- 依 `AGY_IMPLEMENTATION_PLAN.md` 逐 Slice（0 → 3）推進；每個 Slice 必須通過對應 Gate 測試、`ruff check`、`node --check` 與 `scripts/check_anonymity.py`。
- 每個 Slice 最多 2–3 輪修正；若連續 2 輪出現相同錯誤，立即熔斷回報，不盲目重試。
