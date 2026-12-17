# iperf3 桌面監測器 — Windows 免安裝版

## 開始使用

1. 將帶版本號的 ZIP **完整解壓縮**到可寫入的資料夾，例如桌面。
2. 進入對應版本的資料夾，開啟 `IperfMonitor.exe`。
3. 填寫 Server IP、port，選擇 TCP／UDP 和上傳／下載，按「開始測速」。
4. 要讓下次啟動沿用目前設定，按右上角「儲存設定」。

已包含 Python、Tkinter/Tcl/Tk、Matplotlib、Paramiko SSH 及相關依賴，以及 iperf3 3.16 與其 Windows DLL。**不需要另外安裝 Python、pip 或套件。** 程式會自動選取 `iperf3` 子資料夾中的執行檔。

預設 `192.168.137.57:4477`、上傳、60 秒、忽略前 20 秒、低於 100 Mbps 標記。測試秒數填 **0** 可持續測試，直到按停止、關閉視窗或發生錯誤。結果預設存於程式旁的 `gui-results`，也可在介面另選資料夾。

「iperf3 原始輸出」與 `iperf.log` 的 bitrate 使用 **Mbits/sec**（`-f m`），與圖表的 Mbps 相同。低速判定依原始輸出的數值與顯示精度進行。

## 低解析度螢幕

啟動時依 Windows 可用工作區設定視窗大小和位置，避免原本固定高度超出螢幕。底部進度條與四行狀態會優先保留，不再被中間圖表擠出畫面。

- 左側設定區可上下／左右捲動，最下方「開啟結果／HTML」按鈕也能存取；Tab 切換至欄位時會自動捲到該欄位。
- 窄視窗的上方操作按鈕分行顯示，四個速率摘要改排成兩列。
- 圖表保留最低可讀高度；右側內容超過可見高度時，使用右側外層捲軸查看下方事件表。圖表內滾輪仍是縮放時間軸。
- 底部狀態是唯讀文字。長訊息／路徑可用 Home、End 或選取文字水平查看，Ctrl+A 全選、Ctrl+C 複製；文字完整保留，不會因換行把圖表擠掉。

已驗證 1100×650、960×600、850×540 視窗，以及 1.25／1.5 倍字型縮放下的狀態列、設定捲動、圖表可讀性與焦點操作。這些是視窗和字型縮放測試；未改動作業系統的顯示設定。

## 時間單位與曲線

「即時曲線與低速事件」頁籤上方有 **時間單位** 選單：自動／秒／分／時／天，測試中也可以切換。橫軸仍是時間，縱軸維持 Mbps。自動模式依圖上時間範圍切換：不足 60 秒用秒，60 秒起用分，1 小時起用時，1 天起用天。

速率以平滑曲線連接區間中點，藍點代表取樣，紅點標示低速。曲線僅是顯示用插值，不會超過相鄰顯示點的最高／最低值；警示、平均、最低值仍使用原始取樣，不使用插值數據。

停止時保存的 PNG 是整段測試總覽，使用當下選擇的時間單位。縮放、拖移或之後切換單位只改畫面，不覆寫已保存 PNG；`run.json` 保留開始時的設定，CSV 與事件表的時間仍以秒記錄。按「儲存設定」可記住選擇的單位。

## 縮放與查看多天測試的低速事件

- 在圖內滾動滑鼠滾輪，以游標位置為中心放大／縮小；也可按「＋／－」。
- 在圖內按住左鍵左右拖移，或拉動圖下方的水平捲軸，查看歷史時間。
- 低速事件表保留本次測試的全部事件，可用右側捲軸查看早期項目。點選一列會放大到該事件前後的時間；再次點選同一列也會重新定位。
- 手動縮放、拖移或選取事件後，進入「歷史」檢視。新取樣不會將畫面拉回最新，但測速與存檔繼續，頂端「目前 Mbps」仍顯示最新取樣。
- 「跟隨最新」以目前縮放寬度追蹤最新資料；若從全部總覽切換，預設顯示最近 60 秒。
- 「顯示全部」回到完整時間範圍並隨新資料延伸。新測試也會重設為全部檢視。

多天總覽會保留每組最高、最低與低速代表點以加快重畫，畫面標示「總覽取極值」。放大後只繪製所選時段，恢復逐筆取樣與精確低速底色。所有事件、統計及 CSV/log 仍完整保留，沒有因圖表取點而刪減。

時間單位選「自動」時依目前可見時間寬度切換；即使已經運行數天，放大到短事件也能查看秒級細節。圖上方同時顯示天數與時分秒的檢視範圍。

## 設定檔與 TCP／UDP

