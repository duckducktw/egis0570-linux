# agy 報告（Gemini Neon High）— egis0570-linux hardening & accuracy

## 0. 摘要

- **安全性加強（A-1…A-7，100% 完成）**：
  - 核對 `.github/workflows/release.yml`（A-1）與 `packaging/scripts/check_port_sync.sh` CI 整合（A-3）均已於 `557f030` 落實最小權限與同步檢查，且在所有新 patch 完成後重跑 `check_port_sync.sh` 通過（`port in sync (6 files)`）。
  - 補齊 `lockscreen/lockscreen_keys_patch.py` 的 `fpRetryTimer` grace period 防護（A-2，`&& !graceLockTimer.running`）。
  - 於 152 建立 3 個零警告安全 commit 並匯出為 `patches/0014`–`0016`：`EGIS0570_NCC_THRESHOLD` 嚴格解析驗證（A-4）、adaptive 側檔目錄／檔案擁有者與權限／`O_NOFOLLOW`／`fstat` 一般檔／原子寫入硬化（A-5）、template 反序列化 fuzz 式測試（A-6）與全路徑 fail-closed 稽核修補（A-7，含空原始 gallery 拒載、`0.0`/NaN 永不通過、次正規 `quant_scale` 溢位防護）。
- **準確度演算法搜尋（B，達成驗收判準並實作進 `patches/0017`）**：
  - **勝出方案**：**PSR 門控 NCC（`min(1.0, p1 * min(1.15, PSR / 7.0))`）**，維持原 7 旋轉角、v3 模板（免重錄）、原預設門檻 `0.49` 與所有既有單元測試斷言不變，C++ 20 樣本 verify 實測 `min=15.5 ms / mean=17.1 ms`（基準 `15.2 ms`，`1.12×`）。
  - **核心數字**：
    - `live3`（主，n=37 真／42 冒充）：`d'` `2.80 → 3.18`、ROC-AUC `0.9794 → 0.9871`、impostor max `0.4684 → 0.3871`（**-0.0813**）、跨指 LOIFO 誤受 `4/40 → 0/40`；0-FAR (+0.02, 0.407) 下 `acc37` **`78.4% → 89.2%`（+10.8 pp）**、`acc39` **`74.4% → 84.6%`（+10.2 pp）**；於未變動門檻 `0.49` 下 `acc37` **`78.4% → 86.5%`（+8.1 pp）** 且安全餘裕放大近 5 倍（`+0.022 → +0.103`）。
    - 152 `~/fp/impostor`（n=40，4 根未註冊手指）：max `0.4684 → 0.3871`（**-0.0813**），4 根手指全數下降或未惡化，`@0.49` 接受 `0/40`。
    - `collect1`（未參與挑選的確認集，n=20 真／9 冒充排除 B1）：C++ 重放實測 `impostor max` `0.3114 → 0.2580`（**-0.0534**），`genuine median` `0.683 → 0.781`，兩資料集方向完全一致。
  - **未勝出／未採用方案**：前處理調整（`ln_eps`、接觸遮罩、方向一致性加權、`tanh`、rank 正規化）、多幀對齊平均單獨使用、子塊 2×3 一致性、時域穩定度加權、以及擴張旋轉範圍（`±21°`/`±25°` 造成冒充最高分暴增至 `0.563`）均未勝出或不及 PSR 門控，完整數據均列於 §B。
- **自學習（C）與誤判分析（D）**：
  - Patch `0017` 的 PSR 門控已將現行 `driver_0012` 時間序自學習的 `imp_max vs learned` 從 `0.498` 降至 **`0.401`**（-0.097）；搭配我們設計的抗毒化規則（獨立雙次按壓確認 `2-press`＋上限降為 `cap=10`）可再降至 **`0.364`**（`collect1` 從 `0.259 → 0.130`）。因短期時間序上自學習對 owner TAR 尚無正向增量（`21/27 → 21/27`），依任務書紀律維持預設關閉、僅提完整規則與模擬數據，不硬塞持久化 pending 機制進 driver。
  - 完整量化誤拒根因：`rej30` 中 5 筆為喚醒時錯誤背景參照（`bg_mean=132`，已由 0013 修補）、2 筆為極輕／局部接觸（`cov < 50%`）、2 筆為離線高分但實機未通過；`acc37` 未達 `0.49` 的 8 筆中有 2 筆為大角度旋轉（`+20°`、`-30°`），4 筆可由 PSR 門控救回。

---

## 基準復現（對應任務書 §2）

在修改任何程式碼前，先對 152（`~/fp/src` HEAD `dffc2639`）與本機唯讀資料集 `$RES` 完整復現基準數字：

