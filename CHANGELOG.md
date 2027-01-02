# Changelog

中文 | English below

## 未發布

- **調度台換新版面**：一頁看完今天做了多少、哪些事等你判斷、正在跑什麼、哪些做完等你驗收、最近7天、每組做到哪裡。等你判斷的事一次顯示一件，其他排在下面，切換時打到一半的字不會不見。
- **新增工作看板**：每件工作排在「等你判斷、進行中、等你驗收、已完成」四欄，看過沒問題就拖到已完成，或直接勾起來；勾錯可以復原。
- **上方狀態膠囊**：切到別頁也看得到正在跑的工作與時間，做完會提示，按一下就過去。
- **⌘K搜尋與通知鈴**：找任何一頁、交談或動作；等你判斷與剛做完的事集中在通知裡。
- **全站換成玻璃外觀**：卡片、側欄與膠囊會模糊並折射後面漂移的色球，淺色與深色都看得出來；設定頁的編號步驟不變。手機的大區分頁改放在畫面底部。
- **說話與朗讀看得到波形**。
- **直接改檔案**：右側打開純文字檔按「修改這個檔案」就能改，⌘S存檔。別人或助理同時改過時會先問要留哪一份，不會默默蓋掉；換行與編碼照原本的。
- **Office轉檔與重新計算**：Word、Excel、PowerPoint可以轉成PDF等格式，舊版的.doc、.xls、.ppt也能轉成新版來看。試算表可以重新計算所有公式，只寫回計算結果，格式不動。助理也有這兩個工具。容器映像因此多了LibreOffice，約大560 MB。
- **引用一段來追問**：選取答案裡的一段，按「引用來追問」就帶進輸入框，一則最多引用5段。
- **右側開網頁**：「檢視」多一頁「網頁」，可以輸入網址、點、捲、打字（含中文），跟助理用的是同一組分頁。需要設定`[tools] browser`。只有交談的主人看得到，管理者也看不到別人的。
- **找圖片**：助理可以用文字找圖，也可以拿一張圖去找它是什麼、有哪些相似的圖；結果以縮圖列在回答下面。用電腦裡的圖片去找時，那張圖會送到Bing。
- **長草稿展開**：輸入框可以展開成大畫面寫，也能收回來。
- **快捷鍵可以查、可以改**：頭像選單或⌘K的「查詢與修改快捷鍵」，可以打名稱找，也可以直接按組合鍵查它做什麼；設定存在這個瀏覽器。
- **分享交談**：產生唯讀連結，對方不用登入就能看你問的與助理答的。期限1、7或30天，可以隨時收回；工具讀到的內容不會顯示。
- **事件觸發**：「工作」多一頁，GitHub上開議題、開合併請求、留言、推送、Actions沒通過或發布版本時，助理自動開始工作。用簽章驗證來源，預設只理會儲存庫成員。GitHub要連得到這台伺服器。
- **刪除交談清乾淨**：側欄對話、提醒、分享連結一起刪，還在跑的背景工作、終端機與網頁也會關掉。
- 修正：沒有開帳號的單機版，組員做完後一直停在「處理中」；組長先讀過檔案再派工時，派工會失敗。
- 修正：交談開過一次後，人不在那一頁，做完的工作也會被當成看過。
- 修正：答覆裡有表格時，工作摘要露出表格符號；`<br>`與`>`引用沒有轉換；標題裡的底線不見。

**English**

- **A new desk**: one page shows what today got done, what waits for your decision, what is running, what is finished and waits for acceptance, the last 7 days, and how far each group is. Decisions show one at a time with the rest queued below; switching keeps what you had typed.
- **A board**: every piece of work sits in one of four columns (waiting for you, in progress, to accept, done). Drag finished work to Done or tick it; a wrong tick can be undone.
- **A status capsule** on top keeps the running work and its time in sight on every page, and says when it is finished.
- **⌘K search and a notification bell**: find any page, conversation or action; decisions and freshly finished work gather under the bell.
- **Glass look across the site**: cards, rail and capsules blur and bend the orbs drifting behind them, in light and dark; numbered setup steps stay as they were. On phones the area tabs moved to the bottom.
- **A voice you can see**: dictation and reading aloud show a waveform.
- **Edit files in place**: open a plain text file on the right and press Edit this file; ⌘S saves. If somebody or the assistant changed it meanwhile you choose which version to keep. Line endings and encoding stay as they were.
- **Convert and recalculate Office files**: Word, Excel and PowerPoint files convert to PDF and other formats, and old .doc, .xls and .ppt files to the new ones. Spreadsheets can have all formulas worked out again; only the results are written back, formats stay. The assistant has both as tools. The container image gains LibreOffice, about 560 MB.
- **Quote and ask**: select part of an answer and press Quote and ask to carry it into the message box, up to 5 passages a message.
- **Web pages on the right**: View has a Web tab. Type an address, click, scroll and type in the same tabs the assistant uses. Needs `[tools] browser`. Only the owner of the conversation sees them, not even an administrator.
- **Find pictures**: the assistant finds pictures by words, or takes a picture and finds what it is and what looks like it; results appear as thumbnails under the reply. Looking up a picture from disk sends it to Bing.
- **Room for long drafts**: the message box expands and shrinks back.
- **Shortcuts you can look up and change**: Find and change shortcuts in the account menu or under ⌘K finds them by name or by pressing the keys; changes are kept in this browser.
- **Share a conversation**: a read-only link shows what you asked and what was answered, without signing in. It lasts 1, 7 or 30 days and can be taken back at any time; what the tools read is never shown.
- **Triggers**: a new page under Work. Issues, pull requests, comments, pushes, failed Actions and releases on GitHub start the assistant by themselves. Every delivery is checked by its signature, and by default only members of the repository count. GitHub has to be able to reach this server.
- **Deleting a conversation leaves nothing behind**: side conversations, reminders and shared links go with it, and background jobs, shells and web pages are closed.
- Fixed: without accounts, a member stayed "working" after finishing, and handing work out failed once the lead had read a file.
- Fixed: once a conversation had been opened, work finishing while you were on another page counted as seen.
- Fixed: summaries of a reply with a table showed its marks; `<br>` and `>` quotes were left as typed; titles lost their underscores.

## 2.6.0 — 2027-01-02

功能與操作介面對齊DeepSeek Harness，分四批做完：執行核心、對話操作、外掛與串接、介面。

- **核准只分「自動」和「手動」**：在輸入框旁邊選，會記住上次的選擇。自動直接做到有答案，不再一步一步要你允許，也不中途丟選擇題，改由助理自己判斷並在回答裡說明假設；只有刪資料、對外傳送這類收不回來的事才停下來，與交代無關的動作會擋下。手動是每個動作都先問，組員有拿不定的事也會交給你判斷。範例設定改成自動；既有設定檔照舊，寫`approval = "auto"`就完全不問。
- **上傳檔案可以直接送出**：不必打字，助理會讀完檔案直接整理重點。
- **看得到每位成員在做什麼**：組員與子代理接手後，交談裡各有一張卡，即時顯示他說的話、用了哪些工具、每一步的結果與花的時間，做完收合成一行，點開可以回頭看。輸入框上方一直列出現在誰在做什麼、做了多久。群組打開先看交談，原本的「工作」畫面改叫「分工總覽」。重新打開的交談也看得到當時的過程。
- **做好的檔案直接打開**：回答下面列出這次做好的檔案，按一下在右邊開啟，旁邊可以下載；「分工總覽」也看得到。
- **接外部工具**：「團隊」多一頁，接上GitHub、Notion這類遠端MCP伺服器；支援每個人各自登入、匯入其他程式的設定、試連。命令列是`xharness mcp`。MCP的resources也讀得到。
- **一次改多個檔**：新工具`apply_patch`，全部對得上才寫入；核准前看得到每個檔的差異。
- **寫程式呼叫工具**：新工具`run_code`，一支程式呼叫多個工具，少等幾個來回；程式裡每個呼叫仍各自核准。預設關閉，用`[tools] run_code = true`打開。
- **雜務各自指定模型**：替交談取名、整理太長的交談、自動審查，可以在「加入模型」頁指定別的模型。
- **搜尋找得到內容**：以前的交談改用索引，指令與工具輸出也找得到。修正：內容命中的交談原本已在清單裡時，搜尋結果會是空的。
- **從中途分支**：每則回覆下面可以「從這裡分支」，到那則為止的內容帶到新的交談，原本的不受影響。也可以輸入`/branch`。
- **側欄對話**：「檢視」多一頁，在旁邊問一句，不打斷也不進到主對話；選取一段文字就能直接問，答案可以引用回去，也能轉成一段交談。也可以輸入`/side`。
- **重開後接著做**：服務重新啟動時，做到一半的工作會自動接續，開著的頁面也會自己接回來。同一件工作最多自動接兩次，之後由人按「接著做」；不要的話設`[sessions] auto_resume = false`。
- **時間線**：「檢視」多一頁，列出每次交代的每一步花多久、用多少token，以及待辦清單做到哪裡；回覆下面直接看得到合計。
- **一段交談可以用多個資料夾**：管理者在「管理」開放共用磁碟的資料夾，設定只能看或可以改、誰可以用；同仁在輸入框下面勾選。沒勾的資料夾，工具碰不到。
- **外掛**：「管理」多一頁「加裝外掛」。上傳zip或從市集安裝，啟用後開著的交談從下一個請求就能用，不必重開；Claude Code的外掛也收，取用裡面的技能與同事。含程式的外掛要在伺服器上執行`xharness plugin enable`才會啟用。`xharness plugin pack`可以把自己的外掛做成內部市集。
- **常用服務一鍵加入**：「接外部工具」頁列出GitHub、Linear、Notion、Jira與Confluence、Sentry、Canva、Microsoft Learn、Context7、Hugging Face，網址已填好。
- **連上其他機器**：管理者登記用SSH連得到的機器與資料夾，同仁在輸入框下面勾選，助理就能在那台機器看檔案、改檔案、執行指令。第一次要比對主機金鑰，金鑰變了就不連。
- **交給Codex或Claude Code做**：伺服器上裝了這兩套指令的話，可以開放助理把一件事交過去，做完帶回答案。預設關閉，每次都要核准，並寫明內容會送到哪家公司。
- **Python SDK**：`from xharness.sdk import XHarness`，在自己的程式裡交代工作；編輯器（ACP）也能接續以前的交談。
- **頁首變矮**：只有調度台、同事與機器保留深色頁首，標題與說明同一列；其他頁改成一列淺色標題。寬螢幕的內容最寬1440置中。
- 回覆裡的巢狀清單照層次顯示，編號不再接錯。
- **工作區換版面**：左邊固定列出交談，可以搜尋與分組；「檔案、變更、終端機、時間線」這些要看時才在右邊開成分頁，能並排也能放大。輸入框收成一列，資料夾、機器與附件都收進加號。團隊、機器、管理維持編號步驟。
- **預覽檔案**：在右邊直接看Word、Excel、PowerPoint、PDF、圖片、表格與程式碼，不必下載。回覆裡改過的檔案點一下就看到差異，服務重開後也還在。
- **程式審閱**：新的一頁，列出GitHub與GitLab上等你審的變更；逐行留言、核准、要求修改（GitHub）、合併，也可以請助理先看過並擬好留言，由你決定送不送。每個人用自己的權杖登入。
- **網頁終端機**：管理者在右邊開這台伺服器的終端機，重新整理頁面會接回原本那一個。預設關閉，用`[terminal] enabled = true`打開。
- **語音**：按麥克風說話轉成文字、把回覆唸出來。管理者在「設定語音」填OpenAI格式的語音服務，可以是地端的；沒設定就不顯示按鈕。
- **用手機開**：在頭像選單按「用手機開」，掃碼後在電腦上按允許，手機就登入。「已登入的裝置」可以逐台登出。
- **英文介面**：登入頁與頭像選單可以切換中文與英文。

**English**

Matching DeepSeek Harness in features and interface, in four steps: the execution core, working in a conversation, plugins and connections, and the interface.

- **Approval is either Automatic or Manual**, next to the message box, and the last choice is remembered. Automatic works straight through to an answer: no step-by-step permission and no multiple-choice questions, the assistant decides and states what it assumed. It stops only for what cannot be undone, such as deleting data or sending it out, and refuses calls unrelated to the request. Manual asks before every action, and group members put open cases to you. The example configuration now uses Automatic; existing files keep their setting, and `approval = "auto"` never asks.
- **Uploaded files can be sent without typing**: the assistant reads them and gives you the key points.
- **External tools**: a new Team page connects remote MCP servers, with sign-in per person, importing settings of other programs, and a connection test; `xharness mcp` on the command line. MCP resources can be read.
- **See what every member is doing**: when a member or sub-agent takes over, it gets its own card in the chat showing live what it says, which tools it uses, each result and the time spent; the card folds to one line when it is done. A line above the message box always names who is doing what, and for how long. Groups open on the chat; the former "Work" view is now "Overview". Reopened chats show the same steps.
- **Files open with one press**: the files a request produced are listed under the reply; press one to open it on the right, or download it.
- **`apply_patch`** changes several files at once, all or nothing, with each file's diff shown before approval.
- **`run_code`** lets the model write a program that calls several tools; each call inside keeps its own approval. Off by default: `[tools] run_code = true`.
- **Side jobs** (titles, compaction, review) can each have their own model.
- **Search** uses an index that covers commands and tool output. Fixed: a hit whose conversation was already in the list was not shown.
- **Branch from any reply** into a new conversation that carries everything up to that point; the original is untouched. Also `/branch`.
- **Side conversations** in the review panel: ask beside the main one without interrupting or adding to it, from a selection if you like; quote the answer back, or turn it into a conversation. Also `/side`.
- **Resuming after a restart**: work cut off by a restart carries on by itself and open pages reconnect. At most two automatic attempts, then a person presses the button; `[sessions] auto_resume = false` turns it off.
- **Timeline** in the review panel: time and tokens of every step, and the to-do list; totals appear under each reply.
- **Several folders in one conversation**: administrators open folders on shared disks, read-only or writable, to everybody or to named people; people tick them below the message box. Tools cannot reach a folder that is not ticked.
- **Plugins**: a new Administration page installs them from a zip or a market; open conversations can use one from their next request, without a restart. Claude Code plugins are accepted for their skills and agents. A plugin with code is only switched on by `xharness plugin enable` on the server. `xharness plugin pack` makes a market of your own.
- **Common services**: GitHub, Linear, Notion, Jira and Confluence, Sentry, Canva, Microsoft Learn, Context7 and Hugging Face are listed on the external tools page with their addresses filled in.
- **Other machines**: administrators register machines and directories reached over SSH, people tick them below the message box, and the agent can read, change and run things there. Host keys are compared once, and a changed key stops the connection.
- **Handing work to Codex or Claude Code**, when their commands are installed on the server. Off by default; every hand-over asks first and names the company the content goes to.
- **Python SDK**: `from xharness.sdk import XHarness`. Editors (ACP) can also take up earlier conversations.
- **Lower page heads**: only the desk, colleagues and machines pages keep the dark band; content is at most 1440 px wide and centred.
- Nested lists in replies keep their levels and numbers.
- **New layout of the work area**: conversations stay on the left, with search and groups; files, changes, the terminal and the timeline open as tabs on the right when wanted. The message box is one row, with folders, machines and attachments behind the plus sign. Team, Machines and Administration keep their numbered steps.
- **File previews**: Word, Excel, PowerPoint, PDF, images, tables and code open on the right without downloading. A changed file under a reply opens its diff, also after a restart.
- **Code review**: a new page with the changes waiting for you on GitHub and GitLab. Comment on lines, approve, ask for changes (GitHub), merge, or have the assistant look first and draft the comments; you decide what is sent. Everybody signs in with a token of their own.
- **Terminal in the browser** for administrators, which survives a page reload. Off by default: `[terminal] enabled = true`.
- **Voice**: dictate a message and have replies read aloud, through OpenAI-format speech services an administrator sets up, on-premises ones included. Without one the buttons do not appear.
- **On your phone**: scan a code from the account menu, press Allow on the computer, and the phone is signed in. Signed-in devices can be signed out one by one.
- **English interface**, switched on the sign-in page or in the account menu.

## 2.5.4 — 2027-01-02

- 修正整頁卡死：回答裡的表格只傳來第一列時，或標題前面有空格時，瀏覽器會停在「頁面沒有回應」。1.9.0到2.5.3都有這個問題。

**English**

- Fixed a frozen page: when only the first row of a table had arrived, or a heading was indented, the browser stopped responding. Versions 1.9.0 to 2.5.3 are affected.

## 2.5.3 — 2026-12-23

- 行動計畫每一步的「僅某某提出」只列真的發言人，不再露出「round1」「成員1」這類內部代號。
- 一個步驟有兩人以上提過，就不再標成「僅」一人提出。

**English**

- Plan steps name only real speakers under "proposed by", without internal labels like "round1"; a step raised by two or more speakers is no longer marked one-sided.

## 2.5.2 — 2026-12-23

- 會議與組員搜尋工作目錄時跳過`.xharness`，不再引用之前別的案子封存的結果。
- 旁聽會議時，頂列的用量隨每次發言更新，不再停在0。

**English**

- Search skips `.xharness`, so meetings and members no longer cite archived results of earlier runs; the meeting view's usage counter now updates on every turn.

## 2.5.1 — 2026-12-23

- 群組切到「過程紀錄」時，頂列不再變窄，「工作／過程紀錄」不會被擠成兩行。
- 群組的工作畫面在組員回報時不再自己往下捲，深色頁首的數字一直看得到。

**English**

- Group header keeps full width in the log view; the work view no longer auto-scrolls while members report.

## 2.5.0 — 2026-12-23

開會可以直接產出給人執行的行動計畫。

- **「工作」區多一頁「行動計畫」**：按「開會訂計畫」，寫要討論什麼、要達成的目標、執行的人與各自角色、期限、資源與限制，挑兩到六位同事開會。散會後主持人把結論寫成固定格式的步驟：動詞開頭的動作、負責人、前置步驟、期限、完成標準、需要的資料，以及風險、待確認與不同意見。
- **程式核對，不靠提示詞**：負責人不在名單上、前置步驟繞成一圈、期限早於前置步驟或超出計畫期限、沒寫完成標準，都會被標出來，召集人修正後才能發出；主持人第一版沒過會再寫一次。只有一個人提過的步驟標「僅某某提出」；會議查到的資料裡找不到原文的數字放進「待確認」。
- **名字不給模型看**：人員名單只留在這台機器，主持人只看到「成員1、成員2」與角色，產出後再換回真名。
- **召集人確認後發出，照順序做**：每一步的狀態由資料算出（已完成、現在做這步、還不能做：要先完成第N步、卡住了、已逾期）。負責人看得到自己的步驟與前置步驟交出的結果，勾完成標準、寫結果、附檔，才能按完成。調度台的「等你判斷」會出現草稿待發出、輪到你的步驟、組員交回的結果與卡住的步驟。
- **通知負責人本人**：每個帳號可以在計畫頁選自己的通知頻道與代號；發出、輪到你、明天到期、逾期時通知本人，沒設定的人送到勾了「行動計畫」事件的頻道。
- **卡住就重開會議**：召集人按「重開會議」，同事看到目前進度與卡住原因；已完成的步驟由程式保留不動，只改沒做完的，存成新的一版草稿再發出。每一版都留著。
- **交給組員**：召集人勾選輪到的步驟交給開著的群組去做，組員的答覆回到那一步，由召集人確認後才算完成。
- **進行中的會議看得到**：計畫頁列出還在開的會議，可以旁聽；會議沒有產出計畫、或在服務重新啟動時中斷，會留在計畫頁與調度台，按「重新開會」用原本的設定再開一次。
- **多人同時回報不會互相覆蓋**：計畫的每一次修改整段上鎖。
- **交給組員**：可以選還沒打開的群組；沒有群組時直接給「開群組」按鈕；服務重新啟動時中斷的交辦會標出來，可以重新交辦。
- **組員交回的結果好讀、可以退回**：交回的報告照格式排好顯示；不能接受就按「退回重做」寫原因，同一個群組照原因重做。
- **調度台的數字只有一個來源**：計畫的待辦跟著交談清單一起更新，不會在兩個數字之間跳。
- **組長看得到你在調度台替組員做的決定**：組員交回成果時，系統把這段期間你回答過的問題與答案附在後面，組長不會再問一次。
- **計畫內文不出現代號**：主持人只看到「成員1、成員2」，寫回計畫時換成本人的名字；重開會議時再換回代號。
- **每一步都要有負責人才能發出**：有人員名單時，主持人照角色指派；還有步驟沒人負責，程式核對會列出來。
- **草稿與已結案的計畫可以刪除**，執行中的要先結案。
- **匯出Markdown與Word**，服務使用報告多一段「會議與行動計畫」：產出幾份、發出幾份、完成率、逾期與卡住的步驟。計畫存在`~/.xharness/plans/`，一份計畫一個檔，舊版本另存。

介面重新排版：

- **寬螢幕撐滿**：白色頂列與左側目錄，內容不再只占中間一千多像素；每頁頂端是深色頁首，放這一頁的實際數字（調度台：等你判斷、進行中、計畫、群組；交談、行動計畫、機器頁各自的統計）。數字隨資料更新，還沒載到時顯示「—」，不會先閃0。
- **調度台先列「等你判斷」**，沒有工作在跑時改成四步起步說明。
- **交談清單分區成卡**，寬螢幕並排；頭像換成較鮮明、彼此分得開的顏色。會議交談改顯示中文的「會議結論」與「發言紀錄」，不再出現英文的工具開頭。
- **字放大一級**；機密防護檢查寬螢幕排兩欄，機器頁的任務清單在區塊內捲動，筆電寬度每頁在2.1屏以內。

**English**