`config.json` 位於 EXE 旁，啟動時自動讀取。按「儲存設定」才寫入；修改介面、開始或結束測試不會自動覆蓋設定。升級前請保留自己的 `config.json`，新版解壓縮後可放回使用。

```json
{
  "version": 1,
  "server": "192.168.137.57",
  "port": 4477,
  "duration": 60,
  "repeat_minutes": 5,
  "total_minutes": 0,
  "warmup": 20,
  "threshold": 100,
  "parallel": 1,
  "reverse": false,
  "protocol": "TCP",
  "udp_mbps": 1000,
  "time_unit": "auto",
  "iperf": "",
  "output": "gui-results",
  "ssh": {
    "enabled": false,
    "host": "",
    "port": 22,
    "username": "technician",
    "vap": "wlan2.2"
  }
}
```

- `server` 是 IP，`reverse: true` 表示下載，`duration: 0` 表示持續測試。
- `protocol` 可設 `TCP` 或 `UDP`；TCP 不加限速。
- `time_unit` 可設 `auto`、`seconds`、`minutes`、`hours`、`days`，只影響圖表。舊設定缺少此欄位時使用 `auto`。
- `udp_mbps` 是 UDP **每條連線**的目標 Mbps，只有選 UDP 才生效。例如 25 Mbps × 2 條約為 50 Mbps，低速門檻判斷 SUM 合計。
- `iperf` 空字串表示自動尋找包內 iperf3；路徑可相對於設定檔，例如 `iperf3/iperf3.exe`。輸出路徑也可用相對路徑。
- 設定檔錯誤時會顯示載入失敗，使用畫面上的內建預設，並保留原檔；請修正檔案後重開，或確認介面設定後按儲存。

UDP 仍以吞吐量判斷 PASS／LOW；丟包與 jitter 保留在 `iperf.log`，不作為這版的額外通過條件。若目標發送速率低於門檻，出現 LOW 是預期結果。

本次已驗證 Windows client 對 NUC Linux server 的雙條 UDP 下載。包內 Cygwin iperf3 3.16 若作為 **Windows server**，多條 UDP 連線可能失敗；該情境請用單條連線或 Linux server。程式會保留原始錯誤，不會偷偷改成 TCP。

## 重複測試

「測試秒數」是每輪執行的秒數。大於 0 時，可設定「重測等待（分鐘）」及「總排程分鐘（0單次）」；秒數為 **0** 時，這兩欄停用，設定檔中的排程值也會忽略，直接持續測試到手動停止。

| 設定 | 意義 |
|---|---|
| 測試秒數 60、重測等待 5、總排程 30 | 每輪測 60 秒，測完後等 5 分鐘再開始，總共運行 30 分鐘 |
| 測試秒數 60、總排程 0 | 只測一輪，重測等待不生效 |
| 測試秒數 60、重測等待 0、總排程 30 | 上一輪及其報告完成後立即重測，總共運行 30 分鐘 |
| 測試秒數 0 | 持續測試，重測等待與總排程不可設定 |

總排程從按開始啟動排程後計算，包含連線、每輪測試、等待與保存結果。最後一輪若超過總截止時間會中止，保留收到的取樣，報告標示 `INTERRUPTED` 與 `Schedule time limit reached`。最後的 SSH／報告收尾可能超過截止時間，但不會啟動下一輪。非零總時間小於單輪秒數時，同樣會在總時間到期中止。

等待從上一輪 worker 完成測速及基本紀錄保存時起算，PNG／SSH／HTML 保存與等待並行；若到下一輪預定時間仍未完成，會等完成後再開始。每輪重新暖機，時間軸從 0 起算，原始日期時間則保留本機時區。介面顯示輪次、下輪倒數、總排程剩餘時間；等待中可查看剛完成的圖表和報告，測試參數保持鎖定。

按「停止」或關閉視窗會取消後續排程；LOW 會繼續重測，測速 ERROR／中斷或報告存檔錯誤會結束排程。SSH 診斷錯誤仍只影響診斷資料。重測等待／總排程支援小數分鐘；可透過「儲存設定」保留，對應 `repeat_minutes`／`total_minutes`。舊版設定缺少新欄位時，預設等待 5 分鐘、總排程 0，因此仍只測一輪。

結果集中在 `gui-results/schedule-YYYYMMDD-HHMMSS-微秒/`，每輪有獨立時間戳子資料夾，包含 `report.html`、CSV、PNG、JSON 及啟用時的 Station 紀錄。`run.json` 的 `schedule_round` 標示第幾輪，HTML 顯示單輪秒數／重測等待／總排程參數；每份報告只代表該輪，並非多輪合併統計。