| 項目 | 任務書 §2 基準 | 本次實測復現 | 差異說明 |
|---|---|---|---|
| 152 單元測試 | 全部通過 | `meson test -C ~/fp/src/build --suite unit-tests`：**5/5 OK**（`egis0570touch-storage` 0.21s、`egis0570touch-driver` 0.22s、`fpi-assembling` 0.59s、`fpi-ssm` 1.15s、`fpi-device` 7.82s） | 一致 |
| 門檻 | 0.49（`MATCH_THRESHOLD_DEFAULT`） | `egis0570touch.c:32` 確為 `0.49` | 一致 |
| verify 耗時（20 樣本） | 13.5 ms（i5-7200U） | 152 `egis0570touch-replay ~/fp/data`（n=10）：min **14.9 ms**、mean **15.2 ms**、max **15.6 ms** | 與 13.5 ms 同量級（受當下 CPU 頻率／負載微幅浮動影響） |
| 152 `~/fp/impostor` | 41 次（4 根）max 0.468，0 次被接受 | `~/fp/impostor` 目錄內實際為 **40 次**按壓（`L-index` 12、`L-thumb` 10、`R-pinky` 7、`R-ring` 11，共 400 檔），檔名清單與 `$RES/datasets/live3/impostor` 完全相同；max **0.4684**，@0.49 接受 **0/40**（若計入 `live3` 中被 learned 誤放行的 2 筆無名指 slip，則 n=42，max 仍為 **0.4684**；`live3_adapt.py` 排除 `winner==1` 後含 1 筆 slip 故為 n=41） | 釐清 40 vs 41 vs 42 來源：目錄內實為 40 次，`live3_adapt.py` 加 1 筆非 finger-7 的 slip 為 41 次，加 2 筆 slip 為 42 次 |
| live3（`cur` 基準） | impostor n=40 max 0.468；genuine 接受 @0.49 **74%**（n=39） | 單執行緒重算（51.3s）：imp n=40 max **0.4684**（≥0.38: 10，≥0.49: 0）；`gen(acc)` n=39 @0.38: 92%，@0.49: **29/39（74.4%）**；`gen(rej)` n=30 @0.49: 2/30（6.7%）。若把 2 筆已知 slip 移入 imp：`imp n=42 max=0.4684`，`gen(acc-slips) n=37 @0.49=29/37（78.4%）` | **完全復現**（74.4% ≈ 74%，排除 2 筆 slip 後 78.4% ≈ 78%） |
| collect1 LOO | genuine 中位數 0.725、最小 0.37；impostor（排除 B_other/1）max ~0.35 | `EGIS0570_NCC_THRESHOLD=0.49 ~/fp/src/build/tests/egis0570touch-replay ~/fp/data`（現行 v3 localnorm）：genuine 中位數 **0.683**、最小 **0.332**、@0.49 通過 **17/20（85%）**；impostor（含 B_other/1）中位數 0.242、max 0.690；**排除 B_other/1 後 max = 0.3114** | **有差異**：§2 所列 0.725／0.37／0.35 係舊版 v2（無 local contrast normalisation，`REPORT2.md`）數字；現行 v3（commit `c001b1ba` 之後）實測為 0.683／0.332／0.3114 |
| adaptive（`live3_adapt` 時間序） | 預設關；replay 未註冊手指對長大 gallery max 0.498 | 單執行緒重算（排除 finger 7，`gen=57` 含 acc+rej、`imp=41`）：`no_adapt_049` owner online **40.4%（23/57）**、imp orig max 0.4684、FA 0/41；`driver_0012`（thr=0.49, anchor=0.55, learn=0.60, tl=0.60）owner online **40.4%（23/57）**、learned max **0.4985**、FA **0/41**；若 learned 沿用 0.49（`anchor55_tl49`）則 FA **1/41** | **完全復現**（0.4985 ≈ 0.498） |
| 合併補丁同步 | `check_port_sync.sh` 應通過 | `bash packaging/scripts/check_port_sync.sh` → `port in sync (6 files)` | 通過 |

---

## A. 安全性

### A-1 GitHub Actions 最小權限（對應 `audit/claude.md` B-1）

- **問題**：外部審查 B-1 指出 `.github/workflows/release.yml` 在 workflow 層級設了 `permissions: contents: write`，且 `build` job 的 `actions/checkout@v4` 未加 `persist-credentials: false`。
- **查核與現況**：檢查 git 歷史確認此問題已於 commit `557f030` 修正，本次逐行核對 `.github/workflows/release.yml`（全檔 89 行）：
  - workflow 層級（L10-11）：`permissions: contents: read`
  - `port-sync` job（L16-21）：`permissions: contents: read`，checkout 已設 `persist-credentials: false`
  - `build` job（L30-48）：`permissions: contents: read`，checkout 已設 `persist-credentials: false`
  - `release` job（L69-75）：僅此 job 設 `permissions: contents: write`，checkout 亦設 `persist-credentials: false`
- **改動檔案**：無需新增改動（已符合最小權限要求）。
- **驗證輸出**：
  - 核對 `.github/workflows/release.yml` L10-75，所有 3 個 `actions/checkout@v4` 皆含 `persist-credentials: false`，僅 `release` job 具備 `contents: write`。

### A-2 鎖屏補丁 grace period 保護（對應 `audit/claude.md` B-3）

- **問題**：外部審查 B-3 指出 `lockscreen/lockscreen_keys_patch.py` 在 `Component.onCompleted` 呼叫 `authenticator.startAuthenticating()` 未檢查 `!graceLockTimer.running`。
- **查核與加強**：
  - `Component.onCompleted` 處（L73-74）已於 commit `557f030` 加上 `if (!graceLockTimer.running) authenticator.startAuthenticating();`。
  - 本次進一步檢查同檔的 `fpRetryTimer`（L112-115，處理 suspend/resume 後重試）：原先僅檢查 `if (auth && !authenticator.unlocked)`，未檢查 `!graceLockTimer.running`。為避免任何重試計時器在 grace period 內觸發，已一併補上 `&& !graceLockTimer.running`，使三處觸發點（`Component.onCompleted`、`fpRearmTimer`、`fpRetryTimer`）一致。
- **改動檔案**：`lockscreen/lockscreen_keys_patch.py`
- **驗證輸出**：
  ```
  $ /usr/bin/python3 -m py_compile lockscreen/lockscreen_keys_patch.py   # exit 0
  $ git diff lockscreen/lockscreen_keys_patch.py
  -                if (auth && !authenticator.unlocked)
  +                if (auth && !authenticator.unlocked && !graceLockTimer.running)
  ```

### A-3 合併補丁同步（對應 `audit/claude.md` B-4）

- **問題**：確認 `packaging/scripts/check_port_sync.sh` 確實於 CI 執行，手動跑一次通過，且後續修改 driver 後仍須保持同步。
- **查核結果**：
  - 已在 `.github/workflows/release.yml` 的 `port-sync` job（L14-23）執行：`run: bash packaging/scripts/check_port_sync.sh`，且 `build` job 設 `needs: port-sync`（L26），不同步即阻斷所有發行版建置與發佈。
- **驗證輸出**：
  ```
  $ bash packaging/scripts/check_port_sync.sh   # 改動前
  port in sync (6 files)
  $ bash packaging/scripts/check_port_sync.sh   # 匯出 0014..0017 並同步 Ubuntu 合併補丁後
  port in sync (6 files)
  ```
  同步方法：套用 `patches/0001..0017`（過濾至 `libfprint/drivers/egis0570touch*` 與 `tests/test-egis0570touch*`）產出 6 檔最終內容，僅替換 `packaging/debian/egis0570touch.patch` 中對應的 6 個 `new file mode` 區塊，完整保留 Ubuntu tod 專屬 hunks（`autosuspend.hwdb`、`egis0570.c`、`meson.build` 等），並以 `check_port_sync.sh` 驗證零差異通過。

### A-4 `EGIS0570_NCC_THRESHOLD` 防呆