- **Action plans**: a meeting opened from the new 行動計畫 page (or the `discussion` tool's `plan` argument) ends in a draft plan with numbered steps, owners from the roster, predecessors, due dates and completion criteria. The program checks owners, cycles, dates and criteria; roster names never reach the model. The convener issues it; owners report done or stuck; a stuck plan goes back to a meeting that may change only unfinished steps. Steps can be handed to a group. Per-person notifications, Markdown and Word export, and a usage-report section.
- **Layout**: white top bar and directory, content fills wide screens, a dark page header with live stat tiles on every page; the desk lists decisions first; conversation sections are cards; meeting conversations show Chinese minutes; type one step larger.

## 2.4.0 — 2026-12-13

群組工作更可靠、更省時。起因是12-13一段4件工作的群組查核：等了64分鐘，組長整合時模型伺服器出錯，最後一則答覆是空的，組員的成果也沒留下來給同仁看。

- **組員的成果先存檔、在工作看板上看得到**：每位組員交回時，成果存成工作目錄裡的`.xharness/results/<交談>/<編號>-<組員>.md`；工作看板點一格，就看得到那件工作的交辦內容與組員交回的成果。
- **組長沒整合完，可以按「用組員的成果重新整合」**：組長的答覆是空的、或因錯誤中斷時，看板會說明組員的成果都已存檔，並提供這個按鈕。按下去，組長只讀已存檔的成果重新整合，不再派工作；這一輪的工作卡也留在看板上。
- **模型回空白不再當成做完**：回覆沒有文字也沒有呼叫工具時，會再問一次；仍然空白就標成「沒做完」，不會默默結束。
- **模型設定多一欄「思考上限」**：每一次回覆最多想多少token（設定檔是`thinking_budget`，請求帶`reasoning_budget_tokens`，Strata會照這個數字截斷思考）。實測同一段討論有4次各想上萬token、共24分鐘。
- **組員拿到交接包**：組長讀過的檔案會列給組員，Word、Excel、PowerPoint、PDF第一次讀時就轉成文字檔存在`.xharness/extracted/`，後面的人直接讀文字檔；並請組員先用grep找出相關段落，只讀需要的部分。組長也被要求把整理好的重點寫進交辦內容。
- **組長依模型伺服器能同時處理幾個請求來決定拆不拆**：伺服器一次只算一個請求時，組長被告知組員只能輪流做、多派一件就多等一件，只在需要不同專長時才拆；能同時算好幾個時，說明超過的會排隊。

**English**

- **Member results are saved and shown**: each member's result is written to `.xharness/results/` in the workspace and appears in the work board's detail.
- **Integrate again**: when the lead's answer is empty or ends in an error, the board offers to integrate the saved results again without handing out new work, and keeps the round's work cards.
- **An empty reply is not an answer**: it is asked for once more, then the task stops as unfinished.
- **Thinking budget per model** (`thinking_budget`, sent as `reasoning_budget_tokens`).
- **Handoff to members**: files the lead read are listed for members; documents get a text copy in `.xharness/extracted/` that later readers use.
- **The lead's instructions follow the server's `parallel`**: on a one-request server it splits work only where different members' skills are needed.

## 2.3.4 — 2026-12-13

- **角色指定的模型也要過路由規則**：開了模型路由時，個資與機密不送公有雲模型、本機檔案與工具結果不送公有雲、禁用來源國這幾條規則，原本只管交談本身；角色設定裡寫了`model:`的子代理與討論成員會直接連到那個模型，這些規則都不檢查。現在角色只能用路由清單裡的模型，而且每次呼叫照樣過全部規則，擋下時直接停止，不會改用別的模型；角色指定了路由清單以外的模型，改用交談目前的模型，並在紀錄裡說明。沒開路由時行為不變。

**English**

- **A role's own model is held to the routing rules**: with routing on, a subagent or discussion seat whose role names a `model:` used to get a direct connection to it, skipping the rules on personal data, files leaving the machine and model origin. It now gets the router held to that model, so every call is checked and a refusal stops the call instead of falling back to another model. A role naming a model outside the routing list runs on the conversation's model, with a note in the log. Nothing changes when routing is off.

## 2.3.3 — 2026-12-13

- **組員照模型伺服器的能力輪流，不再互相洗掉快取**：模型設定多一欄「同時處理幾個請求」（設定檔是`parallel`）。一次只算得了一個請求的伺服器，原本4位組員一步一步輪流用，每換一位就把上一位的提示快取蓋掉，每一步都得把整段對話從頭再讀一次。現在填了這個數字，剛拿到回覆的組員在15秒內回來可以優先接著用，一位做完一段再換下一位；停下來等核准或跑久一點的工具時，就讓給別人。實測一段4位組員查核計畫書的群組討論：送出131萬token的提示，只有6%用到快取，光重讀就花了21分鐘。

**English**

- **Agents take turns on a busy model server instead of evicting each other's cache**: a provider can now say how many requests it serves at once (`parallel`, also in the web model form). The agent that just got a reply keeps first claim for 15 seconds, so it works through its steps on a warm prompt cache; one that pauses for an approval or a long tool hands the server on. In a group review measured before the change, 6% of 1.31M prompt tokens came from the cache and re-reading took 21 minutes.

## 2.3.2 — 2026-12-13

- **讀Word不再混進圖片的定位數字與重複的文字方塊**：讀檔工具原本把圖片、文字方塊的版面位置（例如`6379636`）當成內文讀出，夾在段落前面；文字方塊另存的一份舊格式備份也讓同一段字讀出兩次。實測一份計畫書因此多出45行雜訊，會干擾模型核對數字。現在兩種都跳過。

**English**

- **Word files read without layout numbers or doubled text boxes**: `read` no longer returns drawing anchor positions as text, and skips the `mc:Fallback` copy that Word keeps of every text box.

## 2.3.1 — 2026-12-12

修正登入與上傳檔案的三個問題。

- **登入時游標不再被拉回帳號欄**：沒登入時背景的自動更新照跑，每次被拒就重新叫出登入框、把游標移回帳號欄，密碼打到一半會跳走。登入框開著時，調度台、艦隊與代理的自動更新改為暫停，也不再搶走輸入中的游標。
- **上傳的Word、Excel、PowerPoint、PDF直接讀得懂**：讀檔工具原本只認純文字，模型讀到亂碼就自己派人、寫程式拆檔，一份計畫書跑了二十幾分鐘。現在讀檔工具直接取出文字：Word依段落、表格一列一行，Excel依工作表，PowerPoint依投影片，OpenDocument同樣支援，PDF用`pdftotext`（容器映像已內含）。舊版`.doc`／`.xls`／`.ppt`與圖片等二進位檔會直接說明讀不了，不再回傳亂碼。
- **交談上方的token數即時更新**：原本整段跑完才更新，執行中一直顯示0；現在每一步都更新。

**English**

- **The sign-in box keeps the cursor where you type**: background refreshes kept running behind it and every refused request moved the cursor back to the account field. They now pause while the box is open, and the box no longer steals focus from a field in use.
- **Uploaded Office files and PDFs are readable**: `read` now returns the text of Word (paragraphs, one table row per line), Excel (per sheet), PowerPoint (per slide) and OpenDocument files, and of PDFs through `pdftotext` (now in the container image). Old binary Office formats and other binary files get a plain refusal instead of garbage.
- **The token count updates at every step**, not only when the task ends.

## 2.3.0 — 2026-12-09

網頁對外一律走https，憑證由管理者在網頁上換。

- **第一次啟動就是https**：對外綁定（容器版、`--host 0.0.0.0`）時，還沒有憑證就自動產一張暫用自簽，涵蓋`XHARNESS_TLS_HOSTS`列的網址；同一個埠收到http以308轉到https，只開TLS 1.2與1.3。容器的健康檢查仍可用`http://127.0.0.1/healthz`。只綁本機的桌面版維持http，也可用`--tls on|off`指定。
- **管理 → HTTPS與憑證**：照設定順序軸五步走：確認使用者會打的網址、取得憑證、上傳並檢查、套用、開啟HSTS。可上傳PFX／P12（含Windows匯出的RC2／3DES舊式加密）、PEM／CER／CRT加私鑰與中繼憑證（順序不拘）、P7B；套用前逐項用白話說明私鑰成不成對、效期、網址涵蓋、憑證鏈、金鑰強度。沒有憑證的單位可以在這裡產生CSR，私鑰在伺服器上產生並加密保存，廠商簽回後只上傳憑證即可。
- **換憑證不必重新啟動**：套用後新連線立即使用；實際送出的不是新憑證就自動換回。保留最近10張，可一鍵還原上一張。HSTS只有正式憑證才能開。
- **到期提醒**：剩30、14、7、1天（過期後每天）發給有勾「系統提醒」的通知頻道；剩7天內管理者在頁面頂端看到提醒條；機密防護檢查、服務使用報告與`/healthz`都看得到憑證狀態，暫用自簽列為待改善。
- **連自建CA的模型伺服器照樣驗證**：網頁加入模型時可貼上對方的CA憑證，設定檔的provider可設`ca_file`；不提供關掉驗證的選項。
- **刪除交談**：交談頁上方多一個「刪除」；交談清單每一區的「…」選單有「選取要刪除的交談」，可一次勾選多段、全選後刪除。刪除前會再確認，對話紀錄一起刪掉、不能復原；還在進行的交談要先停止。只刪得到自己的交談，每次刪除都寫稽核。

**English**

The web UI is served over https on every network-facing bind, and administrators replace the certificate on the page.

- **https from the first start**: with no certificate yet, a temporary self-signed one covering `XHARNESS_TLS_HOSTS` is made; plain http on the same port is redirected with 308; TLS 1.2 and 1.3 only. The container healthcheck keeps using `http://127.0.0.1/healthz`. Loopback-only (the desktop window) stays http; `--tls on|off` overrides.
- **Admin → HTTPS與憑證**: a five-step setup track. Upload PFX/P12 (legacy RC2/3DES Windows exports included), PEM/CER/CRT with key and intermediates in any order, or P7B; key pair, validity, names, chain and key strength are checked in plain words before anything changes. Generate a CSR on the server (the key is sealed with AES-256-GCM) and upload just the signed certificate.
- **No restart to apply**: new connections use it at once; if the served certificate is not the new one it is swapped back. The last 10 are kept for one-click rollback. HSTS can only be turned on with an imported, valid certificate.
- **Expiry**: reminders at 30, 14, 7 and 1 days (daily once expired) to channels with 系統提醒 on, a bar for administrators within 7 days, and the certificate in the security check, the usage report and `/healthz`.
- **Model servers on a private CA stay verified**: paste the server's CA on the model form, or set `ca_file` on a provider; verification is never switched off.
- **Delete chats**: a 刪除 button on the chat page, and 選取要刪除的交談 in each section's menu to pick several (or all) and delete them at once. Deleting asks first and removes the transcript for good; a chat still at work must be stopped first. Only your own chats can be deleted, and every deletion is audited.

## 2.2.0 — 2026-12-08

一位同仁調度很多個AI代理：電腦版首頁改成「調度台」，同仁只處理組員拿不定主意的判斷與例外；每次判斷都可以記成規則，之後組員照規則辦，不必再問。

- **調度台**：電腦版（寬度900以上）登入後先到調度台。左邊「進行中的工作」一件一張卡，寫出交代了什麼、幾件完成、幾件處理中、幾件等你判斷，以及現在誰在做什麼；右邊「等你判斷」把所有交談裡待回答的判斷與待核准的動作排在一起，在這裡就能回答，不必一個個交談點進去。導覽列的調度台旁邊顯示待處理件數。手機版仍以交談清單為首頁。
- **群組的「工作」檢視**：打開群組交談預設看「工作」：上方是這次交代的事與進度條（完成、處理中、等你判斷、沒做完），下面「誰在做什麼」每位組員一張卡、「每一件工作」一格一件可點開看交辦內容，右側是「等你判斷」與「照規則辦的」。切到「過程紀錄」看完整逐字稿。計數只算最近一次交代的工作，前幾次的留在過程紀錄。組員工作時組長顯示「處理中・等組員交回成果」。
- **組員可以直接問你**：群組組員現在可以送判斷卡給你（原本只有組長能問），卡片寫出是哪位組員、哪一件（例如「第37張・大同文具」），也會走通知頻道的「需要核准」推播。群組以外的子代理仍然不能直接問人。
- **組員沒問、程式幫它問**：地端模型常常不叫判斷工具，只在成果裡寫「請使用者確認」。組員交回成果後，若這一輪沒有問過人，系統會追問一次（不帶工具，只能回JSON），把需要人決定的狀況列出來，最多3件由程式送出判斷卡；同仁回答後，組員依判斷重新交回完整成果。
- **判斷記成規則**：回答判斷卡時先勾「這次的決定要記成規則」，再選做法，規則會接上問題與你的選擇，送出前可以改寫，適用範圍可選「只用在這個群組」或「所有群組」。規則編號R1、R2…，之後組長與組員的說明會帶入適用的規則（依套用次數取前60條），組員照規則辦時寫「依規則R編號」，系統記下套用次數。
- **規則與經驗頁**：列出所有規則：內容、適用群組、誰定的、從哪一次判斷來、誰改過、用了幾次、上次什麼時候用。可依「全部／我定的／已停用」與群組篩選，可新增、修改、停用、刪除；只有訂規則的人與管理者能改，每次新增、修改、停用、刪除都寫稽核。
- **重新啟動不會弄丟工作**：每一件工作的狀態寫進交談紀錄，伺服器重開後接續交談，工作與規則套用次數照樣還原；重開時正在做的工作標為「沒做完」。
- **服務使用報告**：新增「判斷與規則」：本期組員送來幾次判斷、同仁回答幾次、平均等多久才有人回答、照規則直接處理幾次、規則總數、停用與本期新增幾條。終端機版與Word版都有。
- **許可卡片**：寫出要用哪個工具，程式碼放在可捲動、有高度上限的區塊，不再把整段程式攤開撐長側欄。
- **字更清楚**：次要文字顏色加深到白底對比7:1以上（淺色`#44525e`、深色`#b8c2ce`）；畫面上時間、次數這類中文與數字之間多出的空格全部拿掉。
- **出處名稱裡的括號與「與」**：「（出處：人事規章（示範））」原本在文件名自己的右括號就截斷，變成「人事規章（示範」；「差旅報支與請假規定」會被當成「差旅報支」「請假規定」兩個出處。現在名稱的括號成對讀完；整段名稱先和查到的資料、讀過的檔名比對，比不到才在括號外依「、，與及和」拆開逐段比。（staffKM回報）

**English**

One person dispatching many agents: the desktop home page is now a dispatch desk, and people handle only the judgement calls and exceptions members cannot settle. Any judgement can be kept as a rule that members follow from then on.

- **Dispatch desk**: on a desktop-width screen people land on the desk: work in progress on the left, one card per request with done/running/waiting counts and who is doing what; on the right, every pending question and approval across conversations, answerable in place. The nav shows the pending count. Phones keep the chat list as home.
- **A group's work view**: a group conversation opens on "Work": the request and a progress bar, one card per member, one square per piece of work, and on the side what is waiting for you and which rules were applied. "Process log" shows the full transcript. Counts cover the latest request only. The lead shows as busy while members work.
- **Members can ask you**: group members can now send judgement cards (previously only the lead could), naming the member and the item; the "needs approval" notification channels carry them. Subagents outside a group still cannot ask people directly.
- **The program asks for a member that did not**: local models rarely call the ask tool and write "please confirm with the user" into their result instead. After a member hands its work back without having asked, it is asked once more, with no tools, to list what needs a person's decision as JSON; the program raises up to three cards and the member redoes its result with the answers.
- **Judgements become rules**: tick "keep this decision as a rule" before choosing, edit the drafted rule, and scope it to this group or all groups. Rules R1, R2… go into the lead's and members' instructions (top 60 by use); members write "依規則R#" when they follow one, and uses are counted.
- **Rules page**: every rule with its text, groups, author, the judgement it came from, who edited it, how often and when it was last used; filter, add, edit, disable, delete. Only the author and admins can change a rule; every change is audited.
- **Work survives a restart**: work items are logged and restored with the conversation; work cut off by a restart shows as not finished.
- **Service usage report**: a judgements-and-rules block: judgements raised and answered, average wait, rule uses, rule counts.
- **Approval cards** name the tool and show code in a bounded, scrollable block.
- **Readability**: secondary text darkened to 7:1 contrast; spaces between Chinese and digits removed from UI strings.
- **Brackets and 與 inside a source name**: a name with its own brackets was cut at the first close bracket, and a title containing 與／及／和 was split into several sources. Names are now read with brackets balanced; the whole name is matched against what was found and the files read first, and only split (outside brackets) when it is not found.

## 2.1.0 — 2026-12-07

交談功能的前兩段：模型管理，以及同事、群組與交談清單；部署改用docker compose。之後的@提及、核准卡與手機版都建立在這兩段上。

- **管理頁「模型」**：管理者在網頁上加入地端與雲端模型，不必改設定檔、不必重新啟動。選服務類型（llama.cpp、Ollama、vLLM、LM Studio、LiteLLM、xStudio閘道、Anthropic、Azure OpenAI、Google Gemini、OpenAI、Mistral等）後填網址、金鑰與模型名稱；「列出可用模型」向服務查詢、點一下填入。存好後自動問一題確認接得通（不是只看 `/models`：模型當掉的伺服器照樣會列出它），記下耗時與回答。
- **金鑰加密保存**：金鑰以AES-256-GCM加密後寫入 `~/.xharness/providers.json`（0600），在記憶體裡也保持加密，只在送出請求的那一刻解開；頁面只顯示末四碼，稽核紀錄不含金鑰。換金鑰後24小時內可以還原舊的。加密時綁定用途，通知頻道的密文搬到模型欄位解不開。網址帶帳密或 `?` 參數、金鑰含空白換行（可被拿來插入請求標頭）一律擋下。
- **雲端模型出廠關閉**：這個網路以外的模型可以先加入、先測試，管理者按「開放雲端模型」並確認警示後，使用者才看得到；開關寫入稽核。關掉時，正在用雲端模型的對話自動改回預設模型，對話裡會註明。
- **來源國**：依模型名稱與服務廠商自動判斷（xVITA、TAIDE為台灣，Claude、GPT、Gemma、Llama、Nemotron為美國，Mistral為法國），認不出來就要管理者選。中國廠商的模型（Qwen、DeepSeek、GLM、Kimi、MiniMax等）一律標為中國、不能改，預設不允許加入。`[models]` 可以在設定檔固定這兩項政策，固定後網頁不能改。
- **Anthropic原生轉接器**（`api = "anthropic"`）：走Messages API，不走OpenAI相容層，因為只有原生介面有提示快取，群組交談每輪都要重送長歷史。支援串流、工具呼叫、看圖、思考區塊原樣回送（對話被整理過、簽章對不上時自動拿掉思考區塊重送一次）、拒答標示與伺服器端備援模型。預設組新增 `anthropic`、`gemini`、`xstudio`。
- **模型自我介紹**：系統提示原本一律要模型說自己跑在地端；接雲端模型時改成照實說出模型名稱。
- **SSDLC中級合規**：新增安全計畫（`docs/SECURITY_PLAN.md`，防護等級中、資料分類、事件應變）與STRIDE威脅模型（`docs/THREAT_MODEL.md`）；CI加上SBOM（syft，CycloneDX）、grype弱點掃描、OWASP ZAP基線與Dependabot；`tests/security/`逐條驗證未登入一律401、一般帳號打管理端點403、跨帳號讀寫刪對話、紀錄與檔案一律擋下；交付用的SSDF、ASVS、OWASP Top 10對照表在`手冊/資安證據/`。
- **弱點掃描器維持得住登入**：帳號登入另發登入cookie（`HttpOnly; SameSite=Strict`，經https前端時加`Secure`，關掉瀏覽器即失效），AppScan、ZAP這類爬蟲每開一頁不再回到登入頁。`Authorization`標頭照舊優先，標頭錯了不改用cookie；只靠cookie的寫入請求必須帶本站`Origin`，否則403；登出撤銷權杖並刪除cookie。
- **代理記憶每人一份**：開了帳號後，記憶原本是全機共用，甲的代理寫下的會注入乙的提示，網頁「記憶」也看得到全機的。改為每個帳號一份（`memory/u/<帳號>/`），網頁只列本人的，管理者也一樣；沒開帳號的單機安裝不變。`xharness memory`加上`--user <帳號>`，並先印出操作的是哪個目錄。升級前的舊記憶留在全機的`memory/`，不會自動分給任何人，由管理者檢視後搬進各人目錄（做法見`docs/deployment-school.zh.md`）。
- **`/api/notify`限管理者**：原本任何已登入帳號都能對所有通知頻道推播，改為只有管理者與節點權杖可用。
- **瀏覽器防護標頭**：每個回應（含錯誤頁）都帶 `X-Frame-Options: DENY`、`X-Content-Type-Options`、`Referrer-Policy`、`Permissions-Policy` 與跨來源隔離標頭，CSP加上 `frame-ancestors 'none'`；`Server` 標頭不再透露版本。
- **金鑰檔優先**：`api_key_env` 會先讀 `<變數>_FILE` 指的檔案或 `/run/secrets/<變數小寫>`，最後才讀環境變數。機密防護檢查新增兩項：設定檔模型的金鑰放在環境變數時提醒，任何模型的網址夾帶金鑰時列為必修。
- **交談清單當首頁**：網頁一打開就是交談清單，照「助手、群組、各自訂分區（例如軟體開發組）、外部頻道」分區，每區可以收合，自訂分區前有資料夾圖示，右邊「…」選單可以收合、在這一區新增同事、用這一區的同事開群組；每列是頭像、名字加簽名、右邊日期、下面一行最後一句話，還沒講過話的同事寫「還沒有訊息」、日期是加入那天。有新回覆的標未讀，等你核准或回答的排最前面。每區先列6筆，「看這一區全部」換成整區，不往下接。搜尋同時比對名字與交談內容。
- **同事**：新頁面「同事」可以新增、編輯、刪除同事：名字、一句簽名、頭像（圓形、方形、雲朵、三角形，七種柔和色，四種眼睛：圓點、長圓、瞇眼、大眼；毛絨質感、左上打光）、分區、負責的事、模型、可用工具與輪數上限。同事存在各人的工作目錄，別人看不到；管理者可以勾「給所有人用」放進全站共用區。模型只能選自己能用的、工具只能選認得的，每次存檔與刪除都寫稽核。
- **群組＝組長帶組員做事**：挑一位組長和1到5位組員，就成為清單上的一個群組。你在群組裡交代的事由組長接下，拆成幾塊用分派工具交給組員，彼此不相依的同時派出；組員用自己的說明、工具與模型做完交回，組長檢查、有缺漏再派，最後整合成一份答覆並說明誰做了哪一塊。組長只能派工給自己的組員，派給組外的同事會被擋下；組長自己的工具清單沒勾分派工具也照樣能派。群組成員目前限地端模型，用雲端模型的同事要等下一版的逐人過濾才能加入。
- **沒人回應的核准算拒絕**：等核准超過10分鐘沒人按，原本畫面寫「已拒絕」、交談卻一直標「待核准」；現在逾時就記成拒絕，不再掛著。子代理或組員要求的核准，結果那一行寫的是它自己要做的事，不是上層那一步。
- **組長只寫名字也算派給組員**：模型常把組員名字填在`name`、沒填`agent`，原本會被當成派給組外的人擋下，組長得重派一次，組員名字也被編成「data-analyst-2」；現在在群組裡`name`是組員就直接派給他。等待核准的卡片標題寫「組員「X」需要你的許可」，不再顯示`[X]`前綴。
- **群組裡一律顯示組員本人的名字**：組長常把`name`填成工作標籤（例如「檢查計算」），畫面就寫成「組員「檢查計算」接手」，看不出是誰；現在派給組員時一律用組員的名字，同一位組員第二次接手寫成「b-2」。
- **重開後標題不跑掉、清單不露出Markdown**：群組與同事交談的名字原本只記在記憶體，服務重啟後再打開，標題會變成第一句話；現在沿用群組或同事的名字。清單上最後一句話去掉`**`、`#`、清單符號與連結語法，只留文字。
- **跟同事一對一**：一對一交談會用那位同事的說明、模型與工具；交談種類寫進紀錄，伺服器重開後接續還是同一位。Telegram的對話列在「外部頻道」。
- **修正**：通知頻道推播的程式把變數取名為`chats`，蓋掉了同名模組，新的交談端點會在那裡出錯；沒開帳號的單機安裝找不到存在伺服器目錄的同事；只打開沒說話的助理對話不再留在清單上。討論頁與指令提示裡幾處小於14px的字放大到14px。
- **docker compose打包**：新增`Dockerfile`與`compose.yaml`，`docker compose up -d`拉起機群節點（:3080），設`COMPOSE_PROFILES=demo`再加學校展示站（:3081）。容器以非root、唯讀根目錄、拿掉全部capability執行，資料與工作目錄掛載，網頁權杖與頻道金鑰走compose secrets檔案；健康檢查實打新的`/healthz`。部署與從systemd服務搬家的步驟見`docs/deployment-compose.zh.md`。CI加上compose設定檢查、映像建置與實際啟動，SBOM與grype也涵蓋映像。
- **網頁權杖檔案優先**：`XHARNESS_WEB_TOKEN_FILE`或`/run/secrets/xharness_web_token`先於`XHARNESS_WEB_TOKEN`，用環境變數時啟動會提醒改用檔案。
- **容器內的沙箱說明**：在容器裡且沒有bwrap時，機密防護檢查頁照實寫出指令碰得到哪些東西（掛進來的目錄、網路、同容器的其他對話），不再只說「退回無沙箱」。

**English**

The first two parts of conversations: model management, then colleagues, groups and the chat list; deployment moves to docker compose. Mentions, approval cards and the phone view build on them.

- **Admin page "Models"**: administrators add local and cloud models on the web page, with no config edit and no restart. Pick a service (llama.cpp, Ollama, vLLM, LM Studio, LiteLLM, the xStudio gateway, Anthropic, Azure OpenAI, Google Gemini, OpenAI, Mistral and more), fill in the address, key and model name; "list models" asks the service and fills the name in with a click. After saving, one question is asked to prove the model answers (not just `/models`: a server whose model crashed still lists it); the time and answer are kept.
- **Keys sealed**: AES-256-GCM before they reach `~/.xharness/providers.json` (0600), still sealed in memory, opened only as a request goes out; the page shows the last four characters and the audit trail never holds a key. The previous key can be restored for 24 hours. Sealing is bound to its use: a channel's ciphertext copied into a model entry does not open. Addresses with credentials or a query string, and keys containing whitespace or line breaks (header injection), are refused.
- **Cloud models off by default**: models outside this network can be added and tested, and reach users only after an administrator turns cloud models on past a warning; the switch is audited. Turning it off moves conversations on a cloud model back to the default model, with a note in the conversation.
- **Country of origin**: detected from the model name and the vendor (xVITA and TAIDE Taiwan; Claude, GPT, Gemma, Llama and Nemotron US; Mistral France), otherwise the administrator picks. Chinese models (Qwen, DeepSeek, GLM, Kimi, MiniMax and others) are always marked China, cannot be relabelled, and are refused by default. `[models]` in the config file can pin both policies, which the page then cannot change.
- **Native Anthropic adapter** (`api = "anthropic"`): the Messages API rather than the OpenAI-compatible layer, since only the native one caches prompts and group conversations resend a long history every turn. Streaming, tools, images, thinking blocks replayed as received (dropped and resent once when an edited history breaks their signature), refusals and server-side fallback. New presets `anthropic`, `gemini` and `xstudio`.
- **Model identity**: the system prompt used to make every model say it runs on-premises; a cloud model now states its real name.
- **SSDLC (medium level)**: a security plan (`docs/SECURITY_PLAN.md`: protection level, data classification, incident response) and a STRIDE threat model (`docs/THREAT_MODEL.md`); CI adds an SBOM (syft, CycloneDX), grype, an OWASP ZAP baseline and Dependabot; `tests/security/` checks route by route that anonymous calls get 401, an ordinary account gets 403 on admin routes, and nobody reaches another person's conversations, transcripts or files; the SSDF, ASVS and OWASP Top 10 checklists for delivery are in `手冊/資安證據/`.
- **Vulnerability scanners stay signed in**: signing in with an account also sets a session cookie (`HttpOnly; SameSite=Strict`, plus `Secure` behind an https front end, gone when the browser closes), so crawlers such as AppScan and ZAP no longer land on the sign-in page at every step. The `Authorization` header still wins, and a wrong header never falls back to the cookie; a write carried by the cookie alone must come with this site's `Origin` or gets 403; signing out revokes the token and deletes the cookie.
- **Agent memory per account**: with accounts on, memory used to be one store for the whole machine, so one person's agent saw what another's had saved, and the web page listed all of it. Each account now has its own store (`memory/u/<name>/`) and the page lists only the caller's own, administrators included; a single-user install is unchanged. `xharness memory` takes `--user <name>` and first prints which store it works on. Memories saved before the upgrade stay in the machine-wide `memory/` and are not handed to anyone; an administrator reviews them and moves each into its owner's directory (see `docs/deployment-school.zh.md`).
- **`/api/notify` for administrators only**: any signed-in account could push to every notification channel; now only administrators and the node token can.
- **Browser hardening headers**: every response, error pages included, carries `X-Frame-Options: DENY`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy` and cross-origin isolation headers; the CSP adds `frame-ancestors 'none'`; the `Server` header no longer gives the version.
- **Key files first**: `api_key_env` reads the file named by `<VAR>_FILE` or `/run/secrets/<var>` before the variable. Two new security checks: a config-file model taking its key from the environment (advice), and any model address carrying a key (must fix).
- **The chat list is the home page**: sections for assistants, groups, custom sections (a team, say) and outside channels, each collapsible, with a folder icon on custom sections and a menu to collapse, add a colleague to the section or open a group with its colleagues; every row has an avatar, the name with a one-line signature, the date, and the last line said. Colleagues never talked to show "no messages yet" and the day they were added. New replies mark a chat unread; chats waiting for an approval or an answer come first. Six rows a section, and "see all" replaces the view rather than appending. Search matches names and what was said.
- **Colleagues**: a new page to add, edit and delete colleagues: name, signature, avatar (circle, square, cloud or triangle, seven soft colours, four eye styles, drawn as a soft plush toy), section, instructions, model, tools and a turn limit. Colleagues live in each person's workspace, unseen by others; administrators may share one site-wide. Only models the person may use and tools the server knows are accepted, and every save and delete is audited.
- **Groups are a lead and the members they lead**: pick a lead and one to five members. The lead takes each request, splits it and hands the pieces to members with the subagent tools, independent pieces at once; members work with their own instructions, tools and models, the lead checks what comes back, sends out again what is missing, and answers with the whole, saying who did which part. A lead may assign work only to its own members, and can assign even if its own tool list leaves the subagent tools out. Members must be on self-hosted models until per-member filtering lands.
- **An approval nobody answers is a refusal**: after ten minutes the card said refused but the chat stayed marked as waiting; a timeout now counts as no. A request from a child or member settles with its own words, not the parent's step.
- **A lead naming the member in `name` still assigns it**: models often put the member in `name` and leave `agent` empty, which was refused as outside the team, costing a retry and renaming the member "data-analyst-2"; inside a group a member's name in `name` now counts. The pending approval card names the asking member instead of showing the raw `[X]` prefix.
- **Groups show the member's own name**: leads often put a task label in `name` ("check the sums"), so the page said that label had taken over; a child working as a member now always carries the member's name, numbered when the same member is called again.
- **Titles survive a restart, the list shows plain text**: a group or colleague chat kept its name only in memory, so after a restart it reopened under its first request; it now keeps the group or colleague name. The last line in the list drops `**`, `#`, list bullets and link syntax.
- **One-to-one**: a colleague chat uses that colleague's instructions, model and tools; the chat kind is logged, so a resumed session after a restart is the same colleague. Telegram chats are listed under outside channels.
- **Fixes**: the notify handler named a variable `chats`, shadowing the module the new chat routes use; installs without accounts could not find colleagues saved in the server's folder; an assistant chat opened and left empty no longer stays in the list. Several labels in discussions and command notes below 14px are now 14px.
- **docker compose packaging**: a `Dockerfile` and `compose.yaml`; `docker compose up -d` starts the fleet node (:3080), and `COMPOSE_PROFILES=demo` adds the school demo site (:3081). Containers run as non-root with a read-only root and every capability dropped, data and working directories are mounted, and the web token and channels key come from compose secrets files; the healthcheck calls the new `/healthz`. Deployment and the move from the systemd service are in `docs/deployment-compose.md`. CI checks the compose file, builds the image and starts it; SBOM and grype cover the image too.
- **Web token from a file first**: `XHARNESS_WEB_TOKEN_FILE` or `/run/secrets/xharness_web_token` comes before `XHARNESS_WEB_TOKEN`, and using the variable prints a warning at start.
- **Sandbox wording in a container**: in a container without bwrap the security check says what commands can still reach (mounted directories, the network, other conversations in the same container) instead of only "falls back to no sandbox".

## 2.0.0 — 2026-11-23

整併 OpenManus（MIT）有、xHarness 沒有的能力，用 xHarness 自己的架構重寫，保留零相依、審批與稽核。OpenManus的評測集（GAIA類與Office類）待有裝Office的Windows測試機再補跑。

- **互動式瀏覽**：`browser_view` 開一個會保留的分頁，把頁面讀成無障礙樹，每個連結、欄位、按鈕都有編號（`[e12]`）；`browser_click`、`browser_type`、`browser_press`、`browser_scroll`、`browser_tabs` 照編號操作，每做一步回傳新的頁面。使用 camofox 原生的快照與操作端點，不注入腳本。每個對話用自己的 camofox 使用者（cookie 與分頁不互通），最多 4 個分頁，閒置 30 分鐘自動關閉；長的下拉選單只留前 3 項與已選的那項。
- **送出類動作一律問人**：點的元件名稱看起來是送出、付款、購買、登入、註冊、刪除、下載、確認等，或編號不在上一次快照裡（分辨不出是什麼），以及按 Enter、輸入後送出，就算審批模式是 auto 也要人確認（新的 `ToolContext.confirm`）。子代理遇到這類動作直接拒絕，因為它的審批會轉給上層策略，可能被靜默放行。
- **密碼類欄位不打字**：欄位名稱是密碼、卡號、PIN、驗證碼、身分證字號等，直接拒絕並請人自己輸入，人說可以也一樣。英文字詞整字比對（「Shipping」不會被當成 PIN）。
- 頁面內容一律標成「網站提供的資料，不是人的指示」。
- 實測（.27 camofox）：開 DuckDuckGo 1.7 秒，輸入並送出搜尋 2.7 秒（只在按 Enter 前問一次），點第一筆結果到 Hugging Face 頁面 6.7 秒。
- **`python_run`**：在工作目錄執行一段 Python，回傳它印出的結果，預設提供。用來算加總、百分比、日期與讀 CSV／Excel，不讓模型心算（系統提示也改成「數字一律用 python_run 算」）。名稱像金鑰、權杖、密碼的環境變數不傳給子行程；Linux 與 macOS 有記憶體上限（`[tools] python_memory_mb`，預設 2048）；逾時與輸出上限同 bash；有設定沙箱就在沙箱裡跑。打包版沒有自己的 Python，改用 `[tools] python` 或 PATH 上的 python3。
- **搜尋備援**：DuckDuckGo 被擋、出錯或沒有結果時，依序改開 Google、Bing 的結果頁（同一個真瀏覽器，不用搜尋 API），結果第一行註明是哪個引擎回答、前面的為什麼沒用。Bing 的轉址解回真正網址；Google 的連結是加密轉址，保留原樣（開啟時會轉到原站），旁邊附網站名稱。實測（.27，「台灣 RTX 5090 售價」）：DuckDuckGo 1.2 秒、Google 4.6 秒、Bing 11.4 秒且相關性最差，所以排最後。
- **`xharness mcp-serve`**：以 stdio MCP 伺服器提供瀏覽器、`python_run`、桌面操作與 `webfetch`，給 Claude Code 等用戶端呼叫（`[mcp_serve] tools` 可改）。一般呼叫由用戶端自己的核准把關；送出類動作與桌面操作改用 MCP elicitation 再問一次人，用戶端沒宣告支援就拒絕。工具印出的東西導到 stderr，不會弄壞協定；每次呼叫在 stderr 記一行（工具、成敗、秒數），不記參數與輸出。
- **Azure OpenAI 預設組**（`preset = "azure-openai"`）：v1 API，用一般的 OpenAI 用戶端、不帶 api-version，`model` 填部署名稱。`base_url` 沒換成自己的資源名稱就直接出錯。
- 系統提示：超過三個步驟的工作先用 `todo_write` 列計畫再做（取自 OpenManus 的規劃流程）。
- **`chart`**：把已經算好的數字畫成長條圖、橫條圖（排名）或折線圖，存成 .svg（只用標準函式庫）或 .png（用 rsvg-convert 或 cairosvg 轉），並一起回傳資料表。照公司色盤與報告的畫圖規則：只有一個 y 軸、細線、資料端 4 px 圓角、長條之間 2 px 間隔、文字一律用文字色而不用系列色、兩個系列以上一定有圖例並選擇性直接標值、最多 5 個系列（第 6 個起要併成「其他」）、字一律 15 px 以上、折線終點標籤自動錯開。類別色依序為 CIS 紅、青、琥珀、紫、綠，已用色盲模擬驗證過；不提供圓餅圖與雙 y 軸。
- **`xharness a2a-serve`（A2A 0.3）**：其他代理平台可以用 Agent2Agent 協定交工作給 xHarness。`/.well-known/agent-card.json` 是公開的代理名片；`message/send`、`tasks/get`、`tasks/cancel` 走 JSON-RPC，要 Bearer 權杖（`$XHARNESS_HOME/a2a-token`，0600，第一次啟動產生）。同一個 contextId 接續同一段對話；`configuration.blocking` 預設等到完成或需要回答。需要核准時任務停在 `input-required`，狀態訊息寫出要做什麼，對方用同一個 taskId 回「允許」才繼續，其他回覆或十分鐘沒回覆一律拒絕。呼叫端可能也是代理，所以桌面工具、點「送出」、在表單按 Enter 這些要人做的事在這裡一律不給。只聽本機位址；要從別台連，放在 xConsole 或 nginx 的 TLS 後面。最多同時跑 4 個任務。不支援串流與推播（`message/stream` 回 -32004）。
- **Windows 指令保護模式**（`[sandbox] mode = "require"`，給學校與企業）：`bash`、`python_run` 等指令改用低完整性等級（Low IL）的受限權杖執行，權限只留 SeChangeNotify、Administrators 改為只拒絕，再放進工作物件，啟動器結束時整棵程序樹一起結束。工作目錄標成 Low，指令只寫得進這裡（TEMP 指到 `%LOCALAPPDATA%\Temp\Low\xharness`），寫不到使用者的文件、桌面與設定。不需要系統管理員權限、不用裝驅動。Windows 無法用這個方式切斷單一程序的網路，所以在 Windows 上設 `allow_network = false` 會直接出錯，不會假裝有效。實測（Windows 11 筆電）：`whoami /groups` 顯示 Low Mandatory Level；寫入工作目錄成功、寫入家目錄被擋；拿掉降級那一步時兩項測試都會失敗。系統管理員身分（例如 SSH）執行時，受限權杖的擁有者與預設存取清單改成使用者本人，否則程序連自己的權杖都讀不到。
- **不相容：桌面個人版預設不包沙箱**。`xharness desktop`（安裝檔裝的個人版）是在使用者自己的電腦上替他做事，例如把下載資料夾的檔案搬到別處，設定檔沒寫 `[sandbox] mode` 時改成 `off`；寫了就照設定。伺服器節點（`xharness web`）的預設不變，仍是 `auto`。
- **內建角色 `data-analyst`**（取自 OpenManus 的資料分析代理）：先看欄位與樣本再算，數字一律來自 `python_run`，交代空白與異常值怎麼處理，用 `chart` 出圖，寫進 Excel 時附公式並另存，不覆蓋原檔。各目錄裡同名的角色會取代它。
- **`POST /api/tools/web_search`**：讓別的平台直接用節點的瀏覽器搜尋，不必跑代理與模型。送 `{"query","max_results"}`，回 `{"query","engine","results":[{title,url,snippet}],"problems","seconds"}`。驗證與其他API相同（帳號權杖或節點權杖，只走Authorization標頭），要帶 `X-XHarness-Client`；帳號被 `deny_tools` 拿掉 `web_search` 時回403；節點沒設 `[tools] browser` 時回404；查詢最多300字，同時最多2個搜尋。第一個使用者是xStudio模型測試台的「網路搜尋」：模型由xStudio照常經閘道呼叫，xHarness只負責搜尋。

**English**

Brings in what OpenManus (MIT) has and xHarness lacked, rewritten on xHarness's own design so it stays dependency-free, approved and audited. The OpenManus-style evaluation runs (GAIA-like and Office tasks) follow once a Windows test machine with Office is available.

- **Interactive browsing**: `browser_view` opens a tab that stays open and reads the page as an accessibility tree in which every link, field and button has a ref (`[e12]`); `browser_click`, `browser_type`, `browser_press`, `browser_scroll` and `browser_tabs` act on those refs and return the page after each step. Uses camofox's own snapshot and action endpoints, no injected scripts. Each conversation is its own camofox user (cookies and tabs are not shared), at most 4 tabs, closed after 30 idle minutes; long dropdowns keep their first 3 options and the selected one.
- **Sending always goes to the person**: a click on an element labelled send, pay, buy, sign in, sign up, delete, download, confirm and the like, or on a ref missing from the last snapshot (we cannot tell what it is), and Enter or typing with submit, need the person's yes even under approval mode "auto" (new `ToolContext.confirm`). A child agent is refused outright: its approvals go to the parent's policy, which may say yes unasked.
- **No typing into secret fields**: a field labelled password, card number, PIN, verification code, ID number and the like is refused, and the person is asked to type it, even if they would allow it. English words match whole ("Shipping" is not a PIN).
- Page content is always marked as data from the site, not instructions from the person.
- Measured (.27 camofox): DuckDuckGo open in 1.7 s, query typed and submitted at 2.7 s (one question, before Enter), first result clicked through to a Hugging Face page at 6.7 s.
- **`python_run`**: runs a Python snippet in the working directory and returns what it printed; offered by default. For sums, percentages, dates and reading CSV or Excel, so the model does not work numbers out in its head (the system prompt now says so). Environment variables named like keys, tokens and passwords are not passed down; memory is capped on Linux and macOS (`[tools] python_memory_mb`, default 2048); timeout and output cap as bash; runs in the sandbox when one is configured. The packaged app has no Python of its own and uses `[tools] python` or python3 on the PATH.
- **Search fallback**: when DuckDuckGo is blocked, fails or finds nothing, Google's and then Bing's results pages are opened (same real browser, no search API); the first line says which engine answered and why the ones before did not. Bing's redirects are decoded to the real address; Google's are encrypted and kept (they lead to the site when opened), with the site name beside them. Measured (.27, "台灣 RTX 5090 售價"): DuckDuckGo 1.2 s, Google 4.6 s, Bing 11.4 s and least relevant, hence last.
- **`xharness mcp-serve`**: a stdio MCP server offering the browser, `python_run`, the desktop tools and `webfetch` to Claude Code and other clients (`[mcp_serve] tools` to change). Ordinary calls are gated by the client's own approval; sending and the desktop tools are put to the person again through MCP elicitation, and refused when the client has not declared it. Anything a tool prints goes to stderr, so the protocol stays intact; each call is logged to stderr as one line (tool, outcome, seconds) without its arguments or output.
- **Azure OpenAI preset** (`preset = "azure-openai"`): the v1 API, the plain OpenAI client, no api-version; `model` is the deployment name. A `base_url` still holding the placeholder is refused.
- System prompt: a task of more than three steps gets a written plan with `todo_write` first (from OpenManus's planning flow).
- **`chart`**: draws numbers already computed as a bar, horizontal-bar (rankings) or line chart, saved as .svg (standard library only) or .png (via rsvg-convert or cairosvg), and returns the data as a table too. Company palette and the reports' charting rules: one y-axis, thin marks with 4 px rounded data ends, a 2 px gap between bars, text in ink rather than series colours, a legend for two or more series plus selective direct labels, at most 5 series (fold the rest into 其他), all text 15 px or larger, and line end labels pushed apart. Categorical order CIS red, cyan, amber, purple, green, checked under colour-blindness simulation; no pie and no second y-axis.
- **`xharness a2a-serve` (A2A 0.3)**: other agent platforms can hand xHarness work over Agent2Agent. `/.well-known/agent-card.json` is the public agent card; `message/send`, `tasks/get` and `tasks/cancel` are JSON-RPC behind a Bearer token (`$XHARNESS_HOME/a2a-token`, 0600, created on first start). The same contextId continues the same conversation; `configuration.blocking` waits, by default, until the task finishes or needs an answer. An approval stops the task at `input-required` with the action in its status message; the caller answers 允許 / allow on the same taskId to go on, and any other answer, or none within ten minutes, refuses. The caller may be an agent too, so the desktop tools, a click on "送出" and Enter in a form are never offered here. Binds loopback only; to reach it from another machine put it behind xConsole's or nginx's TLS. At most 4 tasks run at once. No streaming or push (`message/stream` answers -32004).
- **Windows command protection** (`[sandbox] mode = "require"`, for schools and companies): `bash`, `python_run` and the like run with a restricted token at Low integrity -- every privilege but SeChangeNotify removed, Administrators deny-only -- inside a job object that ends the whole tree with the launcher. The working directory is labelled Low, so commands can write there (TEMP points at `%LOCALAPPDATA%\Temp\Low\xharness`) and not to the person's documents, desktop or settings. No administrator rights, no driver. Windows cannot cut one process's network this way, so `allow_network = false` is refused on Windows instead of pretending. Measured (Windows 11 laptop): `whoami /groups` shows Low Mandatory Level; writing in the working directory works, writing in the home folder is refused; both tests fail when the lowering step is removed. Run as an administrator (an SSH session, say), the restricted token's owner and default DACL become the person, or the process could not open its own token.
- **Incompatible: the desktop app runs unconfined by default.** `xharness desktop` (the installed personal app) works on the person's own computer -- moving a file out of Downloads, say -- so without `[sandbox] mode` in the config it uses `off`; a mode in the config still wins. Server nodes (`xharness web`) keep `auto`.
- **Built-in role `data-analyst`** (from OpenManus's data-analysis agent): looks at the columns and sample rows first, takes every number from `python_run`, says how blanks and odd values were handled, draws with `chart`, and writes formulas into a new Excel file rather than overwriting. A role of the same name in any directory replaces it.
- **`POST /api/tools/web_search`**: lets another platform search through the node's browser without running an agent or a model. Send `{"query","max_results"}`, get `{"query","engine","results":[{title,url,snippet}],"problems","seconds"}`. Same authentication as the rest of the API (account or node token, Authorization header only) plus `X-XHarness-Client`; 403 when the account's `deny_tools` removes `web_search`, 404 when the node has no `[tools] browser`; queries up to 300 characters, at most 2 searches at a time. First user: the "web search" switch in xStudio's model playground, where xStudio still calls the model through its gateway and xHarness only searches.

## 1.19.0 — 2026-11-09

常駐代理：節點上常駐一個代理，自己聽 GitHub 存放庫與 Telegram 群組的事件，接下的工作交給各自隔離的工作代理去做，結果回到原本的話題或 PR；人只在要決定、要驗收時被叫。設計照 DeepSeek〈Super-agent 設計探索〉與其公開原型 dsh-superagent（MIT）的領域模型與規則，以 Python 標準函式庫重寫，並保留 xHarness 的審批、沙箱與稽核。`[superagent] enabled = true` 開啟，預設關閉。

- **雙層架構**：常駐的主會話只負責分派、回覆與跨工作協調，沒有 shell，也不讀程式碼；每張工單一個工作代理，在自己的 git worktree 實作。主會話忙的時候，進來的事件累積到下一輪一次處理。
- **事件與兩層准入**：每則訊息是一筆觸發，同一個 PR、Issue 或回覆串是一條線程。先用程式規則篩選（名單、有沒有點名代理、每個接收範圍的准入表、可信機器人名單），才交給模型判斷。名單上的人點名就是明確要求；沒點名的訊息要符合團隊寫的主動規則，而且每條規則都要逐一表態。接單模式分 off、observe（預設，只記錄「本來會接」）、auto。
- **授權寫死在工單上**：接單時記下強度、範圍、依據的規則與政策版本，訊息內容改不了。改了名單或規則，進行中的工單會收到通知；已結束的工單要重新驗過授權才能接續。
- **訂閱直通**：工單訂閱它的線程，之後同一線程的訊息、CI 結果、審查留言直接送給工作代理，不再經過主會話；人在已結束工單的線程留言，會在原授權下接續。工作代理可以把超出範圍的訊息交回、把無關的線程退訂、追蹤相關的 Issue 或 PR。
- **GitHub 來源**：用輪詢接收，不需要對外網址。來源包括代理帳號的通知、訂閱線程的新留言、行內審查與審查結果、PR 合併或關閉、head commit 的 CI 變化，以及可選的全收範圍（新 Issue、新 PR、所有留言、預設分支 CI）。留言帶標記，重送不會重複貼。
- **PR 由系統代開**：工作代理 commit 後呼叫 `ticket_pull_request`，系統先跑團隊的檢查指令（沙箱內），通過才推分支、開 PR，並讓工單訂閱這個 PR。權杖只出現在 git 子行程的環境變數，工作代理拿不到。
- **Telegram 群組來源**：沿用節點已掛的機器人，回覆照話題與回覆串；群組回覆硬性上限 100 字。名單用數字 id，不用顯示名稱。
- **對外寫入預設每筆核准**：留言、回覆、開 PR 都會在「常駐代理：對外寫入待核准」對話等人按，同時推到 Telegram。auto 模式只放寬接單，寫入要另外設定才放寬。
- **可靠性**：決定之後的動作先存成待辦再做，失敗以 2 秒起倍增、最長 1 分鐘重試。重啟後進行中的派工會附復原說明重開，提醒先查目錄、git 與討論串，不要重複對外動作。
- **看門狗**：在代理之外定時檢查來源、待辦、死掉、卡住或繞圈的工作代理。能自癒的自癒，其餘每小時最多通知一次；可選另開一段沒有工具的對話，判斷工單有沒有實質進展。
- **網頁「常駐代理」頁**：上方是設定順序軸（接上來源、設名單、寫規則、先觀察、開自動，狀態由實際資料算出），分頁依序是待處理、工單、事件（每則訊息去了哪裡）、設定。服務使用報告加入常駐代理的事件數、判斷、工單結果與對外寫入數。

操作這台電腦也支援 Windows（1.18.0 只有 macOS），同樣是 `[tools] desktop_control = true`，同樣每次都問人。

- **讀畫面用 UI Automation**：按鈕、欄位、選單、文字各有編號、類型、名稱、內容與位置；只走視窗內看得到的部分，每一層最多 200 個子項目，檔案很多的資料夾也不會讀很久。Windows 11 實機（2880x1800）讀記事本 0.22 秒、33 個元素。
- **輸入用 SendInput**：文字和 macOS 一樣用剪貼簿貼上，貼完還原剪貼簿原本的內容；貼上的資料標成不進剪貼簿歷程（Win+V）、不雲端同步。逐字送會被輸入法與程式自己的建議干擾：實測記事本在全形冒號後把換行的 Enter 吃掉，Enter 與 Unicode 字元混著送時順序也會亂。按鍵用名稱，Windows 上 `cmd` 等於 ctrl，另有 `win` 鍵。程式宣告 DPI 感知，縮放 125%、150% 的螢幕上讀到的位置、點擊位置與截圖一致。截圖自己用 GDI 截、編成 PNG，不需要額外套件。
- **Windows 另外拒絕**：shift+delete（跳過資源回收筒直接刪除）；前景程式以系統管理員身分執行時不送任何輸入（Windows 會默默丟掉，改請本人操作）；螢幕鎖定或 xHarness 不是在登入者桌面啟動（服務、SSH）時，直接講明原因。
- **核准卡寫出視窗標題**：例如「in Notepad「xh-test.txt - 記事本」」。Windows 11 的記事本一個視窗放好幾份文件，所以換了分頁、畫面編號就失效，核准後叫回前景的也必須是同一份文件，否則什麼都不送。這兩點 macOS 也一起套用。
- **打完字明講結果**：打字之後回報「欄位現在就是這段文字，別再打」或「欄位內容不是這段文字，先看再試」，模型不用自己從畫面清單判斷字有沒有打進去。
- **叫回前景不動鍵盤狀態**：已在前景就不切換；需要切換時用位移 0 的滑鼠移動取得切換權。原本用的 Alt 鍵在記事本會把焦點移到選單列，接著的全選與貼上全打到選單上。
- **實測（Windows 11 筆電，注音，任務：把記事本測試檔改成三行並存檔）**：筆電本機 xGemable-12B（Q6_K，生成每秒 9 個 token）3 次全成功，39～59 秒、3～4 步；.70 的 granite-4.2-30b 2 次全成功，45～52 秒、3 步。修正上面兩個輸入問題之前，granite 3 次都失敗。筆電本機跑 granite-4.2-30b（Q4_K_M）載得進去，但讀提示每秒只有 39 個 token，一步要將近 1 分鐘，不實用。
- **Windows 安裝檔**：`python packaging/desktop/build.py` 在 Windows 上產出 `xHarness-<版本>-setup.exe`（Inno Setup 6，約 15 MB）。預設裝給目前的使用者、不需要系統管理員權限（也可選所有使用者），開始功能表捷徑、可選桌面捷徑，「設定 > 應用程式」可解除安裝；精靈為繁體中文；解除安裝保留 `%USERPROFILE%\.xharness` 的設定、對話與記憶。exe 帶圖示與版本資訊（程式自己畫圖示，不需影像工具）。實機安裝 8 秒，打包版帶起畫面後端首次 2.1 秒、之後 0.34 秒。
- 打包版（`xHarness.exe`／`.app`）改由自己的執行檔帶起畫面後端；原本 macOS 打包版也找不到另一個 Python 可以跑後端。後端與主程式之間只傳 ASCII 的 JSON，因為 Windows 管線的編碼隨地區設定改變，曾讀到空白結果。

Resident agent: an agent that stays up on the node, listens to a GitHub repository and Telegram groups, hands the work it accepts to workers in isolated directories, and answers where it was asked; people are called only for decisions and reviews. The design follows DeepSeek's "Exploring Super-agent Design" and its open prototype dsh-superagent (MIT): the same domain model and rules, rewritten with the Python standard library, keeping xHarness's approvals, sandbox and audit trail. Off by default; `[superagent] enabled = true` turns it on.

- **Two layers**: a resident main Session routes, replies and coordinates; it has no shell and reads no code. Each ticket has a worker in its own git worktree. Events that arrive while the main Session is busy go into its next turn together.
- **Events and a two-stage gate**: each message is a Trigger; one pull request, issue or reply chain is a Thread. Code decides first (the allowed list, whether the agent was addressed, each receiving scope's admission table, trusted bots); only then a model. An allowed sender who addresses the agent makes an explicit request; anything else needs a team rule, and every enabled rule is judged. Accept modes: off, observe (default: records what it would accept) and auto.
- **A frozen Mandate**: an accept records its strength, scope, matched rules and Policy version on the ticket; message text cannot change it. A Policy change is delivered to open tickets, and an ended ticket is revalidated before it resumes.
- **Subscriptions**: a ticket subscribes to its Threads; later messages, CI results and reviews there go straight to its worker without the main Session, and a person's message resumes an ended ticket under its Mandate. A worker can hand back what is beyond its ticket, drop an unrelated Thread and follow a related one.
- **GitHub Source** by polling (no public address): the agent account's notifications, new comments, inline reviews and reviews on subscribed Threads, merges and closes, CI changes on the head commit, and optional receive-all scopes. Comments carry a marker so a retry never posts twice.
- **The system opens pull requests**: a worker commits and calls `ticket_pull_request`; the host runs the team's check (sandboxed), then pushes and opens the pull request and subscribes the ticket to it. The token reaches only the git child process's environment; workers never hold it.
- **Telegram group Source** on the node's existing bot, answering in the right topic and reply chain, at most 100 words per chat reply; the allowed list uses numeric ids.
- **Every write is approved by default**, in a conversation of its own and on Telegram; auto mode widens accepting, not writing.
- **Reliability**: work after a decision is stored first and retried (2 s doubling to a minute); after a restart, running assignments start again with a recovery note.
- **Watchdog**: a control loop outside the agents checks Sources, stored work and dead, stalled or looping workers, heals what it can and tells a person at most once an hour; optionally a tool-less conversation judges whether a stalled ticket still progresses.
- **"常駐代理" page**: a setup track computed from real data, then inbox, tickets, events (where each message went) and settings. The usage report gains the resident agent's numbers.

Using this computer now works on Windows too (1.18.0 was macOS only): the same `[tools] desktop_control = true`, the same approval for every step.

- **The screen through UI Automation**: buttons, fields, menus and text with number, control type, name, value and position; only what is on screen inside the window is walked, at most 200 children per element. On a Windows 11 machine (2880x1800) Notepad reads in 0.22 s, 33 elements.
- **Input through SendInput**: text is pasted, as on macOS, and the clipboard is put back afterwards; the pasted data is marked to stay out of the clipboard history (Win+V) and the cloud clipboard. Characters sent one by one meet the input method and the app's own suggestions: Notepad swallowed the Enter of a line break after a full-width colon, and Enter mixed with Unicode characters arrived out of order. Keys by name; on Windows `cmd` means ctrl, and `win` is the Windows key. The process is DPI aware, so positions, clicks and screenshots agree on a 125% or 150% screen. Screenshots are taken with GDI and written as PNG, with no extra package.
- **Also refused on Windows**: shift+delete (deletes past the Recycle Bin); any input to an app running as administrator (Windows drops it silently, so the person is asked instead); a locked screen, or xHarness started outside the person's sign-in (a service, SSH), is said plainly.
- **Approval cards name the window**, e.g. "in Notepad「xh-test.txt - 記事本」". Windows 11 Notepad holds several documents in one window, so element numbers expire when another tab comes forward, and the window brought back after approval must be the same document or nothing is sent. Both apply on macOS too.
- **Typing reports its result**: "the field now holds exactly that text; do not type it again" or "the field reads ..., which is not that text", so the model need not work it out from the element list.
- **Bringing the app back leaves the keyboard alone**: nothing is switched when the app is already in front; otherwise a zero mouse move earns the right to switch. The ALT tap used before moved Notepad's focus to its menu bar, where the next select-all and paste went.
- **Measured (Windows 11 laptop, Zhuyin; task: make a Notepad scratch file three lines and save it)**: xGemable-12B on the laptop itself (Q6_K, 9 tokens/s) 3 of 3, 39-59 s, 3-4 steps; granite-4.2-30b on .70 2 of 2, 45-52 s, 3 steps. Before the two input fixes above granite failed all 3 runs. granite-4.2-30b (Q4_K_M) loads on the laptop but reads prompts at 39 tokens/s, close to a minute a step: not practical.
- **Windows installer**: on Windows `python packaging/desktop/build.py` also produces `xHarness-<version>-setup.exe` (Inno Setup 6, about 15 MB). It installs for the current user without administrator rights by default (all users is an option), adds a Start menu shortcut and an optional desktop shortcut, uninstalls from Settings > Apps, runs its wizard in Traditional Chinese, and keeps `%USERPROFILE%\.xharness` (settings, conversations, memory) on uninstall. The exe carries an icon and version details; the icon is drawn by the build script, so no image tools are needed. On the laptop: installed in 8 s; the packaged app starts the screen backend in 2.1 s the first time, 0.34 s after.
- The packaged app (`xHarness.exe` / `.app`) starts the screen backend through its own executable; the macOS package had no separate Python to run it with either. Backend and host exchange ASCII-only JSON: a Windows pipe's encoding follows the system locale, and a read once came back empty.

## 1.18.0 — 2026-10-29

操作這台電腦：模型可以看畫面、用滑鼠和鍵盤（macOS）。`[tools] desktop_control = true` 開啟，預設關閉。

- **`desktop_look`**：列出前景程式（或指定程式）的視窗與畫面上的按鈕、欄位、選單、文字，每個帶編號、名稱、內容與位置。資料從「輔助使用」介面讀，不靠看圖，純文字模型也能用；只走看得到的部分，長聊天紀錄的視窗也在一兩秒內讀完（原本用 osascript 走完整棵樹要 107 秒）。`screenshot: true` 會另外截圖交給 `[vision] provider` 描述，截圖用完即刪、不留在磁碟。
- **`desktop_act`**：點擊、雙擊、右鍵（用畫面編號或座標）、輸入文字、按鍵組合（如 `cmd+s`）、捲動、把程式叫到前面。做完自動再看一次畫面並回傳，模型看得到動作的結果。文字一律用剪貼簿貼上再還原原本的剪貼簿內容，因為逐鍵輸入會經過輸入法，注音模式下打 abc 會變成「ㄇ」。
- **每次都問人**：看畫面與每個動作都要人按核准，審批模式設成 auto 也一樣；核准卡寫出要點的是哪個元素（例如「click AXButton「傳送」 in LINE」）。沒有人在就不做。`desktop_approval = false` 可改回一般審批策略，機密防護檢查頁會對此亮警告。
- **核准後先把目標程式叫回前景**：在瀏覽器或桌面視窗按核准，那個視窗會跑到前景，按鍵就會打錯地方。現在核准後會先把動作的目標程式叫回前景並檢查，叫不回來就什麼都不送。
- **直接拒絕的動作**：在密碼欄位輸入（貼上與會打出字元的按鍵都擋，請本人輸入），以及清空垃圾桶的按鍵組合。畫面編號在換了前景程式或超過 5 分鐘後失效，要重新看；核准後送出前會再讀一次畫面，元素移動或換掉就不送。
- **一次一個操作者**：只有對話的主代理拿得到這兩個工具，子代理與討論參與者沒有（子代理的審批會轉給上層策略，自動模式下可能不問人就放行）；整台電腦一把鎖，同時只會有一個動作。其他代理照樣可以平行處理檔案、指令與網頁。
- 讀畫面與送出輸入在獨立的子行程執行，macOS 介面 API 出錯或某個程式卡住都不會拖垮 xHarness，逾時 30 秒。
- 需要在「系統設定 > 隱私權與安全性 > 輔助使用」開啟執行 xharness 的程式，截圖另需「螢幕錄製」；沒開時工具會說明要去哪裡開。Windows 與 Linux 尚未支援。
- 服務使用報告的功能清單與機密防護檢查頁各加一項。

Use this computer: the model can see the screen and use the mouse and keyboard (macOS). Off by default; `[tools] desktop_control = true` turns it on.

- **`desktop_look`** lists the window and the buttons, fields, menus and text of the app in front (or a named app) as numbered elements with label, value and position, read through the Accessibility API rather than from pixels, so a text-only model can use it. Only what is visible is walked: a window with a long chat history reads in a second or two (walking the whole tree through osascript took 107 seconds). `screenshot: true` adds a screenshot described by `[vision] provider`; the picture is deleted right after.
- **`desktop_act`**: click, double-click, right-click (an element number or a point), type, key combinations (`cmd+s`), scroll, bring an app to the front; then it looks again and returns the new screen. Text is pasted through the clipboard, which is put back afterwards: typed keys go through the input method, and with Zhuyin "abc" arrives as "ㄇ".
- **Asks every time**: every look and every action needs the person's approval, approval mode "auto" included; the card names the element. Nobody there means no. `desktop_approval = false` puts the tools under the normal policy; the security check page warns about it.
- **The target app comes back first**: approving in a browser or the desktop window brings that window to the front, where the keys would land. After approval the app the action is for is brought back and checked; if it will not come, nothing is sent.
- **Refused outright**: typing into a password field (pastes and character keys alike), and the key combinations that empty the Trash. Element numbers expire when another app comes to the front or after 5 minutes, and after the approval the screen is read again: an element that moved or changed is not clicked.
- **One operator at a time**: only a conversation's main agent gets the tools (a child's approvals go to its parent's policy, which may approve silently in auto mode); one lock for the screen. Other agents keep working on files, commands and the web in parallel.
- Screen reading and input run in a separate process with a 30-second timeout, so a failing Accessibility call or a hung app cannot take xHarness down.
- Needs Accessibility for the app that runs xharness, and Screen Recording for screenshots; the tools say where to turn them on. Windows and Linux are not supported yet.
- The usage report's feature list and the security check page each gain an item.

多代理協作：代理分工之後，成果能安全地合回來，也知道誰在做什麼、什麼已經被驗證過。參考 microsoft/Agensh 的做法，但寫成 xHarness 的插件、不需要另外架服務。

- **獨立工作區＋整合閘門**：`subagent`、`subagent_batch`、`workflow` 加 `isolate: true`，每個代理在自己的 git worktree 改程式。工作區從工作目錄「現在的樣子」建立（含未 commit 與未追蹤的檔案，用暫存索引做快照，不動使用者的索引）。代理做完，系統在它的工作區跑 `check` 指令（照 bash 的審批與沙箱），通過、`git apply --check` 確認沒有衝突、使用者同意後，才把改動套回工作目錄（不 commit，留給人在 `git status` 檢視）。沒過、衝突或不同意的改動保留成分支 `xharness/<名稱>-<代號>`，回報裡附查看指令。`subagent_batch` 全部套回後，再用同一個檢查跑一次整體。整體檢查沒過、改動沒套回（不同意、出錯）都算這個代理失敗，工作流程不會接著往下跑；代理中途出錯時，做到一半的改動只保留成分支、不套回。子代理名稱不可用 `main`，同名會自動加編號。
- **共享任務板**（`[board] enabled = true`）：`board_add` 貼任務（同名未完成的不重複貼）、`board_claim` 認領（預設 30 分鐘，`board_heartbeat` 續約，逾時自動釋放；跨行程也只會有一個代理領到）、`board_release` 結束（完成／失敗／還回去；失敗可由其他代理重試，最多 3 次，之後留給人處理）、`board_list` 看全貌（一次 60 筆，`offset` 翻下一批）。認領時會附上任務說明；認領逾時後不能再結束該任務，要重新認領。
- **發現與驗證紀錄**：`board_note` 記錄發現、成功、失敗，附證據與適用版本（`git describe`）。帶 `verify` 指令的紀錄由系統實際執行、記下結束碼，標成「系統驗證」；沒帶的標成「代理自述」。Agensh 的看板只檢查文字、不執行指令；這裡分得出兩者。`board_notes` 依任務、種類、關鍵字查。
- 任務板存在專案頂層的 `.xharness/board.db`（0600，自動加進 `.xharness/.gitignore`），在 worktree 裡的子代理與上層共用同一塊；目前只限同一台機器。
- 網頁「代理」分頁顯示任務板與最近的驗證紀錄；服務使用報告與 Word 月報統計獨立工作區的結果（套回、檢查沒過、衝突、不同意）；機密防護檢查頁加一項。

Multi-agent collaboration: work split across agents comes back together safely, and agents can see who is doing what and what has actually been verified. Modelled on microsoft/Agensh, written as xHarness plugins with no extra services.

- **Separate workspaces and an integration gate**: `isolate: true` on `subagent`, `subagent_batch` and `workflow` gives each agent a git worktree of its own, made from the working directory as it is now (uncommitted and untracked files included, snapshotted through a scratch index so the person's index is untouched). When the agent finishes, the system runs `check` in its worktree (approved and sandboxed like bash); the change is applied to the working directory, uncommitted, only if the check passes, `git apply --check` shows no conflict and the person approves. Otherwise it is kept as branch `xharness/<name>-<id>`. After a `subagent_batch` the same check runs once more on everything together. A failed combined check, or a change that was not applied (declined, error), counts as a failure, so a workflow does not go on without it; a child that crashes has its partial work kept as a branch, never applied. Children cannot be named `main`, and a repeated name gets a number.
- **Shared task board** (`[board] enabled = true`): `board_add`, `board_claim` (30 minutes by default, renewed with `board_heartbeat`, released when it runs out; one winner across processes too), `board_release` (done / failed, retried by another agent up to 3 attempts / open), `board_list` (60 at a time, `offset` for the next). A claim returns the task's detail; a claim that ran out cannot be released, only claimed again.
- **Findings and verification**: `board_note` records findings, successes and failures with evidence and the version they apply to. A note with `verify` gets the command run by the system and its exit code recorded ("verified by the system"); without it the note is "the agent's own report". Agensh's board checks text only and never runs the command. `board_notes` searches by task, kind and text.
- The board lives in `.xharness/board.db` (0600) at the top of the project, shared by children in worktrees; one machine for now.
- The Web UI's agents tab shows the board and recent verifications; the usage report and the Word report count workspace outcomes; the security check page gains an item.

通知頻道：管理者在網頁上設定 Telegram、LINE、Microsoft Teams，任務完成、失敗或等人核准時發訊息。

- **「管理 > 通知頻道」**：新增、編輯、停用、刪除、測試發送。每種頻道附取得金鑰的步驟；存檔時先向該服務驗證（Telegram `getMe`、LINE `bot/info`），卡片上看得到機器人或官方帳號名稱、最近一次送出成功與否（台北時間）。
- **金鑰加密保存**：機器人權杖、LINE 權杖、Teams 網址以 AES-256-GCM 加密存在 `channels.json`（`enc:v1:` 前綴，0600），金鑰另存 `channels.key`（0600），也可掛 `/run/secrets/xharness_channels_key`。任何 API 都不回傳已存的金鑰。需要 `cryptography`，缺少時頁面直接說明修法、不開放新增。新增選用相依 `xharness[secure]`。
- **Telegram 改由網頁管理**：網頁存的機器人優先於設定檔的 `[channels.telegram]`，改完立即重掛、不必重新啟動。沒授權的人傳訊息給機器人，機器人照樣不回，但管理頁會列出他（只記名稱與 chat id，不記內容），按「授權」即可。設定檔裡現有的機器人可一鍵「搬到網頁管理」。
- **網頁任務的核准送到 Telegram**：需要核准時，授權的 chat 收到「允許／拒絕」按鈕，按了就生效。
- **LINE、Teams 只通知**，預設不附回覆內容（只送標題、節點、耗時與網頁連結）；要附內容須逐一勾選。Teams 只接受 Microsoft 的 webhook 主機（logic.azure.com、powerplatform.com、webhook.office.com），表單無法用來打內網位址。
- **事件與門檻**：每個頻道選任務完成、任務失敗、需要核准、其他系統推送（`/api/notify`）；「任務完成」可設最短秒數（預設 30 秒）。從 Telegram 下的任務不會再收到一份重複通知。
- **遮罩補洞**：錯誤訊息與記錄裡的 Telegram 權杖（`/bot123:AA…`）與 Teams 網址的 `sig=` 原本不會被遮，現在會。
- 機密防護檢查頁加四項（頻道金鑰是否加密、兩個檔案的權限、哪些頻道會把內容送出本機）；服務使用報告的對外串接改列「通知頻道」；新增、修改、刪除、測試、授權都寫進存取稽核。

Notification channels: an admin sets up Telegram, LINE and Microsoft Teams on the web page, and a message goes out when a task finishes, fails or waits for an approval.

- **Admin > Notification channels**: add, edit, disable, delete, send a test. Each kind comes with the steps for getting its key; saving checks the key with the service first (Telegram `getMe`, LINE `bot/info`), and the card shows the bot or official account and whether the last message got through (Taipei time).
- **Keys stored encrypted**: bot token, LINE token and Teams URL are AES-256-GCM encrypted in `channels.json` (`enc:v1:` prefix, 0600), with the key in `channels.key` (0600) or mounted at `/run/secrets/xharness_channels_key`. No API returns a stored key. Needs `cryptography`; without it the page says how to fix it and adding is disabled. New optional extra `xharness[secure]`.
- **Telegram managed on the page**: a bot saved there wins over `[channels.telegram]` and is remounted at once, no restart. Someone not yet authorised who messages the bot still gets no reply, but the page lists them (name and chat id, never the text) with an Authorise button. A bot already in the config file moves to the page with one click.
- **Approvals for web tasks go to Telegram** as Allow and Deny buttons in the authorised chats.
- **LINE and Teams only notify**, and by default carry no answer text (title, node, duration and a link); carrying it is a per-channel tick. Teams only accepts Microsoft webhook hosts (logic.azure.com, powerplatform.com, webhook.office.com), so the form cannot be pointed at an internal address.
- **Events and threshold**: each channel picks task finished, task failed, approval needed and pushes from other systems (`/api/notify`); "task finished" has a minimum duration (30 s by default). Tasks given from Telegram are not notified a second time.
- **Masking gap closed**: a Telegram token in a URL (`/bot123:AA…`) and a Teams `sig=` were not masked in errors and logs; now they are.
- The security check page gains four items (channel keys encrypted, both files' permissions, which channels send content off the machine); the usage report lists "notification channels" under outbound connections; saving, editing, deleting, testing and authorising are written to the access audit.

## 1.17.1 — 2026-10-24

討論的四個問題，由 staffKM 用 .70 xVITA 跑知識庫討論時回報。

- **參與者的說明不再算證據**：每位參與者的 brief 和角色說明原本會進入可引用的資料，裡面寫到的數字或文件名稱因此不會被標成沒查證。現在只有提出討論的人給的題目與背景、以及工具查到的內容才算。
- **共識由程式核對**：結論的「共識」各點，若其中的數字或出處只出現在一位參與者的發言裡，會加註「只出現在某某的發言，沒有其他人提到或同意」。原本只靠提示詞要求「兩位以上同意」，地端模型擋不住。
- **審查形式**：作者稿沒有再變動（或只回「無需修訂」）就提早收場，不再白跑剩下的輪數；輸出另附「定稿」，取作者最後一篇真正的稿子，跳過「無需修訂」與篇幅不到最長一篇六成的致謝回覆；審查者的規則加上「查不到作者用的資料是正常的，不算問題」，沒問題只回【通過】。
- **結論保留額度**：參與者用到整場 token 上限的九成就停（保留一成、最多 20,000 給主持人），預算用完也一定有結論。
- 發言會清掉模型漏出的控制記號（`<|channel>model`、`<|im_end|>`）與「（資料來源：無）」「（出處：作者）」這類不是出處的出處。

Four discussion problems, reported by staffKM from knowledge-base discussions on .70 xVITA.

- **A participant's brief is not evidence**: briefs and role instructions used to count as citable material, so a figure or document named there was never flagged as unchecked. Only the person's topic and background, and what tools returned, count now.
- **Consensus checked by code**: a consensus item whose figure or source appears in only one participant's turns is marked as such. Asking for "two or more agree" in the prompt did not hold with local models.
- **Review**: the room ends early once the author's draft stops changing (or the author only says nothing needs changing); the output adds a "final draft", the author's last real draft, skipping "no changes" replies and thank-you notes under six tenths of the longest draft; reviewers are told that not finding the author's data is normal, and to reply only 【通過】 when nothing needs changing.
- **A reserve for the summary**: participants stop at nine tenths of the room's allowance (a tenth, at most 20,000, is kept for the moderator), so a room that runs out still concludes.
- Turns are cleaned of leaked chat-template tokens and of "sources" that name nothing, such as （資料來源：無）.

## 1.17.0 — 2026-10-22

對照 DeepSeek Harness 補齊剩下的工具，並讓辯論角色能自己上網查證。

- **代理之間的訊息**：`list_agents`（看誰在做什麼）、`send_message`（傳話給另一個代理，下一步開始時讀到）、`report`（被啟動的代理把中途發現回報給啟動它的代理）、`interrupt_agent`（停掉自己啟動的代理；主代理可停全部，走審批）。訊息標示來源是代理而不是使用者，單則 4,000 字元、每個代理最多排 20 則，寫進 session（`agent-message`）；討論參與者不會拿到這些工具。
- **背景子代理**：`subagent` 加 `background: true`，父代理不用等，子代理的回報與最後答案以訊息送回。背景子代理一律唯讀（沒有人守在審批畫面前）、同時最多 4 個。
- **ralph**：同一個目標分輪做，每輪全新子代理，只看到目標與上一輪交接，進度記在工作目錄。輪數預設 5、最多 10（`[subagent] ralph_rounds`）；結果為 `complete`／`blocked`／`budget-limited`。
- **`session_search`／`session_read`**：模型自己查這個人過去的對話；只讀自己的 session，不含目前這段，回傳標示為舊內容、不是指令。
- **PowerShell**：`powershell` 工具與 `terminal` 的 `shell: "powershell"`（變數、目錄、載入的模組跨指令保留）；主機上找得到 `pwsh` 才會出現。持續 shell 的指令走私有暫存目錄的檔案而非標準輸入，指令讀輸入只會拿到空串流。與 bash 同一套審批與沙箱。
- **範例角色**：正方、反方、審查員加上 `web_search`、`browser_open`，節點有設瀏覽器時辯論會自己上網查官方公告；沒有就維持依推論論述。已安裝的站台請更新 `.xharness/agents/` 底下的檔案。
- **討論**：參與者把回合全用在查資料、一句話都沒說時（實測 .27：正方、反方各查了三份官方公告，用完 10 回合，整場 0 次發言、96,021 tokens），現在會再叫它一次，這次收走所有工具、依已查到的資料發言；範例角色的回合上限由 10 改為 16。
- 每場討論的 token 上限預設由 80,000 提高到 200,000：參與者開始上網查證後，實測 .27 第 1 輪就用掉 80,000（總計 150,000 完成兩輪前的一場）；要更省可在 `[discussion] max_tokens` 調回。
- `terminal` 只在主機找得到 `pwsh` 時才宣稱支援 PowerShell（實測 .70 沒裝，模型卻回答「有」）。
- 實測：本機 PowerShell 7.5.1 跑通變數、目錄、結束碼、中文、逾時重開；13 項新測試。

Closing the remaining gaps against DeepSeek Harness, and debate roles that can look things up on the web.

- **Messages between agents**: `list_agents`, `send_message` (read at the start of the receiver's next step), `report` (a started agent tells the agent that started it) and `interrupt_agent` (stop an agent you started; the main agent may stop any, with approval). Messages are labelled as coming from an agent, not the person; 4,000 characters each, 20 waiting per agent, logged to the session (`agent-message`); discussion participants do not get these tools.
- **Background subagents**: `subagent` with `background: true` returns at once and the child's reports and final answer come back as messages. Background children are read-only (nobody sits at an approval prompt for them) and capped at 4.
- **ralph**: one objective in rounds, each by a fresh child that sees only the objective and the last handoff, with the working directory holding the progress. 5 rounds by default, at most 10 (`[subagent] ralph_rounds`); result `complete`, `blocked` or `budget-limited`.
- **`session_search` / `session_read`**: the model looks things up in the person's earlier conversations; own sessions only, never the current one, results labelled as old text and not an instruction.
- **PowerShell**: a `powershell` tool and `terminal` with `shell: "powershell"` (variables, directory and modules persist); offered only where `pwsh` is found. The open shell takes commands from a file in a private temp directory rather than standard input. Same approval and sandbox as bash.
- **Example roles**: 正方, 反方 and 審查員 gain `web_search` and `browser_open`, so on a node with a browser configured a debate looks up official notices itself; without one they keep arguing from reasoning. Sites that installed the roles should update the files under `.xharness/agents/`.
- **Discussion**: a participant that spends every turn looking things up and never speaks (seen on .27: each side read three official notices, used all 10 turns, 0 utterances for 96,021 tokens) is now asked once more with every tool taken away to speak from what it found; the example roles' turn limit goes from 10 to 16.
- The per-discussion token limit defaults to 200,000 instead of 80,000: once participants look things up on the web, round 1 alone used 80,000 on .27. Lower it with `[discussion] max_tokens` to spend less.
- `terminal` mentions PowerShell only where `pwsh` is found (on .70, which has none, the model had answered "yes").
- Tested: PowerShell 7.5.1 locally for variables, directory, exit codes, Chinese text and restart after a timeout; 13 new tests.

## 1.16.2 — 2026-10-22

- 討論：辯論題目沒有資料可查時（例如「颱風天是否放假」），雙方原本都回「查不到、無法佐證」就停擺。現在提示詞把「事實」和「論點」分開：數字、日期、規定這類事實仍要查到並註明出處，查不到不准編；論點本身可以從原則、推論、利弊與具體情境說理，標明「依推論」，不需要來源。辯論與組對組裡，若某一輪只說查不到資料、沒有表達立場，主持人提醒一次請它直接論述（新的發言取代舊的）。範例角色「正方」「反方」同步改寫；已安裝的站台請自行更新 `.xharness/agents/` 底下的檔案。

- Discussion: a debate on a topic with nothing to look up (say, whether to close for a typhoon) used to stall with both sides answering "no data, cannot verify". The prompt now separates facts from arguments: figures, dates and rules still need a source and are never invented, while reasoning from principle, trade-offs and cases needs none and is labelled as reasoning. In debate and teams, a turn that only says nothing was found gets one moderator nudge to argue its side (the new turn replaces the old one). The example 正方/反方 roles are rewritten to match; sites that installed them should update the files under `.xharness/agents/`.

## 1.16.1 — 2026-10-22

- 路由：成本與位置都相同時，原本會挑強度較低的模型（沒有省任何東西、只是變差）；現在先選預設模型，再依設定檔順序。成本真的比較低時照樣選便宜的。

- Routing: with equal price and place the router used to pick the weaker model (saving nothing, only lowering quality); it now takes the default first, then config order. A model that really costs less still wins.

## 1.16.0 — 2026-10-22

自動路由：設定檔列了好幾個模型時，每個請求自己挑一個。預設關閉（`[routing] enabled = true`）。

- **三層決定，由嚴格到寬鬆**：(1) 硬規則由程式決定、不問模型——帳號分層沒開放的、來源國在 `deny_origins`（預設 `cn`）的、不支援工具或上下文放不下的排除；**外部模型永遠看不到個資、金鑰與內網位址**（身分證字號、手機、電子郵件、通過檢查碼的信用卡號、API 金鑰、內網 IP、操作者的關鍵字與規則運算式），預設也看不到任何來自本機的內容（讀過的檔案、工具結果、附件、圖片、hook 輸出；`external_sees = "all"` 才放行檔案），碰過本機內容的對話即使歷史被壓縮成摘要也一直算；送外部模型用精簡系統提示、不帶 `mcp__` 工具；全部被排除就出錯說明原因，不改送到被排除的模型。(2) 能力與成本：請求依字詞、長度、工具迴圈長度分簡單／中等／困難，挑成本最低而夠強的、同分自己的機器優先；中等這段可交給自家機器上的小模型（`decider`，只回一個字）判斷。(3) 備援：連不上的模型暫時跳過、換下一個，只在還沒輸出任何字之前才換；有備援待命時，連不上的模型不再等 8 秒重試。
- **手動指定仍受規則管**：`/model 名稱` 指定一個模型，個資與本機檔案的規則照樣有效；`/model auto` 回到自動；`/route` 看上一次的決定、誰被排除、誰連不上；`xharness route "請求"` 不呼叫模型直接試算。
- **看得見、查得到**：每個決定寫進 session（`route`、`route-fallback`，只記類別、不記比對到的內容）；網頁在每一步顯示「選用誰、為什麼」，個資或本機檔案擋下外部模型時明說；使用報告與 Word 月報統計各模型次數、因個資或本機檔案而不送外部的次數、備援次數、拒絕次數；機密防護檢查頁新增三項（外部模型看得到什麼、`where` 與位址不符、中國來源模型有沒有被擋）。
- Tailscale 位址（100.64.0.0/10）現在算自建（原本被當成外部，使用報告的「自建 vs 外購」會算錯）。
- 實測 .70（含一個模擬外部的模型與一個在 .27 的中國來源模型）：「你好」第一選擇連不上，改用備援並在畫面標明（連不上的模型有備援待命時只花 0.02 秒，沒有備援才照舊等 8 秒重試）；含身分證字號的請求只用私有模型、畫面說明原因；沒有個資的困難請求用模擬外部模型，它發出讀檔後檔案內容一回來就改走私有模型；對話碰過檔案後手動指定外部模型被拒絕並說明；中國來源模型被排除。決策小模型（OCR 微調的 e4b）把「整理資料夾」判成困難，不適合當決策模型——換用前先用 `xharness route` 驗過。

Model routing: with several models in the config, each request picks one. Off by default (`[routing] enabled = true`).

- **Three layers, strictest first**: (1) hard rules decided by code, never by a model -- models the account's tier does not offer, whose origin is in `deny_origins` (default `cn`), that cannot call tools or whose context is too small are out; **a public model never sees personal data, keys or internal addresses** (national ID, mobile number, e-mail, checksum-valid card numbers, API keys, internal IPs, the operator's words and regexes), and by default nothing from this machine (files read, tool results, attachments, pictures, hook output; `external_sees = "all"` lets files out); a conversation that touched local material stays marked even after its history is compacted into a summary; public-bound calls carry a minimal system prompt and no `mcp__` tools; with nothing left the request fails with the reason instead of falling back to an excluded model. (2) Capability and cost: easy, medium or hard by words, length and tool-loop length; the cheapest strong enough model wins, own hardware first on a tie; an optional small model on your own hardware (`decider`, one-word answer) settles the medium middle. (3) Fallback: an unreachable model is skipped and the next takes over, only before any text was produced; with a stand-in waiting, a dead model no longer costs the 8-second retry.
- **A manual pick still goes through the rules**: `/model name` pins a model, personal-data and local-file rules still apply; `/model auto` restores routing; `/route` shows the last decision, who was excluded and who is down; `xharness route "request"` rates a request without calling a model.
- **Visible and checkable**: every decision is written to the session (`route`, `route-fallback`: categories only, never the text that matched); the Web UI says which model was picked and why on every step, and says so when personal data or local files kept a public model out; the usage report and Word report count decisions per model, requests kept off public models, fallbacks and refusals; the security check gains three items (what public models can see, `where` disagreeing with the address, China-origin models not blocked).
- Tailscale addresses (100.64.0.0/10) now count as self-hosted (they were counted as external, which skewed the report's self-hosted vs bought-in split).
- Measured on .70 (with a stand-in for a public model and a China-origin model on .27): "你好" with an unreachable first choice moved to the stand-in and said so on screen (a dead model costs 0.02 s when a stand-in waits, still 8 s of retries when none does); a request with a national ID used only private models and explained why; a hard request without personal data used the stand-in public model, which asked to read a file and, as soon as the content came back, the router moved to a private model; after the conversation had touched a file, pinning the public model was refused with an explanation; the China-origin model was excluded. The decider tried (an OCR-tuned e4b) rated "tidy this folder" as hard and is not a good decider -- check yours with `xharness route` first.

## 1.15.0 — 2026-10-21

跨對話、跨機器的組對組：討論廳。

- **一組可以由另一個對話負責**：組對組裡把某一組標成遠端（`{"name": "學務組", "remote": true}`），討論區塊就出現邀請碼（`xhall:` 開頭）與「複製邀請碼」；另一個對話——同一台、別人的、或另一台機器的 xHarness——說「加入討論廳 xhall:…，我們是學務組：反方、審查員」就加入。新工具 `discussion_join`。
- **各組用自己那台的人、資料與模型**：組內討論只留在自己的對話，只有代表的公開發言送到討論廳、再轉給其他組；結論由開討論的一方寫，兩邊都收到。別台的發言標「來自哪台，數字由對方查核」。
- **連線方向永遠是加入的一方找討論廳**（長輪詢），.27 加入 .70 只需要 .27 連得到 .70。
- **討論廳用自己的憑證、不走帳號**：邀請碼只能加入、而且討論一開始就失效；加入後每組拿到自己的權杖，只能讀這一廳的公開紀錄、送自己這組的發言、離開；密鑰只放 Authorization 標頭、constant-time 比對；邀請碼只顯示在畫面上、不寫進紀錄；發言長度、組員數、同時開放的廳數有上限。SSDLC 威脅表新增一列。
- 實測跨機器：.70（gemma-4-31b-xvita）開討論廳、教務組用 招生數據.csv；.27（自己設定的模型）以學務組加入、用只有 .27 才有的 學務資料.csv。8 次發言、約 10 分鐘；學務組逐行引用自己的資料，還抓出檔案裡損益兩平人數算不起來；.70 的紀錄裡沒有任何一句學務組的組內討論，也沒有邀請碼。實測跨對話（同一台兩個分頁）：邀請碼、加入、標示都正常。
- 修：模型把要由別的對話加入的組寫成空成員時，錯誤訊息直接示範 `"remote": true` 的寫法（原本只說名字是空的，模型連錯三次）；結束原因的中文；加入討論廳的步驟名稱。
- 設定：`[discussion] join_minutes`、`turn_minutes`；`[web] public_url`（別台連得到的位址，不設就用瀏覽器連進來的位址）。只有網頁介面能開討論廳，終端機可以加入。

Team against team across conversations and machines: halls.

- **A team can be played by another conversation**: mark a team remote (`{"name": "學務組", "remote": true}`) and the discussion shows an invite code (starting `xhall:`) with a copy button; another conversation -- on this node, someone else's, or xHarness on another machine -- says "join the hall xhall:…, we are 學務組: 反方, 審查員" and joins. New tool `discussion_join`.
- **Every team uses its own machine's people, data and model**: internal talk stays in its own conversation; only spokesperson statements go to the hall, which relays them; the host writes the summary and both sides receive it. Statements from elsewhere are labelled with their origin and "figures checked by them".
- **The joining side always calls the hall** (long polling): .27 joining a hall on .70 needs only .27 to reach .70.
- **Halls use their own credentials, not accounts**: the invite only joins and stops working when the discussion starts; each joined team gets a token that can read that hall's public record, post its own statement and leave; secrets travel only in the Authorization header and are compared in constant time; the invite is shown on screen and never written to the record; statement length, members and open halls are capped. A new row in the SSDLC threat table.
- Measured across machines: .70 (gemma-4-31b-xvita) hosted with 教務組 on 招生數據.csv; .27 (its own configured model) joined as 學務組 with 學務資料.csv, which only .27 has. 8 utterances, about 10 minutes; 學務組 cited its own file line by line and found that the file's break-even figure does not add up; the .70 record holds none of 學務組's internal talk and no invite. Measured across conversations (two tabs on one node): invite, joining and labels all work.
- Fix: when a model writes a team that should join from elsewhere with blank members, the error now shows the `"remote": true` form (it used to say only that a name was empty, and the model failed three times); end reasons in Chinese; the join step's label.
- Settings: `[discussion] join_minutes`, `turn_minutes`; `[web] public_url` (an address other machines can reach; defaults to the one the browser used). Only the Web UI hosts a hall; the terminal can join.

## 1.14.0 — 2026-10-21

組對組討論：一個討論群跟另一個討論群討論。

- **新形式 `teams`（組對組）**：2～4 組、每組 1 人以上（全部最多 8 人）。每一輪各組先在組內討論（其他組看不到），代表最後發言、把組內意見收斂；接著各組代表對所有人公開發言；下一輪的組內討論從聽到別組的公開發言開始。代表預設是組裡第一位，也可以指定；只有一人的組直接公開發言。結論逐組寫出最後立場，並說明有沒有因為哪一組的論點而改變。數字與出處查核、逐字紀錄、token 上限、停止都照舊。
- 網頁上方列出對陣（例：教務組（正方、查資料員）對 學務組（反方、審查員）），每段發言標「某組・組內（其他組看不到）」或「某組・代表發言」，頭像依組別上色、組內發言縮排；匯出的逐字稿同樣標明。
- 直接說就會用：「開一場組對組討論：教務組（正方、查資料員）對學務組（反方、審查員），題目：要不要開夜間班，兩輪」。實測 .70 gemma-4-31b-xvita：模型自己選對形式與分組，12 次發言、26,758 tokens、約 8 分鐘；組內發言不外流；一位成員提到資料裡沒有的「2024」被要求先查後改正。殘留：兩組都把 110 學年的「12 人次」說成「去年」，數字是真的但用錯年份，結論照抄——比對數字擋不住這類誤讀。
- 修：出處寫成《檔名》時沒有去掉書名號，真的有讀的檔案被標成未查證出處。

Team against team: one discussion group talking with another.

- **A new `teams` mode**: 2-4 teams of one or more members (8 at most in all). Each round every team talks internally (the other teams cannot see it), its spokesperson speaking last to pull the team together; then each spokesperson speaks to everyone; the next round's internal talk starts from what the other teams said in public. The spokesperson is the first member unless named; a one-member team simply speaks in public. The summary gives each team's final position and whether another team's argument changed it. Figure and source checks, the verbatim record, token limits and Stop work as before.
- The Web UI shows the line-up (e.g. 教務組（正方、查資料員）對 學務組（反方、審查員）), tags every utterance "team, internal (other teams cannot see)" or "team, spokesperson", colours avatars by team and indents internal talk; the export marks the same.
- Ask in plain words: "開一場組對組討論：教務組（正方、查資料員）對學務組（反方、審查員），題目：要不要開夜間班，兩輪". Measured on .70 with gemma-4-31b-xvita: the model chose the mode and teams itself; 12 utterances, 26,758 tokens, about 8 minutes; no internal talk leaked; a member's unsourced "2024" was sent back and corrected. Residual: both teams called the 110 school year's "12 enquiries" "last year" -- a real figure in the wrong year, which the summary repeated; checking numbers cannot catch that kind of misreading.
- Fix: a source cited as 《file name》 kept its title marks and a file that had been read was flagged as unverified.

## 1.13.5 — 2026-10-21

- **升級後不會再看到舊畫面**：網頁本身原本沒有快取指示，部署新版後已開著的分頁照樣跑舊介面（1.13.4 修好的選單方向鍵，舊分頁裡還是壞的）。現在每次載入都向伺服器確認最新版；分頁開著時伺服器升級了，畫面上方會出現「xHarness 已更新到 x.y.z，重新整理才會用到新版」與「重新整理」按鈕。
- 指令選單每次打開都從第一項開始（原本會停在上次的位置）。
- 實測 Edge：方向鍵一次移一格（↓ 五次、↑ 兩次依序停在 2→6→4），滑鼠停在選單上按 ↓ 也照常移動；模擬伺服器升級後一分鐘內出現更新提示，位置在導覽列下方、不擋輸入框。

- **No stale interface after an upgrade**: the page itself carried no caching directive, so a tab left open across a deployment kept running the old interface (the arrow-key fix of 1.13.4 stayed broken in such a tab). The page now revalidates on every load, and when the server is upgraded under an open tab a banner says so with a reload button.
- The command menu starts at the first item each time it opens (it used to remember the last position).
- Measured in Edge: one row per key press (five ↓ and two ↑ step 2→6→4), arrows still move with the mouse resting over the menu, and after a simulated upgrade the banner appears within a minute, below the navigation bar, clear of the input box.

## 1.13.4 — 2026-10-21

- **指令選單用方向鍵選時跟得上**：輸入 `/` 後按 ↓，原本每按一次就把整個選單重建，清單的捲動位置被拉回頂端，超過第八項以後反白跑到看不見的地方、畫面像卡住。改成方向鍵只移動反白、清單在自己的框內捲動讓反白一直看得到（不捲動整頁）；滑鼠移過去與方向鍵共用同一個反白，不再同時亮兩列。實測 .70：按 ↓ 12 次停在第 13 項 `/feedback`，仍在框內可見。`@檔案` 選單同樣修正。

- **Arrow keys in the command menu keep up**: after typing `/`, every ↓ used to rebuild the whole menu, which reset its scroll to the top, so past the eighth item the highlight sank out of sight and the screen looked stuck. Arrow keys now only move the highlight, and the list scrolls inside its own box to keep it in view (the page does not move); hovering moves the same single highlight instead of lighting a second row. Measured on .70: twelve presses of ↓ land on item 13, `/feedback`, still in view. The `@file` menu is fixed the same way.

## 1.13.3 — 2026-10-21

- **角色名稱可以用中文**：原本只收英數字，所以範例角色只能叫 advocate、skeptic；現在任何文字都行（不能有空白或路徑符號），四個範例改名為 `查資料員`、`審查員`、`正方`、`反方`，首頁「代理討論」的範本改成「讓 正方 和 反方 辯論」。

- **Role names in any script**: names were limited to ASCII letters and digits, which is why the examples were called advocate and skeptic; any letters now work (no spaces or path characters), the four examples are `查資料員`, `審查員`, `正方` and `反方`, and the home page's discussion template reads "讓 正方 和 反方 辯論".

## 1.13.2 — 2026-10-21

- **艦隊頁不再跳動**：頁面每 2.5 秒更新一次，原本每次都把所有卡片與數字方塊整個拆掉重建，卡片的進場動畫（淡入並上移）就每 2.5 秒重播一次，整頁看起來一直在跳；在卡片裡回答代理提問時，打到一半的字也會被清掉。改成依任務比對、只更新有變的卡片，只有執行時間變就只改那個數字，進場動畫只在卡片第一次出現時播；正在輸入的卡片不會被換掉。實測 .70：連續三次更新，卡片元素不變、動畫 0 次、新增節點 0 個。
- **用量趨勢圖是平的**：開了帳號之後每個人的 session 存在自己的目錄，趨勢圖只讀共用目錄，所以總用量有三萬多 tokens 圖卻是 0；現在管理者看到所有人的、一般使用者看到自己的。
- **縱軸刻度**：最大值很小時刻度四捨五入成 1、1、1、0、0；改用 1、2、5 倍數的整數刻度。
- **「代理」數字**：艦隊頁的數字方塊與卡片原本只算子代理，現在連工作流程步驟與討論參與者一起算，卡片列出正在工作的代理名稱與角色。

- **The fleet page no longer jumps**: it refreshes every 2.5 seconds and used to tear down and rebuild every card and tile each time, replaying their entrance animation (fade in, slide up) so the whole page appeared to jump, and wiping a half-typed answer to an agent's question. Cards are now matched by task and only changed ones are redrawn; a new running time only updates that number; the entrance animation plays once; a card being typed in is never replaced. Measured on .70: three refreshes, same elements, 0 animations, 0 nodes added.
- **The usage trend was flat**: with accounts on, each person's sessions live in their own directory and the chart read only the shared one, showing 0 beside a total of over 30,000 tokens; admins now see everyone's and others their own.
- **Axis ticks**: a small maximum rounded its quarter ticks to 1, 1, 1, 0, 0; ticks are now whole 1-2-5 steps.
- **The "agents" count**: the fleet tile and cards counted only subagents; workflow steps and discussion participants count too, and cards list the working agents with their roles.

## 1.13.1 — 2026-10-21

- **找得到代理功能**：首頁「從這裡開始」新增「代理討論」，點下去把範本填進輸入框、選取題目讓你直接改，不會自己送出（原本登入後看不到任何代理相關的入口）。
- **現成角色**：`examples/agents/` 附四個角色：`researcher`（查資料員）、`reviewer`（審查員）、`advocate`（正方）、`skeptic`（反方），複製到站台的 `.xharness/agents/` 就給所有人用。

- **Finding the agents**: the home page's starters gain "代理討論" (agent discussion), which fills a template into the input box and selects the topic for you to type over, without sending it (until now nothing after sign-in pointed at the agent features).
- **Ready-made roles**: `examples/agents/` ships `researcher`, `reviewer`, `advocate` and `skeptic`; copy them into the site's `.xharness/agents/` to give them to everyone.

## 1.13.0 — 2026-10-21

管理 AI agent，並讓 agent 之間互相對話。

- **代理角色**：一個 Markdown 檔定義一個代理（工作說明、可用工具、模型、輪數與 token 上限），格式與 Claude Code 的 subagent 相同，`.claude/agents/` 也讀得到；`subagent`、`subagent_batch`、`workflow` 的步驟與討論參與者都能指定角色。角色只能縮小權限：工具與這個人原本可用的取交集，模型必須是設定檔裡、這個人可以用的。
- **代理管理**：每段對話登記正在工作的代理（子代理、工作流程步驟、討論參與者）。網頁「檢視 → 代理」看每個代理的角色、模型、正在做什麼、token 與呼叫次數，可個別停止、停止整場討論或全部停止；終端機 `/agents`、`/agents stop`。每個代理結束時在 session 留下 `agent-run`，服務使用報告與 Word 月報依角色拆開用量、失敗與被停止次數。
- **討論**：新的 `discussion` 工具讓代理之間對話，圓桌、辯論（自動分正反方、主持人裁決）、審查（寫與審來回到全數通過）、自由（主持人點名）四種形式。每位參與者有自己的對話、角色、工具與模型，只收到上次發言後的新內容；每次發言連同發言者、輪次與查過的工具寫進 session，網頁即時顯示，匯出含完整逐字稿；有輪數、每場 token 與每次發言呼叫數上限；結論分共識、分歧（點名）、待確認。
- **數字與出處要查得到**：每次發言的數字與引用的出處都和討論室實際握有的資料比對（題目、背景、工作說明、所有工具結果）。沒查資料就引用的參與者會被要求先查再重講一次；仍找不到的標成未查證、提醒後面的發言者、不准寫進共識。實測 gemma-4-31b-xvita：沒有這道檢查時，辯論雙方引用了資料檔裡沒有的註冊率，結論還把捏造的「畢業 42-48 人」列為共識；加上後，一位辯手的初稿列了九個資料裡沒有的數字，被點出後真的去讀 招生數據.csv、改用 57、54、49、46、44 人與 95%→73.3%，四段發言零未查證；另一場有人引用不存在的「六年制電資系研討會」（以及《本系開設夜間部評估方案》）並被後兩位照抄，現在會標成未查證出處。殘留風險：資料裡確實有的數字仍可能被用錯地方（例：把 81.7% 的那年也說成 90% 以上），國字數字（四成）不在比對範圍。
- **停止會連同代理一起停**：按下對話的停止，原本只停主代理、子代理會繼續跑，現在所有登記中的代理都會停；討論中按停止，正在跑的那次模型呼叫結束後就不再有人發言（實測約 20 秒收尾並寫出結論），在「先查再講」重問時按下也不會被吃掉。
- 修：從首頁「繼續最近的任務」打開一段仍在執行中的對話，原本會另開一個對話接續同一份 session 記錄、兩邊同時寫入；現在直接回到那段執行中的對話。
- 新指令 `/agents`；新設定段 `[agents]`、`[discussion]`；`Agent` 可指定自己的模型（`AgentOptions.llm`）與 token 上限（`max_tokens`）。

Managing AI agents, and letting agents talk to each other.

- **Agent roles**: one Markdown file defines an agent (instructions, tools, model, turn and token limits), in Claude Code's subagent format, and `.claude/agents/` is read too; `subagent`, `subagent_batch`, workflow steps and discussion participants can all name a role. A role can only narrow: its tools are intersected with what the person may already use, and its model must be configured and allowed for this person.
- **Managing agents**: each conversation registers the agents working for it (children, workflow steps, discussion participants). Review → Agents in the Web UI shows each one's role, model, current activity, tokens and calls, and stops one, a whole discussion, or all of them; `/agents` and `/agents stop` in the terminal. Every agent leaves an `agent-run` record, and the usage report and the Word report break spending, failures and stops down by role.
- **Discussions**: a new `discussion` tool lets agents talk to each other as a round table, a debate (sides assigned, the moderator gives a verdict), a review (write and review until everyone approves) or a free discussion (the moderator picks the speaker). Each participant has its own conversation, role, tools and model and hears only what was said since its last turn; every utterance is logged with speaker, round and tools used, shown live, and exported in full; rounds, tokens per room and calls per utterance are capped; the summary separates agreement, disagreement (by name) and what still needs checking.
- **Figures and sources must be found**: every number and every named source in an utterance is checked against what the room actually holds (topic, background, instructions, all tool results). A participant that quotes without looking is asked to check and speak again; what is still unsourced is marked, pointed out to later speakers, and kept out of the agreed summary. Measured on gemma-4-31b-xvita: without the check both sides of a debate quoted registration rates that were not in the data file and the summary listed an invented "42-48 graduates" as agreed; with it, a speaker whose first draft listed nine figures not in the data was told so, actually read 招生數據.csv and used 57, 54, 49, 46, 44 and 95% → 73.3%, leaving four utterances with nothing unverified; in other rooms an invented "六年制電資系研討會" (and 《本系開設夜間部評估方案》) copied by later speakers is now marked as an unverified source. Residual risk: a figure that is in the data can still be misapplied (calling a year at 81.7% "above 90%"), and numbers written in Chinese characters are not checked.
- **Stop stops the agents too**: the conversation's Stop used to stop only the main agent while children kept running; now every registered agent stops. In a discussion nobody speaks after the model call in flight returns (measured: about 20 seconds to wind down and write the summary), and a Stop pressed during a look-it-up retry is no longer lost.
- Fix: opening a still-running conversation from the home page's recent tasks used to open a second conversation on the same session log, both writing to it; it now returns to the running one.
- New command `/agents`; new config sections `[agents]` and `[discussion]`; an `Agent` can have its own model (`AgentOptions.llm`) and token ceiling (`max_tokens`).

## 1.12.0 — 2026-10-21

對照 DeepSeek Harness 補功能的第三批：生態系。三批到此完成。

- **Hooks**：照 Claude Code 的協定，現成的 hook 腳本不用改。`SessionStart`、`UserPromptSubmit`（補脈絡或擋下）、`PreToolUse`（放行、要求審批、拒絕）、`PostToolUse`（附註）、`Stop`（要求繼續，一個任務最多 3 次）、`PreCompact`（否決壓縮）；exit 2 擋下並把 stderr 給模型；比對器認得 Claude Code 的工具名稱。也支援 Codex 的 `notify`。只從操作者的設定檔載入，專案本身不能註冊 hook。
- **工具斷路器**：同一工具在一個任務裡被拒絕 3 次（hook、審批、計畫模式），或同參數連續呼叫 12 次，就收起到任務結束並告知模型。實測 bash 被 hook 擋下時，granite 原本重試 37 次直到輪數上限，現在 3 次就換方法並說明做不到的部分。
- **ACP**：`xharness acp` 讓 Zed 等支援 Agent Client Protocol 的編輯器直接使用：回覆串流、工具呼叫附種類與狀態、寫檔與編輯附差異、審批變成編輯器的許可提示（允許一次／一律允許／拒絕）、可取消。
- **LSP**：新的 `lsp` 工具（定義、引用、型別說明、診斷、大綱），依副檔名自動啟動已安裝的語言伺服器並保持到對話結束，位置可只給行號與名稱。純標準函式庫的 JSON-RPC 客戶端。實測接 pylsp 每次查詢約 1 秒。
- **提醒**：`schedule_add`／`schedule_list`／`schedule_cancel` 與 `/remind`；時間到以標明為提醒的新請求交給模型，可重複；寫進 session、接續時還原並補送錯過的；只在網頁介面開著對話時送出，終端機裡模型會說做不到。
- **工作流程**：新的 `workflow` 工具，把有相依關係的步驟交給子代理依序執行、可平行，結果往下傳，失敗就跳過依賴它的步驟；檢查未知步驟與循環。
- **新指令**：`/remind`、`/hooks`。
- 修：`glob`／`grep` 搜尋不存在的目錄時回「沒有這個目錄」而不是「沒有符合」，讀檔失敗會提醒用相對路徑，system prompt 要求用相對路徑——實測 granite 打錯一長串絕對路徑後，被「沒有符合」誤導成以為檔案不存在。提醒請模型用提醒文字的語言回覆。

Third of three batches closing the gap with DeepSeek Harness: the ecosystem. The three batches are complete.

- **Hooks**: Claude Code's protocol, so existing hook scripts work unchanged. `SessionStart`, `UserPromptSubmit` (add context or block), `PreToolUse` (allow, ask, deny), `PostToolUse` (note), `Stop` (continue, at most 3 times a task), `PreCompact` (veto); exit 2 blocks with stderr given to the model; matchers know Claude Code's tool names. Codex's `notify` too. Loaded only from the operator's configuration; a repository cannot register a hook.
- **Tool circuit breaker**: a tool refused 3 times in a task (hook, approval policy, plan mode), or called 12 times in a row with the same arguments, is withdrawn for the rest of the task and the model is told. Measured: with bash blocked by a hook granite retried it 37 times until the turn limit; now it changes approach after 3 and says what it could not do.
- **ACP**: `xharness acp` lets editors that speak the Agent Client Protocol, such as Zed, use xHarness directly: streamed replies, tool calls with kind and status, diffs for writes and edits, approvals as the editor's permission prompts (allow once / always / reject), cancellation.
- **LSP**: a new `lsp` tool (definition, references, hover, diagnostics, outline) that starts an installed language server for the file type and keeps it for the conversation; a position can be a line plus a name. A standard-library JSON-RPC client. Measured against pylsp: about one second per query.
- **Reminders**: `schedule_add` / `schedule_list` / `schedule_cancel` and `/remind`; due reminders arrive as requests marked as reminders, optionally repeating; logged, restored on resume and caught up; delivered only while the Web UI holds the conversation, and in the terminal the model says it cannot set one.
- **Workflows**: a new `workflow` tool runs steps with dependencies as subagents in order, in parallel where possible, passing results forward and skipping steps built on a failure; unknown steps and cycles are rejected.
- **New commands**: `/remind`, `/hooks`.
- Fix: `glob` / `grep` under a directory that does not exist now say so instead of "no matches", a failed read suggests a relative path, and the system prompt asks for relative paths -- measured: granite mistyped a long absolute path and, told "no files matched", concluded existing files were gone. Reminders ask for a reply in the reminder's own language.

## 1.11.0 — 2026-10-21

對照 DeepSeek Harness 補功能的第二批：能力上限。

- **計畫模式**（輸入框旁的按鈕或 `/plan`）：會改東西的工具與子代理整組從模型的清單收起，硬要呼叫也會被擋；模型只查看、列出編號計畫，回覆底下的「核准計畫並執行」才關閉計畫模式照做。實測 granite 在計畫裡寫錯了日期的星期，正是這一步要讓人看一眼的原因。
- **目標模式**（`/goal 目標`，`--rounds N` 調輪數，預設 5、上限 20）：模型停下卻沒用新的 `goal_done` 回報完成或卡住時，自動再給一輪，直到完成、卡住、輪數用完或停止；畫面上方有目標橫幅。輪數要明寫，`/goal 2026 年的報表` 不會被當成 2026 輪。
- **背景工作**（`job_start`／`job_status`／`job_wait`／`job_stop`）：長指令丟到背景跑，模型繼續做事；與 bash 同樣走審批與沙箱，同時最多 4 個、最長 2 小時（`[jobs]`），記錄在 `.xharness/jobs/`，對話結束時一併停止，完成的工作在下一則訊息告訴模型。檢視面板新增「背景」頁。
- **終端機**（`terminal`）：一直開著的 shell，`cd`、`export`、啟用的虛擬環境會留到下一次；逾時就重開在原目錄並告知模型變數已重設；每個代理各自一個。
- **@檔案**：輸入框打 `@` 列出工作目錄的檔案，選取的文字檔內容隨訊息送出（只限工作目錄內、單檔 2 萬字、合計 6 萬字）；`@圖片` 當成圖片附上。終端機也支援。
- **看圖**：可以貼上、拖進或附加圖片（每則 4 張、每張 5 MB）。供應端 `vision = true` 直接看；看不懂圖的模型由 `[vision] provider` 指定的模型先轉成文字描述（實測 .70 的 xReadable OCR 把錯誤畫面一字不差轉出，granite 據此給出排查步驟）；都沒有時明白告訴模型它看不到。描述模型不會出現在換模型清單。
- 安全：帶圖片的訊息上限 30 MB，但只在身分驗證通過後才放寬；新的 `nosec` 與信任邊界登記在 SSDLC 文件。

Second of three batches closing the gap with DeepSeek Harness: what the agent can take on.

- **Plan mode** (button next to the composer, or `/plan`): every mutating tool and the subagent tools are withdrawn from the model's list and refused if called anyway; the model looks and proposes a numbered plan, and "approve and run" under the reply turns plan mode off and carries it out. In testing granite got a weekday wrong in its plan, which is what this step is for.
- **Goal mode** (`/goal objective`, `--rounds N`, 5 by default, at most 20): when the model stops without reporting done or blocked through the new `goal_done`, it gets another round, until done, blocked, out of rounds or stopped; a banner shows progress. The round count is explicit, so `/goal 2026 年的報表` is not 2026 rounds.
- **Background jobs** (`job_start` / `job_status` / `job_wait` / `job_stop`): long commands run in the background while the model keeps working; same approval and sandbox as bash, 4 at once and 2 hours each (`[jobs]`), logs in `.xharness/jobs/`, stopped when the conversation ends, announced to the model with the next message once finished. The review pane has a background tab.
- **Terminal** (`terminal`): a shell that stays open, so `cd`, `export` and an activated virtualenv carry over; on a timeout it restarts in the same directory and the model is told variables were reset; one per agent.
- **@files**: `@` in the composer lists working-directory files; the chosen text file goes with the message (inside the working directory only, 20,000 characters each, 60,000 in all); `@picture` attaches an image. Works in the terminal too.
- **Images**: paste, drop or attach (4 per message, 5 MB each). A provider with `vision = true` sees them; for one that cannot, the `[vision] provider` model writes a description first (in testing the xReadable OCR model on .70 transcribed an error screenshot exactly and granite worked from it); with neither, the model is told it cannot see. The describer is not offered as a chat model.
- Security: messages with images may be 30 MB, but only once the caller is authenticated; new `nosec` sites and trust boundaries are registered in the SSDLC document.

## 1.10.0 — 2026-10-21

對照 DeepSeek Harness 補功能的第一批（共三批）：使用者每天會碰到的部分。

- **技能（Skills）**：含 `SKILL.md` 的資料夾就是一個技能，格式與 Claude Code、Codex 相同。從工作目錄的 `.xharness/skills`／`.claude/skills`、伺服器目錄的 `.xharness/skills`、`$XHARNESS_HOME/skills` 與 `[skills] dirs` 找，同名時前者優先；`~/.claude/skills` 要 `claude_home = true` 才讀。system prompt 只放名稱與一句說明，模型用新的 `skill` 工具載入全文與附檔清單。
- **斜線指令**：`/compact` `/model` `/skills` `/title` `/feedback` `/export` `/new` `/stop` `/tools` `/memory` `/usage` `/help`，網頁輸入框打 `/` 會跳出清單（方向鍵、Enter），終端機用同一套。指令由 xHarness 處理、不送給模型，執行紀錄寫進 session。看起來像指令卻不存在的字（例如終端機的 `/stop`）直接回「沒有這個指令」：實測 xVITA 收到 `/stop` 後回報「已修改兩個檔案」，其實一個工具都沒呼叫。
- **模型摘要壓縮**：供應端設 `context_tokens` 後，prompt 超過 `[compaction] threshold`（預設八成）就先請同一個模型把較早的內容整理成摘要；遇到「超出 context」也先摘要、不夠才刪舊工具輸出。切點一定落在使用者訊息，不會拆散工具呼叫與結果；摘要寫進 session，接續時在同一位置重建。
- **換模型**：網頁輸入框的選單或 `/model` 為這段對話換成設定檔裡的另一個供應端；`[web] model_switch` 可關閉，各層級可用 `providers = [...]` 限制。每個任務的用量記錄是哪個模型跑的，服務使用報告的「自建 vs 外購」與模型統計改為逐任務計算。
- **標題、搜尋、匯出**：第一個任務完成後由這段對話的模型寫短標題（`[sessions] auto_title`）；任務清單的搜尋查所有舊對話的提問、回覆與標題；對話可匯出成 Markdown（時間以台北時間呈現）。
- **回覆評價**：每則回覆底下可複製、按讚或倒讚、寫備註。評價寫進 session 但不回到模型；服務使用報告「健康與治理」列出讚、倒讚數與最近的倒讚備註，Word 報告同步呈現。
- 修：編輯內容前後相同時不再顯示「+0 −0」的空預覽；測試裡的假金鑰改為執行時組合，避免機密掃描誤判。

First of three batches closing the gap with DeepSeek Harness: what people touch every day.

- **Skills**: a folder holding `SKILL.md` is a skill, in Claude Code's and Codex's layout. Found in the working directory's `.xharness/skills` / `.claude/skills`, the server directory's `.xharness/skills`, `$XHARNESS_HOME/skills` and `[skills] dirs`, earlier winning on a name clash; `~/.claude/skills` only with `claude_home = true`. The system prompt carries names and one line each; the model loads a body and its file list with the new `skill` tool.
- **Slash commands**: `/compact` `/model` `/skills` `/title` `/feedback` `/export` `/new` `/stop` `/tools` `/memory` `/usage` `/help`, with a picker when `/` is typed in the composer; the terminal uses the same set. Commands are handled by xHarness, never sent to the model, and logged. Something that looks like a command but is not one (such as `/stop` in the terminal) is answered with "no such command": handed `/stop` as a request, xVITA reported editing two files without calling a tool.
- **Model-written compaction**: with `context_tokens` on a provider, a prompt past `[compaction] threshold` (80% by default) has the same model summarise the older part first; a context overflow is also answered by a summary before old tool output is dropped. The cut is always at a person's message, so tool calls stay with their results; the summary is logged and rebuilt on resume.
- **Switching models**: a conversation can move to another configured provider from the composer or with `/model`; `[web] model_switch` turns it off and `providers = [...]` limits a tier. Each task's usage records its model, and the usage report's self-hosted vs bought-in split and model counts are now per task.
- **Titles, search, export**: after the first task the conversation's model writes a short title (`[sessions] auto_title`); the task list searches the requests, replies and titles of every earlier conversation; a conversation exports as Markdown (times in Taipei time).
- **Ratings**: each reply can be copied, rated up or down and given a note. Ratings are logged but never reach the model; the usage report's health block (and the Word report) counts them and lists the latest notes on poor answers.
- Fix: an edit whose old and new text are identical no longer shows an empty "+0 −0" preview; fake keys in tests are assembled at runtime so secret scanners do not flag them.

## 1.9.1 — 2026-10-21

- 修 1.9.0 版面左右不對稱：寬螢幕預設展開任務清單、而且把內容推開，看起來就是固定左側欄；標題列的「新任務」與「檢視」又貼在畫面最左最右，跟置中的內容對不齊，右邊留一大塊空白。現在任務清單與檢視面板都是浮在頁面上的圓角卡片、預設收起，選了任務就收；寬螢幕打開時內容欄在剩下的空間重新置中。標題列、內容、輸入框對齊同一個寬度，收起時左右留白完全相同。
- 還沒送出任何訊息的空任務不再出現在任務清單。

- Fix 1.9.0's lopsided layout: wide screens opened the task list by default and pushed the content aside, which read as a fixed sidebar, and the header's title and review button sat at the window edges while the content was centred. Both the task list and the review pane are now floating rounded cards that start closed and close after a choice; on a wide screen the column re-centres in the space left when one is open. Header, content and composer share one width, with equal margins on both sides.
- A task with nothing sent yet no longer appears in the task list.

## 1.9.0 — 2026-10-20

Web UI 照 Codex 的工作方式重做，並修正一個遮罩漏洞。

- **三塊版面**：左邊可收起的任務清單（等你回應／進行中／這次開啟的／較早的任務，可搜尋，點一下接續；有任務等你許可時頂列顯示數字），中間對話，右邊檢視面板（變更／檔案／工具／記憶）。固定左側欄不用，寬螢幕預設展開、窄螢幕滑出。
- **步驟**：每個工具呼叫一行，例如「讀取 README.md」「修改 notes.md +3 −1」，有進行中、完成、失敗與秒數，點開看參數與結果；一輪做完自動收合，有失敗的保持展開。
- **審批直接看差異**：write／edit 開始時伺服器先算出 unified diff（新事件 `change`），許可卡片裡就是修改前後的對照；檢視面板列出這個任務改過的每個檔案與狀態（等你許可／已套用／已拒絕／沒有套用）。超過 512 KB 的檔案只列名稱，差異最多 400 行，內容一樣過遮罩。預覽失敗不會影響任務。
- `tool_start`／`tool_end`／`approval_request` 帶同一個 `call` 編號，前端不再用工具名稱猜是哪一次呼叫。
- 模型回覆照 markdown 顯示（表格、清單、粗體、程式碼），用 DOM 節點組出來，模型輸出永遠不會變成 HTML。
- 任務進行中送出鈕變成停止鈕；首頁有深色主視覺、進行中／等你回應／近 24 小時用量三格數字、建議任務與「接續最近的任務」；`/api/sessions` 多回第一則提問當預覽。
- 艦隊與管理頁換成同一套外觀，拿掉卡片色條，原生確認框換成自己的對話框，提示改用 toast；深淺色預設跟著系統。
- 修：`scrub()` 只遮到 `sk-proj`／`sk-ant` 這段前綴，後面真正的金鑰原樣留在日誌與錯誤訊息裡；`.env` 寫法（`OPENAI_API_KEY=...`、`DB_PASSWORD="..."`）完全沒遮。現在整把金鑰都遮，大寫環境變數名稱的指派也遮，`max_tokens=16384` 這類一般文字不受影響。

The Web UI is rebuilt around how Codex works, and a masking gap is closed.

- **Three parts**: a collapsible task list on the left (waiting for you / running / opened this session / earlier, searchable, one click to resume; the top bar counts tasks waiting for approval), the conversation in the middle, and a review pane on the right (changes / files / tools / memory). No fixed sidebar: open by default on wide screens, a slide-over on narrow ones.
- **Steps**: one line per tool call, such as "read README.md" or "edit notes.md +3 −1", with running, done, failed and seconds, opening to arguments and result; a finished turn folds its steps away unless one failed.
- **Approvals show the diff**: when a write or edit starts, the server computes a unified diff (new `change` event), so the approval card shows the before-and-after; the review pane lists every file the task changed and its state (waiting / applied / denied / not applied). Files over 512 KB are named only, diffs stop at 400 lines, and contents are masked like every other surface. A failing preview never affects the task.
- `tool_start`, `tool_end` and `approval_request` carry the same `call` number, so the page no longer guesses which call an event belongs to by tool name.
- Replies render as markdown (tables, lists, bold, code), built as DOM nodes; model output never becomes HTML.
- While a task runs the send button becomes stop; the landing has a dark hero, running / waiting / last-24-hours counts, suggested tasks and recent tasks to resume; `/api/sessions` returns each session's first request as a preview.
- Fleet and admin pages share the new look, cards lose their colour bars, native confirm boxes become an in-page dialog, notices become toasts; light and dark follow the system by default.
- Fix: `scrub()` masked only the `sk-proj` / `sk-ant` prefix and left the actual key in logs and error messages, and `.env` lines (`OPENAI_API_KEY=...`, `DB_PASSWORD="..."`) were not masked at all. The whole key is masked now, as are assignments to upper-case environment names; prose such as `max_tokens=16384` is left alone.

## 1.8.0 — 2026-10-15

讓模型問人而不是猜，並參考 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 補上長任務的幾個防護。

- **`ask_user` 工具**：模型缺一個只有人知道的事實時，提出 2～4 個選項的問題，等回答再繼續同一個任務。Web UI／桌面版是問題卡（選項按鈕＋可自己打字，有輸入法防護）、艦隊視圖可代答其他節點、Telegram 每個選項一顆按鈕且直接回文字也算、終端機列編號選項。無人值守時立刻告訴模型「沒有人在」，不會卡住；15 分鐘沒人回或任務被停止，模型會被告知沒有回答。子代理拿不到這個工具。
- **system prompt 每次帶今天日期與星期**（含 UTC 偏移），自訂 system prompt 也帶。實測沒有它時 granite 認定今天是 2025-04-21，並把錯的日期寫進檔案。對話開著過夜，換日後第一則訊息會附上新日期。
- **相對日期寫入前先確認**：任務有「下週五」這類日期又要寫進檔案時，先算出確切日期並跟人確認。實測 granite 換算「下週五」8 次錯 8 次（給了日曆也一樣，所以日曆沒留）；加上這條後 8 次裡有 6 次在動手前把算出的日期講出來讓人看，把錯日期直接寫進檔案的從 3 次降到 1 次。這是安全網，不是讓模型算對。
- **先看再問、用同一種字體回答**：要問「哪一份」之前先用工具看工作目錄；繁體中文提問用繁體中文回答。
- **模型請求自動重試**：502／503／504／500／429 與連線被拒，等 2 秒、6 秒各重試一次（照 `Retry-After`，最多 30 秒）。只在回應開始前重試，已串流的字不會重複；400、401、找不到主機不重試。
- **大輸出改存檔**：超過 16,000 字的工具輸出全文存到工作目錄的 `.xharness/spill/`（自帶 `.gitignore`，留最近 20 份），模型只看開頭、結尾與檔名，中間可用 `read` 分段讀。bash 原本 50,000 字就截斷丟棄。
- **context 爆了自救一次**：模型回「超出 context」時，把較舊的工具輸出換成一行說明後重送，保留最近兩筆，原文仍在 session 記錄。
- **重複呼叫提醒**：同工具同參數連續第 3、5、8 次時，在結果後附註「結果不會變」。只提醒，不擋。
- **模型看到的都進記錄**：system prompt（身分、日期、`AGENTS.md`）以 `context` 事件寫進 session，事後查得到模型當時被告知什麼。
- 修：終端機 `/clear` 之後的 system prompt 少了日期、站台與專案指示。
- 問題卡與審批卡拿掉左側色條，改用淡色底。

Letting the model ask instead of guess, plus long-task safeguards modelled on [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness).

- **`ask_user` tool**: when the model is missing a fact only the person has, it puts a 2-4 option question and carries on with the same task once answered. Web UI / desktop show a question card (option buttons plus free text, IME-safe); the fleet view answers for any node; Telegram gives one button per option and a plain reply also counts; the terminal lists numbered options. Unattended runs tell the model at once that nobody is there, so nothing blocks; no answer within 15 minutes, or a stopped task, is reported as no answer. Subagents do not get the tool.
- **Today's date and weekday in every system prompt** (with the UTC offset), custom prompts included. Without it granite took today to be 2025-04-21 and wrote that wrong date into a file. A conversation left open overnight gets the new date with its first message of the day.
- **Confirm relative dates before writing them**: when a task gives a date like "next Friday" that will go into a file, work it out and confirm it with the person. Measured: granite resolved "下週五" wrongly in 8 of 8 runs (with or without a calendar, so the calendar was dropped); with this rule it stated its date before acting in 6 of 8 runs, and wrote a wrong date straight into the file in 1 of 8, down from 3. A safety net, not a fix for the arithmetic.
- **Look before asking, answer in the same script**: check the working directory before asking "which one"; answer Traditional Chinese in Traditional Chinese.
- **Model requests retry**: 502/503/504/500/429 and refused connections retry after 2 s and 6 s (`Retry-After` honoured up to 30 s), only before the response starts, so streamed text is never repeated; 400, 401 and unknown hosts fail at once.
- **Large output is saved, not dropped**: tool output over 16,000 characters is saved in full under `.xharness/spill/` (own `.gitignore`, latest 20 kept); the model sees head, tail and file name and can `read` the middle. bash used to cut at 50,000 characters and discard the rest.
- **Recovering once from a full context**: when the model reports the context exceeded, older tool outputs become a one-line note and the request is resent, keeping the latest two; the originals stay in the session log.
- **Repeat-call note**: the 3rd, 5th and 8th identical call in a row gets a note that the result will not change. Advice only.
- **What the model sees is logged**: the system prompt (identity, date, `AGENTS.md`) is written to the session as a `context` event.
- Fix: after `/clear` in the terminal the system prompt lost the date and the site and project instructions.
- Question and approval cards drop the left colour bar for a tinted background.

## 1.7.3 — 2026-10-07

權杖模式的節點（`--token` 或 `XHARNESS_WEB_TOKEN_FILE`，沒有 `[auth]`）從瀏覽器幾乎進不去。

- **存好的權杖用不到，每次重新載入都要再貼一次。** 1.6.0 加上傳時，`loadFiles()` 被放在 `loadToken()` 前面，第一個請求不帶權杖就出去了。現在先讀權杖、再打第一個請求。
- **兩個原生 `prompt()` 疊在一起，取消任何一個就只剩裸的 `HTTP 401`。** 頁面載入時檔案清單與 meta 同時 401，各跳一個框；取消後掉進通用錯誤分支，回應已讀過一次，只剩狀態碼，沒說要什麼、去哪拿。
- **改法：權杖模式也走正式的登入頁**，換成一個「存取權杖」欄位並說明權杖存放在哪、該向誰要。送出前先拿去打 `/api/meta` 驗證，錯的不存。瀏覽器裡存著已失效的權杖（節點輪換過）時會自動清掉並回到登入頁。`prompt()` 整個拿掉。

Token-mode nodes (`--token` or `XHARNESS_WEB_TOKEN_FILE`, no `[auth]`) were close to unusable from a browser.

- **A saved token was never used, so every reload asked again.** When uploads arrived in 1.6.0, `loadFiles()` was placed before `loadToken()`, so the first request went out without a credential. The saved token is now read before anything is sent.
- **Two native `prompt()` boxes stacked, and cancelling either left a bare `HTTP 401`.** On page load the file list and the meta request both failed and each opened a box; cancelling fell through to the generic error branch with the response already consumed, leaving only a status code.
- **Token mode now uses the real sign-in page**, with a single access-token field that says where the token lives and who to ask. The value is checked against `/api/meta` before it is kept, so a wrong one is never stored; a stale saved token (after rotation) is cleared and the page returns to sign-in. `prompt()` is gone.

## 1.7.2 — 2026-10-05

- 修 1.7.0 的 `extra_body` 根本沒送出去：設定檔載入時 `apply_preset()` 只留 `PROVIDER_KEYS` 白名單裡的欄位，而 `extra_body` 不在名單上，於是 `[providers.X] extra_body = { ... }` 被靜默丟掉，reasoning 模型照樣回空 `content`。補進白名單，並加一個測試鎖住白名單與 `OpenAIAdapter` 的參數一致，下次新增參數忘了登記會直接失敗。
- Fix 1.7.0's `extra_body` never reaching the endpoint: `apply_preset()` keeps only keys in `PROVIDER_KEYS` when the config loads, `extra_body` was not on that list, so `[providers.X] extra_body = { ... }` was silently dropped and reasoning models still came back with empty `content`. It is on the list now, and a test pins the list to `OpenAIAdapter`'s parameters so the next new parameter cannot be forgotten the same way.

## 1.7.1 — 2026-10-01

- 修 1.6.0 的副作用：每人一個工作目錄之後，**操作者放在伺服器啟動目錄的 `AGENTS.md` 就再也沒人讀得到**——而那正是最需要一份共同規範的時候。現在 agent 會先讀伺服器啟動目錄的指示（站台規範），再讀自己工作目錄的（專案慣例），後者可以補充前者。兩邊指到同一個目錄時只讀一次。
- Fix a 1.6.0 side effect: once each person worked in their own directory, an operator's `AGENTS.md` in the server's own working directory stopped reaching anybody — exactly when a shared policy matters most. An agent now reads the server directory's instructions first (site policy), then its own working directory's (project conventions), which refine them. The same directory is never read twice.

## 1.7.0 — 2026-10-01

- **供應端可帶自訂請求欄位**：`[providers.X] extra_body = { ... }` 會併進送往端點的 JSON。**reasoning 模型是這個功能存在的理由**——granite 這類模型若不在請求裡關掉 thinking，答案會跑進 `reasoning_content`，`content` 留空，harness 收到的就是一串空回應；而每個家族關閉的寫法都不同（llama.cpp 吃 `chat_template_kwargs = { enable_thinking = false }`）。adapter 自己擁有的欄位（model、messages、stream、stream_options、tools）不會被覆寫。
- **Per-endpoint request fields**: `[providers.X] extra_body = { ... }` is merged into the JSON sent to the endpoint. **Reasoning models are why this exists** — several of them put the answer in `reasoning_content` and leave `content` empty unless the request turns thinking off, and every family spells that differently (llama.cpp takes `chat_template_kwargs = { enable_thinking = false }`). Fields the adapter owns (model, messages, stream, stream_options, tools) cannot be overwritten.

## 1.6.1 — 2026-09-30

- `GET /api/tools`（側面板的「工具」區）改為依呼叫者的層級過濾：受限帳號不會再看到自己永遠拿不到的工具。清單本來就不該宣傳做不到的事。
- `GET /api/tools` now filters by the caller's tier, so a restricted account no longer sees tools it will never be given. A capability list should not advertise what it cannot do.

## 1.6.0 — 2026-09-30

使用者分層，以及檔案終於能從瀏覽器進來。1.4.0 把對話與用量隔離到人，但**檔案系統還是共用的**——同一台機器上的兩個帳號，一個 `write` 另一個就 `read` 得到。這一版補上。

- **每人一個工作目錄**：`$XHARNESS_HOME/workspaces/u/<帳號>/`，agent 的 cwd 就是它，`read`／`write`／`glob`／`bash` 全都在裡面。隔離是檔案系統層級的，不是查詢時過濾。沒有啟用 `[auth]` 時，agent 照舊使用啟動伺服器的工作目錄。
- **上傳檔案**：輸入框旁的迴紋針，或直接把檔案拖進輸入區。檔案落在自己的 `uploads/`，送出訊息時自動附上路徑告訴 agent；側面板可看清單、用量、重新附加與刪除。`POST /api/files` 走自己寫的 multipart 解析器（`multipart.py`，純標準函式庫，因為 `cgi` 在 Python 3.13 被移除且本專案零相依）。每次上傳寫入存取稽核。
- **上傳的安全邊界**：檔名先消毒再落地（去掉路徑分隔符號與控制字元，同名加序號不覆蓋，落點驗證在 uploads 目錄內）、副檔名白名單（**可執行檔不在內**，上傳的檔案永不執行）、單檔與每人總量上限、0600 權限。
- **使用者分層**：`[auth.roles.<層級>]` 自定層級，可設顯示名稱、是否為管理者、`deny_tools`、該層預設配額。被擋的工具是**不存在**而非被拒絕——它不會出現在模型的工具清單裡，所以受限帳號不會先被答應再失敗。配額優先序：個人 → 帳號記錄 → 層級 → 全站預設。內建的 `admin`／`user` 行為不變。

User tiers, and files can finally get in from the browser. 1.4.0 isolated conversations and usage per person but left **the filesystem shared** — one account's `write` was another's `read`. This release closes that.

- **A working directory per person**: `$XHARNESS_HOME/workspaces/u/<user>/` is the agent's cwd, so `read` / `write` / `glob` / `bash` all stay inside it. The isolation is a filesystem boundary, not a query-time filter. Without `[auth]` the agent uses the server's own working directory as before.
- **File uploads**: a paperclip beside the input, or drop files onto the composer. They land in the uploader's own `uploads/`, and their paths are appended to the message so the agent knows where they are; the side panel lists them with their size and lets you re-attach or delete. `POST /api/files` uses a multipart parser written for this (`multipart.py`, standard library only — `cgi` was removed in Python 3.13 and this project has no runtime dependencies). Every upload is written to the access audit.
- **Upload trust boundary**: names are sanitised before anything is written (path separators and control characters stripped, repeats numbered rather than overwritten, the destination verified to be inside the uploads directory), an extension allow-list (**no executables**, and uploads are never executed), per-file and per-person size limits, 0600 permissions.
- **User tiers**: define them under `[auth.roles.<tier>]` with a label, whether they administer, `deny_tools`, and a default quota. A denied tool is **absent** rather than refused — it never reaches the model's tool list, so a restricted account is never promised something that then fails. Quotas resolve person → stored record → tier → site default. The built-in `admin` / `user` behave exactly as before.

## 1.5.1 — 2026-09-30

修 1.5.0 的兩個排版問題，都出在「同一件事有兩個地方在決定」。

- **切到「管理」或「艦隊」時，空狀態的建議卡還留在頁面最上方。** 視圖切換是用 JS 設 `hidden` 屬性做的，但 `.starters` 在樣式表裡有明確的 `display:grid`，`hidden` 蓋不過去。現在哪個視圖在畫面上只由 body 的一個 class 決定，JS 不再逐個元素設 `hidden` 或 inline `display`。
- **「管理」與「艦隊」的標題被拉成置中的大字。** `.hero` 是這兩頁共用的區塊標題樣式，1.5.0 把落地頁的置中、放大與光暈直接加在上面。這些現在限定在落地頁自己的 `#hero`。

Two layout fixes from 1.5.0, both cases of two places deciding the same thing.

- **The starter cards stayed at the top of the admin and fleet views.** View switching set the `hidden` property from JS, but `.starters` carries an explicit `display:grid` in the stylesheet, which wins. Which view is on screen is now decided by a single body class, and JS no longer sets `hidden` or an inline `display` per element.
- **The admin and fleet headings were centred and oversized.** `.hero` is the shared section-heading block those views use, and 1.5.0 put the landing page's centring, larger type and glow directly on it. Those now apply only to the landing page's own `#hero`.

## 1.5.0 — 2026-09-30

Web UI 重新排版。舊版把狀態晶片和導覽按鈕塞在同一列，人一多、晶片一長就擠成三行把按鈕推開；空狀態只有兩行字，中間留一大片白。

- **導覽列改成三段式且永不換行**：左邊 logo，中間橫向導覽（新對話／艦隊／管理／紀錄，目前所在用淡色底標示），右邊使用者選單。模型、沙箱、審批模式與今日配額（含進度條）收進使用者選單，不再佔用工具列。
- **空狀態重做**：置中的標題與說明，下方四張建議任務卡（點一下直接送出），內容在視窗內垂直置中，緩慢漂移的品牌光暈給深色以外的層次。有對話之後這一整區收起，換成一條狀態列顯示目前對話、執行狀態與用量。
- **行動版**：導覽在 375px 下原本重疊，現在第一列放 logo 與使用者頭像、第二列放可橫向捲動的導覽；建議卡改單欄，hero 字級與間距一併調整。
- 尊重 `prefers-reduced-motion`：關閉光暈漂移與卡片進場動畫。

The Web UI has been re-laid out. The old toolbar mixed status chips with navigation buttons, so a longer chip pushed the buttons onto a third row; the empty state was two lines of text above a large blank area.

- **Three-zone toolbar that never wraps**: wordmark, horizontal navigation (new chat / fleet / admin / history, with the current view on a tinted background), and a user menu. Model, sandbox, approval mode and today's quota (with a meter) moved into that menu instead of crowding the toolbar.
- **Rebuilt empty state**: a centred heading and description over four starter cards that send their task on click, vertically centred in the viewport, with a slow brand-coloured glow for depth. Once a conversation starts the whole area collapses into a single status row.
- **Phone layout**: the toolbar used to overlap at 375px; the wordmark and avatar now share the first row and the navigation scrolls sideways on the second. Starter cards go single-column, with hero type and spacing adjusted to match.
- `prefers-reduced-motion` turns off the glow and the card entrance animation.

## 1.4.2 — 2026-09-30

- 修正 1.4.0 引入的問題：節點綁在對外位址並以 `[auth]` 取代共用 token 時，首頁被 `forbidden host` 擋住，等於開了帳號就進不了 UI。防 DNS rebinding 的 Host 檢查現在只在「完全沒有憑證」的安裝上生效——有 token 或有登入機制時，首頁照常提供（頁面本身不含任何資料，所有 `/api` 路由仍然要求憑證）。
- Fix a 1.4.0 regression: a node bound to a non-loopback address that uses `[auth]` instead of a shared token had its index page refused with `forbidden host`, so enabling accounts made the UI unreachable. The DNS-rebinding Host check now applies only to an install with no credential at all; with a token or sign-in configured the page is served (it holds no data, and every `/api` route still demands a credential).

## 1.4.1 — 2026-09-30

- 服務使用報告的「沙箱」項目改為**實際探測**後端，而不是照設定值回報：`auto` 在沒有可用後端的機器上（常見於 Ubuntu 24.04 停用未授權 user namespaces）會被列為未達建議設定並進入待處理事項，不再顯示「本期無異常」。報告的價值在於說出系統自己的問題，這一項原本說反了。
- 新增 [學校與公部門部署指南](docs/deployment-school.zh.md)：三層架構、模型來源國確認、多使用者節點與 LDAP 設定、桌面版發佈、Ubuntu 24.04 的 user namespaces 問題與三條處理路徑、九項交付前檢查清單、每月例行工作。
- The usage report's sandbox entry now **probes** the backend instead of trusting the configured mode: `auto` on a machine with no working backend (commonly Ubuntu 24.04, which restricts unprivileged user namespaces) is reported as below the recommended setting and raised as an issue, rather than contributing to "no anomalies this period". A report exists to state the system's own problems, and this one had it backwards.
- New [deployment guide for schools and public-sector sites](docs/deployment-school.zh.md): the three-layer architecture, confirming a model's country of origin, multi-user and LDAP configuration, shipping the desktop build, the Ubuntu 24.04 user-namespace problem with three ways out, a nine-item acceptance checklist, and the monthly routine.

## 1.4.0 — 2026-09-30

多使用者與交付治理：一台機器可以同時服務一群人，而且說得出誰用了什麼、花了多少、安不安全。

- **使用者身分（`[auth]`）**：本機帳號（PBKDF2-HMAC-SHA256，雜湊存 0600 檔，密碼永不進設定檔）或學校目錄（`[auth.ldap]`，純標準函式庫的 LDAP simple bind，拒絕空密碼的匿名綁定、DN 樣板防注入、ldaps 預設驗憑證）。連續失敗會暫時鎖定，登入成敗一律寫入 `access-audit.jsonl`。不設這一段時行為與 1.3.x 完全相同。
- **每人獨立的工作階段**：session 記錄改存 `sessions/u/<使用者>/`，對話列表、session 清單、艦隊視圖與用量只回該使用者自己的；管理者才看得到全體。
- **每人配額（`quota_tokens_per_day` / `_per_month`）**：跨任務、跨重啟累計，超額在下一次模型呼叫前硬停。以磁碟上的記錄為真本，涵蓋 CLI、Web、Telegram 與子代理。
- **服務使用報告**：`GET /api/usage-report`（管理者限定）與 `xharness report` 產出六塊——誰在用、花多少、自建 vs 外購、設備有沒有用到、對外串接安不安全、系統健康與治理。`scripts/report/build_usage_report.py` 把它做成 Word（選配 `--pdf`）。報表會揭露系統自己的問題：未歸戶的用量、連不上的節點、零用量的設備、登入失敗。
- **機密防護檢查頁**：`GET /api/security-check`（管理者限定）與 UI 的「管理」分頁，逐項講人話並附修法——設定檔有沒有明文機密、機密有沒有進網址、帳號檔與權杖檔的權限、對外綁定有沒有權杖、沙箱模式、LDAP 是否加密。永遠不顯示機密內容。
- **桌面版可同時當艦隊節點（`[desktop] node = true`）**：同一個視窗多開一個帶權杖的對外埠，使用者用得順、資訊中心看得到，不必二選一。權杖首次啟動自動產生成 0600 檔案。
- **集中遮罩（`redact.py`）**：稽核記錄、錯誤訊息與工作階段記錄統一過一次遮罩，Bearer 權杖、網址查詢字串裡的金鑰、`sk-`／`hf_`／`ghp_` 形狀與連線字串密碼都不會被寫下來。
- CLI：新增 `xharness users [list|add|password|disable|audit]`（密碼用互動輸入，不經命令列）與 `xharness report`。停用帳號是停用不是刪除，歷史用量才歸得了戶。

Multi-user operation and delivery governance: one machine can serve a group of
people and still answer who used what, what it cost, and whether it is safe.

- **Identity (`[auth]`)**: local accounts (PBKDF2-HMAC-SHA256, hashes in a 0600 file, passwords never in the config) or the site directory (`[auth.ldap]`, an LDAP simple bind written against the standard library only — empty-password anonymous binds refused, DN templates injection-proof, ldaps verified by default). Repeated failures lock an account temporarily; every sign-in and refusal lands in `access-audit.jsonl`. Without this section the behaviour is exactly 1.3.x.
- **Per-user sessions**: transcripts move to `sessions/u/<user>/`; conversation lists, session lists, the fleet view and usage return only that person's own work. Administrators see everyone.
- **Per-user quotas** (`quota_tokens_per_day` / `_per_month`): accumulated across tasks and restarts, hard-stopping before the next model call. The session logs on disk are the source of truth, so CLI, Web, Telegram and subagent traffic all count.
- **Service usage report**: `GET /api/usage-report` (admin only) and `xharness report` produce six blocks — who used it, what it cost, self-hosted vs bought-in, whether the hardware was used, whether outbound integrations are safe, system health and governance. `scripts/report/build_usage_report.py` turns it into a Word document (optional `--pdf`). The report states its own problems: unattributed usage, unreachable nodes, idle hardware, failed sign-ins.
- **Secret-handling self-check**: `GET /api/security-check` (admin only) and the UI's admin tab, each finding in plain language with the fix beside it — inline secrets in the config, secrets in URLs, permissions on the account and token files, an exposed binding without a token, the sandbox mode, LDAP encryption. It never shows a secret's value.
- **The desktop window can be a fleet node** (`[desktop] node = true`): a second, token-protected listener on the same instance, so the app stays usable for the person in front of it and visible to the people responsible for it. The token is generated into a 0600 file on first launch.
- **Central redaction (`redact.py`)**: audit records, error messages and transcripts pass through one masker, so bearer tokens, secrets in URL query strings, `sk-` / `hf_` / `ghp_` shapes and connection-string passwords are never written down.
- CLI: `xharness users [list|add|password|disable|audit]` (passwords typed, never passed as arguments) and `xharness report`. Disabling an account keeps its history attributable; deleting would orphan it.

## 1.3.2 — 2026-09-21

- CI：修 bandit SAST 發現——`desktop.py` 關閉時銷毀可能已關閉的原生視窗那段 `try/except/pass` 補上理由並登錄 SSDLC nosec 清單，不再靜默跳過。
- CI: fix a bandit SAST finding — the try/except/pass around destroying a possibly-already-closed native window on desktop shutdown now carries a justification and is registered in the SSDLC nosec list instead of being silently skipped.

## 1.3.1 — 2026-09-21

- Telegram：按下「允許／拒絕」後把按鈕換成結果文字（之前只有一閃即逝的提示，看起來像沒反應）；工具跑完也回報一行；聊天型訊息（問候、閒聊）直接回答不動工具，不再對「還在嗎」跑 `ls`。`WebApp.create()` 多了 `extra_system`、`AgentOptions.system_suffix`。
- Telegram: after allow / deny the buttons are replaced with the verdict (before, only a transient toast, which looked like nothing happened); tool completion is reported too; chat-style messages (greetings, small talk) are answered directly without tools — no more `ls` in reply to "are you there". `WebApp.create()` gains `extra_system`, `AgentOptions.system_suffix`.

## 1.3.0 — 2026-09-21

- 新增桌面版：`xharness desktop` 把 Web UI 開在原生視窗（pywebview，選配 `xharness[desktop]`），伺服器綁隨機 loopback 埠、關窗即停；沒有設定檔時視窗顯示建立方式。`packaging/desktop/build.py` 以 PyInstaller 打包成 `xHarness.app`＋`.dmg`／`xHarness.exe`。`web.start_server()` 從 `serve()` 抽出供兩者共用。
- Desktop app: `xharness desktop` opens the Web UI in a native window (pywebview, optional `xharness[desktop]`); the server binds a random loopback port and stops when the window closes; with no config the window shows how to create one. `packaging/desktop/build.py` bundles `xHarness.app` + `.dmg` / `xHarness.exe` with PyInstaller. `web.start_server()` is split out of `serve()` for both to share.

## 1.2.0 — 2026-09-21

- 新增瀏覽器工具（`[tools] browser = "<camofox 位址>"`）：`web_search` 在真瀏覽器開 DuckDuckGo 結果頁、回傳標題／網址／摘要（結果頁的跳轉連結已還原成真實網址）；`browser_open` 回傳渲染後可見文字。預設走審批，`browser_approval = false` 可放行。
- Browser tools (`[tools] browser = "<camofox url>"`): `web_search` opens the DuckDuckGo results page in a real browser and returns title / URL / snippet (redirect links unwrapped to the real URL); `browser_open` returns the rendered visible text. Approval-gated by default; `browser_approval = false` waives it.

## 1.1.0 — 2026-09-21

- 新增 Telegram 通道（`[channels.telegram]`）：手機直接對節點下任務、有副作用的工具以「允許／拒絕」按鈕審批、`/new` `/stop` `/usage` `/status` 指令；每個聊天就是一個普通對話，艦隊視圖、煞車、session 記錄全部共用。只服務 `allowed_chats`，其餘不回應；token 只從 `token_file` 或 `token_env` 讀。
- 新增 `POST /api/notify {text, chats?}`：讓平台、排程或其他系統把通知推到已掛上的通道；沒有通道回 503。
- Telegram channel (`[channels.telegram]`): drive a node from your phone, approve mutating tools with allow / deny buttons, `/new` `/stop` `/usage` `/status`; every chat is an ordinary conversation sharing the fleet view, the budget brake and the session log. Only `allowed_chats` are served; the token is read from `token_file` or `token_env` only.
- `POST /api/notify {text, chats?}`: let the platform, a scheduler or any other system push a notification through the mounted channels; 503 when none is mounted.

## 1.0.6 — 2026-09-19

- Web UI：側面板新增「工具」區——列出所有工具（標示有副作用）、沙箱狀態、MCP server 與各自貢獻的工具數；新增 `GET /api/tools`。
- Web UI: a "工具" section in the side panel lists every tool (mutating flagged), the sandbox state, and each MCP server with its tool count; new `GET /api/tools`.

## 1.0.5 — 2026-09-19

- Web：終端只記錄寫入與錯誤（艦隊輪詢的 GET 不再洗版）；分頁在背景時暫停艦隊輪詢。
- Web: the terminal logs writes and errors only (fleet polling GETs no longer flood it); fleet polling pauses while the tab is hidden.

## 1.0.4 — 2026-09-19

- Web UI：加上瀏覽器分頁圖示（伺服器自帶的 SVG，品牌紅底白 X）。
- Web UI: browser tab icon (server-provided SVG favicon).

## 1.0.3 — 2026-09-19

- Web UI：艦隊視圖的「目前對話」卡片改用淡色底標示，不再用彩色描邊。
- Web UI: the current conversation card in the fleet view is marked with a tinted background instead of a colored outline.

## 1.0.2 — 2026-09-19

- Web UI：導覽列新增「對話：…」晶片，「回到對話」按鈕寫出目前對話的標題，艦隊視圖把目前對話的卡片標為「目前對話」——多個對話並存時一眼知道現在在哪一個。
- Web UI: a "對話：…" chip in the top bar, the fleet toggle names the current conversation, and the fleet view marks the current card — with many conversations open it is always clear which one you are in.

## 1.0.1 — 2026-09-19

- Web UI：在艦隊視圖按「新對話」或從面板選對話時，現在會切回逐字稿（之前停留在艦隊、每按一次多一張閒置卡）。
- Web UI: creating a conversation or picking one from the panel while in the fleet view now returns to the transcript (it used to stay on the fleet grid and add an idle card per click).

## 1.0.0 — 2026-09-19

首個正式版。從 0.1（2026-08-22）到 1.0 共 10 個功能版本，全部在地端機群實測。

- **核心**：一切皆插件的 `Context`／`Harness`；OpenAI 相容串流 adapter（llama.cpp／vLLM／Ollama／閘道皆可）；工具 bash／read／write／edit／glob／grep／todo；審批策略；JSONL session 與 `--resume`；headless 與 REPL
- **治理**：探測制沙箱（Seatbelt／bwrap）、telemetry 成本煞車、`security_scan`、MCP client、預設關閉的 webfetch、AGENTS.md／CLAUDE.md 注入、SSDLC 威脅模型與 CI 安全閘門（bandit／pip-audit／gitleaks 全歷史）
- **評測**：`xharness eval` TOML 案例套件、七種檢查、內建 `evals/basic`
- **多 agent**：subagent 與平行 batch（子代理不遞迴、副作用回流父審批）
- **介面**：零相依 Web UI（串流、審批卡、IME 防護、開燈關燈）、艦隊視圖（就地審批／停止）、多節點 hub（token 只在檔案或環境變數、只代理審批與停止）、用量歷史趨勢圖
- **記憶**：一則一檔的可稽核記憶、主題頁、彙整（dry-run 預設）、到期與重驗（只歸檔不刪）
- **供應端**：型錄預設集與 `providers probe`
- **1.0 修正**：system prompt 明講實際模型身分，禁止冒稱 GPT／Claude／Gemini 等他家模型

## 1.0.0 — 2026-09-19 (English)

First stable release; ten feature releases since 0.1 (2026-08-22), all exercised on an on-prem fleet.

- **Core**: everything-is-a-plugin `Context`/`Harness`; OpenAI-compatible streaming adapter; bash/read/write/edit/glob/grep/todo tools; approval policy; JSONL sessions with `--resume`; headless and REPL modes
- **Governance**: probed sandbox (Seatbelt/bwrap), telemetry cost brakes, `security_scan`, MCP client, opt-in webfetch, AGENTS.md/CLAUDE.md injection, SSDLC threat model and CI security gates (bandit, pip-audit, full-history gitleaks)
- **Evaluation**: `xharness eval` TOML suites with seven check kinds and the bundled `evals/basic`
- **Multi-agent**: subagents and parallel batches (no recursion; side effects route through the parent's approval)
- **Interfaces**: zero-dependency Web UI (streaming, approval cards, IME-safe composer, light/dark), fleet view with inline approve/stop, multi-node hub (tokens only in files or env, approvals and stop proxied), usage history trend chart
- **Memory**: auditable one-file-per-fact memory, topic pages, consolidation (dry-run by default), expiry and re-verification (archive, never delete)
- **Providers**: catalog presets and `providers probe`
- **1.0 fix**: the system prompt states the real model identity and forbids claiming to be GPT, Claude, Gemini, or any other vendor's model