## SSH / Station 設定

1. 按「SSH / Station 設定」，勾選低速事件擷取，填寫 SSH IP、port（預設 22）、帳號（預設 `technician`）及 VAP（例如 `wlan2.2`）。**IP 留白或未啟用時完全不連線**，手動測試亦同。
2. 輸入 SSH／sudo su 共用密碼，只保留於本次程式執行，不寫入設定、命令列或日誌。主畫面勾選「登入 DUT（SSH）」且密碼留白時，使用內建的 technician 預設密碼。
3. 按「測試 SSH/Station」，首次連線請核對設備 SHA-256 主機指紋並確認，信任記錄存於程式旁的 `ssh_known_hosts`。自動查詢拒絕未知主機；金鑰改變時也拒絕，請確認設備變更後處理舊記錄。
4. 按「套用」回主畫面，需要保存參數時再按「儲存設定」。密碼不會寫入 `config.json`；下次啟動若勾選 DUT 登入，密碼欄會再填入內建預設。舊 `config.json` 與 `ssh_known_hosts` 可沿用。

DUT IP、帳號與 VAP 填完整、且勾選登入時，每一筆取樣都會抓下面的資料。另外勾「只在低速事件時擷取」才改成只在暖機後的 LOW 事件留下紀錄。`wlanX` 是 VAP 的 radio（`wlan2.2` 對應 `wlan2`）：

```sh
dwpal_cli wlan2.2 PeerList
iw dev wlan2.2 station get EA:8C:B6:92:F0:B2
dwpal_cli wlan2.2 PeerRatesInfo EA:8C:B6:92:F0:B2
dwpal_cli wlan2.2 PeerFlowStatus EA:8C:B6:92:F0:B2
cat /proc/net/mtlk/wlan2/tx_power
```

每秒擷取模式會先部署 DUT 腳本。腳本啟動後，程式最多等待 15 秒取得完整且可解析的 Station 樣本，才啟動 iperf3。若逾時，請檢查 VAP、連線裝置及 SSH 權限。登入與準備合計上限為 60 秒。停用 SSH 或只擷取低速事件時，測速不等待首筆樣本。

請讓 DUT 和 PC 顯示相同的當地時間。程式以各列接收時間扣除區間結束秒數，取最早估計值作為起點，按整秒配對，忽略 DUT 可能誤標的時區。正常結束後再採 1.1 秒。每筆 DUT 樣本最多使用一次，多餘樣本只留在 `ssh-dut.log`。若 DUT 漏採，對應區間會顯示 ERROR。單一 Station 的 60 秒測試應有 60 個不同的 event_id（含暖機），多台裝置則每秒每台各一列。

`signal_avg` 優先讀取 PeerFlowStatus 的 AverageRSSI 區塊。例如 `-60 : [0]` 代表索引 0 的數值為 -60 dBm。讀取失敗時，程式在 `flow_error` 留下原因，並保留 iw 回傳的非零平均值。即時訊號 `signal` 仍來自 iw。

程式透過 `sudo -S -p '' -- su -c 'PATH=/sbin:/usr/sbin:/bin:/usr/bin ...'` 執行，等同 `sudo su` 後跑允許的命令，密碼經標準輸入送入。設備需允許無終端 sudo 驗證。直接取得完整 iw 輸出後，在本機選取下列欄位顯示；等同你指定的 `grep -E "Station |inactive|signal|tx bitrate|rx bitrate"` 欄位，保留原始輸出供查核，亦保留 iw 命令本身的錯誤狀態。

```text
Station EA:8C:B6:92:F0:B2 (on wlan2.2)
inactive time: 0 ms
signal: -56 [-58] dBm
signal avg: -56 dBm
tx bitrate: 960.7 MBit/s 80MHz HE-MCS 9 HE-NSS 2 HE-GI 0 HE-DCM 0
rx bitrate: 1080.6 MBit/s 80MHz HE-MCS 10 HE-NSS 2 HE-GI 0 HE-DCM 0
```

詳細頁保留完整值、單位與 PHY 字串，設備沒提供的欄位顯示「未提供」；不強制要求 HE-MCS，因此也接受一般 legacy／HT／VHT bitrate。Station MAC／VAP 不符、命令失敗或沒有任何指定欄位時，顯示查詢錯誤。單一 peer 失敗會繼續查其他 peer。

連續低速只查詢一次，恢復正常後再低速才重抓。每次最多一個背景查詢，新事件若碰到前次尚未結束會記 `SKIPPED_BUSY`。連線／驗證各階段有 7 秒逾時，連線後全部遠端查詢共享 25 秒期限，每條輸出上限 2 MiB。停止會取消查詢；關閉視窗會等取消結果保存。定時測試自然結束時，已啟動的查詢可完成，期間不能開始另一輪。