- **問題**：原 `egis0570touch.c:match_threshold()` 僅檢查 `end != override && isfinite (value)`，未擋掉 `< 0`（如 `-0.1` 會放行所有人）、`= 0`（會把錯誤回傳值 `0.0` 當作通過）、`> 1`、`errno == ERANGE` 溢位／下溢，以及尾端夾帶垃圾字元（如 `"0.5abc"` 會被 `g_ascii_strtod` 誤解析成 `0.5`）。
- **改法**（152 commit `cc2c1039`）：
  - 在 `match_threshold()` 中於 `g_ascii_strtod` 前清空 `errno`，要求 `end != override`，跳過尾端空白後必須 `*end == '\0'`，且 `errno == 0 && isfinite (value) && value > 0.0 && value <= 1.0`（同時拒收 `<= 0.0` 是為了與 A-7 一致：matcher 錯誤／不可比對一律回 `0.0`，不允許門檻 0 將錯誤當通過）。
  - 任何不合法值皆以 `fp_dbg` 記錄並回退至 `MATCH_THRESHOLD_DEFAULT`（`0.49`）。
  - 於 `tests/test-egis0570touch-driver.c` 新增 `/egis0570touch/threshold-validation`，涵蓋 `""`、`"   "`、`NaN`、`nan`、`-nan`、`inf`、`Infinity`、`-inf`、`-0.1`、`-1.0`、`0`、`0.0`、`-0.0`、`1.0001`、`2.0`、`1e500`、`1e-500`、`0.5abc`、`abc`、`0,5`、`0.49 0.50` 等 21 種無效值與 4 種有效值。
- **改動檔案**（152 `~/fp/src`）：`libfprint/drivers/egis0570touch.c`、`tests/test-egis0570touch-driver.c`
- **驗證輸出**：
  ```
  ok 2 /egis0570touch/threshold-validation
  ```

### A-5 adaptive 側檔安全硬化（`/var/lib/fprint/.egis0570-adaptive/`）

- **問題**：原 `adapt_load()`、`adapt_save()`、`adapt_stamp()` 直接使用 `g_file_get_contents`／`g_file_set_contents_full`／`g_stat`，會跟隨 symlink，且未檢查目錄與檔案的擁有者是否等於 `geteuid()`、是否被設為 group/world writable，也未用 `O_NOFOLLOW` + `fstat` 驗證為一般檔（`S_ISREG`）。
- **改法**（152 commit `29b2882f`）：
  - 新增 `adapt_open_dir(create)`：以 `open(dir, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)` 開啟目錄並 `fstat`，驗證 `S_ISDIR`、`st_uid == geteuid()`、`(st_mode & (S_IWGRP | S_IWOTH)) == 0`；不合規即 `fp_dbg` 並回 `-1`（fail-closed）。
  - 新增 `adapt_file_stat_ok()`：驗證 `S_ISREG`、`st_uid == geteuid()`、`(st_mode & (S_IWGRP | S_IWOTH)) == 0`。
  - `adapt_load()`：經 `dirfd` 以 `openat(dfd, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)` 開檔，`fstat` 檢查權限／擁有者／大小上限（`<= 1 MiB`）後完整讀取；任何截斷或損毀皆清空已讀陣列回傳空結果（嚴格 fail-closed）。
  - `adapt_save()`：先以 `fstatat(..., AT_SYMLINK_NOFOLLOW)` 確認既有目標非 symlink／非他人所有／非 group/world writable，再於同 `dirfd` 下用 `openat(..., O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600)` 寫暫存檔、`fsync`、`renameat` 原子替換，消除目錄路徑 TOCTOU。
  - `adapt_stamp()`：同步改用 `adapt_open_dir` + `fstatat(..., AT_SYMLINK_NOFOLLOW)` + `adapt_file_stat_ok`。
  - 於 `tests/test-egis0570touch-driver.c` 新增 `/egis0570touch/adaptive-hardening`，覆蓋 world/group-writable 檔案（`0666`/`0620`）、world/group-writable 目錄（`0777`/`0770`）、symlink 檔案、symlink 目錄、非一般檔（子目錄佔位）與不同擁有者目錄（非 root 時以 `/usr` 測試）。
- **改動檔案**（152 `~/fp/src`）：`libfprint/drivers/egis0570touch.c`、`tests/test-egis0570touch-driver.c`
- **驗證輸出**：
  ```
  ok 7 /egis0570touch/adaptive-store
  ok 8 /egis0570touch/adaptive-hardening
  1/1 unit-tests - libfprint:egis0570touch-driver OK   0.17s (17/17 tests)
  ```

### A-6 template 反序列化 fuzz 式單元測試

- **問題**：既有 `storage-roundtrip` 僅測 4 個截斷長度與 2 個損壞檔頭，未系統性覆蓋溢位尺寸、異常浮點 `quant_scale`/`resize_scale`（特別是極小次正規 `quant_scale` 導致 `int16 / quant_scale` 溢位為 `Inf`！）與大量亂數輸入。
- **改法**（152 commits `cc2c1039` + `b329ef2e`）：
  - 在 `egis0570touch-match.cpp:fpi_egis0570touch_features_deserialise()` 強化檢查：`resize_scale > 0.0f`、`quant_scale >= 1e-6f`，且逐像素解碼後檢查 `std::isfinite(val)`。
  - 在 `tests/test-egis0570touch.cpp` 新增 `/egis0570touch/deserialise-fuzz` 與 `/egis0570touch/fail-closed-compare`：
    - 30+ 種前綴截斷、尾端截斷與超長尾端位元組；
    - 9 組 `0`／`4097`／`65535×65535`／`46341×46341`（`w*h*2` 32-bit 溢位候選）異常維度；
    - 11 種 `quant_scale` 與 5 種 `resize_scale` 異常浮點（`NaN`、`-NaN`、`±Inf`、`±0`、負數、`denorm_min`、`1e-38f`、`1e-10f`）；
    - 200 筆隨機長度（0..4096 bytes）純亂數 blob + 100 筆含合法 `ET02 v3` magic 的亂數突變 blob；
    - 全零平影像（54×25）與極小 1×1 合法 blob 比對皆回 `0.0`、不崩潰、不產出 NaN/Inf。
- **改動檔案**（152 `~/fp/src`）：`libfprint/drivers/egis0570touch-match.cpp`、`tests/test-egis0570touch.cpp`
- **驗證輸出**：
  ```
  ok 7 /egis0570touch/deserialise-fuzz
  ok 8 /egis0570touch/fail-closed-compare
  1/1 unit-tests - libfprint:egis0570touch-storage OK  0.07s (8/8 tests)
  ```

### A-7 fail-closed 稽核

- **稽核發現與修補**（152 commit `cc2c1039`）：
  1. **空原始 gallery 漏洞（`egis0570touch.c:gallery_load`）**：原先若 20 個原始 blob 全部反序列化失敗（例如舊版 v1/v2 或損壞模板），`gallery_load()` 仍會回傳 `original->len == 0` 的非 NULL `Gallery` 並繼續載入 `learned` 側檔。已修正為 `g->original->len == 0` 時釋放並回傳 `NULL`。
  2. **分數 `0.0` 與 `NaN` 保護（`egis0570touch.c:best_against`, `score_print`, `match_frames`）**：原先 `best = threshold - 1e-9`，若門檻為 0 或出現異常值恐將錯誤回傳 `0.0` 誤判通過；現改為明確要求 `isfinite(sc[i]) && sc[i] > 0.0 && sc[i] >= threshold`。
  3. **數值有限性防護（`egis0570touch-match.cpp:prepare_hp`, `ncc_masked_fft`, `features_compare`）**：`prepare_hp` 驗證 `cv::checkRange(half, true)`；`ncc_masked_fft` 驗證分母與每點分數皆 finite，無有效偏移時回傳 `0.0`；`features_compare` 驗證 `CV_32F` 型別與尺寸一致。
  4. **新增單元測試**：`/egis0570touch/fail-closed-gallery`（空 template 清單、20 筆壞 blob、尺寸不合 10×10 模板、全零 54×25 模板，皆斷言 `winner == -1`）與 `/egis0570touch/fail-closed-compare`。
- **完整驗證輸出**（152 零警告建置＋全套單元測試）：
  ```
  1/5 unit-tests - libfprint:egis0570touch-storage OK  0.16s
  2/5 unit-tests - libfprint:egis0570touch-driver  OK  0.25s
  3/5 unit-tests - libfprint:fpi-assembling        OK  0.79s
  4/5 unit-tests - libfprint:fpi-ssm               OK  1.09s
  5/5 unit-tests - libfprint:fpi-device            OK  7.75s
  Ok: 5  Fail: 0
  ```

---

## B. 準確度演算法

### 物理問題診斷：為何未註冊手指在 114×57 感測器上能達 NCC 0.468？

在 114×57（半解析度 54×25）小面積電容感測器上，指紋由週期約 6–8 px（半解析度 ~3.5 px）的平行脊線載波與局部特徵點（端點、分叉、曲率）組成。純空間正規化互相關（NCC）在搜尋 7 旋轉 × ~800 平移時，兩根不同手指只要局部具相似間距的平行脊線，就能在相位對齊時取得 `0.40–0.47` 的高分；這也是既往 `live3_second.py` 發現冒充者連方向場一致度都高達 `0.93–0.98` 的根本原因。

然而兩類匹配的**二維相關曲面結構**截然不同：
- **冒充平行脊線匹配**：沿脊線法向移動 1 個波長（~3.5 px）依然對齊平行脊線，相關曲面呈現高變異的「洗衣板（washboard）」週期條紋，其主峰相對於全曲面背景的峰值旁瓣比 **PSR = (peak − mean) / std** 很低（`live3` 前 8 高冒充樣本實測 **PSR 僅 3.80–5.40**）。
- **真指紋匹配**：特徵點與局部曲率只在唯一正確對齊點重合，移開 1 個波長即劇烈下降，主峰呈尖銳脈衝（**PSR ≥ 7–15**）。

### 候選演算法總表（含所有失敗／未採用候選）

- **開發集（選型）**：`live3`（全 3 指 `{6,7,8}`：`acc37` 為排除 2 筆實機誤受 slip 的真指紋 n=37、`acc39` 對應 `live3_eval.py` 定義 n=39、`imp42` 含 40 筆未註冊手指＋2 筆 slip、`rej30` 為實機拒判 n=30；另於 Part B 前處理對照因 finger 7 無 raw dump，採 2 指 `{6,8}`：`acc27`、`imp41`）。
- **未參與挑選的確認集**：`collect1` LOO（`A_same+A_move` n=20、`B_other` 排除誤按 B1 後 n=9）。
- **152 `~/fp/impostor`**：n=40（`L-index` 12、`L-thumb` 10、`R-pinky` 7、`R-ring` 11，獨立列出最高分）。
- **尺度公平指標**：為避免分數縮尺造成「冒充最高分看似下降」的假象，除 0-FAR (+0.02) 外一併回報尺度無關的 `d'`、ROC-AUC、Leave-One-Impostor-Finger-Out（LOIFO）誤受數與尺度正規化邊界 `@scale-norm`。

#### 表 B-1：v3 相容匹配與多幀候選（全 3 指 `{6,7,8}`，精確 `float64` 驗證與初篩彙整）