事件表顯示 TX／RX 速率摘要與 **Fail 偵測日期時間（本機）**；欄位較多時可拉動表格底下的水平捲軸。選取事件後，「低速 Station 資料」顯示 Station 欄位及日期時間。日期格式例如 `2026-09-15 14:32:08.123+08:00`，表示本機收到第一筆低速區間報告的時間，**不是設備端 date，也不是區間開始時間的推算**。SSH IP 空白亦記錄日期；連續低速跨日保留首次日期，恢復後再低速才產生新日期。準確性取決於本機時鐘與 iperf 輸出延遲。SSH 觸發、開始與結束時間另外保留。

`samples.csv` 新增 `observed_at`，`low_events.csv` 與 `summary.json` 事件新增 `detected_at`，均以含時區的 ISO 8601 記錄。舊人工資料若沒有日期，畫面顯示「未提供」，不猜測。

Station 結果仍保存到 `mcs-events.jsonl` 以沿用原檔名，並另存扁平的 `ssh-station.csv`（一個 station 一列，含 MCS、NSS、BW 與功率）。每行為一次狀態更新，同一 `event_id`（從 0 起）以最後一筆為準。完成紀錄包含 `source: "iw_station"`、`detected_at`、SSH 各階段時間、`peers`，每個 peer 包含 `mac`、`vap`、`inactive_time`、`signal`、`signal_avg`、`tx_bitrate`、`rx_bitrate`、`missing_fields`、`raw` 及成功／錯誤狀態；缺少的值為 null。新版不再產生舊版的 `mcs_1`、`mcs_2`。

狀態包含 `RUNNING`、`OK`、`NO_PEERS`、`ERROR`、`SKIPPED_BUSY`、`CANCELLED`。IP 留白不建立 SSH 紀錄檔，測速 CSV／JSON 的日期仍會保存。SSH 錯誤不改變吞吐量 PASS／LOW；查詢到的 Station 狀態可能晚於 fail。手動測試僅在設定視窗顯示結果。已通過本機模擬 SSH 與真正 Tk 測試，尚未對你的設備實測。

## 圖檔彙整

每輪保存結果時，程式會保留原本的 `throughput.png`，並複製一份到設定的結果根目錄下的 **`throughput-images`**。彙整圖檔使用該輪完整資料夾名稱加上 `.png`，包含 `_LOW` 標記。

```text
gui-results/
  throughput-images/
    20260929-120000-123456_LOW.png
    20260929-121000-123456.png
  20260929-120000-123456_LOW/
    throughput.png
    report.html
  schedule-20260929-120900-123456/
    20260929-121000-123456/
      throughput.png
      report.html
```

一般測試、持續模式停止後的結果，以及不同排程中的輪次，都使用同一個 `throughput-images`。若設定另一個結果根目錄，圖檔也會彙整到新根目錄。圖檔在 PNG 完成、Station 收尾與 `_LOW` 改名後才複製，畫面會顯示彙整圖檔的位置。

已有同名圖檔時不覆寫。複製失敗會保留原圖與其他報告，畫面顯示「圖檔彙整失敗」，並嘗試在該輪資料夾寫入 `image-collection-error.txt`；HTML 仍可開啟，後續排程停止。這項功能自動處理新版執行的測試，不會在啟動時掃描舊報告。

## 低速資料夾標記

每輪測試只要出現暖機後低速事件，結果資料夾就會加上 `_LOW`，例如：

```text
gui-results/
  20260922-170028-123456_LOW/                 有低速事件
  20260922-171028-123456/                     沒有低速事件
  schedule-20260922-172000-123456/
    20260922-172001-123456_LOW/               排程中的低速輪次
```

這項標記依據實際低速事件，不只看最終 PASS／LOW／INTERRUPTED／ERROR。手動停止或總排程到期前曾有低速，也會標記；暖機期間的低速不計入。改名會等測速、PNG 和 Station 查詢結束，保留全部檔案並更新 `run.json` 的 output 路徑，介面開啟結果／HTML 按鈕亦同步更新。若改名或更新路徑失敗，會顯示保存錯誤並保留已有檔案，不覆寫同名目標；排程會停止後續輪次。

## HTML 結果報告

每次測試完成或按停止後，本次結果資料夾會新增 **`report.html`**。關閉程式時會先停止測速、等 Station 查詢取消／完成，再保存 HTML；報告寫完才能開始下一輪。左側「開啟 HTML 報告」會在存好後啟用，使用系統預設瀏覽器開啟。