| 候選 | live3 `d'` / AUC | live3 0-FAR (+0.02) `acc37` (`acc39`) | live3 `@0.49` `acc37` | live3 `imp42` / 152 `imp40` max | LOIFO FA (/40) | collect1 `imp` (excl B1) / `TAR@+0.02` / `d'` | 相對耗時 | 結論 |
|---|---|---|---|---|---|---|---|---|
| **基準 `cur`（7 旋轉）** | 2.80 / 0.9794 | 78.4% (29/37) / 74.4% | 78.4% (29/37) | 0.4684 / 0.4684 | 4/40 | 0.3123 / 95% (19/20) / 4.23 | 1.00× (15.2 ms) | 基準 |
| **`psr_ref70_cap115`（入選，0017）** | **3.18 / 0.9871** | **89.2% (33/37) / 84.6%**（**+10.8 pp**） | **86.5% (32/37)**（**+8.1 pp**） | **0.3871 / 0.3871**（**-0.0813**） | **0/40** | **0.2593**（C++ **0.2580**）/ 95% / 4.14 | **1.12× (17.1 ms)** | **贏（已實作 Patch 0017）** |
| `psr_clip_K7` (`p1*min(1,PSR/7)`) | 3.12 / 0.9884 | **89.2% (33/37)** / 84.6% | 75.7% (28/37) | **0.3871 / 0.3871** (-0.0813) | **0/40** | **0.2593** / 95% / **4.32** | ~1.02× | 贏（不升分但需改 0.49→0.41） |
| `psr_clip_K8` (`p1*min(1,PSR/8)`) | 3.14 / 0.9871 | 89.2% (33/37) / 84.6% | — | 0.3387 / 0.3387 | **0/40** | 0.2269 / 95% / 4.15 | ~1.02× | 贏（C1 d' 略降、略縮尺） |
| `psr_clip_K9` (`p1*min(1,PSR/9)`) | 3.15 / 0.9884 | 91.9% (34/37) / 87.2% | — | 0.3011 / 0.3011 | **0/40** | 0.2017 / 95% / 3.95 | ~1.02× | 過擬合風險（C1 d' 降至 3.95） |
| `psr_ref65_cap115` | 3.19 / 0.9884 | 89.2% (33/37) / 84.6% | 86.5% (32/37) | 0.4169 / 0.4169 (-0.0515) | **0/40** | 0.2792 / 95% / 4.24 | ~1.02× | 贏（但 L-index 0.387→0.415 略升） |
| `psr_tanh_K6` | 3.09 / 0.9858 | 86.5% (32/37) / 82.1% | — | 0.3375 / 0.3375 | 1/40 | 0.2336 / 95% / 3.92 | ~1.02× | 不及 `clip`（self=0.984 < 0.99） |
| `psr003_rot7` (`p1+0.03*PSR`) | 3.23 / 0.9916 | 86.5% (32/37) / 82.1% | — | 0.6211 / 0.6211（無上界） | 1/40 | 0.4867 / 95% / 3.95 | ~1.02× | 分數超出 `[0,1]`，不採 |
| `psr_only` (純 PSR) | — | 40.5% (15/37) | — | 8.428 / 8.428 | — | 5.814 / 95% | ~1.02× | 輸（無 NCC 幅度資訊） |
| `sl05_rot7` (`p1-0.5*sidelobe`) | 2.89 / 0.9781 | 86.5% (32/37) / 82.1% | — | 0.2798 / 0.2798 | 3/40 | 0.2177 / **100% (20/20)** / 3.85 | ~1.02× | 贏，但 d'/AUC/LOIFO 不及 PSR |
| `sl05_rot13`（+2.5° 步進） | 2.88 / 0.9698 | 86.5% (32/37) / 82.1% | — | 0.2916 / 0.2916 | 1/40 | 0.2177 / **100% (20/20)** / 4.25 | ~1.85× | 贏，但較慢且 AUC 不及 PSR |
| `w07_rot7`（頻譜白化 α=0.7） | 2.74 / 0.9710 | 86.5% (32/37) / 82.1% | — | 0.3696 / 0.3696 (-0.0988) | 5/40 | 0.2598 / **100% (20/20)** / 3.95 | ~1.00× | LOIFO 5/40 惡化，不採 |
| `w07_rot13`（白化+2.5°） | 2.66 / 0.9678 | 86.5% (32/37) / 82.1% | — | 0.3721 / 0.3721 | 2/40 | 0.2598 / **100% (20/20)** / 4.26 | ~1.85× | d'/AUC 低於基準，不採 |
| `w10_rot7`（全相位白化） | 2.39 (r13) | 83.8% (31/37) | — | 0.246 / 0.246 | — | 0.221 / 95% | ~1.00× | 放大雜訊、d' 下降，不採 |
| `rot13`（±15° 每 2.5°） | 2.78 / 0.9755 | 83.8% (31/37) / 79.5% | — | 0.4684 / 0.4684 | 3/40 | 0.3123 / 95% / **4.48** | ~1.85× | 改善邊緣旋轉但耗時 1.85× |
| `rot_step3_21`（±21° 每 3°） | — | 62.2% (23/37) | — | **0.563** / 0.563 | — | 0.312 / 95% | ~2.1× | **大輸**（大角度冒充暴增） |
| `rot_step5_25`（±25° 每 5°） | — | 73.0% (27/37) | — | **0.515** / 0.515 | — | 0.312 / 95% | ~1.57× | **輸**（冒充暴增） |
| `mf_align_avg5` / `avg10` | 2.54 / 2.44 | 78.4% (29/37) | — | 0.469 / 0.468 | — | 0.299 / 100% | ~0.25× | 省時但 live3 無準確度增益 |
| `mf_all10_max`（全 10 幀取最大） | — | 78.4% (29/37) | — | 0.468 / 0.468 | — | 0.299 / 100% | ~2.0× | 無增益 |
| `tile_2x3_l03`（2×3 子塊次差） | 2.57 / 0.9749 | 75.7% (28/37) | — | 0.4371 / 0.4371 | 5/40 | 0.2718 / 95% / 3.64 | ~1.2× | **輸**（真指紋局部乾裂被懲罰） |
| `temp_wt_probe`（10 幀時域變異加權） | 2.68 / 0.9723 | 78.4% (29/37) | — | 0.4681 / 0.4681 | 4/40 | 0.3123 / 95% / 4.23 | ~0.4× | 無增益 |

#### 表 B-2：前處理與表示法候選（2 指 `{6,8}`：`acc27`、`imp41`，皆需改模板格式）

| 候選 | `live3(6,8)` `d'` | `live3(6,8)` `imp41` max | `live3(6,8)` `@imp+0.02` `acc27` | `collect1` `imp` (excl B1) / `TAR@+0.02` | 結論 |
|---|---|---|---|---|---|
| 基準 `cur (6,8)` | 2.64 | 0.468 | 77.8% (21/27) | 0.312 / 95% (19/20) | 基準 |
| `ln_eps=0.10 / 0.25 / 0.50` | 2.62 / 2.59 / 2.55 | 0.471–0.477 | 77.8% (21/27) | 0.316–0.322 / 100% | 無增益（imp 略升） |
| `fg_weight`（前景接觸遮罩） | 2.61 | 0.469 | 77.8% (21/27) | 0.314 / 100% | 無增益 |
| `coh_weight`（方向一致性 p=0.5/1.0） | 2.64 / 2.60 | 0.476 / 0.484 | 74.1% (20/27) | 0.327 / 100% | **輸**（imp 上升） |
| `tanh_k15` / `tanh_k20` | 2.63 / 2.63 | 0.471 / 0.469 | 81.5% (22/27) | 0.328 / 100% | 僅 +1 筆（<5 pp，不值得 bump v4） |
| `rank_norm`（分位數正規化） | 2.65 | 0.467 | 77.8% (21/27) | 0.327 / 95% | 無增益 |
| `mf_enroll_cur`（多幀平均註冊） | 2.65 | 0.467 | 77.8% (21/27) | 0.312 / 95% | 無增益 |

### 勝出方案詳解：`psr_ref70_cap115`（Patch `0017`）

- **公式**：在 `ncc_masked_fft()` 原本的 7 旋轉 × 全部合法平移迴圈中，同步累計 `sum_v`、`sum_v2`、`count`，算出
  $$\text{PSR} = \max\left(0,\ \frac{p_1 - \mu}{\sigma + 10^{-9}}\right),\quad \text{score} = \min\left(1.0,\ p_1 \cdot \min\left(1.15,\ \frac{\text{PSR}}{7.0}\right)\right)$$
  （當 $p_1 \le 0$ 時維持原值不變，確保 fail-closed）。
- **為何選 `ref=7.0, cap=1.15` 而非 `psr_clip_K7`（cap=1.0）**：
  1. 兩者在 `live3` 的 0-FAR (+0.02) 均為 **89.2% (33/37)**、LOIFO 均為 **0/40**、`imp42_max` 同為 **0.3871**（4 根 152 未註冊手指**全數下降**：`L-index 0.387→0.385`、`L-thumb 0.468→0.387`、`R-pinky 0.327→0.279`、`R-ring 0.394→0.356`）。
  2. 加上 `1.15` 上限的平滑增益僅作用於 `PSR > 7.0` 的真指紋尖峰，使**現行預設門檻 `0.49` 無需改動**（使用者既有配置與既有測試斷言 100% 維持），且在固定 `0.49` 下 `acc37` 立即從 `78.4%` 升至 **`86.5%`（+8.1 pp）**，安全邊界 `0.49 - 0.387 = +0.103` 達原先（`+0.022`）近 5 倍。
  3. 逐真指紋拆解（@0-FAR +0.02）：`f0(p6)=6/6`（原 6/6）、`f1(p7)=9/10`（原 6/10，+3）、`f2(p8)=18/21`（原 17/21，+1），跨多指改善而非單指巧合。
- **152 C++ 實作與實測驗證**（commit `425c21f0`，`patches/0017`）：
  - `meson test -C build --suite unit-tests`：**5/5 OK**（含新增 `/egis0570touch/psr-attenuates-periodic`，驗證純週期條紋被衰減至 `< 0.8` 而非 `1.0`，既有 `self > 0.99`、`shifted > 0.90` 全數原樣通過）。
  - `EGIS0570_NCC_THRESHOLD=0.49 ./build/tests/egis0570touch-replay ~/fp/data`（`collect1` 實機 C++ 重放）：
    - `genuine median = 0.781`（基準 `0.683`）、`min = 0.263`、`@0.49 = 17/20 (85%)`
    - `impostor max EXCLUDING B_other/1 = 0.2580`（基準 `0.3114`，**-0.0534**，與 Python `0.2593` 吻合至 `0.0013`）
    - **20 樣本 verify 耗時（n=10）**：`min=15.5 ms`、`mean=17.1 ms`、`max=23.4 ms`（基準 `min=14.9 ms / mean=15.2 ms`，約 `1.12×`，遠低於 2× 上限）。

---

## C. 自學習（Adaptive Learning）與自我校準

### 現況風險與抗毒化設計

現行驅動（patch 0012）預設關閉自學習（`EGIS0570_ADAPT=1` 才開），學入條件為 `overall >= 0.60`、`s_orig >= 0.55`、非重複 `< 0.85`、上限 20 張、learned-only 須達 `0.60`。實地發生的 2 次誤放行皆經 learned 樣本，原因在於：(1) 單次按壓即可直接寫入永久側檔；(2) 上限 20 張使總比對空間倍增（20 → 40），增加未註冊手指偶發對齊機會；(3) 僅靠單一原始樣本達到 `0.55` 即可錨定。

針對上述風險，我們設計並模擬三項正交抗毒化機制：
1. **雙次獨立按壓證據（`2-press` staging buffer）**：單次高分按壓不直接進 learned，而是先暫存於記憶體／暫存候選池；必須在**另一次獨立按壓**中也匹配該候選（`>= 0.58` 且 `< 0.85` 非重複）且兩次各自獨立錨定原始 gallery，才正式升格。**安全性論證**：單次偶發誤判（或一次性冒充觸碰）永遠無法獨立毒化 gallery。
2. **多樣本原始錨定（`2-orig-anchor`）**：要求對原始 20 張 gallery 的**次高分**亦達門檻（如 `>= 0.50` / K7 `>= 0.42`），防止靠單一張邊緣樣本巧合漂移。
3. **縮減學習上限（`cap=10`）＋保留嚴格 learned-only 門檻（`tl = thr + 0.11 = 0.60`）**：將額外覆蓋面減半，同時不放寬 learned-only 門檻。

### 時間序模擬結果（`live3_adapt` 與 `collect1` 交叉確認）

#### 表 C-1：`live3` 時間序（`gen=57` 含 27 acc + 30 rej、`imp=41`，固定門檻 `thr=0.49, tl=0.60`）

| 匹配器＋自學習規則 | owner `acc_gen` (/27) | owner `acc_all` (/57) | 學入張數 `{6, 8}` | `imp41` vs orig max | `imp41` vs learned max | 總 FA (/41) |
|---|---|---|---|---|---|---|
| `cur` 無自學習 | 21/27 (77.8%) | 23/57 (40.4%) | `{6:0, 8:0}` | 0.468 | — | 0/41 |
| `cur` + `driver_0012` (cap 20) | 21/27 (77.8%) | 23/57 (40.4%) | `{6:12, 8:5}` | 0.468 | **0.498** | 0/41 |
| `cur` + `2-press + cap10` | 21/27 (77.8%) | 23/57 (40.4%) | `{6:5, 8:2}` | 0.468 | 0.498 | 0/41 |
| `0017 (psr_ref70_cap115)` + `driver_0012` | 21/27 (77.8%) | 23/57 (40.4%) | `{6:9, 8:4}` | **0.385** | **0.401**（**-0.097**） | **0/41** |
| **`0017 (psr_ref70_cap115)` + `2-press + cap10`** | 21/27 (77.8%) | 23/57 (40.4%) | `{6:2, 8:2}` | **0.385** | **0.364**（**-0.134**，低於 orig！） | **0/41** |

#### 表 C-2：`collect1` 交叉確認（`A_same[10]` 註冊、`A_move[10]` 時間序串流、`B_other[2..10]` n=9 冒充）

| 匹配器＋規則 | `A_move` 接受 (/10) | 學入張數 | `B_other[2..10]` orig max | `B_other[2..10]` learned max |
|---|---|---|---|---|
| `cur` + `driver_0012` | 6/10 | 5 | 0.278 | 0.312 |
| `cur` + `2-press + 2-orig + cap10` | 6/10 | 2 | 0.278 | 0.222 |
| `K7` + `driver_0012` (0.41/0.52) | 6/10 | 5 | 0.218 | 0.259 |
| `K7` + `2-press + 2-orig + cap10` | 6/10 | 2 | 0.218 | **0.130** |