將這一個檔案複製到其他電腦即可查看，所有資料與繪圖程式已內嵌，不依賴其他檔案、Python、iperf3 或網路。需要瀏覽器啟用 JavaScript。

- 時間單位：自動／秒／分／時／天，縱軸固定 Mbps。預設沿用測試結束時的單位。
- 圖表操作：滾輪以游標位置縮放，按住左鍵水平拖移，或用下方水平捲軸。捲軸聚焦後也可按左右方向鍵。
- Fail 事件：點選一列，放大到事件前後；顯示本機偵測日期、區間、最低速率與 Station 狀態。超過 100 筆時分頁，每頁有捲軸，所有事件都保留。
- Station 詳情：頁面下方保留 inactive time、signal、signal avg、完整 TX／RX bitrate，以及 SSH 查詢時間、錯誤與原始紀錄。
- 啟用每秒 SSH 擷取後，將滑鼠移到曲線上，或查看「每秒 Station 明細」。每個取樣區間按 MAC 分列，每頁最多 100 個區間。Channel 和 Channel BW 取自 DUT 的 Current Channel Number 與 Current Channel Width。Uplink BW、Downlink BW、Downlink MCS index 和 TX Current Power 取自 PeerRatesInfo 的資料速率與目前發射功率。Average RSSI 取自 PeerFlowStatus 的 AverageRSSI [0]。缺值以 `—` 顯示。只擷取低速事件時不顯示每秒明細。
- 有 Station 資料時，Throughput 下方同步顯示 Downlink MCS、TX Current Power 與 Average RSSI。滑鼠移到任一圖會標出同一個取樣區間，滾輪縮放、拖曳、時間單位與「顯示全部」會套用到四張圖。各圖有獨立縱軸，缺樣處斷線。多台裝置時可用 Station 選單切換 MAC，Throughput 始終代表該次 iperf 的整體測速結果。
- 「顯示全部」回到完整總覽；「查看最後一段」從總覽定位最近 60 秒，其他縮放狀態則保留目前視窗寬度。

完整原始取樣均保存在 HTML 中；多天總覽僅為畫面選取最高／最低及低速代表點，放大恢復逐筆資料。平滑曲線只供顯示，統計和門檻使用原始數據。大報告檔案大小與瀏覽器記憶體用量會隨測試時間增加。HTML 是結果快照，不會繼續測速；重新開啟會回到預設檢視，縮放不會覆寫檔案。

已用 Chrome 與四天人工資料（345,600 筆、173 次 fail）驗證離線切換時間單位、滑鼠縮放拖移、水平捲軸、跨頁事件定位與 Station 顯示。HTML 存檔錯誤會在桌面程式明確顯示，並嘗試寫入 `html-report-error.txt`；原本結果檔案保留。

## 檔案結構

ZIP 與 SHA-256 檔名都包含版本號，例如 `iperf-monitor-windows-x64-v1.7.3.zip` 和 `iperf-monitor-windows-x64-v1.7.3.zip.sha256`。解壓縮的外層資料夾也會包含版本號，內部 EXE 保持原名。

```text
IperfMonitor-v1.7.3/       以 v1.7.3 為例
  IperfMonitor.exe        桌面程式
  config.json             預設／已儲存設定
  _internal/              Python、Tk 與繪圖執行環境
  iperf3/                 iperf3.exe 與配套 DLL
  licenses/               相依軟體授權
  README.md               本說明
  THIRD-PARTY-NOTICES.md   相依版本與來源
  build-manifest.json     程式與 iperf3 檔案校驗值
```

搬到其他電腦時請搬整個資料夾，不能只拿 EXE。打包目標是 **Windows x64**；已在 Windows 11 x64 驗證。Ubuntu／macOS 需要對應系統的另一份打包版本。

Server 端仍需執行 iperf3 server，例如 `iperf3 -s -p 4477`。免安裝包只是包含本機所需程式，不會替遠端啟動 server。

## 診斷

如需檢查包內套件、GUI 與 iperf3 是否完整，可在 CMD 執行：

```bat
IperfMonitor.exe --check-package package-check.json
```

這個診斷只連 `127.0.0.1`：先執行約 4 秒的單條 UDP 持續下載，再執行約 7.2 秒的重測排程，使用真正 Tk 事件循環，檢查等待／重跑／到期、每輪 HTML／CSV／PNG、持續模式欄位停用、設定儲存與重讀。不連到外部 server。結果寫入指定 JSON、旁邊的 `run-data` 與 `package-test-config.json`，不修改 EXE 旁的使用者設定。