### 註冊後自我校準（Enrollment 20×19 LOO 分析）

針對四組 20 張註冊 gallery 計算留一法（LOO）分數分佈：

| Gallery（n=20） | 匹配器 | min | p10 | q25 | median | q75 | max |
|---|---|---|---|---|---|---|---|
| `print 6 (enrB)` | `cur` / `K7` | 0.342 / 0.206 | 0.419 / 0.315 | 0.614 / 0.456 | 0.761 / 0.758 | 0.843 / 0.792 | 0.930 / 0.873 |
| `print 7 (stored)` | `cur` / `K7` | 0.271 / 0.212 | 0.379 / 0.340 | 0.439 / 0.436 | 0.553 / 0.546 | 0.661 / 0.661 | 0.720 / 0.720 |
| `print 8 (enrA)` | `cur` / `K7` | 0.217 / 0.127 | 0.298 / 0.224 | 0.381 / 0.375 | 0.491 / 0.454 | 0.536 / 0.521 | 0.594 / 0.594 |
| `collect1` | `cur` / `K7` | 0.329 / 0.263 | 0.443 / 0.407 | 0.631 / 0.631 | 0.683 / 0.683 | 0.768 / 0.768 | 0.853 / 0.853 |

- **關鍵洞察與誠實限制**：同一位使用者的三根手指註冊品質差異極大（`enrB` 中位數 0.761 vs `enrA` 中位數 0.491，因 `enrA` 註冊時移位幅度較大）。若直接用個人 `p10` 定門檻，`enrA` 會算出 `0.298` 遠低於安全下限（將導致大量誤受）；因此自我校準**絕不能降低安全下限**，只適合作為「註冊品質警訊」（例如 LOO 中位數 `< 0.55` 時提示重錄）或具硬下限的個人化調整 `max(FLOOR, min(CEIL, p10))`。且本資料僅來自**單一使用者、單台感測器**，無法推論跨人泛化性。
- **實作決策（依 §3C 紀律）**：Patch `0017` 的 PSR 門控已直接使現有自學習側檔的冒充最高分從 `0.498 → 0.401`（-0.097）；而時間序資料因跨度短，自學習對 owner TAR 尚未觀察到正向收益（`21/27 → 21/27`），故維持 `EGIS0570_ADAPT` 預設關閉，並將 `2-press + 2-orig + cap10` 保留為完整驗證提案，待有跨季節長期資料證明 TAR 收益後再實作進 driver。

---

## D. 降低誤判（誤受 FA 與誤拒 FR 系統性拆解）

### 1. 誤受（False Accept）來源與量化規則

| 誤受來源 / 規則 | 現況量化證據（基準 `cur`） | 改善後量化證據 | 與 B 項是否重疊 |
|---|---|---|---|
| **平行脊線週期性偽峰（主因）** | `live3` 前 8 高冒充按壓（6 筆 `L-thumb`、1 筆 `R-ring`、1 筆 `L-index`）NCC 達 `0.387–0.468`，但 PSR 僅 **`3.80–5.40`** | **Patch `0017`（PSR 門控）**：`imp42_max` 降至 **`0.387`**（-0.081），LOIFO 誤受 `4/40 → 0/40` | **是（即 B 項勝出機制）** |
| **自學習側檔膨脹** | 實地 2 次誤放行皆經 learned 樣本；`live3_adapt` 基準 `imp_lrn = 0.498`（於 0.49 會誤受 1/41） | 預設關閉＋0012 `tl=0.60`＋0017 PSR 門控後 `imp_lrn` 降至 **`0.401`**（搭配 C 項 `2-press+cap10` 更降至 **`0.364`**） | 部分重疊（0017 降低 learned 分數） |
| **多指紋 IDENTIFY 次佳指差（`s1 - s2` margin）** | 3 指註冊下，基準 `imp42` 次佳指差中位數僅 `0.018`（max `0.190`），真指紋中位數 `0.258`；純 `cur` 加 `gap >= 0.12` 可把 `imp_max` 從 `0.468 → 0.414`、TAR 僅微增 `78.4% → 81.1%`（+2.7 pp，未達 5 pp） | 疊加在 `psr_clip_K7` 上：`s1 + 0.25*margin` 可把 `acc37` 從 `89.2%` 再推至 **`91.9% (34/37)`**（+2.7 pp，僅 +1 筆），但**只適用註冊 ≥2 指的 IDENTIFY**，不適用單指 VERIFY | **否（獨立規則）**；因僅 +1 筆且限多指場景，列為建議而非硬性門檻 |
| **多幀一致度（k-of-5）與分數正規化（z/gap）** | 既有 `live3_consensus.py` 測得 `kth=1/2/3` 反而把 `acc` 從 84% 降至 78%/76%；`live3_norm.py` `z` 暴跌至 19% | 已確認無效，不重做 | 否 |
| **大角度旋轉搜尋** | 將旋轉擴至 `±21°`/`±25°` 使冒充者找到額外平行脊線對齊，`imp42_max` 暴增至 `0.563`/`0.515` | 維持 `±15°` 嚴格上限 | **是（B 項確認）** |

### 2. 誤拒（False Reject）系統性根因分析（為何基準單次接受率 ~78%）

對 `live3` 兩類失敗樣本逐筆診斷：

1. **8 筆未通過基準 `0.49` 的已知真指紋（`acc37` 中 29/37 通過、8 筆被拒）**：
   - **低分數邊緣真指紋（4/8 筆）**：`1793373957963337`（0.439）、`1793418387102031`（0.447）、`1793416820347489`（0.476）、`1793416879148422`（0.479）——接觸良好（`cov 77–100%`）且主峰 PSR > 7，**全數 4 筆已被 Patch `0017` 救回**（固定 `0.49` 下 3 筆過關，@0-FAR +0.02 全數 4 筆過關）。
   - **超出 `±15°` 旋轉範圍（2/8 筆）**：`1793416786422506`（`±15°` 僅 0.362，擴至 `+20°` 升至 **0.479**）、`1793416886609417`（`±15°` 僅 0.396，擴至 `-30°` 升至 **0.595**！）——這兩筆明確是手指傾斜角過大所致，但如上表所示放寬搜尋角度至 `±25°` 會使冒充最高分暴增至 `0.515–0.563`，屬不可貿然放寬的結構取捨。
   - **5° 旋轉格邊緣失配與註冊覆蓋不足（2/8 筆）**：`1793371769516038`（0.397）、`1793418375639812`（0.417）即便擴至 `±30°` 仍低於 0.42，屬手指按壓位置落在 `enrA`（LOO 中位數僅 0.491）覆蓋死角。
2. **30 筆實機拒判按壓（`rej30`，`winner == -1`）**：
   - **錯誤背景參照（5/30 筆）**：`1793378121…` 至 `1793378135…` 連續 5 筆 `bg_mean = 132.0`（正常僅 `64.7–72.5`），證實開機／喚醒時手指壓在感測器上導致空感測器基準過高，**已由 patch 0013 自動重校準解決**。
   - **極輕／局部接觸（2/30 筆）**：`1793418394780974`（`cov=46%, fg=36.0`）、`1793418396619750`（`cov=29%, fg=23.6`）——僅剛跨過 `EGIS0570_MIN_MEAN=20` 門檻，覆蓋率不足正常按壓（`acc37` 中位數 `99%`、最小 `74%`）的一半。
   - **離線高分但實機拒判（2/30 筆）**：`1793370809705038`（離線 NCC `0.636`）、`1793371602811969`（離線 NCC `0.666`），時間戳早於或對應不同註冊／中途取消狀態。
   - **其餘 21/30 筆**：多集中於 `1793418372…–1793418393…` 連續區間（當時實地測試未註冊手指或刻意極端偏移），`cur` 僅 `0.21–0.34`，PSR 門控後亦維持 `0.15–0.31` 穩定拒判。

---

## E. 未完成／未驗證

1. **實體 USB 硬體按壓與 `fprintd` 實機整合測試**：依硬規則不動 152 系統、`fprintd`、`/etc` 與 `/dev/bus/usb`，所有實測皆於離線資料集（`live3`、`collect1`、`152 ~/fp/impostor`）與單元測試完成；實際安裝後的手感與喚醒體驗待 parent 上機驗證。
2. **單一使用者資料規模限制**：全部資料仍來自 1 位 owner、1 台筆電（SF314-51）與 4 根未註冊手指（40 次 `~/fp/impostor`＋2 筆 slip＋9 筆 `collect1 B_other`）。雖然 PSR 門控在 `live3` 與未參與挑選的 `collect1` 兩資料集及 LOIFO 跨指驗證皆一致大幅勝出，但 40–42 次冒充按壓仍不足以宣告群體等級 FAR，本驅動仍維持「便利解鎖、非高強度安全邊界（不建議用於 `sudo`）」定位。
3. **跨發行版容器完整建置（`.deb` / `.rpm` / `.pkg.tar.zst`）**：未在本機跑 `packaging/scripts/build-all.sh` Docker 建置；但已確認 `packaging/scripts/check_port_sync.sh` 通過（`port in sync (6 files)`）、`packaging/arch/PKGBUILD` 與 `packaging/fedora/patch_spec.py` 皆已加入 `0014–0017` 且通過語法檢查，且 152 上 `ninja` 零警告編譯與 `meson test --suite unit-tests` 5/5 通過。
4. **KDE Plasma QML 實機驗證**：`lockscreen/lockscreen_keys_patch.py` 新增 `fpRetryTimer` 的 `!graceLockTimer.running` 檢查，語法已以 `py_compile` 驗證，未在實機 Plasma 環境實際套用並測 suspend/resume。
5. **跨季節長期自學習資料**：因無跨數週／跨季節的長期採集，C 項抗毒化自學習（`2-press + 2-orig + cap10`）僅提供模擬數據與安全論證，未實作進 driver。

---

## F. 檔案清單（新增／修改）

### 152 `~/fp/src` 新建 commits（本地 repo，未 push，base `dffc2639`）
- `cc2c1039` `egis0570touch: validate EGIS0570_NCC_THRESHOLD and enforce fail-closed matching`
- `29b2882f` `egis0570touch: harden adaptive side-store file and directory checks`
- `b329ef2e` `egis0570touch: add fuzz-style template deserialisation and fail-closed tests`
- `425c21f0` `egis0570touch: gate NCC by peak-to-sidelobe ratio (PSR)`

### 本 repo（`/home/user/Data/Dev/egis0570-linux-pub`，未 commit／未 push）
- `docs/report-agy.md`（新增）：本完整報告
- `tools/psr_search/*.py`（新增）：§B 的搜尋與最終驗證腳本（`exp_b6_final.py` 重算 §B 頭條數字；需自備 `~/Data/Dev/egis0570-linux` 資料集）
- `patches/0014-egis0570touch-validate-EGIS0570_NCC_THRESHOLD-and-en.patch`（新增）：A-4 門檻驗證＋A-7 fail-closed 修補與測試
- `patches/0015-egis0570touch-harden-adaptive-side-store-file-and-di.patch`（新增）：A-5 adaptive 側檔安全硬化與測試
- `patches/0016-egis0570touch-add-fuzz-style-template-deserialisatio.patch`（新增）：A-6 template 反序列化 fuzz 測試與 fail-closed 比對測試
- `patches/0017-egis0570touch-gate-NCC-by-peak-to-sidelobe-ratio-PSR.patch`（新增）：B 項 PSR 門控 NCC 與週期條紋衰減測試
- `packaging/debian/egis0570touch.patch`（修改）：與 `patches/0001..0017` 同步（`check_port_sync.sh` 通過）
- `packaging/arch/PKGBUILD`（修改）：`_patches` 加入 `0014–0017`
- `packaging/fedora/patch_spec.py`（修改）：`patches` 清單加入 `0014–0017`
- `lockscreen/lockscreen_keys_patch.py`（修改）：A-2 `fpRetryTimer` 補上 `&& !graceLockTimer.running`
- `README.md`（修改）：更新狀態表與 Patches 0006–0017 說明

### 最終 `git status --short`

```
 M README.md
 M lockscreen/lockscreen_keys_patch.py
 M packaging/arch/PKGBUILD
 M packaging/debian/egis0570touch.patch
 M packaging/fedora/patch_spec.py
?? docs/
?? patches/0014-egis0570touch-validate-EGIS0570_NCC_THRESHOLD-and-en.patch
?? patches/0015-egis0570touch-harden-adaptive-side-store-file-and-di.patch
?? patches/0016-egis0570touch-add-fuzz-style-template-deserialisatio.patch
?? patches/0017-egis0570touch-gate-NCC-by-peak-to-sidelobe-ratio-PSR.patch
```
